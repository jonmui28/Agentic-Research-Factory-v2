"""Reviewable research proposals from live or frozen evidence."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Literal
from uuid import uuid4

from . import generic_campaign as campaign
from .approval import sha256_file
from .model_roles import invoke_role
from .role_contracts import Evidence


def _snapshot(raw: object) -> Evidence:
    evidence = Evidence.model_validate(raw)
    for entries in (evidence.evidence, evidence.actions):
        ids = [entry.id for entry in entries]
        if len(ids) != len(set(ids)):
            raise ValueError("Evidence and candidate IDs must be unique within their respective lists.")
    return evidence


def read_replay(path: Path) -> Evidence:
    return _snapshot(json.loads(path.read_text(encoding="utf-8-sig")))


def campaign_evidence(charter_path: Path, root: Path, actions_path: Path | None) -> Evidence:
    charter = campaign.load_charter(charter_path, root)
    state = campaign._state(root, charter)
    if (state / "run.lock").exists():
        raise ValueError("Wait for the active campaign step before requesting a proposal.")
    if (state / "charter.approval.json").is_file():
        campaign._approval(charter_path, root, charter)
    digest = sha256_file(charter_path)
    events = campaign._events(root, charter)
    completed = [event for event in events if event.get("type") == "completed"]
    if completed and not (root / "mlflow" / "tracking.db").is_file():
        raise ValueError("Campaign tracking database is missing.")
    rows = campaign._history(root, charter, events)
    initial_count = len(rows) - len(completed)
    items = [
        {"id": f"initial:{index}", "kind": "initial", "details": row}
        for index, row in enumerate(rows[:initial_count], 1)
    ]
    for row, event in zip(rows[initial_count:], completed, strict=True):
        items.append({"id": row["measurement_id"], "kind": "measurement", "details": {
            **row, "mlflow_run_id": event["mlflow_run_id"], "result_sha256": event["result_sha256"],
        }})
    remaining = max(0, min(charter["budget"]["max_total_measurements"] - len(rows),
                           charter["budget"]["max_new_measurements"] - len(completed)))
    started = {e["step"] for e in events if e["type"] == "started"}
    if started != {e["step"] for e in completed} or any(
        e["type"] in {"stopped", "failed", "decision_stop"} for e in events
    ):
        remaining = 0
    actions = []
    if actions_path is not None:
        path = (root / actions_path.expanduser()).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError("Candidate action file must be in the problem repository.")
        actions = json.loads(path.read_text(encoding="utf-8-sig"))
    return _snapshot({
        "schema_version": 1, "source": "campaign", "question": charter["goal"]["question"],
        "remaining_measurements": remaining, "evidence": items, "actions": actions,
        "context": {"charter_id": charter["charter_id"], "charter_sha256": digest,
                    "objective": charter["goal"]["objective"], "inputs": charter["inputs"]},
    })


def _digest(snapshot: Evidence) -> str:
    text = json.dumps(snapshot.model_dump(mode="json"), sort_keys=True, allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _save_record(path: Path, record: dict) -> None:
    temporary = path.with_suffix(".tmp")
    campaign._json(temporary, record)
    temporary.replace(path)


def _check_citations(citations: list[str], known_ids: set[str], *, required: bool) -> None:
    if not set(citations) <= known_ids:
        raise ValueError("A role cited evidence IDs outside the snapshot.")
    if required and not citations:
        raise ValueError("This claim or decision requires an evidence citation.")


def _check_decision(decision: dict, snapshot: Evidence, known_ids: set[str]) -> None:
    action = decision["action"]
    candidate_id = decision["candidate_id"]
    question = decision["question"]
    outcomes = decision["expected_outcomes"]
    if not decision["rationale"].strip():
        raise ValueError("Decision needs a rationale.")
    _check_citations(decision["evidence_ids"], known_ids, required=bool(known_ids) and action != "ask")
    if action == "propose":
        cost_by_id = {candidate.id: candidate.measurement_cost for candidate in snapshot.actions}
        if candidate_id not in cost_by_id:
            raise ValueError("Proposed candidate is not in the snapshot.")
        if cost_by_id[candidate_id] > snapshot.remaining_measurements:
            raise ValueError("Proposed candidate exceeds the remaining measurement budget.")
        if question is not None or len({item.strip() for item in outcomes if item.strip()}) < 2:
            raise ValueError("A proposal needs at least two distinct expected outcomes and a null question.")
    elif candidate_id is not None or outcomes:
        raise ValueError("Only a proposal may select a candidate or supply expected outcomes.")
    elif action == "ask" and (question is None or not question.strip()):
        raise ValueError("An ask needs a specific question.")
    elif action == "stop" and question is not None:
        raise ValueError("A stop must use a null question.")


def propose(read_snapshot: Callable[[], Evidence], output_root: Path, *,
            mode: Literal["campaign", "replay"] = "replay") -> tuple[Path, dict]:
    snapshot = read_snapshot()
    digest = _digest(snapshot)
    payload = snapshot.model_dump(mode="json")
    directory = output_root / uuid4().hex
    directory.mkdir(parents=True, exist_ok=False)
    path = directory / "proposal.json"
    traces: list[dict] = []
    record = {"schema_version": 1, "evidence_mode": mode, "snapshot_sha256": digest, "created_at": campaign._now(),
              "status": "pending", "invocations": traces, "execution_authorized": False}
    campaign._json(directory / "evidence.json", payload)
    _save_record(path, record)
    try:
        known_ids = {item.id for item in snapshot.evidence}
        traces.append({})
        analysis = invoke_role("results_analyst", payload, traces[-1])
        record["analysis"] = analysis
        for finding in analysis["findings"]:
            _check_citations(finding["evidence_ids"], known_ids, required=True)
        _save_record(path, record)
        traces.append({})
        decision = invoke_role("next_step_proposer", {"snapshot": payload, "analysis": analysis}, traces[-1])
        record["decision"] = decision
        _check_decision(decision, snapshot, known_ids)
        if _digest(read_snapshot()) != digest:
            raise ValueError("Evidence changed during proposal generation. Request a new proposal.")
        record["status"] = "ready_for_review"
    except (OSError, RuntimeError, ValueError) as error:
        record.update(status="rejected", error=str(error))
    _save_record(path, record)
    return path, record
