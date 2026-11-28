"""Approval-gated runner and local result recording."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .agents import results_analyst_agent
from .approval import load_valid_approval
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
    if protocol.get("experiment_id") != "toy-optimization":
        raise ValueError("No trusted runner is installed for this experiment identifier.")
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
        try:
            metrics = run_toy_optimization(
                trials=int(protocol["trials"]),
                seed=int(protocol["seed"]),
                output_dir=run_dir,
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
                "parameters": {"trials": int(protocol["trials"]), "seed": int(protocol["seed"])},
                "metrics": metrics,
                "started_at": tracked.started_at,
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "status": "FINISHED",
                "files": ["plan.json", "approval.json", "results.csv", "report.md", "manifest.json"],
            }
            (run_dir / "manifest.json").write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            tracked.log_parameters(
                {
                    "experiment_id": protocol["experiment_id"],
                    "trials": int(protocol["trials"]),
                    "seed": int(protocol["seed"]),
                    "source_revision": source_revision,
                    "plan_sha256": approval["plan_sha256"],
                }
            )
            tracked.log_metrics(metrics)
            tracked.log_artifacts(run_dir)
            tracked.set_tags(
                {
                    "plan_id": plan["plan_id"],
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
                    "parameters": {"trials": int(protocol["trials"]), "seed": int(protocol["seed"])},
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
