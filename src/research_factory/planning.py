"""Create and review a scientific design through the factory research roles."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .model_roles import invoke_role, save_role_record
from .role_contracts import ResearchRequest


def read_request(path: Path) -> ResearchRequest:
    if path.suffix.lower() not in {".md", ".txt", ".json"}:
        raise ValueError("Research request must be a Markdown, text, or JSON file.")
    content = path.read_text(encoding="utf-8-sig").strip()
    if path.suffix.lower() == ".json":
        return ResearchRequest.model_validate_json(content)
    return ResearchRequest(question=content, context="", constraints=[])


def draft_design(
    request: ResearchRequest,
    available_methods: list[str],
    max_measurements: int | None,
    project_root: Path,
) -> tuple[Path, dict]:
    if not request.question.strip() or any(not value.strip() for value in request.constraints):
        raise ValueError("The research question and supplied constraints must be nonempty.")
    methods = [method.strip() for method in available_methods]
    if "" in methods or len(methods) != len(set(methods)):
        raise ValueError("Available methods must be nonempty and unique.")
    if max_measurements is not None and max_measurements < 1:
        raise ValueError("--max-measurements must be positive.")

    request_payload = request.model_dump(mode="json")
    supplied_constraints = list(request.constraints)
    if max_measurements is not None:
        supplied_constraints.append(f"Use at most {max_measurements} measurements.")
    request_payload["constraints"] = supplied_constraints
    design_id = f"design-{uuid4().hex}"
    directory = project_root / "plans" / "_designs" / design_id
    directory.mkdir(parents=True)
    path = directory / "design.json"
    traces: list[dict] = []
    record = {
        "schema_version": 1,
        "design_id": design_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "pending",
        "execution_authorized": False,
        "request": request_payload,
        "available_methods": methods,
        "max_measurements": max_measurements,
        "invocations": traces,
    }

    def run_role(role_id: str, payload: dict) -> dict:
        traces.append({})
        try:
            return invoke_role(role_id, payload, traces[-1])
        finally:
            save_role_record(path, record)

    save_role_record(path, record)
    try:
        brief = run_role("research_intake", request_payload)
        record["brief"] = brief
        if not brief["question"].strip():
            raise ValueError("Research intake returned an empty question.")
        brief["constraints"] = list(dict.fromkeys([*supplied_constraints, *brief["constraints"]]))

        design = run_role("experimental_designer", {"brief": brief, "available_methods": methods})
        record["design"] = design
        chosen_methods = design["methods"]
        if not chosen_methods or any(not value.strip() for value in chosen_methods):
            raise ValueError("Draft design must identify at least one method.")
        if len(chosen_methods) != len(set(chosen_methods)):
            raise ValueError("Draft design methods must be unique.")
        if methods and not set(chosen_methods) <= set(methods):
            raise ValueError("Draft design selected a method outside the supplied list.")
        if not design["primary_metric"].strip() or not design["stopping_rule"].strip():
            raise ValueError("Draft design needs a primary metric and stopping rule.")
        budget = design["measurement_budget"]
        if budget < 1 or (max_measurements is not None and budget > max_measurements):
            raise ValueError("Draft design measurement budget is outside the requested limits.")

        review = run_role("plan_reviewer", {"brief": brief, "design": design})
        record["review"] = review
        if review["verdict"] == "revise" or review["requested_changes"]:
            record["status"] = "needs_revision"
        elif brief["open_questions"]:
            record["status"] = "needs_clarification"
        else:
            record["status"] = "ready_for_review"
    except (OSError, ValueError, RuntimeError) as error:
        record.update(status="rejected", error=str(error))
    save_role_record(path, record)
    return path, record
