"""Stable repository experiment numbers, independent of GitHub issue numbers."""

from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from urllib.parse import quote, unquote, urlsplit


def _positive(value: int) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("Experiment number must be a positive integer.")
    return value


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path: Path, value: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


@contextmanager
def _locked(folder: Path):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ".numbering.lock"
    try:
        path.touch(exist_ok=False)
    except FileExistsError as error:
        raise RuntimeError("Experiment numbering is locked by another report operation.") from error
    try:
        yield
    finally:
        path.unlink()


def _records(folder: Path) -> list[dict]:
    path = folder / "index.json"
    if not path.exists():
        return []
    index = _read(path)
    if index.get("schema_version") != 1 or not isinstance(index.get("experiments"), list):
        raise ValueError("Invalid experiment report index.")
    records = index["experiments"]
    keys, numbers = set(), set()
    for row in records:
        number = _positive(row["number"])
        key = row["key"]
        if not isinstance(key, str) or not key or key in keys or number in numbers:
            raise ValueError("Duplicate or invalid experiment identity in report index.")
        keys.add(key)
        numbers.add(number)
        expected = f"{number:04d}-{_slug(key)}.md"
        if row.get("report") != expected:
            raise ValueError("Experiment report path does not match its identity.")
    return records


def _slug(key: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", key.partition(":")[2] or key,
                  flags=re.IGNORECASE).strip("-").lower()[:100] or "experiment"


def reserve_number(root: Path, key: str, *, number: int | None = None) -> dict:
    """Allocate once, or adopt a recorded program number. Never renumber on retry."""
    if not isinstance(key, str) or not key.strip() or len(key) > 240 or any(c in key for c in "\r\n`"):
        raise ValueError("Supply a stable experiment key on one line.")
    if number is not None:
        _positive(number)
    folder = root.resolve() / "experiments"
    with _locked(folder):
        records = _records(folder)
        existing = next((row for row in records if row["key"] == key), None)
        if existing:
            if number is not None and number != existing["number"]:
                raise ValueError("This experiment already has a different number.")
            return dict(existing)
        number = number if number is not None else max((row["number"] for row in records), default=0) + 1
        if any(row["number"] == number for row in records):
            raise ValueError(f"Experiment {number} belongs to a different experiment key.")
        row = {"number": number, "key": key, "report": f"{number:04d}-{_slug(key)}.md"}
        records.append(row)
        _write(folder / "index.json", {"schema_version": 1, "experiments": sorted(records, key=lambda row: row["number"])})
        return dict(row)


def recorded_number(root: Path, state: Path, key: str) -> int | None:
    """Recover program identity without treating an issue ID as an experiment ID."""
    for name in ("experiment-number.json", "github-experiment.json", "program-authorization.json"):
        path = state / name
        if path.is_file() and (number := _read(path).get("experiment_number")) is not None:
            record = _read(path)
            if name != "program-authorization.json" and record.get("key") != key:
                raise ValueError("The saved experiment number belongs to another experiment.")
            return _positive(number)
    authorization = state / "program-authorization.json"
    if not authorization.is_file() or not key.startswith("campaign:"):
        return None
    program_id = _read(authorization).get("program_id")
    if not isinstance(program_id, str) or not re.fullmatch(r"[a-z][a-z0-9-]{2,63}", program_id):
        return None
    repository = root.resolve()
    for parent in (state.resolve(), *state.resolve().parents):
        if not parent.is_relative_to(repository):
            continue
        path = parent / "runs/_programs" / program_id / "state.json"
        if path.is_file():
            matches = [row for row in _read(path).get("runs", []) if row.get("charter_id") == key.partition(":")[2]]
            if len(matches) != 1:
                raise ValueError("Cannot identify this campaign in its recorded program.")
            return _positive(matches[0]["number"])
    return None


def clean_title(title: str) -> str:
    title = re.sub(r"^#\d+\s+", "", title.strip())
    title = re.sub(r"^\[Experiment(?:\s+\d+)?\]\s*", "", title)
    if not title or len(title.splitlines()) != 1:
        raise ValueError("Supply an experiment title on one line.")
    return title


def numbered_body(number: int, title: str, body: str) -> str:
    return f"# Experiment {_positive(number)}: {clean_title(title)}\n\n{body.strip()}\n"


def _rebase_links(body: str, source: Path, destination: Path, root: Path) -> str:
    def replace(match):
        target = match[2]
        address = target[1:-1] if target.startswith("<") else target
        if address.startswith("#") or (urlsplit(address).scheme and not re.match(r"^[A-Za-z]:[/\\]", address)):
            return match[0]
        parts = urlsplit(address)
        address_path = address.split("#", 1)[0].split("?", 1)[0] if re.match(r"^[A-Za-z]:[/\\]", address) else parts.path
        local = Path(unquote(address_path))
        local = local.resolve() if local.is_absolute() else (source.parent / local).resolve()
        if not local.is_relative_to(root):
            raise ValueError("Report link points outside its problem repository.")
        relative = quote(Path(os.path.relpath(local, destination.parent)).as_posix(), safe="/:")
        suffix = ("?" + parts.query if parts.query else "") + ("#" + parts.fragment if parts.fragment else "")
        return match[1] + relative + suffix + match[3]
    return re.sub(r'(!?\[[^\]\n]*\]\()(<[^>]+>|[^\s()]+)(\))', replace, body)


def write_report(root: Path, key: str, title: str, body: str, *, number: int | None = None,
                 source_report: Path | None = None, issue_url: str | None = None,
                 status: str | None = None) -> Path:
    """Write a publishable numbered projection, preserving the original evidence."""
    root = root.resolve()
    title = clean_title(title)
    source = source_report.resolve() if source_report else None
    if source and (not source.is_relative_to(root) or not source.is_file()):
        raise ValueError("Source report must be an existing file inside the problem repository.")
    row = reserve_number(root, key, number=number)
    destination = root / "experiments" / row["report"]
    if source == destination:
        raise ValueError("Keep the original report separate from its numbered publication copy.")
    notes = [f"- Experiment number: **{row['number']}**", f"- Experiment key: `{key}`"]
    if status:
        notes.append(f"- Status: `{status}`")
    if issue_url:
        notes.append(f"- GitHub issue (separate identifier): {issue_url}")
    if source:
        relative = quote(Path(os.path.relpath(source, destination.parent)).as_posix())
        notes.extend([f"- [Original report]({relative})", f"- Original report SHA-256: `{sha256(source.read_bytes()).hexdigest()}`"])
        body = _rebase_links(body, source, destination, root)
    body = re.sub(r"\A# [^\n]*\n", "", body.lstrip(), count=1)
    content = numbered_body(row["number"], title, "\n".join(notes) + "\n\n" + body)
    destination.write_text("\n".join(line.rstrip() for line in content.splitlines()) + "\n", encoding="utf-8")
    with _locked(root / "experiments"):
        records = _records(root / "experiments")
        current = next(item for item in records if item["key"] == key)
        current.update(title=title, **({"status": status} if status else {}))
        if source:
            current.update(source_report=source.relative_to(root).as_posix(), source_sha256=sha256(source.read_bytes()).hexdigest())
        if issue_url:
            current["github_issue"] = issue_url
        _write(root / "experiments/index.json", {"schema_version": 1, "experiments": records})
        lines = ["# Experiment reports", "", "Experiment numbers identify research records; GitHub issue numbers are separate.", "",
                 "| Experiment | Report | Status |", "|---:|---|---|"]
        if (root / "experiments/NUMBERING.md").is_file():
            lines[2] += " [Numbering conventions](NUMBERING.md)."
        for item in records:
            label = item.get("title", item["key"]).replace("|", "\\|")
            lines.append(f"| {item['number']} | [{label}]({item['report']}) | {item.get('status', 'reserved')} |")
        (root / "experiments/INDEX.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return destination
