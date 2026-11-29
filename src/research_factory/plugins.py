"""Discovery and contracts for research-project-owned problem plugins."""

from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
from importlib.metadata import entry_points
from inspect import getfile
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


ENTRY_POINT_GROUP = "research_factory.problems"
MAX_EVALUATIONS = 2_000


@runtime_checkable
class ProblemPlugin(Protocol):
    """Trusted code supplied by a research project or an isolated example."""

    experiment_id: str
    scope_note: str
    max_evaluations: int

    def review_methods(self, intake: dict[str, Any], trials: int) -> dict[str, Any]: ...

    def suggest_next_step(self, previous_run: dict[str, Any]) -> dict[str, Any]: ...

    def design_protocol(
        self,
        intake: dict[str, Any],
        methods_review: dict[str, Any],
        trials: int,
        seed: int,
        suggestion: dict[str, Any] | None,
    ) -> dict[str, Any]: ...

    def protocol_checks(
        self,
        intake: dict[str, Any],
        methods_review: dict[str, Any],
        protocol: dict[str, Any],
        suggestion: dict[str, Any] | None,
    ) -> dict[str, bool]: ...

    def run(self, protocol: dict[str, Any], output_dir: Path) -> dict[str, float]: ...

    def analyze_results(self, metrics: dict[str, float], plan: dict[str, Any]) -> str: ...


class ProblemPluginError(ValueError):
    """Raised when a project plugin is missing or invalid."""


def _validate_plugin(plugin: Any, entry_name: str) -> ProblemPlugin:
    required = (
        "experiment_id",
        "scope_note",
        "max_evaluations",
        "review_methods",
        "suggest_next_step",
        "design_protocol",
        "protocol_checks",
        "run",
        "analyze_results",
    )
    missing = [name for name in required if not hasattr(plugin, name)]
    if missing:
        raise ProblemPluginError(
            f"Problem plugin {entry_name!r} is missing: {', '.join(missing)}."
        )
    if not isinstance(plugin.experiment_id, str) or not plugin.experiment_id.strip():
        raise ProblemPluginError(f"Problem plugin {entry_name!r} has an invalid experiment_id.")
    if (
        not isinstance(plugin.max_evaluations, int)
        or isinstance(plugin.max_evaluations, bool)
        or not 1 <= plugin.max_evaluations <= MAX_EVALUATIONS
    ):
        raise ProblemPluginError(
            f"Problem plugin {plugin.experiment_id!r} must cap evaluations at 1..{MAX_EVALUATIONS}."
        )
    return plugin


@lru_cache(maxsize=1)
def _registered_plugins() -> dict[str, ProblemPlugin]:
    registered: dict[str, ProblemPlugin] = {}
    points = entry_points().select(group=ENTRY_POINT_GROUP)
    for point in points:
        plugin = _validate_plugin(point.load(), point.name)
        if plugin.experiment_id in registered:
            raise ProblemPluginError(
                f"Duplicate problem plugin identifier {plugin.experiment_id!r}."
            )
        registered[plugin.experiment_id] = plugin
    return registered


def get_problem(experiment_id: str | None) -> ProblemPlugin | None:
    """Return the installed plugin for an identifier, if one is registered."""
    if not isinstance(experiment_id, str) or not experiment_id:
        return None
    return _registered_plugins().get(experiment_id)


def available_problems() -> list[str]:
    """Return available problem identifiers in stable display order."""
    return sorted(_registered_plugins())


def code_fingerprints(plugin: ProblemPlugin | None) -> dict[str, str | None]:
    """Hash executable Python sources used by an exact plan revision."""
    def fingerprint(directory: Path) -> str:
        digest = sha256()
        for path in sorted(directory.rglob("*.py")):
            digest.update(path.relative_to(directory).as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
        return digest.hexdigest()

    framework = fingerprint(Path(__file__).resolve().parent)
    project = fingerprint(Path(getfile(plugin.__class__)).resolve().parent) if plugin else None
    return {"framework": framework, "project": project}
