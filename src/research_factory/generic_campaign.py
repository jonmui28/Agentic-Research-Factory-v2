"""Problem agnostic, approval gated sequential measurement campaigns."""

from __future__ import annotations

import csv
import getpass
import json
import math
import os
import random
import re
import subprocess
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .approval import sha256_file
from .github import publication_sidecar
from .repository_sync import require_published
from . import tracking


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _inside(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
        raise ValueError("Expected a project relative path.")
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("Path escapes the problem repository.")
    return path


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number.")
    return float(value)


def _positive(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer.")
    return value


def _json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_charter(path: Path, project_root: Path) -> dict[str, Any]:
    root = project_root.resolve()
    path = path.resolve()
    if not path.is_file() or not path.is_relative_to(root):
        raise ValueError("Charter must be a file in the problem repository.")
    charter = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(charter, dict) or charter.get("schema_version") != 2:
        raise ValueError("Expected generic campaign charter schema version 2.")
    if charter.get("framework_version") != __version__:
        raise ValueError(f"Charter must pin installed framework version {__version__}.")
    cid = charter.get("charter_id")
    if not isinstance(cid, str) or not re.fullmatch(r"[a-z][a-z0-9-]{2,63}", cid):
        raise ValueError("Invalid charter ID.")
    experiment_id = charter.get("experiment_id")
    if not isinstance(experiment_id, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{2,63}", experiment_id):
        raise ValueError("Invalid experiment ID.")
    config_path = root / "research-factory.toml"
    config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    tracking.shared_settings(config)
    project = config.get("project", {})
    if project.get("experiment_id") != charter.get("experiment_id") or project.get("framework_version") != __version__:
        raise ValueError("Project experiment or framework pin differs from charter.")
    measurement = config.get("measurement", {})
    command = measurement.get("command")
    if not isinstance(command, list) or len(command) < 2 or command[0] != "{python}" or not all(isinstance(x, str) for x in command):
        raise ValueError("Measurement command must be an argv list beginning with {python}.")
    executable = _inside(root, command[1])
    if not executable.is_file() or executable.suffix != ".py" or any(x not in {"{request}", "{response}"} for x in command[2:]):
        raise ValueError("Measurement script or command arguments are invalid.")
    if command.count("{request}") != 1 or command.count("{response}") != 1:
        raise ValueError("Measurement command needs one {request} and one {response} argument.")
    timeout = _positive(measurement.get("timeout_seconds"), "measurement.timeout_seconds")
    if timeout > 3600:
        raise ValueError("Measurement timeout exceeds one hour.")
    source_files = measurement.get("source_files", [])
    if not isinstance(source_files, list) or not all(isinstance(item, str) and _inside(root, item).is_file() for item in source_files):
        raise ValueError("Measurement source_files must name project-local files.")
    goal = charter.get("goal", {})
    if not isinstance(goal.get("question"), str) or not goal["question"].strip():
        raise ValueError("Goal question is required.")
    objective = goal.get("objective", {})
    if objective.get("direction") not in {"minimize", "maximize"}:
        raise ValueError("Objective direction must be minimize or maximize.")
    name = objective.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
        raise ValueError("Objective name is invalid.")
    inputs = charter.get("inputs")
    if not isinstance(inputs, dict) or not inputs:
        raise ValueError("At least one controllable input is required.")
    for key, pair in inputs.items():
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", key) or not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("Input names and bounds must be valid.")
        if _number(pair[0], key) >= _number(pair[1], key):
            raise ValueError(f"Input {key} bounds must be increasing.")
    observations = charter.get("observations")
    if not isinstance(observations, list) or name not in observations or len(observations) != len(set(observations)) or not all(isinstance(x, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", x) for x in observations):
        raise ValueError("Observations must include the objective and use unique valid names.")
    budget = charter.get("budget", {})
    total = _positive(budget.get("max_total_measurements"), "max_total_measurements")
    new = _positive(budget.get("max_new_measurements"), "max_new_measurements")
    if new > total:
        raise ValueError("New measurement budget exceeds total budget.")
    initial = charter.get("initial_dataset")
    execution = charter.get("execution")
    if execution is not None and (not isinstance(execution, dict)
                                  or set(execution) - {"backend", "initialize", "score"}
                                  or execution.get("backend") != "ssh_slurm"):
        raise ValueError("Execution must use the ssh_slurm backend with optional initialize and score scripts.")
    if execution:
        for key in ("initialize", "score"):
            if key in execution and (not isinstance(execution[key], str)
                                     or not _inside(root, execution[key]).is_file()
                                     or Path(execution[key]).suffix != ".py"):
                raise ValueError(f"Execution {key} must name a project-local Python script.")
        if execution.get("initialize") and (not initial or total <= new):
            raise ValueError("An initializer needs a dataset path and a positive starting budget.")
    if initial is not None:
        dataset = _inside(root, initial)
        if dataset.suffix.lower() != ".csv" or (not dataset.is_file() and not (execution or {}).get("initialize")):
            raise ValueError("Initial dataset must be a CSV in the project.")
        rows = _read_initial(dataset, charter) if dataset.is_file() else []
        if len(rows) > total - new:
            raise ValueError("Initial dataset leaves less room than the authorized new measurement budget.")
    policy = charter.get("policy", {})
    if policy.get("type") not in {"random_search", "gp_expected_improvement", "codex_exec", "fixed_schedule"}:
        raise ValueError("Unsupported generic decision policy.")
    if policy["type"] == "fixed_schedule":
        schedule = policy.get("schedule")
        if not isinstance(schedule, list) or len(schedule) != new:
            raise ValueError("A fixed schedule must supply one input set per new measurement.")
        for scheduled in schedule:
            _check_inputs(scheduled, charter)
    if "measurement_unit" in charter and (
        charter["measurement_unit"] != "replay_block" or policy["type"] != "fixed_schedule" or initial is not None
    ):
        raise ValueError("Replay blocks require a fixed schedule and no initial observations in the ledger.")
    if execution and policy["type"] == "codex_exec":
        raise ValueError("SSH workers use a numerical policy. Model roles run on the coordinating machine.")
    if "gp_length_scale" in policy and (
        policy["type"] != "gp_expected_improvement"
        or policy["gp_length_scale"] not in ("fixed_shared", "fit_shared")
    ):
        raise ValueError("gp_length_scale must be fixed_shared or fit_shared for GP expected improvement.")
    if not isinstance(policy.get("seed"), int) or isinstance(policy["seed"], bool) or policy["seed"] < 0:
        raise ValueError("Policy requires a nonnegative integer seed.")
    authority = charter.get("authority", {})
    if (not isinstance(authority, dict) or type(authority.get("github_writes")) is not bool
            or authority != {"execution": "ssh_slurm" if execution else "local", "network_access": False,
                             "remote_execution": bool(execution),
                             "source_changes": False, "github_writes": authority["github_writes"]}):
        raise ValueError("Charter authority must match the execution backend and specify a GitHub publication choice.")
    return charter


def _read_initial(path: Path, charter: dict[str, Any]) -> list[dict[str, Any]]:
    with path.open(newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file)
        required = set(charter["inputs"]) | set(charter["observations"])
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("Initial dataset lacks required input or observation columns.")
        rows = []
        for raw in reader:
            inputs = {key: _number(float(raw[key]), key) for key in charter["inputs"]}
            _check_inputs(inputs, charter)
            observations = {key: _number(float(raw[key]), key) for key in charter["observations"]}
            rows.append({"inputs": inputs, "observations": observations, "source": "initial"})
        return rows


def _check_inputs(inputs: dict[str, Any], charter: dict[str, Any]) -> None:
    if not isinstance(inputs, dict) or set(inputs) != set(charter["inputs"]):
        raise ValueError("Decision inputs differ from approved controllable variables.")
    for key, value in inputs.items():
        low, high = charter["inputs"][key]
        if not low <= _number(value, key) <= high:
            raise ValueError(f"Input {key} is outside approved bounds.")


def _state(root: Path, charter: dict[str, Any]) -> Path:
    return root / "runs" / "_campaigns" / charter["charter_id"]


def _fingerprints(root: Path, charter: dict[str, Any]) -> dict[str, str]:
    config = root / "research-factory.toml"
    project = tomllib.loads(config.read_text(encoding="utf-8"))
    measurement = project["measurement"]
    result = {"config": sha256_file(config), "measurement": sha256_file(_inside(root, measurement["command"][1])),
              "framework_runner": sha256_file(Path(__file__)),
              "framework_tracking": sha256_file(Path(tracking.__file__))}
    if charter["authority"]["github_writes"] and (sidecar := publication_sidecar(root, project)):
        result["experiment_tracking"] = sha256_file(sidecar)
    for source in measurement.get("source_files", []):
        result[f"source:{source}"] = sha256_file(_inside(root, source))
    execution = charter.get("execution", {})
    if execution:
        result["framework_ssh"] = sha256_file(Path(__file__).with_name("ssh_campaign.py"))
        for key in ("initialize", "score"):
            if key in execution:
                result[f"execution:{key}"] = sha256_file(_inside(root, execution[key]))
    if charter["initial_dataset"] and not execution.get("initialize"):
        result["initial_dataset"] = sha256_file(_inside(root, charter["initial_dataset"]))
    return result


def _events(root: Path, charter: dict[str, Any]) -> list[dict[str, Any]]:
    path = _state(root, charter) / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] if path.is_file() else []


def _append(root: Path, charter: dict[str, Any], event: dict[str, Any]) -> None:
    path = _state(root, charter) / "events.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps({"at": _now(), **event}, ensure_ascii=False) + "\n")
        file.flush()
        os.fsync(file.fileno())


def approve_charter(path: Path, root: Path, *, remote_target: dict | None = None) -> Path:
    charter = load_charter(path, root)
    approval = _state(root, charter) / "charter.approval.json"
    if approval.exists() or _events(root, charter):
        raise ValueError("Charter already approved or used; choose a new charter ID.")
    digest = sha256_file(path)
    fingerprints = _fingerprints(root, charter)
    if bool(charter.get("execution")) != bool(remote_target):
        raise ValueError("SSH charter approval must record a worker target.")
    print(f"Charter: {charter['charter_id']} | Goal: {charter['goal']['question']}")
    print(f"Budget: {charter['budget']} | Policy: {charter['policy']['type']}")
    print(f"SHA-256: {digest}")
    print(f"Pinned project files: {json.dumps(fingerprints, sort_keys=True)}")
    if remote_target:
        print(f"SSH worker target: {json.dumps(remote_target, sort_keys=True)}")
    phrase = approval_phrase(charter, digest, remote_target, fingerprints)
    if input(f"Type exactly '{phrase}' to authorize this campaign: ").strip() != phrase:
        raise ValueError("Approval was not recorded.")
    _json(approval, {"charter_id": charter["charter_id"], "charter_sha256": digest,
                     "fingerprints": fingerprints, "approved_at": _now(),
                     "approved_by_local_account": getpass.getuser(),
                     **({"remote_target": remote_target} if remote_target else {})})
    return approval


def approval_phrase(charter: dict, digest: str, remote_target: dict | None = None,
                    fingerprints: dict | None = None) -> str:
    if remote_target:
        import hashlib

        approved = {"charter_sha256": digest, "target": remote_target, "files": fingerprints}
        digest = hashlib.sha256(json.dumps(approved, sort_keys=True).encode()).hexdigest()
    return f"APPROVE CHARTER {charter['charter_id']} {digest[:12]}"


def _approval(path: Path, root: Path, charter: dict[str, Any], *,
              verify_current_environment: bool = True) -> dict[str, Any]:
    approval = _state(root, charter) / "charter.approval.json"
    if not approval.is_file():
        raise ValueError("Charter is not approved. Use campaign approve first.")
    record = json.loads(approval.read_text(encoding="utf-8"))
    if record.get("charter_id") != charter["charter_id"] or record.get("charter_sha256") != sha256_file(path):
        raise ValueError("Approved charter changed; use the originally approved charter.")
    if verify_current_environment and record.get("fingerprints") != _fingerprints(root, charter):
        raise ValueError("Approved charter or measurement code changed; draft and approve a new charter.")
    if (not verify_current_environment and not charter.get("execution", {}).get("initialize")
            and (initial := charter.get("initial_dataset"))):
        if record["fingerprints"].get("initial_dataset") != sha256_file(_inside(root, initial)):
            raise ValueError("The initial dataset differs from the approved experiment.")
    return record


def _history(root: Path, charter: dict[str, Any], events: list[dict[str, Any]], *,
             verify_tracking: bool = True) -> list[dict[str, Any]]:
    rows = []
    if charter["initial_dataset"]:
        dataset = _inside(root, charter["initial_dataset"])
        if charter.get("execution", {}).get("initialize"):
            initialized = [event for event in events if event["type"] == "initialized"]
            if initialized:
                if len(initialized) != 1 or sha256_file(dataset) != initialized[0]["dataset_sha256"]:
                    raise ValueError("Generated initial dataset differs from the campaign ledger.")
                rows = _read_initial(dataset, charter)
                if len(rows) != charter["budget"]["max_total_measurements"] - charter["budget"]["max_new_measurements"]:
                    raise ValueError("Generated initial dataset differs from the approved starting budget.")
        else:
            rows = _read_initial(dataset, charter)
    started = [e["step"] for e in events if e.get("type") == "started"]
    finished = [e["step"] for e in events if e.get("type") in {"completed", "failed"}]
    if len(started) != len(set(started)) or len(finished) != len(set(finished)):
        raise ValueError("Campaign ledger has duplicate step events.")
    clients = {}
    for event in events:
        if event.get("type") != "completed":
            continue
        if event["step"] not in started:
            raise ValueError("Completed step has no started event.")
        path = _state(root, charter) / "steps" / f"{event['step']:04d}" / "result.json"
        if not path.is_file() or sha256_file(path) != event["result_sha256"]:
            raise ValueError("Completed measurement result is missing or changed.")
        row = json.loads(path.read_text(encoding="utf-8"))
        _check_inputs(row["inputs"], charter)
        for key in charter["observations"]:
            _number(row["observations"][key], key)
        if verify_tracking:
            uri = event.get("mlflow_tracking_uri")
            if uri not in clients:
                clients[uri] = tracking.recorded_client(root, uri)
            tracked = tracking.get_run(clients[uri], event["mlflow_run_id"])
            if tracked.info.status != "FINISHED" or tracked.data.tags.get("result_sha256") != event["result_sha256"]:
                raise ValueError("MLflow result differs from local campaign evidence.")
        rows.append(row)
    return rows


def fit_campaign_gp(inputs, values, policy: dict[str, Any]):
    from sklearn.gaussian_process import GaussianProcessRegressor
    from sklearn.gaussian_process.kernels import Matern, WhiteKernel

    fit_shared = policy.get("gp_length_scale", "fixed_shared") == "fit_shared"
    kernel = Matern(length_scale=1.0, length_scale_bounds=(0.02, 2.0), nu=2.5)
    kernel += WhiteKernel(noise_level=1e-8, noise_level_bounds="fixed")
    gp = GaussianProcessRegressor(
        kernel=kernel, normalize_y=True, random_state=policy["seed"],
        optimizer="fmin_l_bfgs_b" if fit_shared else None,
    )
    return gp.fit(inputs, values)


def _decision(charter: dict[str, Any], rows: list[dict[str, Any]], step: int, root: Path) -> dict[str, Any]:
    policy = charter["policy"]
    keys = list(charter["inputs"])
    rng = random.Random(policy["seed"] + step)
    bounds = charter["inputs"]
    if policy["type"] == "fixed_schedule":
        decision = {"action": "measure", "inputs": policy["schedule"][step - 1],
                    "rationale": "Evaluate the next input set in the approved fixed schedule."}
    elif policy["type"] == "codex_exec":
        schema = {"type": "object", "properties": {"action": {"type": "string", "enum": ["measure", "stop"]},
                  "inputs": {"type": "object", "properties": {k: {"type": "number"} for k in keys},
                             "required": keys, "additionalProperties": False},
                  "rationale": {"type": "string"}}, "required": ["action", "rationale"],
                  "additionalProperties": False}
        work = _state(root, charter) / "steps" / f"{step:04d}"
        work.mkdir(parents=True, exist_ok=True)
        _json(work / "decision-schema.json", schema)
        evidence = {"goal": charter["goal"], "inputs": bounds, "observations": charter["observations"],
                    "budget": charter["budget"], "measurements": rows, "next_step": step}
        _json(work / "evidence.json", evidence)
        prompt = ("You are the research decision agent. Read evidence.json. Return one next measurement "
                  "inside the approved bounds, or stop with a concrete evidence-based rationale. "
                  "Only the inputs are controllable; observed variables are not. Use the output schema. "
                  "Do not run measurements or edit files.")
        (work / "prompt.txt").write_text(prompt + "\n", encoding="utf-8")
        result = subprocess.run(["codex", "exec", "-s", "read-only", "-C", str(work),
                                 "--output-schema", str(work / "decision-schema.json"), "-o",
                                 str(work / "decision.json"), prompt], capture_output=True, text=True,
                                timeout=180, check=False)
        (work / "decision.log").write_text(result.stderr[-10000:], encoding="utf-8")
        (work / "decision.stdout.log").write_text(result.stdout[-10000:], encoding="utf-8")
        if result.returncode:
            raise RuntimeError(f"Codex decision failed with exit code {result.returncode}.")
        decision = json.loads((work / "decision.json").read_text(encoding="utf-8"))
    elif policy["type"] == "gp_expected_improvement" and len(rows) >= max(3, len(keys) + 1):
        import numpy as np
        from scipy.stats import norm
        x = np.array([[row["inputs"][k] for k in keys] for row in rows], dtype=float)
        y = np.array([row["observations"][charter["goal"]["objective"]["name"]] for row in rows], dtype=float)
        if charter["goal"]["objective"]["direction"] == "minimize":
            y = -y
        scale = np.array([bounds[k][1] - bounds[k][0] for k in keys])
        low = np.array([bounds[k][0] for k in keys])
        length_scale = policy.get("gp_length_scale", "fixed_shared")
        model = fit_campaign_gp((x - low) / scale, y, policy)
        candidates = np.array([[rng.random() for _ in keys] for _ in range(2048)])
        mean, std = model.predict(candidates, return_std=True)
        improvement = mean - max(y) - 0.01 * max(float(np.std(y)), 1e-6)
        z = improvement / np.maximum(std, 1e-12)
        ei = improvement * norm.cdf(z) + std * norm.pdf(z)
        for index, point in enumerate(candidates):
            if np.any(np.linalg.norm((x - low) / scale - point, axis=1) < 1e-6):
                ei[index] = -1
        selected = int(np.argmax(ei))
        if ei[selected] < 0:
            raise ValueError("GP expected improvement found no unmeasured candidate.")
        chosen = candidates[selected] * scale + low
        sign = -1 if charter["goal"]["objective"]["direction"] == "minimize" else 1
        decision = {"action": "measure", "inputs": dict(zip(keys, map(float, chosen))),
                    "rationale": "Gaussian process expected improvement over observed objective values.",
                    "gp_diagnostics": {
                        "kernel": "Matern 5/2", "length_scale_mode": length_scale,
                        "length_scale": float(model.kernel_.k1.length_scale),
                        "length_scale_bounds": [0.02, 2.0] if length_scale == "fit_shared" else None,
                        "input_scale": "inputs normalized to [0, 1]",
                        "log_marginal_likelihood": float(model.log_marginal_likelihood_value_),
                        "predicted_mean": float(sign * mean[selected]),
                        "predicted_std": float(std[selected]),
                        "expected_improvement": float(ei[selected]),
                        "candidate_count": len(candidates), "selected_candidate_index": selected,
                        "training_observations": len(rows),
                    }}
    else:
        decision = {"action": "measure", "inputs": {k: rng.uniform(*bounds[k]) for k in keys},
                    "rationale": "Seeded global exploration before surrogate fitting."}
    if decision.get("action") not in {"measure", "stop"} or not isinstance(decision.get("rationale"), str) or not decision["rationale"].strip():
        raise ValueError("Decision agent returned an invalid action or rationale.")
    if decision["action"] == "measure":
        _check_inputs(decision.get("inputs"), charter)
    return decision


def campaign_status(path: Path, root: Path, *, verify_current_approval: bool = True) -> dict[str, Any]:
    charter = load_charter(path, root)
    approval_path = _state(root, charter) / "charter.approval.json"
    if verify_current_approval and approval_path.exists():
        _approval(path, root, charter)
    events = _events(root, charter)
    rows = _history(root, charter, events)
    completed = sum(e.get("type") == "completed" for e in events)
    started = {e["step"] for e in events if e.get("type") == "started"}
    finished = {e["step"] for e in events if e.get("type") in {"completed", "failed"}}
    name = charter["goal"]["objective"]["name"]
    values = [row["observations"][name] for row in rows]
    best = (min(values) if charter["goal"]["objective"]["direction"] == "minimize" else max(values)) if values else None
    state = "stopped" if any(e.get("type") == "stopped" for e in events) else "failed" if any(e.get("type") == "failed" for e in events) else "interrupted" if started != finished else "complete" if any(e.get("type") == "decision_stop" for e in events) or completed >= charter["budget"]["max_new_measurements"] or len(rows) >= charter["budget"]["max_total_measurements"] else "ready_for_execution" if approval_path.exists() else "awaiting_approval"
    return {"charter_id": charter["charter_id"], "status": state, "approved": approval_path.exists(),
            "initial_measurements": len(rows) - completed, "completed_steps": completed,
            "total_measurements": len(rows), "best_objective": best}


def stop_campaign(path: Path, root: Path, reason: str) -> dict[str, Any]:
    charter = load_charter(path, root)
    if not reason.strip():
        raise ValueError("Stop reason is required.")
    if (_state(root, charter) / "run.lock").exists():
        raise ValueError("Campaign has an active or unreconciled lock.")
    if charter.get("execution") and (_state(root, charter) / "ssh-job.json").exists():
        raise ValueError("A Slurm job has been submitted for this charter. Inspect its scheduler state before stopping.")
    _append(root, charter, {"type": "stopped", "reason": reason.strip(), "by": getpass.getuser()})
    return campaign_status(path, root)


def _initialize(path: Path, root: Path, charter: dict, script: str) -> None:
    events = _events(root, charter)
    if any(event["type"] == "initialized" for event in events):
        return
    dataset = _inside(root, charter["initial_dataset"])
    if events or dataset.exists():
        raise ValueError("Initial measurements must be generated in a fresh worker directory.")
    subprocess.run([sys.executable, str(_inside(root, script)), str(path)], cwd=root, check=True)
    rows = _read_initial(dataset, charter)
    if len(rows) != charter["budget"]["max_total_measurements"] - charter["budget"]["max_new_measurements"]:
        raise ValueError("The initializer produced a different number of observations than approved.")
    _append(root, charter, {"type": "initialized", "dataset_sha256": sha256_file(dataset)})


def run_campaign(path: Path, root: Path, max_steps: int, *, remote_worker: bool = False) -> dict[str, Any]:
    require_published(root)
    charter = load_charter(path, root)
    if bool(charter.get("execution")) != remote_worker:
        raise ValueError("Use the approved SSH launcher for a remote charter.")
    _positive(max_steps, "max_steps")
    state = _state(root, charter)
    state.mkdir(parents=True, exist_ok=True)
    lock = state / "run.lock"
    try:
        with lock.open("x", encoding="utf-8") as file:
            file.write(f"{os.getpid()} {_now()}\n")
    except FileExistsError as error:
        raise ValueError("Campaign has an active or unreconciled lock.") from error
    try:
        approval = _approval(path, root, charter)
        experiment = tracking.prepare_tracking(root, charter["experiment_id"], private=True) if remote_worker else None
        if remote_worker and (script := charter["execution"].get("initialize")):
            _initialize(path, root, charter, script)
        for _ in range(max_steps):
            _approval(path, root, charter)
            status = campaign_status(path, root)
            if status["status"] != "ready_for_execution":
                break
            step = status["completed_steps"] + 1
            rows = _history(root, charter, _events(root, charter))
            work = state / "steps" / f"{step:04d}"
            work.mkdir(parents=True, exist_ok=True)
            decision = _decision(charter, rows, step, root)
            _json(work / "decision.json", decision)
            if decision["action"] == "stop":
                _append(root, charter, {"type": "decision_stop", "step": step,
                                        "decision_sha256": sha256_file(work / "decision.json")})
                break
            if experiment is None:
                experiment = tracking.prepare_tracking(root, charter["experiment_id"])
            request = {"schema_version": 1, "measurement_id": f"{charter['charter_id']}:{step}",
                       "inputs": decision["inputs"]}
            _json(work / "request.json", request)
            _append(root, charter, {"type": "started", "step": step,
                                    "decision_sha256": sha256_file(work / "decision.json"),
                                    "request_sha256": sha256_file(work / "request.json")})
            try:
                config = tomllib.loads((root / "research-factory.toml").read_text(encoding="utf-8"))["measurement"]
                cmd = [sys.executable if arg == "{python}" else str(work / "request.json") if arg == "{request}" else str(work / "response.json") if arg == "{response}" else str(_inside(root, arg)) for arg in config["command"]]
                result = subprocess.run(cmd, cwd=root, capture_output=True, text=True,
                                        timeout=config["timeout_seconds"], check=False)
                (work / "stdout.log").write_text(result.stdout[-10000:], encoding="utf-8")
                (work / "stderr.log").write_text(result.stderr[-10000:], encoding="utf-8")
                if result.returncode:
                    raise RuntimeError(f"Measurement command exited {result.returncode}.")
                response = json.loads((work / "response.json").read_text(encoding="utf-8"))
                if response.get("measurement_id") != request["measurement_id"] or not isinstance(response.get("observations"), dict):
                    raise ValueError("Measurement response ID or observations are invalid.")
                observations = {key: _number(response["observations"][key], key) for key in charter["observations"]}
                row = {"inputs": request["inputs"], "observations": observations, "source": "measured",
                       "measurement_id": request["measurement_id"]}
                if gp := decision.get("gp_diagnostics"):
                    observed = observations[charter["goal"]["objective"]["name"]]
                    row["gp_diagnostics"] = {
                        **gp, "observed_objective": observed,
                        "prediction_error": observed - gp["predicted_mean"],
                    }
                _json(work / "result.json", row)
                result_digest = sha256_file(work / "result.json")
                with experiment.run(request["measurement_id"], {
                    "campaign_id": charter["charter_id"], "charter_id": charter["charter_id"],
                    "experiment_id": charter["experiment_id"], "charter_sha256": approval["charter_sha256"],
                    "result_sha256": result_digest, "step": str(step),
                }) as run:
                    run.log_parameters(request["inputs"])
                    run.log_metrics(observations)
                    if "gp_diagnostics" in row:
                        run.log_metrics({
                            f"gp.{key}": row["gp_diagnostics"][key]
                            for key in ("length_scale", "log_marginal_likelihood", "predicted_mean",
                                        "predicted_std", "expected_improvement", "prediction_error")
                        })
                    for artifact in ("request.json", "response.json", "result.json", "decision.json", "stdout.log", "stderr.log"):
                        run.log_artifact(work / artifact)
                    for artifact in ("evidence.json", "prompt.txt", "decision.log", "decision.stdout.log"):
                        if (work / artifact).is_file():
                            run.log_artifact(work / artifact)
                    if charter["initial_dataset"]:
                        run.log_artifact(_inside(root, charter["initial_dataset"]), artifact_path="initial_data")
                _append(root, charter, {"type": "completed", "step": step, "mlflow_run_id": run.run_id,
                                        "mlflow_tracking_uri": run.remote_uri, "result_sha256": result_digest})
            except Exception as error:
                _append(root, charter, {"type": "failed", "step": step, "error": f"{type(error).__name__}: {error}"})
                raise
        return campaign_status(path, root)
    finally:
        lock.unlink(missing_ok=True)
