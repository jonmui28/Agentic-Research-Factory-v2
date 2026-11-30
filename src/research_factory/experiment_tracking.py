"""Publish summaries of recorded experiments in their problem repository."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from . import generic_campaign as campaign
from .approval import sha256_file
from .github import github_cli, publication_sidecar
from .tracking import get_run, project_tracking, recorded_client


LABEL = "experiment"
_REPOSITORY = r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+"
_RUN_ID = r"[0-9a-f]{32}"


@dataclass(frozen=True)
class ExperimentTracking:
    repository: str
    mlflow_url: str


def load_tracking(root: Path) -> ExperimentTracking | None:
    config = tomllib.loads((root / "research-factory.toml").read_text(encoding="utf-8"))
    section = config.get("experiment_tracking")
    if sidecar := publication_sidecar(root, config):
        section = tomllib.loads(sidecar.read_text(encoding="utf-8")).get("experiment_tracking")
    if section is None:
        return None
    if not isinstance(section, dict) or set(section) != {"repository", "mlflow_url"}:
        raise ValueError("experiment_tracking requires repository and mlflow_url.")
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
    return ExperimentTracking(repository, url.rstrip("/"))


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


def _verify_repository(root: Path, target: str) -> None:
    git_root = _command(root, ["git", "rev-parse", "--show-toplevel"])
    if not root.resolve().is_relative_to(Path(git_root).resolve()):
        raise ValueError("Experiment publication requires a project inside the problem Git repository.")
    origin = _command(root, ["git", "remote", "get-url", "origin"])
    match = re.fullmatch(rf"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)({_REPOSITORY})/?", origin)
    if match is None or match[1].removesuffix(".git").lower() != target.lower():
        raise ValueError("Configured experiment tracking repo must match this problem's GitHub origin.")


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


def _publish(root: Path, config: ExperimentTracking, state: Path, key: str, title: str, summary: str) -> str:
    _verify_repository(root, config.repository)
    prefix = f"repos/{config.repository}"
    start = f"<!-- research-factory:{key} -->"
    end = f"<!-- /research-factory:{key} -->"
    receipt_path = state / "github-experiment.json"
    body = f"{start}\n{summary.strip()}\n{end}"
    if receipt_path.is_file():
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        if receipt["repository"].lower() != config.repository.lower() or receipt["key"] != key:
            raise ValueError("Existing experiment receipt refers to a different repository or experiment.")
        existing = _api(root, f"{prefix}/issues/{int(receipt['number'])}")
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
    if existing:
        previous = existing.get("body") or ""
        left, marker, remainder = previous.partition(start)
        _, closing, right = remainder.partition(end)
        if not marker or not closing:
            raise ValueError("GitHub issue is missing its experiment markers. Restore them before updating.")
        updated = left + body + right
        if updated != previous or needs_label:
            data = {"body": updated}
            if needs_label:
                data["labels"] = [*labels, LABEL]
            existing = _api(root, f"{prefix}/issues/{existing['number']}", method="PATCH", data=data)
    else:
        existing = _api(root, f"{prefix}/issues", method="POST", data={
            "title": title, "body": body, "labels": [LABEL],
        })
    receipt = {"key": key, "repository": config.repository, "number": existing["number"],
               "url": existing["html_url"]}
    temporary = receipt_path.with_suffix(".tmp")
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


def _run_link(client, config: ExperimentTracking, run_id: str, expected_tags: dict[str, str]) -> tuple[str, str]:
    if not isinstance(run_id, str) or not re.fullmatch(_RUN_ID, run_id):
        raise ValueError("Expected a recorded MLflow run ID.")
    run = get_run(client, run_id)
    if run.info.status != "FINISHED" or any(run.data.tags.get(key) != value for key, value in expected_tags.items()):
        raise ValueError(f"MLflow run {run_id} does not match the completed experiment record.")
    experiment_url = f"{config.mlflow_url}/#/experiments/{int(run.info.experiment_id)}"
    return experiment_url, f"[{run_id}]({experiment_url}/runs/{run_id})"


def _access_note(config: ExperimentTracking) -> str:
    if urlsplit(config.mlflow_url).hostname in {"localhost", "127.0.0.1", "::1"}:
        return "\nThe MLflow links open on the machine running the MLflow server.\n"
    return ""


def publish_run(root: Path, config: ExperimentTracking, run_id: str) -> str:
    if not re.fullmatch(_RUN_ID, run_id):
        raise ValueError("Expected a recorded MLflow run ID.")
    state = root / "runs" / run_id
    manifest = json.loads((state / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("run_id") != run_id or manifest.get("status") != "FINISHED":
        raise ValueError("The run manifest does not identify a finished run.")
    with _publication_lock(state / "github-experiment.lock"):
        uri = manifest.get("mlflow_tracking_uri")
        link_config = _link_config(root, config, uri)
        _, link = _run_link(_client(root, uri), link_config, run_id, {"plan_id": manifest["plan_id"]})
        body = (f"Experiment `{manifest['experiment_id']}`, plan `{manifest['plan_id']}`, "
                f"iteration {manifest.get('iteration', 1)}.\n\n"
                f"- MLflow run {link}\n"
                f"- Parameters `{json.dumps(manifest['parameters'], sort_keys=True)}`\n"
                f"- Metrics `{json.dumps(manifest['metrics'], sort_keys=True)}`\n"
                + _access_note(link_config))
        return _publish(root, config, state, f"run:{run_id}", f"[Experiment] {manifest['plan_id']}", body)


def publish_campaign(path: Path, root: Path, config: ExperimentTracking, *, historical: bool = False) -> str | None:
    charter = campaign.load_charter(path, root)
    state = campaign._state(root, charter)
    if not state.exists() or not any(event["type"] == "completed" for event in campaign._events(root, charter)):
        return None
    with _publication_lock(state / "github-experiment.lock"):
        charter_digest = sha256_file(path)
        approval = json.loads((state / "charter.approval.json").read_text(encoding="utf-8"))
        if approval.get("charter_sha256") != charter_digest:
            raise ValueError("Campaign publication requires the original approved charter.")
        events = campaign._events(root, charter)
        status = campaign.campaign_status(path, root, verify_current_approval=not historical)
        if campaign._events(root, charter) != events:
            raise RuntimeError("Campaign results changed during publication. Retry to publish a fresh summary.")
        completed = [event for event in events if event["type"] == "completed"]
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
                f"- Policy `{charter['policy']['type']}`\n"
                f"- Best observed `{objective['name']}` ({objective['direction']}): {status['best_objective']}\n"
                f"{count_line}")
        links = []
        experiment = ""
        for event in completed[-100:]:
            experiment, link = _run_link(client, link_config, event["mlflow_run_id"],
                                         {"charter_id": charter["charter_id"], "charter_sha256": charter_digest,
                                          "result_sha256": event["result_sha256"]})
            links.append(f"- {unit} {event['step']}: {link}")
        body += f"[MLflow experiment]({experiment})\n\n" + "\n".join(links) + "\n"
        if len(completed) > len(links):
            body += "\nEarlier measurements are available from the MLflow experiment link.\n"
        body += _access_note(link_config)
        return _publish(root, config, state, f"campaign:{charter['charter_id']}",
                        f"[Experiment] {charter['charter_id']}", body)
