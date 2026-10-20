"""
Purpose: TestRunState TypedDict — the single shared state object passed through every LangGraph node.
Reads: N/A (type definition only)
Writes: N/A (type definition only)
Must not: contain business logic
"""
from __future__ import annotations

from typing import TypedDict


class TestRunState(TypedDict, total=False):
    run_id: str
    test_request: dict
    target_url: str | None
    test_plan: list[dict]
    generated_test_files: list[str]
    validation_status: str | None
    validation_errors: list[str]
    generation_retry_count: int
    human_review_decision: str | None
    human_review_count: int
    reviewer_note: str | None
    edited_code: str | None
    execution_result: dict | None
    execution_evidence: list[dict]
    failure_analysis: dict | None
    failure_type: str | None
    fix_proposal: dict | None
    approval_decision: str | None
    healing_retry_count: int
    models_used: dict[str, str]
    terminal_status: str | None
    errors: list[str]
    report_path: str | None