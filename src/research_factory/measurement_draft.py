"""Use Codex to draft a reviewable measurement script from project references."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .approval import sha256_file
from .model_roles import invoke_role


def draft_measurement(root: Path, instructions: Path, references: list[Path]) -> Path:
    root = root.expanduser().resolve()
    if not (root / "research-factory.toml").is_file():
        raise ValueError("Problem repository configuration is missing.")
    paths = [instructions, *references]
    sources = []
    total = 0
    for path in paths:
        path = path.expanduser().resolve()
        if not path.is_file() or not path.is_relative_to(root):
            raise ValueError("Directions and references must be files in the problem repository.")
        if path.suffix.lower() not in {".md", ".txt", ".py", ".sh", ".json", ".toml"}:
            raise ValueError("Reference must be a text or code file.")
        content = path.read_text(encoding="utf-8")
        total += len(content)
        if total > 100_000:
            raise ValueError("Directions and references exceed 100,000 characters.")
        sources.append({"path": str(path.relative_to(root)), "sha256": sha256_file(path), "content": content})
    target = root / "measurement.py"
    before = target.read_bytes() if target.exists() else None
    if before is not None and b"NotImplementedError" not in before:
        raise ValueError("measurement.py already contains an implementation; review it before replacing.")
    trace: dict = {}
    answer = invoke_role("measurement_integrator", {"sources": sources}, trace)
    script = answer["script"]
    if not 100 <= len(script.strip()) <= 100_000:
        raise ValueError("Codex returned an empty or oversized measurement script.")
    try:
        compile(script, str(target), "exec")
    except SyntaxError as error:
        raise ValueError(f"Measurement draft contains invalid Python at line {error.lineno}.") from error
    if (target.read_bytes() if target.exists() else None) != before:
        raise ValueError("measurement.py changed while the draft was being generated.")
    target.write_text(script.rstrip() + "\n", encoding="utf-8")
    record = {"created_at": datetime.now(timezone.utc).isoformat(),
              "sources": [{"path": item["path"], "sha256": item["sha256"]} for item in sources],
              "script_sha256": sha256_file(target), "rationale": answer["rationale"],
              "assumptions": answer["assumptions"], "status": "draft_requires_review",
              "role": {key: value for key, value in trace.items() if key != "raw_response"}}
    (root / "measurement.draft.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return target
