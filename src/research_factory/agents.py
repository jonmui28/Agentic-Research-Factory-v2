"""Deterministic role pipeline used by the first local prototype."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any


SUPPORTED_EXPERIMENT = "toy-optimization"
MAX_TRIALS = 2_000


def _sections(markdown: str) -> dict[str, str]:
    headings = list(re.finditer(r"(?m)^#{1,6}\s+(.+?)\s*$", markdown))
    result: dict[str, str] = {}
    for index, match in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(markdown)
        title = match.group(1).strip().lower()
        body = markdown[match.end() : end].strip()
        result[title] = body
    return result


def intake_agent(request_text: str) -> dict[str, Any]:
    sections = _sections(request_text)
    experiment_match = re.search(
        r"(?im)^\s*(?:experiment|experiment id)\s*:\s*([a-z0-9_-]+)\s*$",
        request_text,
    )
    hypothesis = sections.get("hypothesis", "")
    method = sections.get("proposed method", sections.get("method", ""))
    constraints = sections.get("constraints", "")
    missing = [
        name
        for name, value in (
            ("hypothesis", hypothesis),
            ("proposed method", method),
            ("experiment identifier", experiment_match.group(1) if experiment_match else ""),
        )
        if not value.strip()
    ]
    return {
        "agent": "research_intake",
        "status": "complete" if not missing else "needs_information",
        "hypothesis": hypothesis,
        "proposed_method": method,
        "experiment_id": experiment_match.group(1) if experiment_match else None,
        "constraints": constraints,
        "missing_fields": missing,
    }


def methods_reviewer_agent(intake: dict[str, Any], trials: int) -> dict[str, Any]:
    issues: list[str] = []
    if intake["experiment_id"] != SUPPORTED_EXPERIMENT:
        issues.append(f"Only the {SUPPORTED_EXPERIMENT!r} plugin is executable in this prototype.")
    method = intake["proposed_method"].lower()
    supported_method = any(
        phrase in method
        for phrase in ("random search", "uniform random", "uniform sampling", "randomly sample")
    )
    if not supported_method:
        issues.append("The supported plugin requires a uniform random-search method.")
    if intake["missing_fields"]:
        issues.append("The request is missing: " + ", ".join(intake["missing_fields"]) + ".")
    if trials < 1 or trials > MAX_TRIALS:
        issues.append(f"Evaluation count must be between 1 and {MAX_TRIALS}.")
    return {
        "agent": "methods_reviewer",
        "status": "eligible" if not issues else "needs_revision",
        "findings": issues or [
            "The requested method matches the bounded synthetic optimization plugin.",
            "This run validates the workflow and does not test a real-world scientific hypothesis.",
        ],
        "checks": {
            "supported_experiment": intake["experiment_id"] == SUPPORTED_EXPERIMENT,
            "supported_method": supported_method,
            "evaluation_budget": 1 <= trials <= MAX_TRIALS,
            "required_request_fields": not intake["missing_fields"],
        },
    }


def experimental_designer_agent(
    intake: dict[str, Any], methods_review: dict[str, Any], trials: int, seed: int
) -> dict[str, Any]:
    return {
        "agent": "experimental_designer",
        "status": "complete",
        "protocol": {
            "experiment_id": SUPPORTED_EXPERIMENT,
            "objective": "f(x, y) = (x - 2.5)^2 + (y + 1.5)^2",
            "known_optimum": {"x": 2.5, "y": -1.5, "value": 0.0},
            "method": "Uniform random search over x and y in [-5, 5].",
            "trials": trials,
            "seed": seed,
            "metrics": ["best_objective", "best_x", "best_y", "evaluations", "runtime_seconds"],
            "expected_outputs": ["results.csv", "manifest.json", "report.md", "plan.json"],
            "resource_limits": {"max_evaluations": MAX_TRIALS, "network_access": False},
            "request_hypothesis": intake["hypothesis"],
            "request_method": intake["proposed_method"],
            "methods_review_status": methods_review["status"],
        },
    }


def plan_reviewer_agent(
    intake: dict[str, Any], methods_review: dict[str, Any], protocol: dict[str, Any]
) -> dict[str, Any]:
    checks = {
        "hypothesis_present": bool(intake["hypothesis"].strip()),
        "supported_experiment": protocol["protocol"]["experiment_id"] == SUPPORTED_EXPERIMENT
        and intake["experiment_id"] == SUPPORTED_EXPERIMENT,
        "method_compatible": methods_review["checks"]["supported_method"],
        "budget_bounded": 1 <= protocol["protocol"]["trials"] <= MAX_TRIALS,
        "approval_required": True,
    }
    eligible = all(checks.values()) and methods_review["status"] == "eligible"
    return {
        "agent": "plan_reviewer",
        "status": "eligible" if eligible else "needs_revision",
        "eligible_for_approval": eligible,
        "checks": checks,
        "findings": [] if eligible else ["Resolve the failed checks before approval."],
    }


def create_plan(request_text: str, trials: int = 250, seed: int = 7) -> dict[str, Any]:
    if not 0 <= seed <= 2_147_483_647:
        raise ValueError("Seed must be between 0 and 2,147,483,647.")
    created_at = datetime.now(timezone.utc)
    intake = intake_agent(request_text)
    methods_review = methods_reviewer_agent(intake, trials)
    protocol = experimental_designer_agent(intake, methods_review, trials, seed)
    reviewer = plan_reviewer_agent(intake, methods_review, protocol)
    return {
        "schema_version": 1,
        "plan_id": "plan-" + created_at.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8],
        "created_at": created_at.isoformat(),
        "request_text": request_text,
        "intake": intake,
        "methods_review": methods_review,
        "protocol": protocol["protocol"],
        "plan_review": reviewer,
        "approval_required": True,
        "approval_status": "not_approved",
        "scope_note": "This synthetic workflow demo does not test a real-world scientific hypothesis.",
    }


def validate_plan(plan: dict[str, Any]) -> None:
    """Recompute all rule-based reviews so edited plans cannot bypass the gate."""
    required = {
        "schema_version",
        "plan_id",
        "created_at",
        "request_text",
        "intake",
        "methods_review",
        "protocol",
        "plan_review",
        "approval_required",
        "approval_status",
        "scope_note",
    }
    if not required.issubset(plan) or plan.get("schema_version") != 1:
        raise ValueError("Plan is missing required fields or uses an unsupported schema version.")
    if not re.fullmatch(r"plan-\d{8}T\d{6}Z-[0-9a-f]{8}", str(plan.get("plan_id", ""))):
        raise ValueError("Plan identifier is malformed.")
    try:
        datetime.fromisoformat(str(plan["created_at"]))
    except ValueError as error:
        raise ValueError("Plan creation time is malformed.") from error
    if not isinstance(plan.get("request_text"), str):
        raise ValueError("Plan request_text must be a string.")
    protocol = plan.get("protocol")
    if not isinstance(protocol, dict):
        raise ValueError("Plan protocol must be an object.")
    trials = protocol.get("trials")
    seed = protocol.get("seed")
    if not isinstance(trials, int) or isinstance(trials, bool):
        raise ValueError("Plan trial count must be an integer.")
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= 2_147_483_647:
        raise ValueError("Plan seed must be an integer between 0 and 2,147,483,647.")

    intake = intake_agent(plan["request_text"])
    methods_review = methods_reviewer_agent(intake, trials)
    designed_protocol = experimental_designer_agent(intake, methods_review, trials, seed)["protocol"]
    plan_review = plan_reviewer_agent(intake, methods_review, {"protocol": designed_protocol})
    if plan.get("intake") != intake:
        raise ValueError("Plan intake no longer matches its request text. Generate a new plan.")
    if plan.get("methods_review") != methods_review:
        raise ValueError("Plan methods review is inconsistent. Generate a new plan.")
    if protocol != designed_protocol:
        raise ValueError("Plan protocol is inconsistent with the supported experiment. Generate a new plan.")
    if plan.get("plan_review") != plan_review:
        raise ValueError("Plan review is inconsistent. Generate a new plan.")
    if plan.get("approval_required") is not True or plan.get("approval_status") != "not_approved":
        raise ValueError("Plan approval state is invalid. Generate a new plan.")
    if plan.get("scope_note") != "This synthetic workflow demo does not test a real-world scientific hypothesis.":
        raise ValueError("Plan scope note is invalid. Generate a new plan.")


def results_analyst_agent(metrics: dict[str, float], plan: dict[str, Any]) -> str:
    protocol = plan["protocol"]
    return (
        "## Observations\n\n"
        f"Uniform random search evaluated {int(metrics['evaluations'])} candidates with seed "
        f"{int(protocol['seed'])}. The best observed objective was "
        f"{metrics['best_objective']:.8g} at (x={metrics['best_x']:.6g}, y={metrics['best_y']:.6g}).\n\n"
        "## Interpretation and limits\n\n"
        "The known minimum of this synthetic objective is 0 at (2.5, -1.5). The observed result "
        "describes only this bounded toy search. It does not validate a scientific hypothesis in "
        "another domain. A different seed or evaluation budget may produce a different best point.\n"
    )
