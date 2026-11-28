"""Approval-gated runner and local result recording."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .agents import ACKLEY_EXPERIMENT, is_supported_experiment, results_analyst_agent
from .approval import load_valid_approval, sha256_file
from .experiments.ackley_optimization import run as run_ackley_optimization
from .experiments.toy_optimization import run as run_toy_optimization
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


def run_approved_plan(plan_path: Path, plan: dict[str, Any], project_root: Path) -> Path:
    if not plan.get("plan_review", {}).get("eligible_for_approval"):
        raise ValueError("This plan is not eligible for approval or execution.")
    approval = load_valid_approval(plan_path, plan)
    protocol = plan["protocol"]
    experiment_id = protocol.get("experiment_id")
    if not is_supported_experiment(experiment_id):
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
    source_revision = _source_revision(project_root)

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
            "trials": int(protocol["trials"]),
            "seed": int(protocol["seed"]),
            "search_bounds": protocol.get(
                "search_bounds", {"x": [-5.0, 5.0], "y": [-5.0, 5.0]}
            ),
        }
        if experiment_id == ACKLEY_EXPERIMENT:
            run_parameters["algorithm"] = str(protocol["algorithm"])
        try:
            if experiment_id == ACKLEY_EXPERIMENT:
                metrics = run_ackley_optimization(
                    trials=int(protocol["trials"]),
                    seed=int(protocol["seed"]),
                    output_dir=run_dir,
                    search_bounds=protocol.get("search_bounds"),
                    algorithm=str(protocol["algorithm"]),
                )
            else:
                metrics = run_toy_optimization(
                    trials=int(protocol["trials"]),
                    seed=int(protocol["seed"]),
                    output_dir=run_dir,
                    search_bounds=protocol.get("search_bounds"),
                )
            report = results_analyst_agent(metrics, plan)
            (run_dir / "report.md").write_text(report, encoding="utf-8")
            manifest = {
                "run_id": run_id,
                "plan_id": plan["plan_id"],
                "plan_sha256": approval["plan_sha256"],
                "approved_at": approval["approved_at"],
                "source_revision": source_revision,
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
                "search_x_min": protocol.get("search_bounds", {"x": [-5.0, 5.0]})["x"][0],
                "search_x_max": protocol.get("search_bounds", {"x": [-5.0, 5.0]})["x"][1],
                "search_y_min": protocol.get("search_bounds", {"y": [-5.0, 5.0]})["y"][0],
                "search_y_max": protocol.get("search_bounds", {"y": [-5.0, 5.0]})["y"][1],
                "source_revision": source_revision,
                "plan_sha256": approval["plan_sha256"],
            }
            if experiment_id == ACKLEY_EXPERIMENT:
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
                    "plan_id": plan["plan_id"],
                    "plan_sha256": approval["plan_sha256"],
                    "approved_at": approval["approved_at"],
                    "source_revision": source_revision,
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
            raise
