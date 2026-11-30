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


def _validate_design(design: dict, methods: list[str], max_measurements: int | None) -> None:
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
    minimum = 0 if max_measurements == 0 else 1
    if budget < minimum or (max_measurements is not None and budget > max_measurements):
        raise ValueError("Draft design measurement budget is outside the requested limits.")


def review_status(review: dict) -> str:
    if review["unresolved_questions"]:
        return "needs_clarification"
    if review["verdict"] == "revise" or review["requested_changes"]:
        return "needs_revision"
    return "ready_for_review"


def draft_design(
    request: ResearchRequest,
    available_methods: list[str],
    max_measurements: int | None,
    project_root: Path,
    *,
    max_iterations: int = 1,
) -> tuple[Path, dict]:
    if not request.question.strip() or any(not value.strip() for value in request.constraints):
        raise ValueError("The research question and supplied constraints must be nonempty.")
    methods = [method.strip() for method in available_methods]
    if "" in methods or len(methods) != len(set(methods)):
        raise ValueError("Available methods must be nonempty and unique.")
    if max_measurements is not None and max_measurements < 1:
        raise ValueError("--max-measurements must be positive.")
    if max_iterations < 1:
        raise ValueError("--max-iterations must be positive.")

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
    iterations: list[dict] = []
    record = {
        "schema_version": 2,
        "design_id": design_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "pending",
        "execution_authorized": False,
        "request": request_payload,
        "available_methods": methods,
        "max_measurements": max_measurements,
        "max_iterations": max_iterations,
        "iterations": iterations,
        "invocations": traces,
    }

    def run_role(role_id: str, payload: dict, iteration: int | None = None) -> dict:
        traces.append({"iteration": iteration})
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

        revision = None
        for number in range(1, max_iterations + 1):
            entry = {"number": number, "status": "pending"}
            iterations.append(entry)
            design = run_role("experimental_designer", {
                "brief": brief, "available_methods": methods, "revision": revision,
            }, number)
            entry["design"] = design
            _validate_design(design, methods, max_measurements)
            review = run_role("plan_reviewer", {
                "brief": brief, "design": design,
                "previous_review": revision["previous_review"] if revision else None,
            }, number)
            status = review_status(review)
            entry.update(review=review, status=status)
            record.update(design=design, review=review, status=status)
            save_role_record(path, record)
            if status != "needs_revision":
                break
            revision = {"previous_design": design, "previous_review": review}
    except (OSError, ValueError, RuntimeError) as error:
        if iterations and iterations[-1]["status"] == "pending":
            iterations[-1].update(status="rejected", error=str(error))
        record.update(status="rejected", error=str(error))
    save_role_record(path, record)
    return path, record
