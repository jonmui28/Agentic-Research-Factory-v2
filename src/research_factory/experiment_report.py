"""Maintain one readable report for each executed campaign."""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import quote

from . import generic_campaign as campaign
from .approval import sha256_file
from .proposal_report import proposal_sections, write_markdown
from .role_contracts import Evidence
from .tracking import get_run, recorded_client


def _link(label: str, path: Path, folder: Path) -> str:
    return f"[{label}]({quote(Path(os.path.relpath(path, folder)).as_posix())})"


def _notes(root: Path, state: Path) -> dict[str, str]:
    snapshot = state / "experiment-context.json"
    if snapshot.is_file():
        return json.loads(snapshot.read_text(encoding="utf-8"))
    notes = {}
    for name in ("problem", "protocol"):
        source = root / f"{name}.md"
        if source.is_file():
            notes[name] = source.read_text(encoding="utf-8-sig").strip()
    campaign._json(snapshot, notes)
    return notes


def _append_note(lines: list[str], title: str, text: str) -> None:
    if text:
        lines.extend(["", f"### {title}", ""])
        lines.extend(f"> {line}" if line else ">" for line in text.splitlines())


def _campaign_issue(state: Path) -> dict | None:
    receipt = state / "github-experiment.json"
    try:
        issue = json.loads(receipt.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    if isinstance(issue, dict) and issue.get("key") == f"campaign:{state.name}":
        number = issue.get("number")
        if type(number) is int and number > 0:
            return issue
    return None


def _campaign_report_path(state: Path, issue: dict | None) -> Path:
    prefix = f"{issue.get('experiment_number', issue['number']):04d}-" if issue is not None else ""
    return state / f"{prefix}{state.name}.md"


def campaign_report_paths(state: Path) -> tuple[Path, Path]:
    """Return the numbered path when available, followed by the legacy path."""
    return _campaign_report_path(state, _campaign_issue(state)), _campaign_report_path(state, None)


def _current_proposal(state: Path, digest: str, rows: list[dict], completed: list[dict]):
    measured = [(event["mlflow_run_id"], event["result_sha256"]) for event in completed]
    initial = rows[:len(rows) - len(completed)]
    paths = sorted((state / "proposals").glob("*/proposal.json"),
                   key=lambda path: path.stat().st_mtime_ns, reverse=True)
    for path in paths:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("status") not in {"ready_for_review", "needs_revision", "needs_clarification"}:
                continue
            evidence = Evidence.model_validate_json(path.with_name("evidence.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if evidence.context.get("charter_sha256") != digest:
            continue
        if [item.details for item in evidence.evidence if item.kind == "initial"] != initial:
            continue
        if [(item.details.get("mlflow_run_id"), item.details.get("result_sha256"))
            for item in evidence.evidence if item.kind == "measurement"] != measured:
            continue
        return path, record, evidence
    return None


def render_experiment_report(charter_path: Path, root: Path, status: dict | None = None) -> Path | None:
    charter = campaign.load_charter(charter_path, root)
    state = campaign._state(root, charter)
    events = campaign._events(root, charter)
    if not any(event["type"] == "started" for event in events):
        return None
    digest = sha256_file(charter_path)
    approval = state / "charter.approval.json"
    if approval.is_file() and json.loads(approval.read_text(encoding="utf-8"))["charter_sha256"] != digest:
        raise ValueError("The experiment report requires the original charter.")
    status = status or campaign.campaign_status(charter_path, root, verify_current_approval=False)
    rows = campaign._history(root, charter, events)
    completed = [event for event in events if event["type"] == "completed"]
    if status["completed_steps"] != len(completed) or status["total_measurements"] != len(rows):
        raise RuntimeError("The campaign changed while building the report. Retry once the run finishes.")

    notes = _notes(root, state)
    issue = _campaign_issue(state)
    heading = f"Experiment {issue.get('experiment_number', issue['number'])}" if issue is not None else "Experiment"
    objective = charter["goal"]["objective"]
    replay = charter.get("measurement_unit") == "replay_block"
    budget_text = (f"- Budget **{charter['budget']['max_new_measurements']}** archived-history replay blocks "
                   "with **0** new acquisitions" if replay else
                   f"- Budget **{charter['budget']['max_total_measurements']}** total and"
                   f" **{charter['budget']['max_new_measurements']}** new measurements")
    lines = [
        f"# {heading} `{charter['charter_id']}`", "",
        f"- Problem `{charter['experiment_id']}`",
        f"- Status `{status['status']}`",
        f"- {_link('Campaign charter', charter_path, state)}",
        "", "## Problem and hypothesis", "", charter["goal"]["question"],
    ]
    if hypothesis := charter["goal"].get("hypothesis"):
        lines.extend(["", "### Hypothesis", "", hypothesis])
    _append_note(lines, "Problem notes", notes.get("problem", ""))
    lines.extend([
        "", "## Experiment design", "",
        f"- Objective `{objective['direction']}` the observed `{objective['name']}`",
        f"- Policy `{charter['policy']['type']}` with seed `{charter['policy']['seed']}`",
        budget_text,
        "- Observations " + ", ".join(f"`{name}`" for name in charter["observations"]),
    ])
    for name, bounds in charter["inputs"].items():
        lines.append(f"- Input `{name}` bounded by `[{bounds[0]}, {bounds[1]}]`")
    if charter["initial_dataset"]:
        lines.append(f"- {_link('Starting observations', root / charter['initial_dataset'], state)}")
    _append_note(lines, "Protocol", notes.get("protocol", ""))
    lines.extend([
        "", "## Results", "",
        (f"- **{status['completed_steps']}** completed replay blocks using **0** new acquisitions" if replay else
         f"- **{status['total_measurements']}** observations available,"
         f" including **{status['completed_steps']}** completed new measurements"),
    ])
    if rows:
        def value(indexed):
            return indexed[1]["observations"][objective["name"]]

        choose = max if objective["direction"] == "maximize" else min
        index, best = choose(enumerate(rows, 1), key=value)
        inputs = ", ".join(f"`{name}={number}`" for name, number in best["inputs"].items())
        unit = "replay block" if replay else "measurement"
        lines.append(f"- Best observed `{objective['name']}` **{value((index, best)):.17g}**"
                     f" at {unit} {index} with {inputs}")
    if completed:
        event = completed[-1]
        run_id = event["mlflow_run_id"]
        if uri := event.get("mlflow_tracking_uri"):
            run = get_run(recorded_client(root, uri), run_id)
            link_label = "Latest MLflow replay block" if replay else "Latest MLflow measurement"
            lines.append(f"- [{link_label}]({uri}/#/experiments/{run.info.experiment_id}/runs/{run_id})")
        else:
            lines.append(f"- Latest MLflow run ID `{run_id}` in the project tracking store")
    if issue and isinstance(url := issue.get("url"), str):
        lines.append(f"- [GitHub experiment issue #{issue['number']}]({url})")
    if (summary_path := state / "summary" / "summary.json").is_file():
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        if summary.get("charter_id") == charter["charter_id"] and summary.get("measurements") == len(rows):
            lines.append(f"- {_link('Scoring summary', summary_path, state)}")
            if isinstance(reference := summary.get("reference_y"), (int, float)):
                lines.append(f"- Reference value **{reference:.17g}**")
            if isinstance(gap := summary.get("final_gap"), (int, float)):
                lines.append(f"- Final gap to the reference **{gap:.17g}**")
            if (trajectory := summary_path.with_name("measurements.csv")).is_file():
                lines.append(f"- {_link('Measurement trajectory', trajectory, state)}")
    if (gp_path := state / "summary" / "gp-summary.json").is_file():
        gp = json.loads(gp_path.read_text(encoding="utf-8"))
        if gp.get("charter_id") == charter["charter_id"] and gp.get("measurements") == len(rows):
            lines.extend(["", "### GP diagnostics", ""])
            for field, label in (("final_length_scale", "Final fitted length scale"),
                                 ("mean_absolute_error", "Mean absolute prediction error"),
                                 ("root_mean_squared_error", "Root mean squared prediction error")):
                if isinstance(value := gp.get(field), (int, float)):
                    lines.append(f"- {label} **{value:.6g}**")
            lines.append(f"- {_link('GP diagnostic summary', gp_path, state)}")

    if proposal := _current_proposal(state, digest, rows, completed):
        path, record, evidence = proposal
        lines.extend(proposal_sections(record, evidence, in_experiment=True))
        lines.extend(["", _link("Proposal record", path, state)
                      + " · " + _link("Evidence snapshot", path.with_name("evidence.json"), state)])
    else:
        lines.extend(["", "## Results analysis", "",
                      "Analysis will be added when a proposal is reviewed for these results.",
                      "", "## Next steps", "",
                      "Use a proposal checkpoint to review the results and recommend a follow-up."])
    report = write_markdown(_campaign_report_path(state, issue), lines)
    old_report = _campaign_report_path(state, None)
    if old_report != report and old_report.is_file():
        write_markdown(old_report, [f"# {heading}", "", _link("Open the current experiment report", report, state)])
    return report
