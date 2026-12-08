"""Approval-gated runner and local result recording."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from typing import Any

from .agents import is_supported_experiment
from .approval import load_valid_approval, sha256_file
from .plugins import code_fingerprints, get_problem
from .repository_sync import require_published
from .tracking import mlflow_run


def _source_revision(project_root: Path) -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=project_root,
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unversioned-workspace"


def _source_dirty(project_root: Path) -> bool:
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain", "--ignore-submodules=all"],
            cwd=project_root, check=True, capture_output=True, text=True, timeout=5,
        )
        return bool(result.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        return True


def run_approved_plan(
    plan_path: Path, plan: dict[str, Any], project_root: Path,
    campaign_authorization: dict[str, Any] | None = None,
    *, on_recorded_failure: Callable[[str], None] | None = None,
) -> Path:
    require_published(project_root)
    if not plan.get("plan_review", {}).get("eligible_for_approval"):
        raise ValueError("This plan is not eligible for approval or execution.")
    if campaign_authorization is not None:
        charter_path = Path(campaign_authorization.get("charter_path", "")).resolve()
        charter_id = plan.get("lineage", {}).get("campaign_id")
        if (plan.get("schema_version") != 4 or not isinstance(charter_id, str)
            or not charter_path.is_relative_to(project_root.resolve())
            or not charter_path.is_file()):
            raise ValueError("Campaign authorization has no valid local charter.")
        approval_path = project_root / "runs" / "_campaigns" / charter_id / "charter.approval.json"
        if not approval_path.is_file():
            raise ValueError("Campaign charter has no approval record.")
        charter_approval = json.loads(approval_path.read_text(encoding="utf-8"))
        if (charter_approval.get("charter_id") != charter_id
            or charter_approval.get("charter_sha256") != sha256_file(charter_path)
            or charter_approval.get("charter_sha256") != campaign_authorization.get("charter_sha256")
            or campaign_authorization.get("plan_sha256") != sha256_file(plan_path)
            or charter_approval.get("request_sha256") != sha256_file(project_root / json.loads(charter_path.read_text(encoding="utf-8"))["request_path"])
            or charter_approval.get("code_fingerprints") != code_fingerprints(get_problem(plan["protocol"].get("experiment_id")))):
            raise ValueError("Campaign charter, source, or generated plan changed after approval.")
    approval = campaign_authorization or load_valid_approval(plan_path, plan)
    protocol = plan["protocol"]
    experiment_id = protocol.get("experiment_id")
    plugin = get_problem(experiment_id)
    if plugin is None or not is_supported_experiment(experiment_id):
        raise ValueError("No trusted runner is installed for this experiment identifier.")
    previous_run = plan.get("previous_run")
    if previous_run:
        parent_manifest = project_root / "runs" / previous_run["run_id"] / "manifest.json"
        if not parent_manifest.is_file() or sha256_file(parent_manifest) != previous_run.get("manifest_sha256"):
            raise ValueError("The previous run record changed or is missing. Create and approve a fresh follow-up plan.")
        parent_data = json.loads(parent_manifest.read_text(encoding="utf-8"))
        recorded_context = {
            "run_id": parent_data.get("run_id"),
            "experiment_id": parent_data.get("experiment_id"),
            "status": parent_data.get("status"),
            "metrics": parent_data.get("metrics"),
            "parameters": parent_data.get("parameters"),
            "campaign_id": parent_data.get("campaign_id"),
            "iteration": parent_data.get("iteration", 1),
        }
        expected_context = {key: previous_run.get(key) for key in recorded_context}
        if recorded_context != expected_context:
            raise ValueError("Follow-up evidence does not match the recorded parent run.")
    framework_root = Path(__file__).resolve().parents[2]
    framework_revision = _source_revision(framework_root)
    problem_revision = _source_revision(project_root)
    framework_dirty = _source_dirty(framework_root)
    problem_dirty = _source_dirty(project_root)

    with mlflow_run(project_root, plan, approval) as tracked:
        run_id = tracked.run_id
        run_dir = project_root / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=False)
        (run_dir / "plan.json").write_text(
            json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (run_dir / "approval.json").write_text(
            json.dumps(approval, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        run_parameters: dict[str, Any] = {
            "trials": int(protocol["trials"]), "seed": int(protocol["seed"]),
        }
        for key in ("search_bounds", "algorithm"):
            if key in protocol:
                run_parameters[key] = protocol[key]
        try:
            metrics = plugin.run(protocol, run_dir)
            if not isinstance(metrics, dict) or not metrics or any(
                not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value)
                for value in metrics.values()
            ):
                raise ValueError("Problem plugin returned missing or non-finite metrics.")
            if not (run_dir / "results.csv").is_file():
                raise ValueError("Problem plugin did not write results.csv.")
            report = plugin.analyze_results(metrics, plan)
            (run_dir / "report.md").write_text(report, encoding="utf-8")
            manifest = {
                "run_id": run_id,
                "mlflow_tracking_uri": tracked.remote_uri,
                "plan_id": plan["plan_id"],
                "plan_sha256": approval["plan_sha256"],
                "approved_at": approval["approved_at"],
                "authorization_type": approval.get("authorization_type", "exact_plan"),
                "charter_sha256": approval.get("charter_sha256"),
                "decision_id": approval.get("decision_id"),
                "source_revision": framework_revision,
                "framework_revision": framework_revision,
                "problem_revision": problem_revision,
                "framework_dirty": framework_dirty,
                "problem_dirty": problem_dirty,
                "experiment_id": protocol["experiment_id"],
                "campaign_id": plan.get("lineage", {}).get("campaign_id", plan["plan_id"]),
                "iteration": plan.get("lineage", {}).get("iteration", 1),
                "parent_run_id": plan.get("lineage", {}).get("parent_run_id"),
                "parameters": run_parameters,
                "metrics": metrics,
                "started_at": tracked.started_at,
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "status": "FINISHED",
                "files": ["plan.json", "approval.json", "results.csv", "report.md", "manifest.json"],
            }
            (run_dir / "manifest.json").write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            tracking_parameters = {
                "experiment_id": protocol["experiment_id"],
                "trials": int(protocol["trials"]),
                "seed": int(protocol["seed"]),
                "source_revision": framework_revision,
                "framework_revision": framework_revision,
                "problem_revision": problem_revision,
                "plan_sha256": approval["plan_sha256"],
            }
            for axis, interval in protocol.get("search_bounds", {}).items():
                tracking_parameters[f"search_{axis}_min"] = interval[0]
                tracking_parameters[f"search_{axis}_max"] = interval[1]
            if "algorithm" in protocol:
                tracking_parameters["algorithm"] = str(protocol["algorithm"])
            tracked.log_parameters(tracking_parameters)
            tracked.log_metrics(metrics)
            tracked.log_artifacts(run_dir)
            tracked.set_tags(
                {
                    "plan_id": plan["plan_id"],
                    "campaign_id": plan.get("lineage", {}).get("campaign_id", plan["plan_id"]),
                    "iteration": str(plan.get("lineage", {}).get("iteration", 1)),
                    "parent_run_id": str(plan.get("lineage", {}).get("parent_run_id") or ""),
                    "approval_status": "approved",
                    "workflow": "agentic-research-factory",
                    "experiment_id": protocol["experiment_id"],
                    "framework_dirty": str(framework_dirty).lower(),
                    "problem_dirty": str(problem_dirty).lower(),
                }
            )
            return run_dir
        except Exception as error:
            (run_dir / "error.txt").write_text(f"{type(error).__name__}: {error}\n", encoding="utf-8")
            manifest_path = run_dir / "manifest.json"
            if manifest_path.is_file():
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            else:
                manifest = {
                    "run_id": run_id,
                    "mlflow_tracking_uri": tracked.remote_uri,
                    "plan_id": plan["plan_id"],
                    "plan_sha256": approval["plan_sha256"],
                    "approved_at": approval["approved_at"],
                    "source_revision": framework_revision,
                    "framework_revision": framework_revision,
                    "problem_revision": problem_revision,
                    "framework_dirty": framework_dirty,
                    "problem_dirty": problem_dirty,
                    "experiment_id": protocol["experiment_id"],
                    "campaign_id": plan.get("lineage", {}).get("campaign_id", plan["plan_id"]),
                    "iteration": plan.get("lineage", {}).get("iteration", 1),
                    "parent_run_id": plan.get("lineage", {}).get("parent_run_id"),
                    "parameters": run_parameters,
                    "started_at": tracked.started_at,
                    "files": ["plan.json", "approval.json", "error.txt", "manifest.json"],
                }
            manifest["status"] = "FAILED"
            manifest["completed_at"] = datetime.now(timezone.utc).isoformat()
            manifest["error"] = f"{type(error).__name__}: {error}"
            manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            tracked.set_tags({"run_status": "FAILED", "plan_id": plan["plan_id"]})
            try:
                tracked.log_artifacts(run_dir)
            except Exception:
                pass
            if on_recorded_failure is not None:
                on_recorded_failure(run_id)
            raise
