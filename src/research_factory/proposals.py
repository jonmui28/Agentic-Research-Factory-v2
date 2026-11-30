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
from .model_roles import invoke_role, save_role_record
from .planning import _validate_design, review_status
from .proposal_report import render_proposal_report
from .role_contracts import Analysis, Decision, Evidence


def _snapshot(raw: object) -> Evidence:
    evidence = Evidence.model_validate(raw)
    for entries in (evidence.evidence, evidence.actions):
        ids = [entry.id for entry in entries]
        if len(ids) != len(set(ids)):
            raise ValueError("Evidence and candidate IDs must be unique within their respective lists.")
    return evidence


def read_replay(path: Path) -> Evidence:
    return _snapshot(json.loads(path.read_text(encoding="utf-8-sig")))


def campaign_evidence(charter_path: Path, root: Path, actions_path: Path | None,
                      *, follow_up_budget: int | None = None) -> Evidence:
    charter = campaign.load_charter(charter_path, root)
    state = campaign._state(root, charter)
    if (state / "run.lock").exists():
        raise ValueError("Wait for the active campaign step before requesting a proposal.")
    if (state / "charter.approval.json").is_file():
        campaign._approval(charter_path, root, charter, verify_current_environment=False)
    digest = sha256_file(charter_path)
    events = campaign._events(root, charter)
    completed = [event for event in events if event.get("type") == "completed"]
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
    context = {"charter_id": charter["charter_id"], "charter_sha256": digest,
               "objective": charter["goal"]["objective"], "inputs": charter["inputs"],
               "initial_policy": charter["policy"]}
    if (gp_path := state / "summary" / "gp-summary.json").is_file():
        gp = json.loads(gp_path.read_text(encoding="utf-8"))
        if gp.get("charter_id") == charter["charter_id"] and gp.get("measurements") == len(rows):
            context["gp_summary"] = {key: gp[key] for key in (
                "final_length_scale", "mean_absolute_error", "root_mean_squared_error",
            ) if key in gp}
    if follow_up_budget is not None:
        if follow_up_budget < 1 or not completed:
            raise ValueError("A follow-up needs a positive planning budget and recorded measurements.")
        context.update(parent_remaining_measurements=remaining, proposed_follow_up_only=True)
        remaining = follow_up_budget
    return _snapshot({
        "schema_version": 1, "source": "campaign", "question": charter["goal"]["question"],
        "remaining_measurements": remaining, "evidence": items, "actions": actions,
        "context": context,
    })


def _digest(snapshot: Evidence) -> str:
    text = json.dumps(snapshot.model_dump(mode="json"), sort_keys=True, allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_citations(citations: list[str], known_ids: set[str], *, required: bool) -> None:
    if not set(citations) <= known_ids:
        raise ValueError("A role cited evidence IDs outside the snapshot.")
    if required and not citations:
        raise ValueError("This claim or decision requires an evidence citation.")


def _check_decision(decision: dict, snapshot: Evidence, known_ids: set[str],
                    *, open_proposals: bool = False) -> None:
    action = decision["action"]
    candidate_id = decision["candidate_id"]
    question = decision["question"]
    outcomes = decision["expected_outcomes"]
    method = decision.get("method_proposal")
    if not decision["rationale"].strip():
        raise ValueError("Decision needs a rationale.")
    _check_citations(decision["evidence_ids"], known_ids, required=bool(known_ids) and action != "ask")
    if action == "propose":
        cost_by_id = {candidate.id: candidate.measurement_cost for candidate in snapshot.actions}
        if method is not None:
            if not open_proposals or candidate_id is not None:
                raise ValueError("An open-ended method requires permission and a null candidate ID.")
            if not method["description"].strip() or method["measurement_cost"] < 0:
                raise ValueError("The proposed method needs a description and a nonnegative measurement cost.")
            cost = method["measurement_cost"]
        else:
            if candidate_id not in cost_by_id:
                raise ValueError("Proposed candidate is not in the snapshot.")
            cost = cost_by_id[candidate_id]
        if cost > snapshot.remaining_measurements:
            raise ValueError("Proposed candidate exceeds the remaining measurement budget.")
        if question is not None or len({item.strip() for item in outcomes if item.strip()}) < 2:
            raise ValueError("A proposal needs at least two distinct expected outcomes and a null question.")
    elif candidate_id is not None or method is not None or outcomes:
        raise ValueError("Only a proposal may select a candidate or supply expected outcomes.")
    elif action == "ask" and (question is None or not question.strip()):
        raise ValueError("An ask needs a specific question.")
    elif action == "stop" and question is not None:
        raise ValueError("A stop must use a null question.")


def propose(read_snapshot: Callable[[], Evidence], output_root: Path, *,
            mode: Literal["campaign", "replay"] = "replay",
            max_iterations: int | None = None, open_proposals: bool = False,
            resume_from: Path | None = None) -> tuple[Path, dict]:
    if max_iterations is not None and max_iterations < 1:
        raise ValueError("--max-iterations must be positive.")
    snapshot = read_snapshot()
    digest = _digest(snapshot)
    payload = snapshot.model_dump(mode="json")
    previous = None
    if resume_from is not None:
        previous = json.loads(resume_from.read_text(encoding="utf-8"))
        if (previous.get("status") != "rejected" or previous.get("iterations")
                or previous.get("snapshot_sha256") != digest or previous.get("evidence_mode") != mode
                or previous.get("open_proposals") != open_proposals or max_iterations is None):
            raise ValueError("Resume requires a rejected early proposal and its original evidence and proposal mode.")
        completed_roles = [(trace.get("role_id"), trace.get("status")) for trace in previous.get("invocations", [])]
        if completed_roles != [("results_analyst", "valid"), ("next_step_proposer", "valid")]:
            raise ValueError("Resume requires saved and validated analyst and proposer outputs.")
        previous["analysis"] = Analysis.model_validate(previous.get("analysis")).model_dump(mode="json")
        previous["decision"] = Decision.model_validate(previous.get("decision")).model_dump(mode="json")
    directory = output_root / uuid4().hex
    directory.mkdir(parents=True, exist_ok=False)
    path = directory / "proposal.json"
    traces: list[dict] = list(previous["invocations"]) if previous else []
    record = {"schema_version": 1, "evidence_mode": mode, "snapshot_sha256": digest, "created_at": campaign._now(),
              "status": "pending", "invocations": traces, "execution_authorized": False,
              "open_proposals": open_proposals}
    if previous:
        record["resumed_from"] = str(resume_from.resolve())
    iterations: list[dict] = []
    if max_iterations is not None:
        record.update(schema_version=2, iterations=iterations, max_iterations=max_iterations)
    campaign._json(directory / "evidence.json", payload)
    save_role_record(path, record)

    def run_role(role: str, role_payload: dict, number: int | None = None) -> dict:
        trace = {"iteration": number} if max_iterations is not None else {}
        traces.append(trace)
        try:
            return invoke_role(role, role_payload, trace)
        finally:
            save_role_record(path, record)

    try:
        known_ids = {item.id for item in snapshot.evidence}
        analysis = previous["analysis"] if previous else run_role("results_analyst", payload)
        record["analysis"] = analysis
        for finding in analysis["findings"]:
            _check_citations(finding["evidence_ids"], known_ids, required=True)
        save_role_record(path, record)
        revision = None
        status = "ready_for_review"
        for number in range(1, (max_iterations or 1) + 1):
            decision = previous["decision"] if previous and number == 1 else run_role("next_step_proposer", {
                "snapshot": payload, "analysis": analysis, "revision": revision, "open_proposals": open_proposals,
            }, number)
            record["decision"] = decision
            _check_decision(decision, snapshot, known_ids, open_proposals=open_proposals)
            if max_iterations is None:
                break
            entry = {"number": number, "decision": decision, "status": "pending"}
            iterations.append(entry)
            if decision["action"] != "propose":
                status = "needs_clarification" if decision["action"] == "ask" else "ready_for_review"
                entry["status"] = status
                break
            method = decision.get("method_proposal")
            if method is None:
                candidate = next(item for item in snapshot.actions if item.id == decision["candidate_id"])
                method = candidate.model_dump(mode="json")
            cost = method["measurement_cost"]
            cited = [item for item in payload["evidence"] if item["id"] in decision["evidence_ids"]]
            evidence_context = json.dumps({"evidence": cited, "analysis": analysis}, ensure_ascii=False)
            brief = {
                "question": method["description"],
                "hypotheses": decision["expected_outcomes"],
                "constraints": [
                    f"Proposed method: {json.dumps(method, ensure_ascii=False)}",
                    f"Use at most {cost} new measurements. Separate approval is required.",
                    "The draft measurement_budget counts new calls only. Report any reused data separately.",
                    *(["This is a retrospective analysis. Its measurement_budget must be zero. Treat simulator oracle "
                       "lookups in the existing library as evaluation only and never as adaptive acquisitions."]
                      if cost == 0 else []),
                    f"Proposer rationale: {decision['rationale']}",
                    f"Cited prior measurements and analysis: {evidence_context}",
                ],
                "open_questions": [],
            }
            same_candidate = revision and revision["previous_decision"]["candidate_id"] == decision["candidate_id"]
            design_revision = ({key: revision[key] for key in ("previous_design", "previous_review")}
                               if same_candidate else None)
            design = run_role("experimental_designer", {
                "brief": brief, "available_methods": [], "revision": design_revision,
            }, number)
            entry["design"] = design
            _validate_design(design, [], cost)
            review = run_role("plan_reviewer", {
                "brief": brief, "design": design,
                "previous_review": revision["previous_review"] if same_candidate else None,
            }, number)
            status = review_status(review)
            entry.update(review=review, status=status)
            save_role_record(path, record)
            if status != "needs_revision":
                break
            revision = {"previous_decision": decision, "previous_design": design, "previous_review": review}
        if _digest(read_snapshot()) != digest:
            raise ValueError("Evidence changed during proposal generation. Request a new proposal.")
        record["status"] = status
    except (OSError, RuntimeError, ValueError) as error:
        if iterations and iterations[-1]["status"] == "pending":
            iterations[-1].update(status="rejected", error=str(error))
        record.update(status="rejected", error=str(error))
    save_role_record(path, record)
    render_proposal_report(path)
    return path, record
