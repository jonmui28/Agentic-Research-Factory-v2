"""Create an independent, version-pinned research problem repository."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tomllib
from importlib.resources import files
from pathlib import Path

from . import __version__
from .github import _setup_command, push_new_repository


TEMPLATE_FILES = {
    "gitignore.tmpl": ".gitignore",
    "README.md.tmpl": "README.md",
    "problem.md.tmpl": "problem.md",
    "protocol.md.tmpl": "protocol.md",
    "agent_instructions.md.tmpl": "agent_instructions.md",
    "experiment_history.md.tmpl": "experiment_history.md",
    "research-factory.toml.tmpl": "research-factory.toml",
    "requests/request.md.tmpl": "requests/request.md",
    "measurement.py.tmpl": "measurement.py",
    "campaigns/charter.json.tmpl": "campaigns/charter.json",
}
RESERVED_NAMES = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def _factory_dir(path: Path) -> Path:
    root = path.expanduser().resolve()
    metadata = root / "pyproject.toml"
    if not metadata.is_file():
        raise ValueError(f"Factory directory has no pyproject.toml: {root}")
    project = tomllib.loads(metadata.read_text(encoding="utf-8")).get("project", {})
    if project.get("name") != "agentic-research-factory":
        raise ValueError(f"This is not an Agentic Research Factory checkout: {root}")
    if project.get("version") != __version__:
        raise ValueError(
            f"Factory checkout is version {project.get('version')}; "
            f"the installed command is version {__version__}."
        )
    return root


def init_problem(
    name: str,
    parent_dir: Path,
    experiment_id: str | None = None,
    factory_dir: Path | None = None,
) -> tuple[Path, Path | None]:
    """Render the bundled template without touching an existing destination."""
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,49}", name) or name.lower() in RESERVED_NAMES:
        raise ValueError("Problem name must start with a letter and contain only letters, digits, or hyphens (max 50 characters).")
    slug = name.lower()
    experiment_id = experiment_id or f"{slug}-experiment"
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", experiment_id):
        raise ValueError("Experiment ID must start with a lowercase letter and contain only lowercase letters, digits, hyphens, or underscores.")
    parent = parent_dir.expanduser().resolve()
    if not parent.is_dir():
        raise ValueError(f"Parent directory does not exist: {parent}")
    for ancestor in (parent, *parent.parents):
        metadata = ancestor / "pyproject.toml"
        if metadata.is_file():
            project = tomllib.loads(metadata.read_text(encoding="utf-8")).get("project", {})
            if isinstance(project, dict) and project.get("name") == "agentic-research-factory":
                raise ValueError("Create research projects outside the factory checkout; use --parent-dir.")
    destination = parent / name
    if destination.exists():
        raise ValueError(f"Destination already exists: {destination}")
    checkout = _factory_dir(factory_dir) if factory_dir else None
    if checkout and destination.is_relative_to(checkout):
        raise ValueError("Create research projects outside the factory checkout.")
    if shutil.which("git") is None:
        raise RuntimeError("Git is required to initialize the independent problem repository.")

    workspace_path = parent / f"{name}.code-workspace" if checkout else None
    if workspace_path and workspace_path.exists():
        raise ValueError(f"Workspace file already exists: {workspace_path}")
    package = f"{slug.replace('-', '_')}_problem"
    replacements = {
        "{{PROJECT_NAME}}": name,
        "{{PROJECT_SLUG}}": slug,
        "{{PACKAGE_NAME}}": package,
        "{{EXPERIMENT_ID}}": experiment_id,
        "{{FRAMEWORK_VERSION}}": __version__,
    }
    template = files("research_factory").joinpath("templates", "problem")
    rendered: dict[str, str] = {}
    for source, target in TEMPLATE_FILES.items():
        contents = template.joinpath(*source.split("/")).read_text(encoding="utf-8")
        for marker, value in replacements.items():
            contents = contents.replace(marker, value)
        if re.search(r"\{\{[A-Z_]+\}\}", contents):
            raise RuntimeError(f"Unresolved placeholder in template file {source}.")
        rendered[target.format(package=package)] = contents

    destination.mkdir()
    for relative, contents in rendered.items():
        output = destination / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(contents, encoding="utf-8")
    try:
        subprocess.run(
            ["git", "init", "-b", "main", str(destination)],
            check=True, capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"Files were created, but Git initialization failed in {destination}: {error}") from error

    if workspace_path and checkout:
        try:
            factory_link = os.path.relpath(checkout, parent)
        except ValueError:
            factory_link = str(checkout)
        workspace = {
            "folders": [
                {"name": "Research Factory", "path": factory_link},
                {"name": name, "path": name},
            ],
            "settings": {},
        }
        workspace_path.write_text(json.dumps(workspace, indent=2) + "\n", encoding="utf-8")
    return destination, workspace_path


def publish_scaffold(root: Path, repository: str, visibility: str) -> str:
    """Publish just the generated project template and enable experiment issues."""
    config = root / "research-factory.toml"
    with config.open("a", encoding="utf-8") as handle:
        handle.write(f'\n[experiment_tracking]\nrepository = {json.dumps(repository)}\n'
                     'mlflow_url = "http://127.0.0.1:5002"\n')
    charter_path = root / "campaigns" / "charter.json"
    charter = json.loads(charter_path.read_text(encoding="utf-8"))
    charter["authority"]["github_writes"] = True
    charter_path.write_text(json.dumps(charter, indent=2) + "\n", encoding="utf-8")
    try:
        _setup_command(root, ["git", "add", "--", *TEMPLATE_FILES.values()])
        _setup_command(root, ["git", "commit", "-m", "Initialize research problem"])
        return push_new_repository(root, repository, visibility)
    except RuntimeError as error:
        raise RuntimeError(f"Local problem is at {root}. GitHub setup for {repository} failed: {error}") from error
