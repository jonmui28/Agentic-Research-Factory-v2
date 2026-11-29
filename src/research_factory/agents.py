"""Generic research-plan workflow; problem-specific behavior lives in plugins."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from math import isfinite
from typing import Any

from .plugins import MAX_EVALUATIONS, code_fingerprints, get_problem


def is_supported_experiment(experiment_id: str | None) -> bool:
    return get_problem(experiment_id) is not None


def _sections(markdown: str) -> dict[str, str]:
    headings = list(re.finditer(r"(?m)^#{1,6}\s+(.+?)\s*$", markdown))
    result: dict[str, str] = {}
    for index, match in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(markdown)
        result[match.group(1).strip().lower()] = markdown[match.end() : end].strip()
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
    plugin = get_problem(intake.get("experiment_id"))
    generic_checks = {
        "supported_experiment": plugin is not None,
        "required_request_fields": not intake["missing_fields"],
        "evaluation_budget": (
            isinstance(trials, int)
            and not isinstance(trials, bool)
            and 1 <= trials <= (plugin.max_evaluations if plugin else MAX_EVALUATIONS)
        ),
    }
    if plugin is None:
        return {
            "agent": "methods_reviewer",
            "status": "needs_revision",
            "findings": [
                f"No trusted local problem plugin is installed for {intake.get('experiment_id')!r}.",
                *(["The request is missing: " + ", ".join(intake["missing_fields"]) + "."]
                  if intake["missing_fields"] else []),
            ],
            "checks": {**generic_checks, "supported_method": False},
        }

    review = plugin.review_methods(intake, trials)
    checks = {**review.get("checks", {}), **generic_checks}
    eligible = review.get("status") == "eligible" and all(checks.values())
    findings = list(review.get("findings", []))
    if intake["missing_fields"]:
        findings.append("The request is missing: " + ", ".join(intake["missing_fields"]) + ".")
    if not generic_checks["evaluation_budget"]:
        findings.append(
            f"Evaluation count must be between 1 and {plugin.max_evaluations}."
        )
    return {
        "agent": "methods_reviewer",
        "status": "eligible" if eligible else "needs_revision",
        "findings": findings,
        "checks": checks,
    }


def next_step_proposer_agent(previous_run: dict[str, Any]) -> dict[str, Any]:
    plugin = get_problem(previous_run.get("experiment_id"))
    if plugin is None:
        raise ValueError("No installed problem plugin can propose a follow-up for this run.")
    return plugin.suggest_next_step(previous_run)


def experimental_designer_agent(
    intake: dict[str, Any],
    methods_review: dict[str, Any],
    trials: int,
    seed: int,
    suggestion: dict[str, Any] | None = None,
) -> dict[str, Any]:
    plugin = get_problem(intake.get("experiment_id"))
    if plugin is None:
        return {
            "agent": "experimental_designer",
            "status": "incomplete",
            "protocol": {
                "experiment_id": intake.get("experiment_id"),
                "method": intake.get("proposed_method", ""),
                "trials": trials,
                "seed": seed,
                "resource_limits": {"max_evaluations": MAX_EVALUATIONS, "network_access": False},
            },
        }
    return {
        "agent": "experimental_designer",
        "status": "complete",
        "protocol": plugin.design_protocol(intake, methods_review, trials, seed, suggestion),
    }


def plan_reviewer_agent(
    intake: dict[str, Any],
    methods_review: dict[str, Any],
    protocol: dict[str, Any],
    suggestion: dict[str, Any] | None = None,
) -> dict[str, Any]:
    experiment_id = protocol.get("experiment_id")
    plugin = get_problem(experiment_id)
    checks = {
        "hypothesis_present": bool(intake["hypothesis"].strip()),
        "supported_experiment": plugin is not None
        and experiment_id == intake.get("experiment_id"),
        "method_compatible": methods_review.get("checks", {}).get("supported_method", False),
        "budget_bounded": (
            isinstance(protocol.get("trials"), int)
            and not isinstance(protocol.get("trials"), bool)
            and 1 <= protocol["trials"] <= (plugin.max_evaluations if plugin else MAX_EVALUATIONS)
        ),
        "followup_has_previous_run": suggestion is None or bool(suggestion.get("based_on_run_id")),
        "approval_required": True,
    }
    if plugin is not None:
        checks.update(plugin.protocol_checks(intake, methods_review, protocol, suggestion))
    eligible = all(checks.values()) and methods_review["status"] == "eligible"
    return {
        "agent": "plan_reviewer",
        "status": "eligible" if eligible else "needs_revision",
        "eligible_for_approval": eligible,
        "checks": checks,
        "findings": [] if eligible else ["Resolve the failed checks before approval."],
    }


def create_plan(
    request_text: str,
    trials: int = 250,
    seed: int = 7,
    previous_run: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not isinstance(trials, int) or isinstance(trials, bool) or not 1 <= trials <= MAX_EVALUATIONS:
        raise ValueError(f"Evaluation count must be between 1 and {MAX_EVALUATIONS}.")
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= 2_147_483_647:
        raise ValueError("Seed must be between 0 and 2,147,483,647.")
    if previous_run is not None and previous_run.get("experiment_id") != intake_agent(request_text).get("experiment_id"):
        raise ValueError("Follow-up request and parent run must use the same problem plugin.")

    created_at = datetime.now(timezone.utc)
    intake = intake_agent(request_text)
    plugin = get_problem(intake.get("experiment_id"))
    methods_review = methods_reviewer_agent(intake, trials)
    suggestion = next_step_proposer_agent(previous_run) if previous_run else None
    designed = experimental_designer_agent(intake, methods_review, trials, seed, suggestion)
    protocol = designed["protocol"]
    reviewer = plan_reviewer_agent(intake, methods_review, protocol, suggestion)
    lineage = {
        "campaign_id": (
            previous_run.get("campaign_id") or f"campaign-{previous_run['run_id']}"
            if previous_run
            else "campaign-" + uuid.uuid4().hex[:12]
        ),
        "iteration": int(previous_run.get("iteration", 1)) + 1 if previous_run else 1,
        "parent_run_id": previous_run["run_id"] if previous_run else None,
    }
    return {
        "schema_version": 3,
        "plan_id": "plan-" + created_at.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8],
        "created_at": created_at.isoformat(),
        "request_text": request_text,
        "intake": intake,
        "methods_review": methods_review,
        "protocol": protocol,
        "plan_review": reviewer,
        "previous_run": previous_run,
        "next_step_suggestion": suggestion,
        "lineage": lineage,
        "approval_required": True,
        "approval_status": "not_approved",
        "scope_note": plugin.scope_note if plugin else "No trusted local problem plugin is installed.",
        "code_fingerprints": code_fingerprints(plugin),
    }


def validate_plan(plan: dict[str, Any]) -> None:
    """Recompute plugin decisions and generic checks before approval or execution."""
    required = {
        "schema_version", "plan_id", "created_at", "request_text", "intake", "methods_review",
        "protocol", "plan_review", "previous_run", "next_step_suggestion", "lineage",
        "approval_required", "approval_status", "scope_note", "code_fingerprints",
    }
    if not required.issubset(plan) or plan.get("schema_version") != 3:
        raise ValueError("Plan is missing required fields or uses an obsolete plan schema; draft a fresh plan.")
    if not re.fullmatch(r"plan-\d{8}T\d{6}Z-[0-9a-f]{8}", str(plan.get("plan_id", ""))):
        raise ValueError("Plan identifier is malformed.")
    try:
        datetime.fromisoformat(str(plan["created_at"]))
    except ValueError as error:
        raise ValueError("Plan creation time is malformed.") from error
    if not isinstance(plan.get("request_text"), str) or not isinstance(plan.get("protocol"), dict):
        raise ValueError("Plan request text or protocol is malformed.")
    protocol = plan["protocol"]
    trials, seed = protocol.get("trials"), protocol.get("seed")
    if not isinstance(trials, int) or isinstance(trials, bool):
        raise ValueError("Plan evaluation count must be an integer.")
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= 2_147_483_647:
        raise ValueError("Plan seed must be an integer between 0 and 2,147,483,647.")

    intake = intake_agent(plan["request_text"])
    plugin = get_problem(intake.get("experiment_id"))
    previous_run = plan.get("previous_run")
    if previous_run is not None:
        if not isinstance(previous_run, dict) or previous_run.get("status") != "FINISHED":
            raise ValueError("Follow-up plans require a completed previous run.")
        if previous_run.get("experiment_id") != intake.get("experiment_id") or plugin is None:
            raise ValueError("Follow-up plans require a previous run from the same installed problem plugin.")
        if not re.fullmatch(r"[0-9a-f]{32}", str(previous_run.get("run_id", ""))):
            raise ValueError("Previous run ID is malformed.")
        if not re.fullmatch(r"[0-9a-f]{64}", str(previous_run.get("manifest_sha256", ""))):
            raise ValueError("Previous run manifest digest is malformed.")
        iteration = previous_run.get("iteration", 1)
        if not isinstance(iteration, int) or isinstance(iteration, bool) or iteration < 1:
            raise ValueError("Previous run iteration is malformed.")
        if not isinstance(previous_run.get("metrics"), dict) or not isinstance(previous_run.get("parameters"), dict):
            raise ValueError("Previous run metrics or parameters are malformed.")
        if previous_run.get("campaign_id") is not None and not isinstance(previous_run.get("campaign_id"), str):
            raise ValueError("Previous run campaign ID is malformed.")
        if not previous_run["metrics"]:
            raise ValueError("Previous run has no metrics.")
        if any(
            not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value)
            for value in previous_run["metrics"].values()
        ):
            raise ValueError("Previous run metrics must be finite numbers.")

    methods_review = methods_reviewer_agent(intake, trials)
    suggestion = next_step_proposer_agent(previous_run) if previous_run else None
    protocol = experimental_designer_agent(intake, methods_review, trials, seed, suggestion)["protocol"]
    plan_review = plan_reviewer_agent(intake, methods_review, protocol, suggestion)
    lineage = plan.get("lineage")
    if not isinstance(lineage, dict) or not isinstance(lineage.get("campaign_id"), str):
        raise ValueError("Plan lineage is malformed.")
    expected_campaign = (
        previous_run.get("campaign_id") or f"campaign-{previous_run['run_id']}"
        if previous_run
        else lineage.get("campaign_id")
    )
    expected_lineage = {
        "campaign_id": expected_campaign,
        "iteration": int(previous_run.get("iteration", 1)) + 1 if previous_run else 1,
        "parent_run_id": previous_run["run_id"] if previous_run else None,
    }
    if previous_run is None and not re.fullmatch(r"campaign-[0-9a-f]{12}", lineage["campaign_id"]):
        raise ValueError("Initial campaign ID is malformed.")
    expected_scope = plugin.scope_note if plugin else "No trusted local problem plugin is installed."
    if plan.get("intake") != intake or plan.get("methods_review") != methods_review:
        raise ValueError("Plan intake or methods review is inconsistent. Generate a new plan.")
    if plan.get("protocol") != protocol:
        raise ValueError("Plan protocol is inconsistent with the selected problem plugin. Generate a new plan.")
    if plan.get("next_step_suggestion") != suggestion or plan.get("plan_review") != plan_review:
        raise ValueError("Plan suggestion or review is inconsistent. Generate a new plan.")
    if lineage != expected_lineage:
        raise ValueError("Plan lineage is inconsistent with its previous run.")
    if plan.get("approval_required") is not True or plan.get("approval_status") != "not_approved":
        raise ValueError("Plan approval state is invalid. Generate a new plan.")
    if plan.get("scope_note") != expected_scope:
        raise ValueError("Plan scope note is inconsistent with the selected problem plugin.")
    if plan.get("code_fingerprints") != code_fingerprints(plugin):
        raise ValueError("Framework or project executable code changed since this plan was drafted. Draft a new plan.")


def results_analyst_agent(metrics: dict[str, float], plan: dict[str, Any]) -> str:
    plugin = get_problem(plan.get("protocol", {}).get("experiment_id"))
    if plugin is None:
        raise ValueError("No installed problem plugin can analyze these results.")
    return plugin.analyze_results(metrics, plan)
