"""Publish summaries of recorded experiments in their problem repository."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import generic_campaign as campaign
from .approval import sha256_file
from .experiment_source import campaign_sources, exact_plan_sources, save_source_archive, time_label, utc_time
from .github import github_cli, publication_sidecar
from .report_numbering import clean_title, numbered_body, recorded_number, reserve_number, write_report
from .repository_sync import mark_pending, queue_publication, sync_report
from .tracking import get_run, project_tracking, recorded_client


LABEL = "experiment"
_REPOSITORY = r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+"
_RUN_ID = r"[0-9a-f]{32}"


@dataclass(frozen=True)
class ExperimentTracking:
    repository: str
    mlflow_url: str
    branch: str | None = None
    publish_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class _SourcePublication:
    started: datetime | None
    files: dict[str, bytes] | None
    client: Any
    run_id: str
    run_url: str


def load_tracking(root: Path) -> ExperimentTracking | None:
    config = tomllib.loads((root / "research-factory.toml").read_text(encoding="utf-8"))
    section = config.get("experiment_tracking")
    if sidecar := publication_sidecar(root, config):
        section = tomllib.loads(sidecar.read_text(encoding="utf-8")).get("experiment_tracking")
    if section is None:
        return None
    return _tracking_config(section)


def _tracking_config(section: dict) -> ExperimentTracking:
    if (not isinstance(section, dict) or not {"repository", "mlflow_url"} <= set(section)
            or set(section) - {"repository", "mlflow_url", "branch", "publish_paths"}):
        raise ValueError("experiment_tracking requires repository and mlflow_url; branch and publish_paths are optional.")
    repository, url = section["repository"], section["mlflow_url"]
    if (not isinstance(repository, str) or not re.fullmatch(_REPOSITORY, repository)
            or repository.split("/")[1] in {".", ".."}):
        raise ValueError("experiment_tracking.repository must be a GitHub owner/repo.")
    if not isinstance(url, str) or re.search(r"[\s<>\\\[\]()]", url):
        raise ValueError("experiment_tracking.mlflow_url must be an HTTP or HTTPS UI base URL.")
    parts = urlsplit(url)
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment):
        raise ValueError("Set the MLflow UI base URL without credentials, a run fragment, or query parameters.")
    branch = section.get("branch")
    if branch is not None and (not isinstance(branch, str) or not branch or branch.startswith('-')
                               or re.search(r'[\s~^:?*\[\\]', branch) or '..' in branch or '@{' in branch):
        raise ValueError("experiment_tracking.branch must be a Git branch name.")
    paths = section.get("publish_paths", [])
    if not isinstance(paths, list) or any(not isinstance(item, str) or not item for item in paths):
        raise ValueError("experiment_tracking.publish_paths must list exact repository-relative files.")
    if any(Path(item).is_absolute() or '..' in Path(item).parts or re.search(r'[*?\[\]]', item) for item in paths):
        raise ValueError("Publication paths cannot escape the repository or use directory/glob discovery.")
    return ExperimentTracking(repository, url.rstrip("/"), branch, tuple(paths))


def _command(root: Path, argv: list[str]) -> str:
    try:
        result = subprocess.run(argv, cwd=root, capture_output=True, encoding="utf-8", errors="replace",
                                timeout=40, check=True)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"{argv[0]} timed out while publishing the experiment.") from error
    except subprocess.CalledProcessError as error:
        detail = error.stderr.strip().splitlines()
        raise RuntimeError(f"{argv[0]} failed while publishing: {detail[-1] if detail else error.returncode}") from error
    return result.stdout.strip()


def _verify_repository(root: Path, target: str) -> Path:
    git_root = Path(_command(root, ["git", "rev-parse", "--show-toplevel"])).resolve()
    if not root.resolve().is_relative_to(git_root):
        raise ValueError("Experiment publication requires a project inside the problem Git repository.")
    origin = _command(root, ["git", "remote", "get-url", "origin"])
    match = re.fullmatch(rf"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)({_REPOSITORY})/?", origin)
    if match is None or match[1].removesuffix(".git").lower() != target.lower():
        raise ValueError("Configured experiment tracking repo must match this problem's GitHub origin.")
    return git_root


def _api(root: Path, endpoint: str, *, method: str = "GET", data: dict | None = None, paginate: bool = False):
    argv = [github_cli(), "api", "--hostname", "github.com", endpoint, "--method", method]
    if paginate:
        argv.extend(["--paginate", "--slurp"])
    if data is None:
        return json.loads(_command(root, argv))
    with tempfile.TemporaryDirectory(prefix="arf-experiment-issue-") as folder:
        path = Path(folder) / "input.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return json.loads(_command(root, [*argv, "--input", str(path)]))


@contextmanager
def _publication_lock(path: Path):
    try:
        lock = path.open("x", encoding="utf-8")
    except FileExistsError as error:
        raise RuntimeError("Another experiment publication is active or left a lock.") from error
    try:
        lock.close()
        yield
    finally:
        path.unlink()


def _publish(root: Path, config: ExperimentTracking, state: Path, key: str, title: str, summary: str,
             *, source: _SourcePublication | None = None, number_title: bool = False,
             status: str | None = None) -> str:
    repository = _verify_repository(root, config.repository)
    mark_pending(repository, key, config.repository, issue_pending=True)
    experiment = reserve_number(repository, key, number=recorded_number(repository, state, key))
    experiment_number = experiment["number"]
    title = f"[Experiment {experiment_number}] {clean_title(title)}"
    summary = numbered_body(experiment_number, title, summary)
    prefix = f"repos/{config.repository}"
    start = f"<!-- research-factory:{key} -->"
    end = f"<!-- /research-factory:{key} -->"
    receipt_path = state / "github-experiment.json"
    previous_receipt = None
    body = f"{start}\n{summary.strip()}\n{end}"
    if receipt_path.is_file():
        previous_receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        if previous_receipt["repository"].lower() != config.repository.lower() or previous_receipt["key"] != key:
            raise ValueError("Existing experiment receipt refers to a different repository or experiment.")
        number = campaign._positive(previous_receipt["number"], "GitHub issue number")
        existing = _api(root, f"{prefix}/issues/{number}")
    else:
        pages = _api(root, f"{prefix}/issues?state=all&per_page=100", paginate=True)
        matches = [issue for page in pages for issue in page if "pull_request" not in issue
                   and start in (issue.get("body") or "")]
        if matches:
            account = _api(root, "user")["login"].casefold()
            matches = [issue for issue in matches if (issue.get("user") or {}).get("login", "").casefold() == account]
        if len(matches) > 1:
            raise ValueError("Multiple GitHub issues claim this experiment.")
        existing = matches[0] if matches else None
    labels = [label["name"] for label in existing.get("labels", [])] if existing else []
    needs_label = LABEL not in {name.casefold() for name in labels}
    if needs_label:
        repo_labels = _api(root, f"{prefix}/labels?per_page=100", paginate=True)
        if not any(label["name"].casefold() == LABEL for page in repo_labels for label in page):
            _api(root, f"{prefix}/labels", method="POST", data={
                "name": LABEL, "color": "1D76DB", "description": "Recorded research experiment",
            })
    if not existing:
        existing = _api(root, f"{prefix}/issues", method="POST", data={
            "title": title, "body": body, "labels": [LABEL],
        })
        needs_label = False
    previous = existing.get("body") or ""
    left, marker, remainder = previous.partition(start)
    _, closing, right = remainder.partition(end)
    if not marker or not closing:
        raise ValueError("GitHub issue is missing its experiment markers. Restore them before updating.")
    number = campaign._positive(existing["number"], "GitHub issue number")
    receipt = {"key": key, "repository": config.repository, "number": number,
               "url": existing["html_url"], "experiment_number": experiment_number,
               "report": (Path("experiments") / experiment["report"]).as_posix()}
    temporary = receipt_path.with_suffix(".tmp")
    if previous_receipt is None:
        campaign._json(temporary, receipt)
        temporary.replace(receipt_path)
    data = {}
    if existing.get("title", title) != title:
        data["title"] = title
    if source is not None:
        archive = save_source_archive(repository, number, key, source.started, source.files) if source.started else None
        if archive:
            relative = archive.relative_to(repository).as_posix()
            checksum = sha256_file(archive)
            if previous_receipt and previous_receipt.get("source_archive") and (
                previous_receipt["source_archive"] != relative or previous_receipt["source_sha256"] != checksum
            ):
                raise ValueError("Source archive differs from the recorded experiment snapshot.")
            artifact_path = "experiment_source"
            if not any(item.path == f"{artifact_path}/{archive.name}"
                       for item in source.client.list_artifacts(source.run_id, artifact_path)):
                source.client.log_artifact(source.run_id, str(archive), artifact_path=artifact_path)
            summary = (f"{summary.rstrip()}\n\n"
                       f"- Source archive `{relative}`\n"
                       f"- Source SHA-256 `{checksum}`\n"
                       f"- [MLflow source archive]({source.run_url}) under `{artifact_path}/`")
            receipt.update(source_archive=relative, source_sha256=checksum)
        else:
            summary = f"{summary.rstrip()}\n\n- Verified source archive unavailable for the recorded execution."
        if source.started:
            receipt["started_at"] = time_label(source.started)
        body = f"{start}\n{summary.strip()}\n{end}"
    updated = left + body + right
    if updated != previous:
        data["body"] = updated
    if needs_label:
        data["labels"] = [*labels, LABEL]
    if data:
        _api(root, f"{prefix}/issues/{number}", method="PATCH", data=data)
    if receipt != previous_receipt:
        campaign._json(temporary, receipt)
        temporary.replace(receipt_path)
    write_report(repository, key, title, summary, number=experiment_number, issue_url=receipt["url"], status=status)
    mark_pending(repository, key, config.repository)
    synced = sync_report(repository, config.repository, key, branch=config.branch,
                         include=tuple(Path(item) for item in config.publish_paths))
    receipt.update(github_publication="published", git_commit=synced["verified_remote_commit"], git_branch=synced["branch"])
    campaign._json(temporary, receipt)
    temporary.replace(receipt_path)
    return receipt["url"]


def _client(root: Path, remote_uri: str | None):
    return recorded_client(root, remote_uri)


def _link_config(root: Path, config: ExperimentTracking, remote_uri: str | None) -> ExperimentTracking:
    shared = project_tracking(root)
    if remote_uri is None:
        if shared:
            raise ValueError("This run belongs to the old project-local MLflow database, not the shared UI.")
        return config
    if shared and shared.uri == remote_uri:
        return config
    return ExperimentTracking(config.repository, remote_uri)


def _run_link(client, config: ExperimentTracking, run_id: str, expected_tags: dict[str, str]) -> tuple[str, str, Any]:
    if not isinstance(run_id, str) or not re.fullmatch(_RUN_ID, run_id):
        raise ValueError("Expected a recorded MLflow run ID.")
    run = get_run(client, run_id)
    if run.info.status != "FINISHED" or any(run.data.tags.get(key) != value for key, value in expected_tags.items()):
        raise ValueError(f"MLflow run {run_id} does not match the completed experiment record.")
    experiment_url = f"{config.mlflow_url}/#/experiments/{int(run.info.experiment_id)}"
    return experiment_url, f"[{run_id}]({experiment_url}/runs/{run_id})", run.info


def _time_lines(started: datetime | None, completed: datetime | None, *, latest: bool = False) -> str:
    lines = []
    if started:
        lines.append(f"- Started `{time_label(started)}` (UTC)")
    if completed:
        label = "Latest completed step" if latest else "Completed"
        lines.append(f"- {label} `{time_label(completed)}` (UTC)")
    return "".join(f"{line}\n" for line in lines)


def _run_time(recorded: str | None, milliseconds: int | None) -> datetime | None:
    if instant := utc_time(recorded):
        return instant
    if milliseconds is not None:
        return datetime.fromtimestamp(milliseconds / 1000, timezone.utc)
    return None


def _access_note(config: ExperimentTracking) -> str:
    if urlsplit(config.mlflow_url).hostname in {"localhost", "127.0.0.1", "::1"}:
        return "\nThe MLflow links open on the machine running the MLflow server.\n"
    return ""


def publish_run(root: Path, config: ExperimentTracking, run_id: str) -> str:
    if not re.fullmatch(_RUN_ID, run_id):
        raise ValueError("Expected a recorded MLflow run ID.")
    state = root / "runs" / run_id
    manifest = json.loads((state / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("run_id") != run_id or manifest.get("status") not in {"FINISHED", "FAILED"}:
        raise ValueError("The run manifest does not identify a completed or failed run.")
    with _publication_lock(state / "github-experiment.lock"):
        queue_publication(root, f'run:{run_id}', config.repository)
        if manifest['status'] == 'FAILED':
            body = (f"Experiment `{manifest['experiment_id']}`, plan `{manifest['plan_id']}`.\n\n"
                    "- Status `FAILED`\n"
                    f"{_time_lines(utc_time(manifest.get('started_at')), utc_time(manifest.get('completed_at')))}"
                    f"- MLflow run ID `{run_id}`. See the local run log for the failure details.\n")
            return _publish(root, config, state, f"run:{run_id}", f"[Experiment] {manifest['plan_id']}",
                            body, number_title=True, status='failed')
        uri = manifest.get("mlflow_tracking_uri")
        link_config = _link_config(root, config, uri)
        client = _client(root, uri)
        experiment, link, info = _run_link(client, link_config, run_id, {"plan_id": manifest["plan_id"]})
        started = _run_time(manifest.get("started_at"), getattr(info, "start_time", None))
        finished = _run_time(manifest.get("completed_at"), getattr(info, "end_time", None))
        body = (f"Experiment `{manifest['experiment_id']}`, plan `{manifest['plan_id']}`, "
                f"iteration {manifest.get('iteration', 1)}.\n\n"
                f"{_time_lines(started, finished)}"
                f"- MLflow run {link}\n"
                f"- Parameters `{json.dumps(manifest['parameters'], sort_keys=True)}`\n"
                f"- Metrics `{json.dumps(manifest['metrics'], sort_keys=True)}`\n"
                + _access_note(link_config))
        source = _SourcePublication(started, exact_plan_sources(root, state, manifest), client, run_id,
                                    f"{experiment}/runs/{run_id}")
        return _publish(root, config, state, f"run:{run_id}", f"[Experiment] {manifest['plan_id']}", body, source=source,
                        status=manifest['status'].lower())


def publish_campaign(path: Path, root: Path, config: ExperimentTracking, *, historical: bool = False) -> str | None:
    charter = campaign.load_charter(path, root)
    state = campaign._state(root, charter)
    if not state.exists() or not any(event["type"] in {"completed", "failed"} for event in campaign._events(root, charter)):
        return None
    with _publication_lock(state / "github-experiment.lock"):
        queue_publication(root, f"campaign:{charter['charter_id']}", config.repository)
        charter_digest = sha256_file(path)
        approval = json.loads((state / "charter.approval.json").read_text(encoding="utf-8"))
        if approval.get("charter_sha256") != charter_digest:
            raise ValueError("Campaign publication requires the original approved charter.")
        events = campaign._events(root, charter)
        status = campaign.campaign_status(path, root, verify_current_approval=not historical)
        if campaign._events(root, charter) != events:
            raise RuntimeError("Campaign results changed during publication. Retry to publish a fresh summary.")
        completed = [event for event in events if event["type"] == "completed"]
        started = next((instant for event in events if event["type"] == "started"
                        and (instant := utc_time(event.get("at")))), None)
        if not completed:
            failed = [event for event in events if event['type'] == 'failed']
            finished = utc_time(failed[-1].get('at'))
            body = (f"Campaign `{charter['charter_id']}` for `{charter['experiment_id']}`.\n\n"
                    f"- Status `{status['status']}`\n"
                    f"{_time_lines(started, finished)}"
                    f"- Measurement step {failed[-1]['step']} failed. See the local run log.\n"
                    '- Completed measurements: 0.\n')
            return _publish(root, config, state, f"campaign:{charter['charter_id']}",
                            f"[Experiment] {charter['charter_id']}", body, status=status['status'])
        finished = utc_time(completed[-1].get("at"))
        uris = {event.get("mlflow_tracking_uri") for event in completed}
        if len(uris) != 1:
            raise ValueError("This campaign has runs in multiple MLflow stores.")
        uri = uris.pop()
        link_config = _link_config(root, config, uri)
        client = _client(root, uri)
        objective = charter["goal"]["objective"]
        unit = "Replay block" if charter.get("measurement_unit") == "replay_block" else "Measurement"
        if unit == "Replay block":
            count_line = (f"- Completed {status['completed_steps']}/{charter['budget']['max_new_measurements']} "
                          "replay blocks using archived observations. New acquisitions: 0.\n\n")
        else:
            count_line = (f"- Completed {status['completed_steps']} new measurements; "
                          f"{status['total_measurements']}/{charter['budget']['max_total_measurements']} total including initial points.\n\n")
        body = (f"Campaign `{charter['charter_id']}` for `{charter['experiment_id']}`.\n\n"
                f"- Status `{status['status']}`\n"
                f"{_time_lines(started, finished, latest=status['status'] != 'complete')}"
                f"- Policy `{charter['policy']['type']}`\n"
                f"- Best observed `{objective['name']}` ({objective['direction']}): {status['best_objective']}\n"
                f"{count_line}")
        links = []
        experiment = ""
        first_experiment = ""
        for event in completed[-100:]:
            experiment, link, _ = _run_link(client, link_config, event["mlflow_run_id"],
                                         {"charter_id": charter["charter_id"], "charter_sha256": charter_digest,
                                          "result_sha256": event["result_sha256"]})
            if event is completed[0]:
                first_experiment = experiment
            timestamp = utc_time(event.get("at"))
            when = f" · `{time_label(timestamp)}`" if timestamp else ""
            links.append(f"- {unit} {event['step']}: {link}{when}")
        body += f"[MLflow experiment]({experiment})\n\n" + "\n".join(links) + "\n"
        if len(completed) > len(links):
            body += "\nEarlier measurements are available from the MLflow experiment link.\n"
        body += _access_note(link_config)
        first = completed[0]
        if not first_experiment:
            first_experiment, _, _ = _run_link(client, link_config, first["mlflow_run_id"],
                                               {"charter_id": charter["charter_id"], "charter_sha256": charter_digest,
                                                "result_sha256": first["result_sha256"]})
        first_run = first["mlflow_run_id"]
        source = _SourcePublication(started, campaign_sources(root, charter, approval), client, first_run,
                                    f"{first_experiment}/runs/{first_run}")
        return _publish(root, config, state, f"campaign:{charter['charter_id']}",
                        f"[Experiment] {charter['charter_id']}", body, source=source, status=status['status'])
