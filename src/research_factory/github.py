"""Use the authenticated GitHub CLI for repository setup and issue publication."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


PUBLICATION_CONFIG = "experiment-tracking.toml"


def publication_sidecar(root: Path, config: dict) -> Path | None:
    """Preserve existing pinned project configs when enabling publication."""
    path = root / PUBLICATION_CONFIG
    return path if "experiment_tracking" not in config and path.is_file() else None


def github_cli() -> str:
    executable = shutil.which("gh")
    if executable:
        return executable
    conda_executable = Path(sys.executable).parent / "Library" / "bin" / "gh.exe"
    if os.name == "nt" and conda_executable.is_file():
        return str(conda_executable)
    raise RuntimeError("The GitHub CLI (gh) is required. Install it and authenticate to github.com.")


def _setup_command(root: Path, argv: list[str]) -> str:
    try:
        result = subprocess.run(
            argv, cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
            env={**os.environ, "GH_HOST": "github.com", "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0"},
            timeout=90, check=True,
        )
    except subprocess.CalledProcessError as error:
        messages = error.stderr.strip().splitlines()
        raise RuntimeError(messages[-1] if messages else f"Repository setup exited {error.returncode}.") from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("Repository setup timed out. Check local Git and the GitHub repository before retrying.") from error
    return result.stdout.strip()


def authenticated_owner(root: Path) -> str:
    owner = _setup_command(root, [github_cli(), "api", "--hostname", "github.com", "user", "--jq", ".login"])
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", owner):
        raise RuntimeError("Could not verify the signed-in GitHub account.")
    return owner


def push_new_repository(root: Path, repository: str, visibility: str) -> str:
    """Connect and push an already committed, newly created local repository."""
    if visibility not in {"public", "private"}:
        raise ValueError("Repository visibility must be public or private.")
    _setup_command(root, [github_cli(), "repo", "create", repository, f"--{visibility}",
                          "--source", str(root), "--remote", "origin", "--push"])
    return f"https://github.com/{repository}"
