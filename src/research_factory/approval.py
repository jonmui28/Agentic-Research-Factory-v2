"""Plan hashing and explicit local approval records."""

from __future__ import annotations

import getpass
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def approval_path(plan_path: Path) -> Path:
    return plan_path.with_name(f"{plan_path.stem}.approval.json")


def write_approval(plan_path: Path, plan: dict[str, Any]) -> Path:
    approval = {
        "plan_id": plan["plan_id"],
        "plan_sha256": sha256_file(plan_path),
        "approved_at": datetime.now(timezone.utc).isoformat(),
        "approved_by_local_account": getpass.getuser(),
        "approval_phrase": f"APPROVE {plan['plan_id']}",
    }
    path = approval_path(plan_path)
    path.write_text(json.dumps(approval, indent=2) + "\n", encoding="utf-8")
    return path


def load_valid_approval(plan_path: Path, plan: dict[str, Any]) -> dict[str, Any]:
    path = approval_path(plan_path)
    if not path.is_file():
        raise ValueError("No approval record exists. Run the approve command first.")
    approval = json.loads(path.read_text(encoding="utf-8"))
    if approval.get("plan_id") != plan.get("plan_id"):
        raise ValueError("The approval record refers to a different plan.")
    if approval.get("plan_sha256") != sha256_file(plan_path):
        raise ValueError("The plan changed after approval. Review and approve the current plan again.")
    return approval
