"""MLflow tracking for shared problem experiments and existing local stores."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from contextlib import contextmanager, redirect_stdout, suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit
from urllib.request import urlopen


DEFAULT_PORT = 5002
DEFAULT_STORE = Path.home() / ".research-factory" / "mlflow"
PROJECT_TAG = "research_factory.experiment_id"


@dataclass(frozen=True)
class SharedTracking:
    uri: str
    experiment_name: str


def _http_uri(value: Any) -> str:
    if not isinstance(value, str) or any(ch.isspace() for ch in value):
        raise ValueError("MLflow tracking_uri must be an HTTP or HTTPS server URL.")
    parts = urlsplit(value)
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment):
        raise ValueError("Set MLflow tracking_uri to a server URL without credentials or a run path.")
    return value.rstrip("/")


def shared_settings(config: dict) -> SharedTracking | None:
    settings = config.get("mlflow")
    if settings is None:
        return None
    if not isinstance(settings, dict) or set(settings) != {"tracking_uri", "experiment_name"}:
        raise ValueError("[mlflow] requires tracking_uri and experiment_name.")
    name = settings["experiment_name"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("MLflow experiment_name must be nonempty.")
    return SharedTracking(_http_uri(settings["tracking_uri"]), name.strip())


def project_tracking(root: Path) -> SharedTracking | None:
    path = root / "research-factory.toml"
    return shared_settings(tomllib.loads(path.read_text(encoding="utf-8"))) if path.exists() else None


def _sqlite_uri(path: Path) -> str:
    return f"sqlite:///{path.resolve().as_posix()}"


def _mlflow_client(uri: str):
    from mlflow import MlflowClient

    return MlflowClient(tracking_uri=uri)


def _assert_server(uri: str) -> None:
    try:
        with urlopen(f"{uri}/health", timeout=3):
            pass
    except OSError as error:
        raise RuntimeError(f"Shared MLflow is unavailable at {uri}. Start research-factory tracking serve.") from error


def recorded_client(root: Path, remote_uri: str | None):
    if remote_uri is not None:
        uri = _http_uri(remote_uri)
        _assert_server(uri)
        return _mlflow_client(uri)
    database = root / "mlflow" / "tracking.db"
    if not database.is_file():
        raise ValueError("The project's local MLflow database is missing.")
    return _mlflow_client(_sqlite_uri(database))


def get_run(client, run_id: str):
    from mlflow.exceptions import MlflowException

    try:
        return client.get_run(run_id)
    except MlflowException as error:
        raise RuntimeError(f"Cannot retrieve MLflow run {run_id}: {error}") from error


@dataclass
class TrackedRun:
    run_id: str
    started_at: str
    remote_uri: str | None
    _client: Any

    def log_parameters(self, parameters: dict[str, Any]) -> None:
        for key, value in parameters.items():
            self._client.log_param(self.run_id, key, value)

    def log_metrics(self, metrics: dict[str, float]) -> None:
        for key, value in metrics.items():
            self._client.log_metric(self.run_id, key, value)

    def log_artifacts(self, path: Path) -> None:
        self._client.log_artifacts(self.run_id, str(path))

    def log_artifact(self, path: Path, artifact_path: str | None = None) -> None:
        self._client.log_artifact(self.run_id, str(path), artifact_path)

    def set_tags(self, tags: dict[str, str]) -> None:
        for key, value in tags.items():
            self._client.set_tag(self.run_id, key, value)


@dataclass
class TrackingExperiment:
    client: Any
    experiment_id: str
    problem_id: str
    remote_uri: str | None

    def _terminate(self, run_id: str, status: str) -> None:
        # The MLflow client prints links with emoji on HTTP runs. Keep CLI JSON
        # intact and support Windows stdout streams with a legacy encoding.
        with redirect_stdout(StringIO()):
            self.client.set_terminated(run_id, status)

    @contextmanager
    def run(self, name: str, tags: dict[str, str]) -> Iterator[TrackedRun]:
        from mlflow.exceptions import MlflowException

        try:
            active = self.client.create_run(self.experiment_id, run_name=name,
                                            tags={**tags, "problem_id": self.problem_id})
        except MlflowException as error:
            raise RuntimeError(f"Could not create MLflow run: {error}") from error
        tracker = TrackedRun(active.info.run_id, datetime.now(timezone.utc).isoformat(),
                             self.remote_uri, self.client)
        try:
            yield tracker
            self._terminate(tracker.run_id, "FINISHED")
        except BaseException as error:
            with suppress(MlflowException):
                self._terminate(tracker.run_id, "FAILED")
            if isinstance(error, MlflowException):
                raise RuntimeError(f"Could not record MLflow run: {error}") from error
            raise


def prepare_tracking(root: Path, study_id: str, *, exact_plan: bool = False,
                     private: bool = False) -> TrackingExperiment:
    from mlflow.exceptions import MlflowException

    shared = None if private else project_tracking(root)
    if shared:
        uri = shared.uri
        _assert_server(uri)
        name = shared.experiment_name
        artifact_location = None
        tags = {PROJECT_TAG: study_id}
    else:
        name = "agentic-research-factory" if exact_plan else f"{study_id}-schema2"
        database = root / "mlflow" / "tracking.db"
        artifacts = database.parent / "artifacts"
        if not exact_plan:
            artifacts = artifacts / name
        artifacts.mkdir(parents=True, exist_ok=True)
        uri = _sqlite_uri(database)
        artifact_location = artifacts.resolve().as_uri()
        tags = {}

    client = _mlflow_client(uri)
    try:
        experiment = client.get_experiment_by_name(name)
        if experiment is None:
            try:
                experiment_id = client.create_experiment(name, artifact_location=artifact_location, tags=tags)
            except MlflowException as error:
                if error.error_code != "RESOURCE_ALREADY_EXISTS":
                    raise
                experiment = client.get_experiment_by_name(name)
                if experiment is None:
                    raise
            else:
                return TrackingExperiment(client, experiment_id, name if shared else study_id,
                                          shared.uri if shared else None)
        if shared and experiment.tags.get(PROJECT_TAG) != study_id:
            raise ValueError(f"MLflow experiment {name!r} belongs to a different problem or was created outside the factory.")
        if not shared and not exact_plan and experiment.artifact_location != artifact_location:
            raise ValueError("MLflow experiment artifact location differs from this project.")
        return TrackingExperiment(client, experiment.experiment_id, name if shared else study_id,
                                  shared.uri if shared else None)
    except MlflowException as error:
        raise RuntimeError(f"Could not open MLflow experiment {name!r}: {error}") from error


@contextmanager
def mlflow_run(project_root: Path, plan: dict, approval: dict) -> Iterator[TrackedRun]:
    study_id = plan["protocol"]["experiment_id"]
    experiment = prepare_tracking(project_root, study_id, exact_plan=True)
    with experiment.run(plan["plan_id"], {
        "experiment_id": study_id,
        "plan_id": plan["plan_id"],
        "plan_sha256": approval["plan_sha256"],
        "approval_status": "approved",
        "authorization_type": approval.get("authorization_type", "exact_plan"),
        **({"charter_sha256": approval["charter_sha256"]} if approval.get("charter_sha256") else {}),
        **({"decision_id": approval["decision_id"]} if approval.get("decision_id") else {}),
    }) as tracker:
        yield tracker


def serve_tracking(store_dir: Path, port: int) -> int:
    if not 1 <= port <= 65535:
        raise ValueError("--port must be between 1 and 65535.")
    store = store_dir.expanduser().resolve()
    store.mkdir(parents=True, exist_ok=True)
    return subprocess.call([
        sys.executable, "-m", "mlflow", "server", "--backend-store-uri", _sqlite_uri(store / "tracking.db"),
        "--serve-artifacts", "--artifacts-destination", (store / "artifacts").as_uri(),
        "--host", "127.0.0.1", "--port", str(port), "--workers", "1",
    ], cwd=store)
