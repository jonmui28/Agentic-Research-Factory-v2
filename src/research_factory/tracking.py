"""Small MLflow adapter using a local SQLite store and local artifacts."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


@dataclass
class TrackedRun:
    run_id: str
    started_at: str
    _mlflow: Any

    def log_parameters(self, parameters: dict[str, Any]) -> None:
        self._mlflow.log_params(parameters)

    def log_metrics(self, metrics: dict[str, float]) -> None:
        self._mlflow.log_metrics(metrics)

    def log_artifacts(self, path: Path) -> None:
        self._mlflow.log_artifacts(str(path))

    def set_tags(self, tags: dict[str, str]) -> None:
        self._mlflow.set_tags(tags)


@contextmanager
def mlflow_run(
    project_root: Path, plan: dict[str, Any], approval: dict[str, Any]
) -> Iterator[TrackedRun]:
    try:
        import mlflow
    except ImportError as error:
        raise RuntimeError(
            "MLflow is required to run experiments. Install the project with `python -m pip install -e .`."
        ) from error

    tracking_dir = project_root / "mlflow"
    artifacts_dir = tracking_dir / "artifacts"
    tracking_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    database_uri = f"sqlite:///{(tracking_dir / 'tracking.db').resolve().as_posix()}"
    mlflow.set_tracking_uri(database_uri)

    experiment_name = "agentic-research-factory"
    experiment = mlflow.get_experiment_by_name(experiment_name)
    if experiment is None:
        experiment_id = mlflow.create_experiment(
            experiment_name, artifact_location=artifacts_dir.resolve().as_uri()
        )
    else:
        experiment_id = experiment.experiment_id

    with mlflow.start_run(experiment_id=experiment_id, run_name=plan["plan_id"]) as active:
        tracker = TrackedRun(
            run_id=active.info.run_id,
            started_at=datetime.now(timezone.utc).isoformat(),
            _mlflow=mlflow,
        )
        mlflow.set_tags(
            {
                "plan_id": plan["plan_id"],
                "plan_sha256": approval["plan_sha256"],
                "approval_status": "approved",
                "authorization_type": approval.get("authorization_type", "exact_plan"),
                **({"charter_sha256": approval["charter_sha256"]}
                   if approval.get("charter_sha256") else {}),
                **({"decision_id": approval["decision_id"]}
                   if approval.get("decision_id") else {}),
            }
        )
        yield tracker
