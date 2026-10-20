"""
Purpose: Planner agent — inspects the live site and decides what is worth testing, how many scenarios, and positive vs negative coverage.
Reads: target_url, requirements (from test_request)
Writes: test_plan
Must not: write Playwright code, exceed the scenario_cap, invent credentials
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Mapping

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError

from contracts.scenario import Scenario
from llm.client import (
    _invoke_tool,
    _truncate,
    get_model,
    message_text,
    record_model_used,
)

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROMPT_PATH = PROJECT_ROOT / "prompts" / "planner.md"
MAX_TOOL_ROUNDS = 6
MAX_PARSE_RETRIES = 1

def generate_plan(request, llm_client=None, sandbox_mode=False):

    if sandbox_mode:
        return mock_generate_plan(request)

    # return real_generate_plan(request, llm_client)   //call llm
    raise NotImplementedError(
        "Real Planner is not implemented yet."
    )


def mock_generate_plan(request):
    scenario = Scenario(
        name="Invalid Login",
        steps=[
            {
                "action": "navigate",
                "target": request.get("url") or "https://example.com/login"
            },
            {
                "action": "fill",
                "target": "username",
                "value": "invalid_user"
            },
            {
                "action": "fill",
                "target": "password",
                "value": "wrong_password"
            },
            {
                "action": "click",
                "target": "Login"
            },
            {
                "action": "verify",
                "target": "Invalid credentials"
            }
        ],
        expected_result="Error message displayed"
    )

    return [scenario.model_dump()]


def build_planner_agent(model_string: str, mcp_tools: list):
    #     -> Creates a LangChain agent with the planner system prompt (prompts/planner.md),
    #        structured output (list[Scenario]), and allowed MCP tools:
    #        browser_navigate, browser_snapshot, browser_click, browser_type
    model = get_model(model_string)
    return model.bind_tools(mcp_tools) if mcp_tools else model

def _parse_scenarios(text: str, cap: int) -> list[Scenario]:
    stripped = text.strip()
    fenced = re.compile(r"```(?:json)?\s*\n(.*?)\n```", re.S).search(stripped)
    if fenced:
        stripped = fenced.group(1).strip()
    start = stripped.find("[")
    if start == -1:
        raise ValueError("No JSON array found in reply")
    data = json.loads(stripped[start:])
    if not isinstance(data, list):
        raise ValueError("Expected a JSON array")
    return [Scenario.model_validate(item) for item in data][:cap]


def run_planner(state: Mapping[str, Any], *, mcp_tools: list | None = None) -> dict[str, Any]:
    #     -> LangGraph node function
    #     -> Reads target_url and requirements from state
    #     -> Calls build_planner_agent, invokes it, validates output as list[Scenario]
    #     -> One retry with validation error on structured-output failure
    #     -> Writes test_plan; records model used in models_used["planner"]
    errors = list(state.get("errors") or [])
    try:
        request = state.get("test_request") or {}
        target_url = state.get("target_url") or request.get("url")
        requirements = request.get("requirements", "")
        scenario_cap = request.get("scenario_cap", 3)

        model_string = request.get("planner_model") or os.environ.get("DEFAULT_MODEL")
        if not model_string:
            raise ValueError("No model configured; set DEFAULT_MODEL in .env")

        system_prompt = PROMPT_PATH.read_text(encoding="utf-8").replace(
            "{{ scenario_cap }}", str(scenario_cap)
        )

        tools = mcp_tools or []
        agent = build_planner_agent(model_string, tools)
        tools_by_name = {t.name: t for t in tools}

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=f"Target URL: {target_url}\n\nRequirements:\n{requirements}"),
        ]

        reply = None
        for round_no in range(MAX_TOOL_ROUNDS + 1):
            reply = agent.invoke(list(messages))
            messages.append(reply)
            tool_calls = list(getattr(reply, "tool_calls", None) or [])
            if not tool_calls:
                break
            if round_no == MAX_TOOL_ROUNDS:
                messages.append(HumanMessage(content="Tool budget exhausted. Reply with the JSON array only."))
                reply = agent.invoke(list(messages))
                messages.append(reply)
                break
            for call in tool_calls:
                tool = tools_by_name.get(call["name"])
                if tool is None:
                    content = f"error: unknown tool '{call['name']}'"
                else:
                    try:
                        output = _invoke_tool(tool, call.get("args") or {})
                        content = _truncate(output if isinstance(output, str) else json.dumps(output, default=str))
                    except Exception as exc:
                        content = f"error: {exc}"[:600]
                messages.append(ToolMessage(content=content, tool_call_id=call["id"], name=call["name"]))

        final_text = message_text(reply)
        for attempt in range(MAX_PARSE_RETRIES + 1):
            try:
                scenarios = _parse_scenarios(final_text, scenario_cap)
                break
            except (ValueError, ValidationError) as exc:
                logger.warning("planner output rejected (attempt %d): %s", attempt + 1, exc)
                if attempt == MAX_PARSE_RETRIES:
                    raise
                messages.append(HumanMessage(
                    content=f"Your reply could not be parsed: {exc}\nReply with a JSON array of Scenario objects only."
                ))
                reply = agent.invoke(list(messages))
                messages.append(reply)
                final_text = message_text(reply)

        update: dict[str, Any] = {
            "test_plan": [s.model_dump() for s in scenarios],
            "errors": errors,
        }
        update.update(record_model_used("planner", model_string, state))
        return update

    except Exception as exc:
        logger.exception("planner node failed")
        return {"errors": [*errors, f"planner: {exc}"]}

