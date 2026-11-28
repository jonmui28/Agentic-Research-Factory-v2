"""Command line interface for the local research workflow."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from .agents import create_plan, is_supported_experiment, validate_plan
from .approval import sha256_file, write_approval
from .runner import run_approved_plan


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PLANS_DIR = PROJECT_ROOT / "plans"


def _load_plan(path: Path) -> dict[str, Any]:
    resolved = path.resolve()
    try:
        resolved.relative_to(PLANS_DIR.resolve())
    except ValueError as error:
        raise ValueError(f"Plan files must be stored under {PLANS_DIR}.") from error
    if not resolved.is_file():
        raise FileNotFoundError(f"Plan file not found: {resolved}")
    value = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("schema_version") not in (1, 2):
        raise ValueError("Unsupported or malformed plan file.")
    validate_plan(value)
    return value


def _plan_command(args: argparse.Namespace) -> int:
    request_path = args.request.expanduser().resolve()
    if not request_path.is_file():
        raise FileNotFoundError(f"Request file not found: {request_path}")
    request_text = request_path.read_text(encoding="utf-8")
    previous_run = _previous_run_context(args.from_run) if args.from_run else None
    plan = create_plan(request_text, trials=args.trials, seed=args.seed, previous_run=previous_run)
    PLANS_DIR.mkdir(parents=True, exist_ok=True)
    plan_path = PLANS_DIR / f"{plan['plan_id']}.json"
    plan_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(plan, indent=2, ensure_ascii=False))
    print(f"\nDraft saved: {plan_path}")
    print("Plan review: " + ("eligible for approval" if plan["plan_review"]["eligible_for_approval"] else "needs revision"))
    return 0 if plan["plan_review"]["eligible_for_approval"] else 2


def _previous_run_context(run_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("Run IDs must be 32-character MLflow hexadecimal IDs.")
    manifest_path = PROJECT_ROOT / "runs" / run_id / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Completed local run manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("run_id") != run_id:
        raise ValueError("The local run manifest is malformed or does not match the requested run ID.")
    if not isinstance(manifest.get("metrics"), dict) or not isinstance(manifest.get("parameters"), dict):
        raise ValueError("The local run manifest is missing metrics or parameters.")
    if manifest.get("status") != "FINISHED":
        raise ValueError("Only a successfully completed run can seed a follow-up plan.")
    if not is_supported_experiment(manifest.get("experiment_id")):
        raise ValueError("This experiment does not support follow-up plans in the local prototype.")
    return {
        "run_id": run_id,
        "manifest_sha256": sha256_file(manifest_path),
        "experiment_id": manifest["experiment_id"],
        "status": manifest["status"],
        "metrics": manifest["metrics"],
        "parameters": manifest["parameters"],
        "campaign_id": manifest.get("campaign_id"),
        "iteration": manifest.get("iteration", 1),
    }


def _approve_command(args: argparse.Namespace) -> int:
    plan_path = args.plan.expanduser().resolve()
    plan = _load_plan(plan_path)
    if not plan.get("plan_review", {}).get("eligible_for_approval"):
        raise ValueError("Plan review marked this plan as ineligible. Revise the request and create a new plan.")
    print(f"Plan: {plan['plan_id']}")
    print(f"Experiment: {plan['protocol']['experiment_id']}")
    print(f"Hypothesis: {plan['intake']['hypothesis']}")
    print(f"Method: {plan['protocol']['method']}")
    if plan["protocol"].get("algorithm"):
        print(f"Algorithm: {plan['protocol']['algorithm']}")
    if plan["protocol"].get("adaptation_threshold") is not None:
        print(f"Follow-up threshold: {plan['protocol']['adaptation_threshold']}")
    print(f"Request method: {plan['intake']['proposed_method']}")
    print(f"Constraints: {plan['intake']['constraints'] or '(none specified)'}")
    print(f"Evaluations: {plan['protocol']['trials']} | Seed: {plan['protocol']['seed']}")
    search_bounds = plan["protocol"].get("search_bounds", {"x": [-5.0, 5.0], "y": [-5.0, 5.0]})
    print(f"Search bounds: {search_bounds}")
    lineage = plan.get("lineage", {"campaign_id": plan["plan_id"], "iteration": 1})
    print(f"Campaign: {lineage['campaign_id']} | Iteration: {lineage['iteration']}")
    if plan.get("next_step_suggestion"):
        print(f"Follow-up rationale: {plan['next_step_suggestion']['rationale']}")
    print(f"Scope: {plan['scope_note']}")
    phrase = f"APPROVE {plan['plan_id']}"
    response = input(f"Type exactly '{phrase}' to approve this plan: ").strip()
    if response != phrase:
        print("Approval not recorded.")
        return 1
    path = write_approval(plan_path, plan)
    print(f"Approval saved: {path}")
    print(f"Approval hash: {sha256_file(plan_path)}")
    return 0


def _run_command(args: argparse.Namespace) -> int:
    plan_path = args.plan.expanduser().resolve()
    plan = _load_plan(plan_path)
    run_dir = run_approved_plan(plan_path, plan, PROJECT_ROOT)
    print(f"Experiment finished. MLflow run ID: {run_dir.name}")
    print(f"Local results: {run_dir}")
    print(f"MLflow tracking database: {PROJECT_ROOT / 'mlflow' / 'tracking.db'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="research-factory",
        description="Draft, review, approve, and run a bounded local research experiment.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    plan = commands.add_parser("plan", help="Create a reviewed draft plan from a Markdown request.")
    plan.add_argument("--request", type=Path, required=True, help="Markdown request file.")
    plan.add_argument("--trials", type=int, default=250, help="Evaluation budget, 1 to 2,000 (default: 250).")
    plan.add_argument("--seed", type=int, default=7, help="Reproducible random seed (default: 7).")
    plan.add_argument("--from-run", help="Create an adaptive follow-up plan from a completed local run ID.")
    plan.set_defaults(handler=_plan_command)

    approve = commands.add_parser("approve", help="Approve one exact eligible plan revision.")
    approve.add_argument("--plan", type=Path, required=True, help="Draft plan JSON under plans/.")
    approve.set_defaults(handler=_approve_command)

    run = commands.add_parser("run", help="Run an approved plan and log results to MLflow.")
    run.add_argument("--plan", type=Path, required=True, help="Approved plan JSON under plans/.")
    run.set_defaults(handler=_run_command)
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        result = args.handler(args)
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    raise SystemExit(result)
