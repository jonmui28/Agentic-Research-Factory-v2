"""Stage an approved campaign as one Slurm job and import its evidence over SSH."""

from __future__ import annotations

import io
import json
import os
import re
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import tomllib
from importlib.metadata import version
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile

from . import generic_campaign as campaign, tracking
from .approval import sha256_file
from .github import publication_sidecar
from .repository_sync import require_published

_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_RESULT = "result.zip"


def read_target(path: Path) -> dict:
    target = json.loads(path.expanduser().read_text(encoding="utf-8-sig"))
    names = ("host", "user", "account", "partition", "qos")
    numbers = ("minutes", "memory_mb")
    if not isinstance(target, dict) or set(target) != {*names, *numbers, "python"}:
        raise ValueError("SSH profile requires host, user, account, partition, qos, minutes, memory_mb, and python.")
    for name in names:
        if not isinstance(target[name], str) or not _TOKEN.fullmatch(target[name]):
            raise ValueError(f"Invalid SSH profile field {name}.")
    for name in numbers:
        campaign._positive(target[name], f"SSH profile {name}")
    python = target["python"]
    if not isinstance(python, str) or not all(_TOKEN.fullmatch(x) for x in python.split("/")):
        raise ValueError("SSH worker interpreter must be a path relative to its home directory.")
    return target


def _ssh(target: dict, command: str, payload: bytes | None = None) -> bytes:
    identity = Path.home() / ".ssh" / "id_ed25519"
    result = subprocess.run(
        ["ssh", "-T", "-a", "-i", str(identity), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
         "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=10",
         f"{target['user']}@{target['host']}", command],
        input=payload if payload is not None else b"", capture_output=True, timeout=120, check=False,
    )
    if result.returncode:
        error = result.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"SSH command failed ({result.returncode}) on {target['host']}: {error}")
    return result.stdout


def _archive(path: Path, root: Path, charter: dict, approval: Path) -> bytes:
    config = root / "research-factory.toml"
    project = tomllib.loads(config.read_text(encoding="utf-8"))
    measurement = project["measurement"]
    files = {path, config, approval, campaign._inside(root, measurement["command"][1])}
    if charter["authority"]["github_writes"] and (sidecar := publication_sidecar(root, project)):
        files.add(sidecar)
    files.update(campaign._inside(root, p) for p in measurement.get("source_files", []))
    execution = charter["execution"]
    files.update(campaign._inside(root, execution[key]) for key in ("initialize", "score") if key in execution)
    if charter["initial_dataset"] and not execution.get("initialize"):
        files.add(campaign._inside(root, charter["initial_dataset"]))
    archive_bytes = io.BytesIO()
    with ZipFile(archive_bytes, "w", ZIP_DEFLATED) as archive:
        for file in sorted(files):
            archive.write(file, f"project/{file.relative_to(root).as_posix()}")
        package = Path(__file__).parent
        for file in sorted(package.rglob("*.py")):
            archive.write(file, f"source/research_factory/{file.relative_to(package).as_posix()}")
    return archive_bytes.getvalue()


def _submit(target: dict, remote_dir: str, charter_rel: str, archive: bytes) -> str:
    python = '"$HOME"/' + target["python"]
    job = (f'umask 077; {python} -m zipfile -e input.zip stage && '
           f'cd stage && PYTHONPATH="$PWD/source" OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 '
           f'{python} -m research_factory.ssh_campaign {shlex.quote("project/" + charter_rel)}')
    args = ["sbatch", "--parsable", f"--account={target['account']}", f"--partition={target['partition']}",
            f"--qos={target['qos']}", f"--time={target['minutes']}", "--nodes=1", "--ntasks=1",
            "--cpus-per-task=1", f"--mem={target['memory_mb']}M", "--no-requeue", "--output=slurm.log", "--wrap", job]
    command = (
        f'umask 077; mkdir -p {remote_dir} && cd {remote_dir} || exit; '
        'if test -s job-id; then cat job-id; exit; fi; '
        'if ! mkdir submitting 2>/dev/null; then '
        'echo "Submission state is uncertain. Inspect the remote run directory before retrying." >&2; exit 1; fi; '
        f'if ! cat >input.zip || ! {python} -m zipfile -t input.zip >/dev/null; then '
        'rm -f input.zip; rmdir submitting; exit 1; fi; '
        f'{shlex.join(args)} >job-id.tmp && mv job-id.tmp job-id && cat job-id'
    )
    result = _ssh(target, command, archive).decode().strip().split(";")[0]
    if not result.isascii() or not result.isdigit():
        raise RuntimeError("Locust did not return a numeric Slurm job ID.")
    return result


def _retrieve(target: dict, remote_dir: str, job_id: str) -> bytes:
    deadline = time.monotonic() + 60 * (target["minutes"] + 5)
    while time.monotonic() < deadline:
        status = _ssh(target, f'cd {remote_dir} && if test -f {_RESULT}; then echo READY; '
                              f'else sacct -X -n -P -j {job_id} -o State; fi').decode().strip().rstrip("|")
        if status == "READY":
            return _ssh(target, f"cd {remote_dir} && cat {_RESULT}")
        if status.split() and status.split()[0] in {
            "BOOT_FAIL", "CANCELLED", "COMPLETED", "DEADLINE", "FAILED", "NODE_FAIL",
            "OUT_OF_MEMORY", "PREEMPTED", "REVOKED", "TIMEOUT",
        }:
            output = _ssh(target, f"cd {remote_dir} && tail -60 slurm.log").decode(errors="replace")
            raise RuntimeError(f"Slurm job {job_id} ended without a result archive ({status}).\n{output}")
        time.sleep(5)
    raise RuntimeError(f"Still waiting for Slurm job {job_id}. Run the same command to collect it.")


def _worker(path: Path) -> None:
    root = Path("project").resolve()
    charter = campaign.load_charter(path, root)
    packages = {name: version(name) for name in ("numpy", "scipy", "scikit-learn", "mlflow")}
    if sqlite3.sqlite_version_info < (3, 31):
        raise RuntimeError(f"The worker needs SQLite >= 3.31 for MLflow. Found {sqlite3.sqlite_version}.")
    job_id = os.environ["SLURM_JOB_ID"]
    status = campaign.run_campaign(path, root, charter["budget"]["max_new_measurements"], remote_worker=True)
    if status["status"] != "complete":
        raise RuntimeError(f"Worker stopped with campaign status {status['status']}.")
    if script := charter["execution"].get("score"):
        subprocess.run([sys.executable, str(campaign._inside(root, script)), str(path)], cwd=root, check=True)
    state = campaign._state(root, charter)
    client = tracking.recorded_client(root, None)
    exported = {}
    for event in campaign._events(root, charter):
        if event["type"] != "completed":
            continue
        run_id = event["mlflow_run_id"]
        run = tracking.get_run(client, run_id)
        exported[run_id] = {
            "name": run.info.run_name, "start": run.info.start_time, "status": run.info.status,
            "params": run.data.params, "tags": run.data.tags,
            "artifact": run.info.artifact_uri.partition("/mlflow/artifacts/")[2],
            "metrics": {key: [[m.timestamp, m.step, m.value] for m in client.get_metric_history(run_id, key)]
                        for key in run.data.metrics},
        }
    campaign._json(state / "worker-tracking.json", exported)
    campaign._json(state / "worker.json", {
        "status": status,
        "host": socket.gethostname(),
        "slurm_job_id": job_id,
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version,
        "packages": packages,
    })
    paths = [state, root / "mlflow" / "artifacts"]
    if charter["execution"].get("initialize"):
        paths.append(campaign._inside(root, charter["initial_dataset"]))
        initialized = root / "runs" / "_initialization" / charter["charter_id"]
        if initialized.is_dir():
            paths.append(initialized)
    with ZipFile("../result.zip.tmp", "w", ZIP_DEFLATED) as archive:
        for path in paths:
            for file in sorted(path.rglob("*")) if path.is_dir() else [path]:
                if file.is_file():
                    archive.write(file, file.relative_to(root).as_posix())
    Path("../result.zip.tmp").replace("../" + _RESULT)


def _import_runs(staged: Path, root: Path, charter: dict, events: list[dict], worker: dict) -> None:
    from mlflow.entities import Metric

    experiment = tracking.prepare_tracking(root, charter["experiment_id"])
    exported = json.loads((campaign._state(staged, charter) / "worker-tracking.json").read_text(encoding="utf-8"))
    destination = experiment.client
    for event in events:
        if event["type"] != "completed":
            continue
        original_id = event["mlflow_run_id"]
        if not re.fullmatch(r"[a-f0-9]{32}", original_id):
            raise ValueError("Worker returned an invalid MLflow run ID.")
        original = exported[original_id]
        if original["status"] != "FINISHED" or original["tags"].get("result_sha256") != event["result_sha256"]:
            raise ValueError("Worker tracking record differs from the completed measurement.")
        recorded = destination.search_runs([experiment.experiment_id],
                                          f"tags.`remote_run_id` = '{original_id}'", max_results=2)
        if len(recorded) > 1:
            raise ValueError("Worker MLflow run was imported more than once.")
        run = recorded[0] if recorded else destination.create_run(
            experiment.experiment_id, start_time=original["start"], run_name=original["name"],
            tags={**original["tags"], "remote_run_id": original_id, "remote_host": worker["host"],
                  "slurm_job_id": worker["slurm_job_id"], "problem_id": experiment.problem_id},
        )
        run_id = run.info.run_id
        if run.info.status != "FINISHED":
            for key, value in original["params"].items():
                destination.log_param(run_id, key, value)
            metrics = []
            for key, history in original["metrics"].items():
                previous = {(m.timestamp, m.step, m.value) for m in destination.get_metric_history(run_id, key)}
                for timestamp, step, value in history:
                    if (timestamp, step, value) not in previous:
                        metrics.append(Metric(key, value, timestamp, step))
            if metrics:
                destination.log_batch(run_id, metrics=metrics, synchronous=True)
            artifact = original["artifact"]
            relative = PurePosixPath(artifact)
            if not artifact or relative.is_absolute() or ".." in relative.parts:
                raise ValueError("Worker returned an invalid artifact location.")
            directory = staged / "mlflow" / "artifacts" / relative
            if not directory.is_dir():
                raise ValueError("Worker artifact directory is missing.")
            destination.log_artifacts(run_id, str(directory))
            experiment._terminate(run_id, "FINISHED")
        event.update({"mlflow_run_id": run_id, "mlflow_tracking_uri": experiment.remote_uri,
                      "worker_mlflow_run_id": original_id})


def _import_result(bundle: Path, root: Path, charter: dict, job_id: str) -> None:
    state = campaign._state(root, charter)
    with tempfile.TemporaryDirectory(prefix="ssh-import-", dir=state) as temp:
        staged = Path(temp)
        with ZipFile(bundle) as archive:
            for name in archive.namelist():
                member = PurePosixPath(name)
                if member.is_absolute() or ".." in member.parts or ":" in name or "\\" in name:
                    raise ValueError("Worker returned an unsafe archive path.")
            archive.extractall(staged)
        remote_state = campaign._state(staged, charter)
        approval = "charter.approval.json"
        if sha256_file(remote_state / approval) != sha256_file(state / approval):
            raise ValueError("Worker results correspond to a different approval record.")
        worker = json.loads((remote_state / "worker.json").read_text(encoding="utf-8"))
        if worker["slurm_job_id"] != job_id or worker["status"]["status"] != "complete":
            raise ValueError("Worker results correspond to a different or unfinished Slurm job.")
        events = campaign._events(staged, charter)
        if len(campaign._history(staged, charter, events, verify_tracking=False)) != worker["status"]["total_measurements"]:
            raise ValueError("Worker ledger and measurement count disagree.")
        _import_runs(staged, root, charter, events, worker)
        for item in remote_state.iterdir():
            if item.name in {approval, "events.jsonl"}:
                continue
            if item.is_dir():
                shutil.copytree(item, state / item.name, dirs_exist_ok=True)
            else:
                shutil.copyfile(item, state / item.name)
        shutil.copyfile(remote_state / "events.jsonl", state / "worker-events.jsonl")
        if charter["execution"].get("initialize"):
            generated = campaign._inside(root, charter["initial_dataset"])
            generated.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(staged / charter["initial_dataset"], generated)
            init = Path("runs") / "_initialization" / charter["charter_id"]
            if (staged / init).is_dir():
                shutil.copytree(staged / init, root / init, dirs_exist_ok=True)
        ledger = state / "events.jsonl.tmp"
        ledger.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
        ledger.replace(state / "events.jsonl")


def run(path: Path, root: Path, target: dict) -> dict:
    require_published(root)
    charter = campaign.load_charter(path, root)
    if not charter.get("execution"):
        raise ValueError("SSH requires a charter with execution.backend set to ssh_slurm.")
    approval = campaign._approval(path, root, charter)
    if approval.get("remote_target") != target:
        raise ValueError("The SSH profile differs from the approved target.")
    settings = tracking.project_tracking(root)
    if not settings:
        raise ValueError("SSH campaigns require the shared MLflow configuration.")
    tracking._assert_server(settings.uri)
    status = campaign.campaign_status(path, root)
    if status["status"] == "complete":
        return status
    if status["status"] != "ready_for_execution":
        raise ValueError(f"SSH campaign cannot start or collect results from status {status['status']}.")
    state = campaign._state(root, charter)
    local_lock = state / "run.lock"
    with local_lock.open("x"):
        pass
    try:
        if charter["execution"].get("initialize") and campaign._inside(root, charter["initial_dataset"]).exists():
            if not (state / _RESULT).is_file():
                raise ValueError("Generated dataset destination already exists.")
        token = campaign.approval_phrase(charter, approval["charter_sha256"], target,
                                         approval["fingerprints"]).split()[-1]
        remote_dir = f'"$HOME"/research-factory-workers/campaigns/{charter["charter_id"]}-{token}'
        receipt = state / "ssh-job.json"
        if receipt.is_file():
            job_id = json.loads(receipt.read_text(encoding="utf-8"))["slurm_job_id"]
        else:
            relative = path.relative_to(root).as_posix()
            job_id = _submit(target, remote_dir, relative, _archive(path, root, charter, state / "charter.approval.json"))
            campaign._json(receipt, {"slurm_job_id": job_id, "target": target})
        print(f"Slurm job {job_id} on {target['host']}. Waiting for its result archive.", file=sys.stderr, flush=True)
        bundle = state / _RESULT
        if not bundle.is_file():
            received = bundle.with_suffix(".tmp")
            received.write_bytes(_retrieve(target, remote_dir, job_id))
            received.replace(bundle)
        _import_result(bundle, root, charter, job_id)
        return campaign.campaign_status(path, root)
    finally:
        local_lock.unlink(missing_ok=True)


if __name__ == "__main__":
    _worker(Path(sys.argv[1]).resolve())
