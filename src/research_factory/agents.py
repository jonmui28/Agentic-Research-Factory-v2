"""Deterministic role pipeline used by the first local prototype."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from math import isfinite
from typing import Any


SUPPORTED_EXPERIMENT = "toy-optimization"
ACKLEY_EXPERIMENT = "ackley-optimization"
MAX_TRIALS = 2_000
GLOBAL_BOUNDS = {"x": [-5.0, 5.0], "y": [-5.0, 5.0]}
EXPERIMENTS = {
    SUPPORTED_EXPERIMENT: {
        "objective": "f(x, y) = (x - 2.5)^2 + (y + 1.5)^2",
        "known_optimum": {"x": 2.5, "y": -1.5, "value": 0.0},
        "initial_algorithm": "uniform_random",
    },
    ACKLEY_EXPERIMENT: {
        "objective": "Ackley(x, y), global minimum 0 at (0, 0)",
        "known_optimum": {"x": 0.0, "y": 0.0, "value": 0.0},
        "initial_algorithm": "uniform_random",
    },
}


def is_supported_experiment(experiment_id: str | None) -> bool:
    return experiment_id in EXPERIMENTS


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
    if not is_supported_experiment(intake["experiment_id"]):
        issues.append("The requested experiment has no trusted local plugin in this prototype.")
    method = intake["proposed_method"].lower()
    supported_phrases = (
        ("random search", "uniform random", "uniform sampling", "randomly sample", "differential evolution")
        if intake["experiment_id"] == ACKLEY_EXPERIMENT
        else ("random search", "uniform random", "uniform sampling", "randomly sample")
    )
    supported_method = any(
        phrase in method for phrase in supported_phrases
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
            "supported_experiment": is_supported_experiment(intake["experiment_id"]),
            "supported_method": supported_method,
            "evaluation_budget": 1 <= trials <= MAX_TRIALS,
            "required_request_fields": not intake["missing_fields"],
        },
    }


def next_step_proposer_agent(previous_run: dict[str, Any]) -> dict[str, Any]:
    """Suggest a bounded local refinement from the preceding toy run."""
    metrics = previous_run.get("metrics", {})
    parameters = previous_run.get("parameters", {})
    if previous_run.get("experiment_id") == ACKLEY_EXPERIMENT:
        try:
            best_objective = float(metrics["best_objective"])
            center = {axis: float(metrics[f"best_{axis}"]) for axis in GLOBAL_BOUNDS}
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("Previous Ackley run is missing valid best-point metrics.") from error
        if not isfinite(best_objective):
            raise ValueError("Previous Ackley run has a non-finite objective metric.")

        previous_algorithm = parameters.get("algorithm", "uniform_random")
        if best_objective > 1.0:
            if previous_algorithm != "differential_evolution":
                algorithm = "differential_evolution"
                rationale = (
                    f"The previous best Ackley objective ({best_objective:.6g}) exceeds the "
                    "predeclared 1.0 threshold. Keep the full domain and switch from pointwise "
                    "uniform sampling to population-based differential evolution to test whether "
                    "guided population updates improve search on the multimodal landscape."
                )
            else:
                algorithm = "uniform_random"
                rationale = (
                    f"Differential evolution still produced a best objective of {best_objective:.6g}, "
                    "above the predeclared 1.0 threshold. Use a fresh global uniform sample as a "
                    "method-change check instead of repeatedly applying the same optimizer."
                )
            bounds = {axis: list(interval) for axis, interval in GLOBAL_BOUNDS.items()}
        else:
            algorithm = "uniform_random"
            prior_bounds = parameters.get("search_bounds", GLOBAL_BOUNDS)
            bounds = {}
            for axis, (global_low, global_high) in GLOBAL_BOUNDS.items():
                try:
                    low, high = (float(value) for value in prior_bounds[axis])
                except (KeyError, TypeError, ValueError) as error:
                    raise ValueError("Previous Ackley run has malformed search bounds.") from error
                if not global_low <= low < high <= global_high:
                    raise ValueError("Previous Ackley search bounds are outside the supported domain.")
                radius = max((high - low) / 4.0, 0.05)
                bounds[axis] = [
                    round(max(global_low, center[axis] - radius), 12),
                    round(min(global_high, center[axis] + radius), 12),
                ]
            rationale = (
                f"The previous best Ackley objective ({best_objective:.6g}) met the "
                "predeclared 1.0 threshold. Refine locally around the best observed point with "
                "uniform sampling to test whether the candidate basin can be improved."
            )

        method = (
            "Differential evolution across the full bounded domain."
            if algorithm == "differential_evolution"
            else "Uniform random search within the proposed bounds."
        )
        return {
            "agent": "next_step_proposer",
            "status": "complete",
            "strategy": "ackley_result_threshold_adaptation",
            "algorithm": algorithm,
            "method": method,
            "search_bounds": bounds,
            "rationale": rationale,
            "based_on_run_id": previous_run["run_id"],
        }

    try:
        center = {axis: float(metrics[f"best_{axis}"]) for axis in GLOBAL_BOUNDS}
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("Previous run is missing valid best-point metrics.") from error

    prior_bounds = parameters.get("search_bounds", GLOBAL_BOUNDS)
    bounds: dict[str, list[float]] = {}
    for axis, (global_low, global_high) in GLOBAL_BOUNDS.items():
        try:
            low, high = (float(value) for value in prior_bounds[axis])
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("Previous run has malformed search bounds.") from error
        if not global_low <= low < high <= global_high:
            raise ValueError("Previous run search bounds are outside the supported domain.")
        radius = max((high - low) / 4.0, 0.05)
        bounds[axis] = [
            round(max(global_low, center[axis] - radius), 12),
            round(min(global_high, center[axis] + radius), 12),
        ]
        if bounds[axis][0] >= bounds[axis][1]:
            raise ValueError("Previous best point produced an empty follow-up search interval.")

    return {
        "agent": "next_step_proposer",
        "status": "complete",
        "strategy": "local_uniform_refinement",
        "search_bounds": bounds,
        "rationale": (
            "Center the next uniform-search batch on the previous best observed point and "
            "halve each interval width, while keeping the search inside the toy domain."
        ),
        "based_on_run_id": previous_run["run_id"],
    }


def experimental_designer_agent(
    intake: dict[str, Any], methods_review: dict[str, Any], trials: int, seed: int,
    suggestion: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if intake["experiment_id"] == ACKLEY_EXPERIMENT:
        definition = EXPERIMENTS[ACKLEY_EXPERIMENT]
        algorithm = suggestion["algorithm"] if suggestion else definition["initial_algorithm"]
        search_bounds = suggestion["search_bounds"] if suggestion else GLOBAL_BOUNDS
        method = (
            suggestion["method"]
            if suggestion
            else "Uniform random search over the full Ackley domain [-5, 5] for x and y."
        )
        return {
            "agent": "experimental_designer",
            "status": "complete",
            "protocol": {
                "experiment_id": ACKLEY_EXPERIMENT,
                "objective": definition["objective"],
                "known_optimum": definition["known_optimum"],
                "algorithm": algorithm,
                "method": method,
                "search_bounds": search_bounds,
                "trials": trials,
                "seed": seed,
                "adaptation_threshold": 1.0,
                "metrics": [
                    "best_objective", "best_x", "best_y", "distance_to_optimum",
                    "evaluations", "runtime_seconds",
                ],
                "expected_outputs": ["results.csv", "manifest.json", "report.md", "plan.json"],
                "resource_limits": {"max_evaluations": MAX_TRIALS, "network_access": False},
                "request_hypothesis": intake["hypothesis"],
                "request_method": intake["proposed_method"],
                "methods_review_status": methods_review["status"],
            },
        }

    search_bounds = suggestion["search_bounds"] if suggestion else GLOBAL_BOUNDS
    method = (
        "Uniform random search inside bounds proposed from the previous best point."
        if suggestion
        else "Uniform random search over x and y in [-5, 5]."
    )
    return {
        "agent": "experimental_designer",
        "status": "complete",
        "protocol": {
            "experiment_id": SUPPORTED_EXPERIMENT,
            "objective": "f(x, y) = (x - 2.5)^2 + (y + 1.5)^2",
            "known_optimum": {"x": 2.5, "y": -1.5, "value": 0.0},
            "method": method,
            "search_bounds": search_bounds,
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
    intake: dict[str, Any], methods_review: dict[str, Any], protocol: dict[str, Any],
    suggestion: dict[str, Any] | None = None,
) -> dict[str, Any]:
    experiment_id = protocol["protocol"]["experiment_id"]
    checks = {
        "hypothesis_present": bool(intake["hypothesis"].strip()),
        "supported_experiment": is_supported_experiment(experiment_id)
        and intake["experiment_id"] == experiment_id,
        "method_compatible": methods_review["checks"]["supported_method"],
        "budget_bounded": 1 <= protocol["protocol"]["trials"] <= MAX_TRIALS,
        "search_bounds_bounded": all(
            GLOBAL_BOUNDS[axis][0] <= protocol["protocol"]["search_bounds"][axis][0]
            < protocol["protocol"]["search_bounds"][axis][1]
            <= GLOBAL_BOUNDS[axis][1]
            for axis in GLOBAL_BOUNDS
        ),
        "followup_has_previous_run": suggestion is None or bool(suggestion.get("based_on_run_id")),
        "approval_required": True,
    }
    if experiment_id == ACKLEY_EXPERIMENT:
        checks["supported_algorithm"] = protocol["protocol"].get("algorithm") in {
            "uniform_random", "differential_evolution"
        }
        checks["algorithm_budget_valid"] = (
            protocol["protocol"].get("algorithm") != "differential_evolution"
            or protocol["protocol"]["trials"] >= 4
        )
        checks["adaptation_threshold_fixed"] = protocol["protocol"].get("adaptation_threshold") == 1.0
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
    if not 0 <= seed <= 2_147_483_647:
        raise ValueError("Seed must be between 0 and 2,147,483,647.")
    created_at = datetime.now(timezone.utc)
    intake = intake_agent(request_text)
    methods_review = methods_reviewer_agent(intake, trials)
    suggestion = next_step_proposer_agent(previous_run) if previous_run else None
    protocol = experimental_designer_agent(intake, methods_review, trials, seed, suggestion)
    reviewer = plan_reviewer_agent(intake, methods_review, protocol, suggestion)
    lineage = {
        "campaign_id": (
            previous_run.get("campaign_id")
            or f"campaign-{previous_run['run_id']}"
            if previous_run
            else "campaign-" + uuid.uuid4().hex[:12]
        ),
        "iteration": int(previous_run.get("iteration", 1)) + 1 if previous_run else 1,
        "parent_run_id": previous_run["run_id"] if previous_run else None,
    }
    return {
        "schema_version": 2,
        "plan_id": "plan-" + created_at.strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8],
        "created_at": created_at.isoformat(),
        "request_text": request_text,
        "intake": intake,
        "methods_review": methods_review,
        "protocol": protocol["protocol"],
        "plan_review": reviewer,
        "previous_run": previous_run,
        "next_step_suggestion": suggestion,
        "lineage": lineage,
        "approval_required": True,
        "approval_status": "not_approved",
        "scope_note": "This synthetic workflow demo does not test a real-world scientific hypothesis.",
    }


def _validate_legacy_plan(plan: dict[str, Any]) -> None:
    """Continue to accept already-approved draft plans from schema version 1."""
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
    designed_protocol = {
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
    }
    legacy_checks = {
        "hypothesis_present": bool(intake["hypothesis"].strip()),
        "supported_experiment": designed_protocol["experiment_id"] == SUPPORTED_EXPERIMENT
        and intake["experiment_id"] == SUPPORTED_EXPERIMENT,
        "method_compatible": methods_review["checks"]["supported_method"],
        "budget_bounded": 1 <= trials <= MAX_TRIALS,
        "approval_required": True,
    }
    legacy_eligible = all(legacy_checks.values()) and methods_review["status"] == "eligible"
    plan_review = {
        "agent": "plan_reviewer",
        "status": "eligible" if legacy_eligible else "needs_revision",
        "eligible_for_approval": legacy_eligible,
        "checks": legacy_checks,
        "findings": [] if legacy_eligible else ["Resolve the failed checks before approval."],
    }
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


def validate_plan(plan: dict[str, Any]) -> None:
    """Recompute all reviews and follow-up suggestions so edits cannot bypass approval."""
    if plan.get("schema_version") == 1:
        _validate_legacy_plan(plan)
        return
    required = {
        "schema_version", "plan_id", "created_at", "request_text", "intake", "methods_review",
        "protocol", "plan_review", "previous_run", "next_step_suggestion", "lineage",
        "approval_required", "approval_status", "scope_note",
    }
    if not required.issubset(plan) or plan.get("schema_version") != 2:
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
    trials, seed = protocol.get("trials"), protocol.get("seed")
    if not isinstance(trials, int) or isinstance(trials, bool):
        raise ValueError("Plan trial count must be an integer.")
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= 2_147_483_647:
        raise ValueError("Plan seed must be an integer between 0 and 2,147,483,647.")

    previous_run = plan.get("previous_run")
    if previous_run is not None:
        if not isinstance(previous_run, dict) or previous_run.get("status") != "FINISHED":
            raise ValueError("Follow-up plans require a completed previous run.")
        request_experiment = intake_agent(plan["request_text"])["experiment_id"]
        if (
            not is_supported_experiment(previous_run.get("experiment_id"))
            or previous_run.get("experiment_id") != request_experiment
        ):
            raise ValueError("Follow-up plans require a previous run from the same supported experiment.")
        if not re.fullmatch(r"[0-9a-f]{32}", str(previous_run.get("run_id", ""))):
            raise ValueError("Previous run ID is malformed.")
        if not re.fullmatch(r"[0-9a-f]{64}", str(previous_run.get("manifest_sha256", ""))):
            raise ValueError("Previous run manifest digest is malformed.")
        prior_iteration = previous_run.get("iteration", 1)
        if not isinstance(prior_iteration, int) or isinstance(prior_iteration, bool) or prior_iteration < 1:
            raise ValueError("Previous run iteration is malformed.")
        metrics = previous_run.get("metrics")
        if not isinstance(metrics, dict):
            raise ValueError("Previous run metrics are malformed.")
        for key in ("best_objective", "best_x", "best_y"):
            value = metrics.get(key)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value):
                raise ValueError("Previous run is missing finite best-point metrics.")
        if not isinstance(previous_run.get("parameters"), dict):
            raise ValueError("Previous run parameters are malformed.")
        if previous_run.get("campaign_id") is not None and not isinstance(previous_run.get("campaign_id"), str):
            raise ValueError("Previous run campaign ID is malformed.")
    intake = intake_agent(plan["request_text"])
    methods_review = methods_reviewer_agent(intake, trials)
    suggestion = next_step_proposer_agent(previous_run) if previous_run else None
    designed_protocol = experimental_designer_agent(
        intake, methods_review, trials, seed, suggestion
    )["protocol"]
    plan_review = plan_reviewer_agent(intake, methods_review, {"protocol": designed_protocol}, suggestion)
    lineage = plan.get("lineage")
    expected_campaign_id = (
        previous_run.get("campaign_id") or f"campaign-{previous_run['run_id']}"
        if previous_run
        else None
    )
    expected_lineage = {
        "campaign_id": expected_campaign_id or (lineage.get("campaign_id") if isinstance(lineage, dict) else None),
        "iteration": int(previous_run.get("iteration", 1)) + 1 if previous_run else 1,
        "parent_run_id": previous_run["run_id"] if previous_run else None,
    }
    if not isinstance(lineage, dict) or not isinstance(lineage.get("campaign_id"), str):
        raise ValueError("Plan lineage is malformed.")
    if previous_run is None and not re.fullmatch(r"campaign-[0-9a-f]{12}", lineage["campaign_id"]):
        raise ValueError("Initial campaign ID is malformed.")
    if plan.get("intake") != intake or plan.get("methods_review") != methods_review:
        raise ValueError("Plan intake or methods review is inconsistent. Generate a new plan.")
    if protocol != designed_protocol:
        raise ValueError("Plan protocol is inconsistent with the supported experiment. Generate a new plan.")
    if plan.get("next_step_suggestion") != suggestion or plan.get("plan_review") != plan_review:
        raise ValueError("Plan suggestion or review is inconsistent. Generate a new plan.")
    if lineage != expected_lineage:
        raise ValueError("Plan lineage is inconsistent with its previous run.")
    if plan.get("approval_required") is not True or plan.get("approval_status") != "not_approved":
        raise ValueError("Plan approval state is invalid. Generate a new plan.")
    if plan.get("scope_note") != "This synthetic workflow demo does not test a real-world scientific hypothesis.":
        raise ValueError("Plan scope note is invalid. Generate a new plan.")


def results_analyst_agent(metrics: dict[str, float], plan: dict[str, Any]) -> str:
    protocol = plan["protocol"]
    if protocol.get("experiment_id") == ACKLEY_EXPERIMENT:
        algorithm = protocol.get("algorithm", "uniform_random")
        threshold = float(protocol.get("adaptation_threshold", 1.0))
        outcome = (
            "The predeclared threshold was met; the follow-up rule will draft a local uniform refinement."
            if metrics["best_objective"] <= threshold
            else "The predeclared threshold was not met; the follow-up rule will change the method while keeping the search global."
        )
        return (
            "## Observations\n\n"
            f"The Ackley benchmark used {algorithm} for {int(metrics['evaluations'])} evaluations "
            f"with seed {int(protocol['seed'])} inside {protocol['search_bounds']}. The best "
            f"objective was {metrics['best_objective']:.8g} at "
            f"(x={metrics['best_x']:.6g}, y={metrics['best_y']:.6g}), at distance "
            f"{metrics['distance_to_optimum']:.6g} from the known optimum (0, 0).\n\n"
            "## Interpretation and next-step rule\n\n"
            f"{outcome} This is a predeclared deterministic decision rule, not a model-backed "
            "scientific judgment. The objective is a synthetic multimodal benchmark; its results "
            "do not validate a physical or chemical hypothesis. Compare runs and seeds before "
            "claiming that one search method is generally better.\n"
        )

    lineage = plan.get("lineage", {})
    prior = plan.get("previous_run")
    followup_note = (
        f"This is iteration {lineage.get('iteration', 1)} of campaign "
        f"{lineage.get('campaign_id', 'untracked')}; it follows run {prior['run_id']}. "
        f"The approved next-step suggestion searched within {protocol.get('search_bounds')}.\n\n"
        if prior
        else "This is the initial run in its campaign.\n\n"
    )
    return (
        "## Observations\n\n"
        f"Uniform random search evaluated {int(metrics['evaluations'])} candidates with seed "
        f"{int(protocol['seed'])} within bounds {protocol.get('search_bounds')}. The best observed objective was "
        f"{metrics['best_objective']:.8g} at (x={metrics['best_x']:.6g}, y={metrics['best_y']:.6g}).\n\n"
        f"{followup_note}"
        "## Interpretation and limits\n\n"
        "The known minimum of this synthetic objective is 0 at (2.5, -1.5). The observed result "
        "describes only this bounded toy search. It does not validate a scientific hypothesis in "
        "another domain. A different seed or evaluation budget may produce a different best point.\n"
    )
