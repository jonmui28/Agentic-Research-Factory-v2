"""Save checksum-verified experiment code under its GitHub issue and start time."""

from __future__ import annotations

import json
import os
import re
import tempfile
import tomllib
from datetime import datetime, timezone
from hashlib import sha256
from inspect import getfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from . import generic_campaign as campaign
from .plugins import get_problem


_CODE_SUFFIXES = {".py", ".sh", ".bash", ".ps1", ".r", ".jl", ".m", ".c", ".cpp", ".h", ".hpp", ".ipynb"}


def utc_time(value: str | None) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        instant = datetime.fromisoformat(value)
    except ValueError:
        return None
    return instant.astimezone(timezone.utc) if instant.tzinfo is not None else None


def time_label(instant: datetime) -> str:
    return instant.isoformat(timespec="seconds").replace("+00:00", "Z")


def campaign_sources(root: Path, charter: dict, approval: dict) -> dict[str, bytes] | None:
    """Read only project code covered by the approved campaign fingerprints."""
    fingerprints = approval["fingerprints"]
    config = (root / "research-factory.toml").read_bytes()
    if sha256(config).hexdigest() != fingerprints.get("config"):
        return None
    measurement = tomllib.loads(config.decode("utf-8"))["measurement"]
    paths = {"measurement": measurement["command"][1]}
    for role in ("initialize", "score"):
        if source := charter.get("execution", {}).get(role):
            paths[f"execution:{role}"] = source
    for key in fingerprints:
        if key.startswith("source:"):
            relative = key.removeprefix("source:")
            if Path(relative).suffix.lower() in _CODE_SUFFIXES:
                paths[key] = relative
    sources = {}
    for key, relative in paths.items():
        path = campaign._inside(root, relative)
        if not path.is_file():
            return None
        content = path.read_bytes()
        if sha256(content).hexdigest() != fingerprints.get(key):
            return None
        name = Path(os.path.normpath(relative)).as_posix()
        if name == ".." or name.startswith("../"):
            return None
        sources[name] = content
    return sources


def exact_plan_sources(root: Path, state: Path, manifest: dict) -> dict[str, bytes] | None:
    plan_path = state / "plan.json"
    if not plan_path.is_file():
        return None
    raw = plan_path.read_bytes()
    if sha256(raw).hexdigest() != manifest.get("plan_sha256"):
        return None
    plan = json.loads(raw)
    plugin = get_problem(manifest["experiment_id"])
    if plugin is None:
        return None
    directory = Path(getfile(plugin.__class__)).resolve().parent
    if not directory.is_relative_to(root.resolve()):
        return None
    digest = sha256()
    sources = {}
    for path in sorted(directory.rglob("*.py")):
        if not path.resolve().is_relative_to(directory):
            return None
        content = path.read_bytes()
        digest.update(path.relative_to(directory).as_posix().encode("utf-8") + b"\0" + content + b"\0")
        sources[path.relative_to(root.resolve()).as_posix()] = content
    return sources if digest.hexdigest() == plan.get("code_fingerprints", {}).get("project") else None


def save_source_archive(
    repository: Path, number: int, key: str, started: datetime, source: dict[str, bytes] | None,
) -> Path | None:
    identifier = re.sub(r"[^a-zA-Z0-9_-]+", "-", key.partition(":")[2]).strip("-")[:64]
    parent = (repository / "experiments").resolve()
    if not parent.is_relative_to(repository.resolve()):
        raise ValueError("Experiment archive directory is outside the problem repository.")
    stamp = started.strftime("%Y%m%dT%H%M%SZ")
    destination = parent / f"{number:04d}-{stamp}-{identifier}-code.zip"
    if destination.is_symlink():
        raise ValueError("Experiment archive path must be a regular file.")
    record = {"issue_number": number, "experiment": key, "started_at": time_label(started)}
    if destination.is_file():
        with ZipFile(destination) as archive:
            saved = json.loads(archive.read("source-manifest.json"))
            if any(saved.get(field) != value for field, value in record.items()):
                raise ValueError("Existing source archive belongs to a different experiment.")
            expected = saved["files"]
            members = archive.namelist()
            if (not expected or len(members) != len(expected) + 1
                    or set(members) != {"source-manifest.json", *(f"source/{path}" for path in expected)}
                    or any(sha256(archive.read(f"source/{path}")).hexdigest() != checksum
                           for path, checksum in expected.items())):
                raise ValueError("Existing source archive failed checksum verification.")
            if source and expected != {path: sha256(data).hexdigest() for path, data in source.items()}:
                raise ValueError("Existing source archive differs from the approved code.")
        return destination
    if not source:
        return None
    record["files"] = {path: sha256(data).hexdigest() for path, data in sorted(source.items())}
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".source-", dir=parent) as folder:
        staged = Path(folder) / "code.zip"
        with ZipFile(staged, "w") as archive:
            archive.writestr(ZipInfo("source-manifest.json"), json.dumps(record, indent=2) + "\n", ZIP_DEFLATED)
            for path, data in sorted(source.items()):
                archive.writestr(ZipInfo(f"source/{path}"), data, ZIP_DEFLATED)
        staged.replace(destination)
    return destination
