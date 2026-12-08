"""Command line interface for the local research workflow."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

from . import __version__
from .agents import create_plan, intake_agent, is_supported_experiment, validate_plan
from .approval import sha256_file, write_approval
from .experiment_report import render_experiment_report
from .report_numbering import write_report as write_numbered_report
from .repository_sync import require_published, sync_report
from .experiment_tracking import load_tracking, publish_campaign, publish_run
from .github import authenticated_owner
from . import generic_campaign, ssh_campaign
from .measurement_draft import draft_measurement
from .planning import draft_design, read_request
from .plugins import available_problems
from .project_summary import summarize_project
from .proposals import campaign_evidence, propose, read_replay
from .role_contracts import ResearchRequest
from .runner import run_approved_plan
from .scaffold import init_problem, publish_scaffold
from .tracking import DEFAULT_PORT, DEFAULT_STORE, project_tracking, serve_tracking


def _project_root(path: Path, override: Path | None = None) -> Path:
    if override is not None:
        root = override.expanduser().resolve()
        if not root.is_dir():
            raise ValueError(f"Project directory does not exist: {root}")
        return root
    location = path if path.is_dir() else path.parent
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], cwd=location,
            check=True, capture_output=True, text=True, timeout=5,
        )
        return Path(result.stdout.strip()).resolve()
    except (OSError, subprocess.SubprocessError):
        return location.resolve()


def _load_plan(path: Path, project_root: Path) -> dict[str, Any]:
    resolved = path.resolve()
    plans_dir = project_root / "plans"
    try:
        resolved.relative_to(plans_dir.resolve())
    except ValueError as error:
        raise ValueError(f"Plan files must be stored under {plans_dir}.") from error
    if not resolved.is_file():
        raise FileNotFoundError(f"Plan file not found: {resolved}")
    value = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("schema_version") != 3:
        raise ValueError("This plan uses an obsolete schema. Draft a new plan for the installed plugin.")
    protocol = value.get("protocol")
    if not isinstance(protocol, dict):
        raise ValueError("Plan protocol is malformed.")
    _check_project_plugin(project_root, protocol.get("experiment_id"))
    validate_plan(value)
    return value


def _check_project_plugin(project_root: Path, experiment_id: str | None) -> None:
    config_path = project_root / "research-factory.toml"
    if not config_path.is_file():
        raise ValueError(f"Project configuration is missing: {config_path}")
    config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    project = config.get("project")
    if not isinstance(project, dict):
        raise ValueError(f"Project configuration has no [project] table: {config_path}")
    expected = project.get("experiment_id")
    if not isinstance(expected, str) or not expected:
        raise ValueError(f"Project configuration has no [project].experiment_id: {config_path}")
    if experiment_id != expected:
        raise ValueError(f"Experiment {experiment_id!r} does not belong to project {project_root}.")
    required_version = project.get("framework_version")
    if required_version is not None and required_version != __version__:
        raise ValueError(
            f"Project requires Agentic Research Factory {required_version}; "
            f"this environment has {__version__}."
        )


def _plan_command(args: argparse.Namespace) -> int:
    request_path = args.request.expanduser().resolve()
    if not request_path.is_file():
        raise FileNotFoundError(f"Request file not found: {request_path}")
    request_text = request_path.read_text(encoding="utf-8")
    project_root = _project_root(request_path, args.project_dir)
    _check_project_plugin(project_root, intake_agent(request_text).get("experiment_id"))
    previous_run = _previous_run_context(args.from_run, project_root) if args.from_run else None
    plan = create_plan(request_text, trials=args.trials, seed=args.seed, previous_run=previous_run)
    plans_dir = project_root / "plans"
    plans_dir.mkdir(parents=True, exist_ok=True)
    plan_path = plans_dir / f"{plan['plan_id']}.json"
    plan_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(plan, indent=2, ensure_ascii=False))
    print(f"\nDraft saved: {plan_path}")
    print("Plan review: " + ("eligible for approval" if plan["plan_review"]["eligible_for_approval"] else "needs revision"))
    return 0 if plan["plan_review"]["eligible_for_approval"] else 2


def _previous_run_context(run_id: str, project_root: Path) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise ValueError("Run IDs must be 32-character MLflow hexadecimal IDs.")
    manifest_path = project_root / "runs" / run_id / "manifest.json"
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
    project_root = _project_root(plan_path, args.project_dir)
    plan = _load_plan(plan_path, project_root)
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
    if "search_bounds" in plan["protocol"]:
        print(f"Search bounds: {plan['protocol']['search_bounds']}")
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
    project_root = _project_root(plan_path, args.project_dir)
    plan = _load_plan(plan_path, project_root)
    tracking = load_tracking(project_root)
    failed: list[str] = []
    try:
        run_dir = run_approved_plan(plan_path, plan, project_root, on_recorded_failure=failed.append)
    except Exception:
        if tracking is not None and failed:
            _publish_after_run(lambda: publish_run(project_root, tracking, failed[-1]))
        raise
    print(f"Experiment finished. MLflow run ID: {run_dir.name}")
    print(f"Local results: {run_dir}")
    shared = project_tracking(project_root)
    if shared:
        print(f"MLflow tracking server: {shared.uri} | experiment: {shared.experiment_name}")
    else:
        print(f"MLflow tracking database: {project_root / 'mlflow' / 'tracking.db'}")
    if tracking is not None:
        issue = _publish_after_run(lambda: publish_run(project_root, tracking, run_dir.name))
        if issue:
            print(f"GitHub experiment: {issue}")
        else:
            print(f"GitHub publication pending. Retry experiment publish --run-id {run_dir.name}.")
            return 1
    return 0


def _plugins_command(args: argparse.Namespace) -> int:
    for experiment_id in available_problems():
        print(experiment_id)
    return 0


def _init_problem_command(args: argparse.Namespace) -> int:
    parent = args.parent_dir.expanduser().resolve()
    if not parent.is_dir():
        raise ValueError(f"Parent directory does not exist: {parent}")
    owner = None if args.local_only else authenticated_owner(parent)
    destination, workspace = init_problem(
        args.name, parent, args.experiment_id, args.factory_dir
    )
    print(f"Created local Git repository: {destination}")
    if owner:
        url = publish_scaffold(destination, f"{owner}/{args.name}", args.visibility)
        print(f"Created and pushed GitHub repository: {url}")
    print(f"Pinned framework version: {__version__}")
    if workspace:
        print(f"Multi-root workspace: {workspace}")
    print("Implement measurement.py, set the input bounds and objective in campaigns/charter.json,")
    print("then validate the charter. No problem plugin installation is required.")
    return 0


def _measurement_draft_command(args: argparse.Namespace) -> int:
    root = _project_root(args.instructions, args.project_dir)
    output = draft_measurement(root, args.instructions, args.reference)
    print(f"Measurement draft saved: {output}")
    print(f"Draft record: {root / 'measurement.draft.json'}")
    print("Review and check the script against known measurements before charter approval.")
    return 0


def _campaign_command(args: argparse.Namespace) -> int:
    charter_path = args.charter.expanduser().resolve()
    project_root = _project_root(charter_path, args.project_dir)
    raw = json.loads(charter_path.read_text(encoding="utf-8"))
    service = generic_campaign if raw.get("schema_version") == 2 else None
    if service is None:
        raise ValueError("Campaign schema 1 is historical. Migrate to generic schema 2 before approval or execution.")
    charter = service.load_charter(charter_path, project_root)
    _check_project_plugin(project_root, charter["experiment_id"])
    profile = getattr(args, "ssh_profile", None)
    target = ssh_campaign.read_target(profile) if profile is not None else None
    remote = charter.get("execution") is not None
    if target is not None and not remote:
        raise ValueError("A local charter does not accept an SSH profile.")
    if remote and target is None and args.campaign_command in {"approve", "run"}:
        raise ValueError("Supply the approved worker profile with --ssh-profile.")
    if args.campaign_command == "report":
        path = render_experiment_report(charter_path, project_root)
        if path is None:
            raise ValueError("Save an experiment report after its first measurement step starts.")
        print(json.dumps({"experiment_report": str(path)}, indent=2))
        return 0
    tracking = None
    if charter["authority"]["github_writes"] and args.campaign_command != "status":
        tracking = load_tracking(project_root)
        if tracking is None:
            raise ValueError("GitHub publication requires [experiment_tracking] in research-factory.toml.")
    if args.campaign_command == "validate":
        digest = sha256_file(charter_path)
        result = {"valid": True, "charter_id": charter["charter_id"], "sha256": digest, "budget": charter["budget"]}
        if target:
            result.update({"remote_target": target, "approval_phrase": service.approval_phrase(
                charter, digest, target, service._fingerprints(project_root, charter),
            )})
        print(json.dumps(result, indent=2))
        return 0
    if args.campaign_command == "approve":
        if tracking:
            print(f"Approved runs may publish experiment summaries to {tracking.repository}.")
        print(f"Charter approval saved: {service.approve_charter(charter_path, project_root, remote_target=target)}")
        return 0
    if args.campaign_command == "status":
        print(json.dumps(service.campaign_status(charter_path, project_root), indent=2))
        return 0
    if args.campaign_command == "run":
        if remote and args.max_steps is not None:
            raise ValueError("An SSH campaign runs its approved budget as one job. Omit --max-steps.")
        try:
            status = (ssh_campaign.run(charter_path, project_root, target) if remote
                      else service.run_campaign(charter_path, project_root, 1 if args.max_steps is None else args.max_steps))
        except Exception:
            if tracking:
                _publish_after_run(lambda: publish_campaign(charter_path, project_root, tracking))
            _refresh_experiment_report(charter_path, project_root)
            raise
    else:
        status = service.stop_campaign(charter_path, project_root, args.reason)
    if tracking:
        issue = _publish_after_run(lambda: publish_campaign(charter_path, project_root, tracking))
        if issue:
            status["github_issue"] = issue
            status["github_publication"] = "published"
        elif status["completed_steps"] or status["status"] == "failed":
            status["github_publication"] = "pending"
    if report := _refresh_experiment_report(charter_path, project_root, status):
        status["experiment_report"] = str(report)
    print(json.dumps(status, indent=2))
    return 1 if status.get("github_publication") == "pending" else 0


def _publish_after_run(publish):
    try:
        return publish()
    except Exception as error:
        print(f"Warning: GitHub publication failed. Retry with experiment publish. {error}", file=sys.stderr)
        return None


def _refresh_experiment_report(charter: Path, root: Path, status: dict | None = None) -> Path | None:
    try:
        return render_experiment_report(charter, root, status)
    except Exception as error:
        print(f"Warning: experiment report could not be refreshed. Retry with campaign report. {error}",
              file=sys.stderr)
        return None


def _experiment_report_command(args: argparse.Namespace) -> int:
    root = _project_root(Path.cwd(), args.project_dir)
    project = root
    root = _project_root(root)
    source = args.source if args.source.is_absolute() else root / args.source
    report = write_numbered_report(
        root, args.key, args.title, source.read_text(encoding="utf-8-sig"),
        number=args.number, source_report=source, status=args.status,
    )
    result = {"experiment_report": str(report)}
    tracking = load_tracking(project) if (project / 'research-factory.toml').exists() else None
    if tracking and not args.local_only:
        synced = sync_report(root, tracking.repository, args.key, branch=tracking.branch,
                             include=tuple(Path(item) for item in tracking.publish_paths) + tuple(args.include))
        result.update(github_publication='published', github_commit=synced['verified_remote_commit'])
    print(json.dumps(result, indent=2))
    return 0


def _experiment_sync_command(args: argparse.Namespace) -> int:
    root = _project_root(Path.cwd(), args.project_dir)
    project = root
    root = _project_root(root)
    tracking = load_tracking(project) if (project / 'research-factory.toml').exists() else None
    repository = args.repository or (tracking.repository if tracking else None)
    if repository is None:
        raise ValueError('Configure experiment_tracking or supply --repository owner/repo.')
    if tracking and repository.casefold() != tracking.repository.casefold():
        raise ValueError('The sync repository differs from configured experiment tracking.')
    branch = args.branch or (tracking.branch if tracking else None)
    include = tuple(Path(item) for item in tracking.publish_paths) if tracking else ()
    receipt = sync_report(root, repository, args.key, branch=branch, include=include + tuple(args.include))
    print(json.dumps(receipt, indent=2))
    return 0


def _experiment_publish_command(args: argparse.Namespace) -> int:
    charter = args.charter.expanduser().resolve() if args.charter else None
    root = _project_root(charter or Path.cwd(), args.project_dir)
    tracking = load_tracking(root)
    if tracking is None:
        raise ValueError("Set [experiment_tracking] in research-factory.toml before publishing.")
    if charter:
        issue = publish_campaign(charter, root, tracking, historical=True)
        if issue is None:
            raise ValueError("This campaign has no completed MLflow runs to publish.")
    else:
        issue = publish_run(root, tracking, args.run_id)
    print(f"GitHub experiment: {issue}")
    if charter and (report := _refresh_experiment_report(charter, root)):
        print(f"Experiment report: {report}")
    return 0


def _proposal_command(args: argparse.Namespace) -> int:
    if args.evidence is not None:
        if args.actions is not None or args.project_dir is not None or args.follow_up_budget is not None:
            raise ValueError("Frozen evidence already includes its action catalog and project context.")
        read_snapshot = lambda: read_replay(args.evidence.expanduser())
        output_root = args.output_dir or Path.cwd() / "runs" / "_proposals"
    else:
        if args.output_dir is not None:
            raise ValueError("Live proposals are saved in the campaign directory.")
        charter_path = args.charter.expanduser().resolve()
        root = _project_root(charter_path, args.project_dir)
        charter = generic_campaign.load_charter(charter_path, root)
        read_snapshot = lambda: campaign_evidence(
            charter_path, root, args.actions, follow_up_budget=args.follow_up_budget,
        )
        output_root = generic_campaign._state(root, charter) / "proposals"
    path, record = propose(read_snapshot, output_root.expanduser().resolve(),
                           mode="replay" if args.evidence is not None else "campaign",
                           max_iterations=args.max_iterations, open_proposals=args.open_proposals,
                           resume_from=args.resume_from.expanduser() if args.resume_from else None)
    result = {"record": str(path), "report": str(path.with_suffix(".md")), "status": record["status"]}
    if args.charter is not None:
        if experiment_report := _refresh_experiment_report(charter_path, root):
            result["experiment_report"] = str(experiment_report)
    if record["status"] in {"ready_for_review", "needs_revision", "needs_clarification"}:
        result["decision"] = record["decision"]
        if "iterations" in record:
            result["completed_iterations"] = len(record["iterations"])
        print(json.dumps(result, indent=2))
        return 0 if record["status"] == "ready_for_review" else 2
    result["error"] = record["error"]
    print(json.dumps(result, indent=2), file=sys.stderr)
    return 1


def _design_command(args: argparse.Namespace) -> int:
    if args.request is None:
        root = _project_root(Path.cwd(), args.project_dir)
        request = ResearchRequest(question=args.question, context="", constraints=[])
    else:
        request_path = args.request.expanduser().resolve()
        root = _project_root(request_path, args.project_dir)
        request = read_request(request_path)
    path, record = draft_design(request, args.method, args.max_measurements, root, max_iterations=args.max_iterations)
    result = {"record": str(path), "status": record["status"],
              "completed_iterations": sum("review" in entry for entry in record["iterations"]),
              "max_iterations": record["max_iterations"]}
    if record["status"] == "rejected":
        result["error"] = record["error"]
        print(json.dumps(result, indent=2), file=sys.stderr)
        return 1
    result["open_questions"] = record["review"]["unresolved_questions"]
    result["design"] = record["design"]
    result["review"] = record["review"]
    print(json.dumps(result, indent=2))
    return 0 if record["status"] == "ready_for_review" else 2


def _project_summary_command(args: argparse.Namespace) -> int:
    root = _project_root(Path.cwd(), args.project_dir)
    output = args.output_dir or root / "runs" / "_project_summaries"
    result = summarize_project(root, output.expanduser().resolve(), args.focus)
    print(json.dumps(result, indent=2))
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
    plan.add_argument("--project-dir", type=Path, help="Research project root; defaults to the request's Git repo.")
    plan.set_defaults(handler=_plan_command)

    approve = commands.add_parser("approve", help="Approve one exact eligible plan revision.")
    approve.add_argument("--plan", type=Path, required=True, help="Draft plan JSON under plans/.")
    approve.add_argument("--project-dir", type=Path, help="Research project root; defaults to the plan's Git repo.")
    approve.set_defaults(handler=_approve_command)

    run = commands.add_parser("run", help="Run an approved plan and log results to MLflow.")
    run.add_argument("--plan", type=Path, required=True, help="Approved plan JSON under plans/.")
    run.add_argument("--project-dir", type=Path, help="Research project root; defaults to the plan's Git repo.")
    run.set_defaults(handler=_run_command)

    plugins = commands.add_parser("plugins", help="List installed research problem plugins.")
    plugins.set_defaults(handler=_plugins_command)

    project = commands.add_parser("project", help="Review recorded evidence across a research project.")
    project_commands = project.add_subparsers(dest="project_command", required=True)
    summary = project_commands.add_parser("summarize", help="Generate an evidence-linked project summary and figures.")
    summary.add_argument("--project-dir", type=Path, help="Problem repo root. Defaults to the current Git repo.")
    summary.add_argument("--output-dir", type=Path, help="Parent folder for timestamped summaries.")
    summary.add_argument("--focus", help="Optional research question or theme to emphasize.")
    summary.set_defaults(handler=_project_summary_command)

    experiment = commands.add_parser("experiment", help="Publish recorded experiment results to GitHub.")
    experiment_commands = experiment.add_subparsers(dest="experiment_command", required=True)
    report = experiment_commands.add_parser("report", help="Prepare a numbered publication copy of a saved report without executing experiments.")
    report.add_argument("--key", required=True, help="Stable key such as study:structure-conditions.")
    report.add_argument("--title", required=True, help="Human-readable experiment title.")
    report.add_argument("--source", type=Path, required=True, help="Existing Markdown report inside the project.")
    report.add_argument("--number", type=int, help="Preserve a known experiment number; otherwise allocate the next number.")
    report.add_argument("--status", help="Recorded outcome, including failures or preflight stops.")
    report.add_argument("--project-dir", type=Path, help="Problem repository root.")
    report.add_argument("--local-only", action="store_true", help="Prepare a draft without GitHub publication.")
    report.add_argument("--include", type=Path, action="append", default=[], help="Exact additional file reviewed for publication; repeat as needed.")
    report.set_defaults(handler=_experiment_report_command)
    sync = experiment_commands.add_parser("sync", help="Commit, push and verify a recorded report without running measurements.")
    sync.add_argument("--key", required=True, help="Existing stable experiment report key.")
    sync.add_argument("--repository", help="GitHub owner/repo; defaults to configured experiment tracking.")
    sync.add_argument("--branch", help="Authorized destination branch; otherwise use configured branch or origin upstream.")
    sync.add_argument("--include", type=Path, action="append", default=[], help="Exact additional file reviewed for publication; repeat as needed.")
    sync.add_argument("--project-dir", type=Path, help="Problem repository root.")
    sync.set_defaults(handler=_experiment_sync_command)
    publish = experiment_commands.add_parser("publish", help="Publish or retry a GitHub experiment issue without running measurements.")
    source = publish.add_mutually_exclusive_group(required=True)
    source.add_argument("--charter", type=Path, help="Schema 2 campaign charter.")
    source.add_argument("--run-id", help="Finished exact-plan MLflow run ID.")
    publish.add_argument("--project-dir", type=Path, help="Research project root.")
    publish.set_defaults(handler=_experiment_publish_command)

    tracking = commands.add_parser("tracking", help="Manage the shared MLflow server.")
    tracking_commands = tracking.add_subparsers(dest="tracking_command", required=True)
    serve = tracking_commands.add_parser("serve", help="Start one local MLflow UI and tracking server.")
    serve.add_argument("--store-dir", type=Path, default=DEFAULT_STORE,
                       help=f"Shared database and artifact directory (default: {DEFAULT_STORE}).")
    serve.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Local port (default: {DEFAULT_PORT}).")
    serve.set_defaults(handler=lambda args: serve_tracking(args.store_dir, args.port))

    init = commands.add_parser("init-problem", help="Create a version-pinned local and GitHub problem repository.")
    init.add_argument("name", help="Project folder name, for example P3.")
    init.add_argument("--parent-dir", type=Path, default=Path.cwd(), help="Existing parent directory; defaults to the current directory.")
    init.add_argument("--experiment-id", help="Unique experiment ID; defaults to <name>-experiment.")
    init.add_argument("--factory-dir", type=Path, help="Factory checkout to include in a multi-root .code-workspace file.")
    repository = init.add_mutually_exclusive_group()
    repository.add_argument("--local-only", action="store_true", help="Skip GitHub repository creation.")
    repository.add_argument("--visibility", choices=("public", "private"), default="public",
                            help="Visibility of the new GitHub repository (default: public).")
    init.set_defaults(handler=_init_problem_command)

    measurement = commands.add_parser("measurement", help="Draft a measurement adapter from project directions.")
    measurement_commands = measurement.add_subparsers(dest="measurement_command", required=True)
    draft = measurement_commands.add_parser("draft", help="Ask Codex to draft measurement.py without running it.")
    draft.add_argument("--instructions", type=Path, required=True, help="Project-local Markdown or text directions.")
    draft.add_argument("--reference", type=Path, action="append", default=[], help="Optional project-local text or code reference; repeatable.")
    draft.add_argument("--project-dir", type=Path, help="Problem repo root; defaults to the directions' Git repo.")
    draft.set_defaults(handler=_measurement_draft_command)

    campaign = commands.add_parser("campaign", help="Validate, approve, inspect, or run a bounded local pilot charter.")
    campaign_commands = campaign.add_subparsers(dest="campaign_command", required=True)
    design = campaign_commands.add_parser("design", help="Draft and review an initial research design with Codex.")
    design_source = design.add_mutually_exclusive_group(required=True)
    design_source.add_argument("--request", type=Path, help="Markdown, text, or structured JSON research request.")
    design_source.add_argument("--question", help="Research question and any context supplied inline.")
    design.add_argument("--project-dir", type=Path, help="Project root for saving the design record.")
    design.add_argument("--method", action="append", default=[], help="Available method name. Repeat for each method.")
    design.add_argument("--max-measurements", type=int, help="Optional hard cap for the draft design.")
    design.add_argument("--max-iterations", type=int, default=1,
                        help="Maximum designer and reviewer passes including the first pass (default: 1).")
    design.set_defaults(handler=_design_command)
    for command in ("validate", "approve", "status", "run", "stop", "report"):
        subcommand = campaign_commands.add_parser(command)
        subcommand.add_argument("--charter", type=Path, required=True, help="Versioned charter JSON in the problem repo.")
        subcommand.add_argument("--project-dir", type=Path, help="Research project root; defaults to charter's Git repo.")
        if command in {"validate", "approve", "run"}:
            subcommand.add_argument("--ssh-profile", type=Path, help="SSH and Slurm worker profile for a remote charter.")
        if command == "run":
            subcommand.add_argument("--max-steps", type=int,
                                    help="Maximum new runs for a local charter (default: 1).")
        if command == "stop":
            subcommand.add_argument("--reason", required=True,
                                    help="Researcher reason for permanently stopping this charter.")
        subcommand.set_defaults(handler=_campaign_command)
    proposal = campaign_commands.add_parser("propose", help="Analyze evidence and save a recommendation for review.")
    evidence_source = proposal.add_mutually_exclusive_group(required=True)
    evidence_source.add_argument("--charter", type=Path, help="Analyze verified evidence from this campaign.")
    evidence_source.add_argument("--evidence", type=Path, help="Replay a frozen evidence JSON packet.")
    proposal.add_argument("--project-dir", type=Path, help="Problem root for a live charter.")
    proposal.add_argument("--actions", type=Path, help="Project-local JSON catalog of candidate actions for a live charter.")
    proposal.add_argument("--output-dir", type=Path, help="Output directory for frozen evidence replays.")
    proposal.add_argument("--follow-up-budget", type=int,
                          help="Prospective measurement budget for a separate, unapproved experiment.")
    proposal.add_argument("--max-iterations", type=int,
                          help="Enable proposer, designer, and reviewer collaboration with this pass limit.")
    proposal.add_argument("--open-proposals", action="store_true",
                          help="Allow advisory recommendations outside the candidate list.")
    proposal.add_argument("--resume-from", type=Path,
                          help="Reuse saved analyst and proposer outputs from a rejected early proposal on the same evidence.")
    proposal.set_defaults(handler=_proposal_command)
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        # Also guard script-run wrappers that may be added by local extensions.
        if getattr(args, 'experiment_command', None) == 'run':
            require_published(_project_root(Path.cwd(), args.project_dir))
        result = args.handler(args)
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    raise SystemExit(result)
