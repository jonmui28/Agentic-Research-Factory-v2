"""Bounded, local campaign execution for the P0/P1 pilot charter designs."""

from __future__ import annotations

import getpass
import json
import os
import re
import statistics
import tomllib
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .agents import intake_agent, methods_reviewer_agent
from .approval import sha256_file
from .plugins import code_fingerprints, get_problem
from .runner import run_approved_plan


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _positive_int(value: Any, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{name} must be a positive integer.")
    return value


def _bounds(value: Any) -> dict[str, list[float]]:
    if not isinstance(value, dict) or set(value) != {"x", "y"}:
        raise ValueError("Charter bounds must contain x and y.")
    result: dict[str, list[float]] = {}
    for axis in ("x", "y"):
        pair = value[axis]
        if not isinstance(pair, list) or len(pair) != 2 or any(
            not isinstance(number, (int, float)) or isinstance(number, bool)
            for number in pair
        ):
            raise ValueError(f"Charter bounds for {axis} are malformed.")
        low, high = map(float, pair)
        if not -5 <= low < high <= 5:
            raise ValueError(f"Charter bounds for {axis} must be inside [-5, 5].")
        result[axis] = [low, high]
    return result


def load_charter(path: Path, project_root: Path) -> dict[str, Any]:
    path = path.expanduser().resolve()
    project_root = project_root.resolve()
    if not path.is_relative_to(project_root) or not path.is_file():
        raise ValueError("The charter must be a file inside its problem repository.")
    charter = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(charter, dict) or charter.get("schema_version") != 1:
        raise ValueError("Expected campaign charter schema version 1.")
    charter_id = charter.get("charter_id")
    if not isinstance(charter_id, str) or not re.fullmatch(r"[a-z][a-z0-9-]{2,63}", charter_id):
        raise ValueError("Charter ID is malformed.")
    experiment_id = charter.get("experiment_id")
    if charter.get("framework_version") != __version__:
        raise ValueError(f"Charter requires framework {charter.get('framework_version')!r}; installed version is {__version__}.")
    plugin = get_problem(experiment_id)
    if plugin is None:
        raise ValueError(f"No installed problem plugin for {experiment_id!r}.")
    config_path = project_root / "research-factory.toml"
    if not config_path.is_file() or tomllib.loads(config_path.read_text(encoding="utf-8")).get("project", {}).get("experiment_id") != experiment_id:
        raise ValueError("Charter experiment does not match the problem repository.")
    request_rel = charter.get("request_path")
    if not isinstance(request_rel, str) or not request_rel.startswith("requests/"):
        raise ValueError("Charter request_path must name a file under requests/.")
    request_path = (project_root / request_rel).resolve()
    if not request_path.is_relative_to((project_root / "requests").resolve()) or not request_path.is_file():
        raise ValueError("Charter request file is missing or outside requests/.")
    if intake_agent(request_path.read_text(encoding="utf-8"))["experiment_id"] != experiment_id:
        raise ValueError("Charter request uses a different experiment ID.")
    if not isinstance(charter.get("goal"), dict) or not all(
        isinstance(charter["goal"].get(key), str) and charter["goal"][key].strip()
        for key in ("question", "primary_metric", "interpretation_limit")
    ):
        raise ValueError("Charter goal needs a question, primary metric, and interpretation limit.")
    if charter["goal"]["primary_metric"] != "best_objective":
        raise ValueError("Pilot charters use best_objective as the primary metric.")
    authority = charter.get("authority")
    if not isinstance(authority, dict) or any(authority.get(key) is not False for key in (
        "network_access", "remote_execution", "source_changes", "github_writes"
    )) or authority.get("execution") != "local":
        raise ValueError("Pilot campaign authority must allow local execution only.")
    methods = authority.get("methods")
    if not isinstance(methods, list) or not methods or not all(
        method in {"uniform_random", "differential_evolution"} for method in methods
    ) or len(set(methods)) != len(methods):
        raise ValueError("Charter methods are invalid.")
    _bounds(authority.get("bounds"))
    limits = charter.get("limits")
    if not isinstance(limits, dict):
        raise ValueError("Charter limits are missing.")
    max_runs = _positive_int(limits.get("max_runs"), "max_runs")
    max_total = _positive_int(limits.get("max_total_evaluations"), "max_total_evaluations")
    max_per_run = _positive_int(limits.get("max_evaluations_per_run"), "max_evaluations_per_run")
    if max_per_run > plugin.max_evaluations:
        raise ValueError("Charter per-run limit exceeds the installed plugin limit.")
    design = charter.get("design")
    if not isinstance(design, dict):
        raise ValueError("Charter design is missing.")
    if design.get("type") == "branched_refinement":
        if experiment_id != "toy-optimization" or methods != ["uniform_random"]:
            raise ValueError("Branched refinement requires the P0 uniform-search plugin.")
        blocks = design.get("blocks")
        if not isinstance(blocks, list) or len(blocks) != 3:
            raise ValueError("P0 pilot requires three blocks.")
        seeds = []
        for block in blocks:
            if not isinstance(block, dict):
                raise ValueError("P0 block is malformed.")
            seeds.extend(block.get(key) for key in ("initial_seed", "refine_seed", "global_seed"))
        if any(not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= 2_147_483_647 for seed in seeds) or len(set(seeds)) != 9:
            raise ValueError("P0 blocks require nine distinct valid seeds.")
        trials = _positive_int(design.get("trials_per_step"), "trials_per_step")
        if (trials, max_runs, max_total, max_per_run) != (250, 9, 2250, 250):
            raise ValueError("P0 pilot limits must equal nine 250-evaluation runs.")
    elif design.get("type") == "paired_methods":
        if experiment_id != "ackley-optimization" or set(methods) != {"uniform_random", "differential_evolution"}:
            raise ValueError("Paired methods require the P1 plugin and both supported algorithms.")
        seeds = design.get("seeds")
        if not isinstance(seeds, list) or len(seeds) != 3 or any(
            not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= 2_147_483_647
            for seed in seeds
        ) or len(set(seeds)) != 3:
            raise ValueError("P1 pilot needs three distinct paired seeds.")
        diagnostic_seed = design.get("diagnostic_seed")
        if not isinstance(diagnostic_seed, int) or isinstance(diagnostic_seed, bool) or diagnostic_seed in seeds or not 0 <= diagnostic_seed <= 2_147_483_647:
            raise ValueError("P1 diagnostic seed is invalid.")
        if (_positive_int(design.get("trials_per_method"), "trials_per_method"),
            _positive_int(design.get("diagnostic_trials"), "diagnostic_trials"),
            max_runs, max_total, max_per_run) != (250, 500, 8, 2500, 500):
            raise ValueError("P1 pilot limits must cover six 250-evaluation and two 500-evaluation runs.")
        gap = design.get("clear_pilot_gap")
        if not isinstance(gap, (int, float)) or isinstance(gap, bool) or not 0 < gap <= 5:
            raise ValueError("P1 clear_pilot_gap must be positive and bounded.")
    else:
        raise ValueError("Unsupported pilot campaign design.")
    return charter


def _state_dir(project_root: Path, charter: dict[str, Any]) -> Path:
    return project_root / "runs" / "_campaigns" / charter["charter_id"]


def _approval_path(project_root: Path, charter: dict[str, Any]) -> Path:
    return _state_dir(project_root, charter) / "charter.approval.json"


def approve_charter(charter_path: Path, project_root: Path) -> Path:
    charter = load_charter(charter_path, project_root)
    approval_path = _approval_path(project_root, charter)
    if approval_path.exists():
        raise ValueError("This charter already has an approval record.")
    if _events(project_root, charter, strict=False):
        raise ValueError("This charter already has campaign events. Use a new charter ID.")
    digest = sha256_file(charter_path)
    print(f"Charter: {charter['charter_id']} | Experiment: {charter['experiment_id']}")
    print(f"Goal: {charter['goal']['question']}")
    print(f"Limits: {charter['limits']}")
    print(f"Methods: {charter['authority']['methods']} | Design: {charter['design']['type']}")
    print(f"SHA-256: {digest}")
    phrase = f"APPROVE CHARTER {charter['charter_id']} {digest[:12]}"
    if input(f"Type exactly '{phrase}' to authorize this campaign: ").strip() != phrase:
        raise ValueError("Charter approval was not recorded.")
    plugin = get_problem(charter["experiment_id"])
    record = {
        "charter_id": charter["charter_id"], "charter_sha256": digest,
        "approved_at": _now(), "approved_by_local_account": getpass.getuser(),
        "code_fingerprints": code_fingerprints(plugin),
        "request_sha256": sha256_file(project_root / charter["request_path"]),
        "approval_phrase": phrase,
    }
    approval_path.parent.mkdir(parents=True, exist_ok=True)
    approval_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return approval_path


def _valid_approval(charter_path: Path, project_root: Path, charter: dict[str, Any]) -> dict[str, Any]:
    path = _approval_path(project_root, charter)
    if not path.is_file():
        raise ValueError("Charter is not approved. Use campaign approve first.")
    record = json.loads(path.read_text(encoding="utf-8"))
    if record.get("charter_id") != charter["charter_id"] or record.get("charter_sha256") != sha256_file(charter_path):
        raise ValueError("Approved charter changed. Create a new charter ID and approval.")
    if record.get("code_fingerprints") != code_fingerprints(get_problem(charter["experiment_id"])):
        raise ValueError("Framework or problem code changed after charter approval. Draft and approve a new charter.")
    if record.get("request_sha256") != sha256_file(project_root / charter["request_path"]):
        raise ValueError("Research request changed after charter approval. Draft and approve a new charter.")
    return record


def _events(project_root: Path, charter: dict[str, Any], *, strict: bool = True) -> list[dict[str, Any]]:
    path = _state_dir(project_root, charter) / "events.jsonl"
    if not path.is_file():
        return []
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    started = [event["step_id"] for event in events if event.get("type") == "started"]
    finished = [event["step_id"] for event in events if event.get("type") in {"completed", "failed"}]
    if len(started) != len(set(started)) or len(finished) != len(set(finished)):
        raise ValueError("Campaign ledger contains duplicate step IDs.")
    if strict and set(started) != set(finished):
        raise ValueError("Campaign has an interrupted step. Reconcile it before resuming.")
    if strict and any(event.get("type") == "failed" for event in events):
        raise ValueError("Campaign has a failed step and requires researcher review.")
    return events


def _append_event(project_root: Path, charter: dict[str, Any], event: dict[str, Any]) -> None:
    path = _state_dir(project_root, charter) / "events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps({"at": _now(), **event}, ensure_ascii=False) + "\n")
        file.flush()
        os.fsync(file.fileno())


def _completed(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {event["step_id"]: event for event in events if event.get("type") == "completed"}


def _reconcile(project_root: Path, completed: dict[str, dict[str, Any]], charter: dict[str, Any]) -> None:
    if not completed:
        return
    import mlflow

    mlflow.set_tracking_uri(f"sqlite:///{(project_root / 'mlflow' / 'tracking.db').resolve().as_posix()}")
    client = mlflow.MlflowClient()
    for event in completed.values():
        run_id = event["run_id"]
        manifest_path = project_root / "runs" / run_id / "manifest.json"
        if not manifest_path.is_file() or sha256_file(manifest_path) != event["manifest_sha256"]:
            raise ValueError(f"Campaign manifest is missing or changed for run {run_id}.")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        tracked = mlflow.get_run(run_id)
        if (manifest.get("status") != "FINISHED" or tracked.info.status != "FINISHED"
            or manifest.get("run_id") != run_id or manifest.get("metrics") != tracked.data.metrics
            or tracked.data.tags.get("charter_sha256") != event["charter_sha256"]
            or tracked.data.tags.get("plan_sha256") != manifest.get("plan_sha256")
            or manifest.get("authorization_type") != "campaign"
            or manifest.get("charter_sha256") != event["charter_sha256"]
            or manifest.get("metrics", {}).get("best_objective") != event["best_objective"]
            or int(manifest.get("parameters", {}).get("trials", -1)) != event["trials"]
            or tracked.data.params.get("trials") != str(event["trials"])
            or manifest.get("experiment_id") != charter["experiment_id"]):
            raise ValueError(f"Campaign evidence does not match MLflow for run {run_id}.")
        local_files = set(manifest.get("files", []))
        remote_files = {artifact.path for artifact in client.list_artifacts(run_id)}
        if not local_files.issubset(remote_files) or any(
            not (manifest_path.parent / name).is_file() for name in local_files
        ):
            raise ValueError(f"Campaign artifacts are missing for run {run_id}.")


def _next_action(charter: dict[str, Any], completed: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    design = charter["design"]
    if design["type"] == "branched_refinement":
        for block_number, block in enumerate(design["blocks"], 1):
            root = f"block-{block_number}"
            for suffix, seed_key in (("initial", "initial_seed"), ("refine", "refine_seed"), ("global", "global_seed")):
                step_id = f"{root}-{suffix}"
                if step_id not in completed:
                    return {
                        "step_id": step_id, "kind": suffix, "seed": block[seed_key],
                        "trials": design["trials_per_step"],
                        "parent_step_id": f"{root}-initial" if suffix != "initial" else None,
                        "algorithm": "uniform_random",
                    }
        return None
    for index, seed in enumerate(design["seeds"], 1):
        for algorithm in ("uniform_random", "differential_evolution"):
            step_id = f"pair-{index}-{algorithm}"
            if step_id not in completed:
                return {"step_id": step_id, "kind": "comparison", "seed": seed,
                        "trials": design["trials_per_method"], "algorithm": algorithm,
                        "parent_step_id": None}
    differences = [
        completed[f"pair-{index}-uniform_random"]["best_objective"]
        - completed[f"pair-{index}-differential_evolution"]["best_objective"]
        for index in range(1, 4)
    ]
    clear = (all(diff > 0 for diff in differences) or all(diff < 0 for diff in differences)) and abs(statistics.median(differences)) >= design["clear_pilot_gap"]
    if clear:
        return None
    for algorithm in ("uniform_random", "differential_evolution"):
        step_id = f"diagnostic-{algorithm}"
        if step_id not in completed:
            return {"step_id": step_id, "kind": "budget_diagnostic", "seed": design["diagnostic_seed"],
                    "trials": design["diagnostic_trials"], "algorithm": algorithm,
                    "parent_step_id": None}
    return None


def campaign_status(charter_path: Path, project_root: Path) -> dict[str, Any]:
    charter = load_charter(charter_path, project_root)
    if _approval_path(project_root, charter).exists():
        _valid_approval(charter_path, project_root, charter)
    events = _events(project_root, charter, strict=False)
    completed = _completed(events)
    _reconcile(project_root, completed, charter)
    stopped = any(event.get("type") == "stopped" for event in events)
    failed = any(event.get("type") == "failed" for event in events)
    started = {event["step_id"] for event in events if event.get("type") == "started"}
    finished = {event["step_id"] for event in events if event.get("type") in {"completed", "failed"}}
    interrupted = started != finished
    next_action = None if stopped or failed or interrupted else _next_action(charter, completed)
    comparisons: list[dict[str, Any]] = []
    if charter["design"]["type"] == "branched_refinement":
        for index in range(1, 4):
            initial, refine, global_step = (
                completed.get(f"block-{index}-{suffix}")
                for suffix in ("initial", "refine", "global")
            )
            if initial and refine and global_step:
                comparisons.append({
                    "block": index,
                    "refinement_best_after_500": min(initial["best_objective"], refine["best_objective"]),
                    "global_best_after_500": min(initial["best_objective"], global_step["best_objective"]),
                })
    else:
        for index in range(1, 4):
            uniform = completed.get(f"pair-{index}-uniform_random")
            evolution = completed.get(f"pair-{index}-differential_evolution")
            if uniform and evolution:
                comparisons.append({
                    "pair": index, "uniform_best": uniform["best_objective"],
                    "differential_evolution_best": evolution["best_objective"],
                    "gap_uniform_minus_de": uniform["best_objective"] - evolution["best_objective"],
                })
    approved = _approval_path(project_root, charter).is_file()
    return {
        "charter_id": charter["charter_id"],
        "approved": approved,
        "completed_steps": len(completed),
        "evaluations_used": sum(event["trials"] for event in completed.values()),
        "comparisons": comparisons,
        "next_action": next_action,
        "status": "stopped" if stopped else "interrupted" if interrupted else "failed" if failed else "complete" if next_action is None else (
            "ready_for_execution" if approved else "awaiting_approval"
        ),
    }


def stop_campaign(charter_path: Path, project_root: Path, reason: str) -> dict[str, Any]:
    charter = load_charter(charter_path, project_root)
    if not reason.strip():
        raise ValueError("A stop reason is required.")
    events = _events(project_root, charter, strict=False)
    if any(event.get("type") == "stopped" for event in events):
        raise ValueError("Campaign is already stopped.")
    lock_path = _state_dir(project_root, charter) / "run.lock"
    if lock_path.exists():
        raise ValueError("Campaign has an active or unreconciled run lock.")
    _append_event(project_root, charter, {"type": "stopped", "reason": reason.strip(),
                                          "stopped_by_local_account": getpass.getuser()})
    return campaign_status(charter_path, project_root)


def run_campaign(charter_path: Path, project_root: Path, max_steps: int) -> dict[str, Any]:
    charter = load_charter(charter_path, project_root)
    lock_path = _state_dir(project_root, charter) / "run.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with lock_path.open("x", encoding="utf-8") as file:
            file.write(f"{os.getpid()} {_now()}\n")
    except FileExistsError as error:
        raise ValueError("Campaign is already running or has an unreconciled lock.") from error
    try:
        return _run_campaign_unlocked(charter_path, project_root, max_steps)
    finally:
        lock_path.unlink(missing_ok=True)


def _run_campaign_unlocked(charter_path: Path, project_root: Path, max_steps: int) -> dict[str, Any]:
    charter = load_charter(charter_path, project_root)
    approval = _valid_approval(charter_path, project_root, charter)
    _positive_int(max_steps, "max_steps")
    plugin = get_problem(charter["experiment_id"])
    request_text = (project_root / charter["request_path"]).read_text(encoding="utf-8")
    intake = intake_agent(request_text)
    for _ in range(max_steps):
        _valid_approval(charter_path, project_root, charter)
        events = _events(project_root, charter)
        if any(event.get("type") == "stopped" for event in events):
            raise ValueError("Campaign was stopped and cannot resume under this charter.")
        completed = _completed(events)
        _reconcile(project_root, completed, charter)
        action = _next_action(charter, completed)
        if action is None:
            break
        if len(completed) + 1 > charter["limits"]["max_runs"] or sum(
            event["trials"] for event in completed.values()
        ) + action["trials"] > charter["limits"]["max_total_evaluations"]:
            raise ValueError("Next action exceeds charter budget.")
        if action["trials"] > charter["limits"]["max_evaluations_per_run"] or action["algorithm"] not in charter["authority"]["methods"]:
            raise ValueError("Next action is outside charter authority.")
        parent = completed.get(action["parent_step_id"]) if action["parent_step_id"] else None
        previous_run = None
        suggestion = None
        if parent is not None:
            assert parent is not None
            manifest_path = project_root / "runs" / parent["run_id"] / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            previous_run = {key: manifest.get(key) for key in (
                "run_id", "experiment_id", "status", "metrics", "parameters", "campaign_id", "iteration"
            )}
            previous_run["manifest_sha256"] = sha256_file(manifest_path)
            if action["kind"] == "refine":
                suggestion = plugin.suggest_next_step(previous_run)
            else:
                suggestion = {
                    "search_bounds": charter["authority"]["bounds"],
                    "based_on_run_id": previous_run["run_id"],
                    "rationale": "Continue global uniform search from the shared initial result as a control arm.",
                }
        elif action["algorithm"] == "differential_evolution":
            suggestion = {"algorithm": "differential_evolution", "method": "Differential evolution across the full bounded domain.",
                          "search_bounds": charter["authority"]["bounds"]}
        review = methods_reviewer_agent(intake, action["trials"])
        if review["status"] != "eligible":
            raise ValueError("Problem method review rejected the campaign action.")
        protocol = plugin.design_protocol(intake, review, action["trials"], action["seed"], suggestion)
        if action["kind"] == "global":
            protocol["method"] = "Uniform random search over the full domain as the global-continuation control."
        checks = plugin.protocol_checks(intake, review, protocol, suggestion)
        if not checks or not all(checks.values()) or protocol.get("trials") != action["trials"] or protocol.get("seed") != action["seed"]:
            raise ValueError("Problem protocol checks rejected the campaign action.")
        bounds = _bounds(protocol.get("search_bounds"))
        authorized = _bounds(charter["authority"]["bounds"])
        if any(bounds[axis][0] < authorized[axis][0] or bounds[axis][1] > authorized[axis][1] for axis in ("x", "y")):
            raise ValueError("Protocol bounds exceed charter authority.")
        if protocol.get("algorithm", "uniform_random") != action["algorithm"] or protocol.get("resource_limits", {}).get("network_access") is not False:
            raise ValueError("Protocol method or network setting is outside charter authority.")
        plan_id = "plan-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        plan = {
            "schema_version": 4, "plan_id": plan_id, "created_at": _now(),
            "request_text": request_text, "intake": intake, "methods_review": review,
            "protocol": protocol, "plan_review": {"eligible_for_approval": True, "checks": checks},
            "previous_run": previous_run, "next_step_suggestion": suggestion,
            "lineage": {"campaign_id": charter["charter_id"], "iteration": len(completed) + 1,
                        "parent_run_id": parent["run_id"] if parent else None},
            "campaign_action": action, "scope_note": plugin.scope_note,
            "code_fingerprints": code_fingerprints(plugin),
        }
        plan_dir = project_root / "plans"
        plan_dir.mkdir(parents=True, exist_ok=True)
        plan_path = plan_dir / f"{plan_id}.json"
        plan_path.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        decision_id = f"{charter['charter_id']}:{action['step_id']}"
        authorization = {
            "authorization_type": "campaign", "charter_sha256": approval["charter_sha256"],
            "charter_path": str(charter_path.resolve()),
            "decision_id": decision_id, "approved_at": approval["approved_at"],
            "approved_by_local_account": approval["approved_by_local_account"],
            "plan_id": plan_id, "plan_sha256": sha256_file(plan_path),
        }
        _append_event(project_root, charter, {"type": "started", "step_id": action["step_id"],
                                              "decision_id": decision_id, "action": action,
                                              "plan_id": plan_id, "plan_sha256": authorization["plan_sha256"]})
        try:
            run_dir = run_approved_plan(plan_path, plan, project_root, authorization)
            manifest_path = run_dir / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            _append_event(project_root, charter, {"type": "completed", "step_id": action["step_id"],
                                                  "run_id": run_dir.name, "manifest_sha256": sha256_file(manifest_path),
                                                  "charter_sha256": approval["charter_sha256"],
                                                  "trials": action["trials"],
                                                  "best_objective": manifest["metrics"]["best_objective"]})
        except Exception as error:
            _append_event(project_root, charter, {"type": "failed", "step_id": action["step_id"],
                                                  "error": f"{type(error).__name__}: {error}"})
            raise
    return campaign_status(charter_path, project_root)
