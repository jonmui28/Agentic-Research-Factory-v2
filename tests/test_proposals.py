"""Proposal workflow regression tests with no live model or measurements."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from research_factory.cli import build_parser
from research_factory.model_roles import load_role
from research_factory.proposals import _digest, propose, read_replay
from research_factory.role_contracts import ROLE_CONTRACTS


FIXTURE = Path(__file__).resolve().parents[1] / "docs/examples/p1-missing-pair-evidence.json"
ANALYSIS = {
    "findings": [{"claim": "One paired seed is missing the DE arm.", "evidence_ids": ["pair-23-incomplete"]}],
    "uncertainties": ["The paired difference for seed 23 is unknown."],
    "competing_explanations": ["Seed sensitivity", "A consistent method effect"],
}
DECISION = {
    "action": "propose", "candidate_id": "complete-pair-23", "question": None,
    "method_proposal": None,
    "rationale": "Complete the pair before interpreting a method effect.",
    "evidence_ids": ["pair-23-incomplete"],
    "expected_outcomes": ["A lower DE objective supports improvement for seed 23.",
                          "A higher DE objective supports seed sensitivity."],
}


class ProposalTests(unittest.TestCase):
    def test_cli_uses_role_settings_and_saves_advisory_proposal(self):
        for role_id in ROLE_CONTRACTS:
            self.assertEqual(load_role(role_id).metadata.id, role_id)
        answers = iter([ANALYSIS, DECISION])
        prompts = []

        def fake_codex(argv, **kwargs):
            prompts.append(kwargs["input"])
            role_id = ("results_analyst", "next_step_proposer")[len(prompts) - 1]
            settings = load_role(role_id).metadata
            self.assertEqual(argv[argv.index("-m") + 1], settings.model)
            self.assertIn(f'model_reasoning_effort="{settings.reasoning_effort}"', argv)
            self.assertEqual(argv[argv.index("--disable") + 1], "shell_tool")
            Path(argv[argv.index("-o") + 1]).write_text(json.dumps(next(answers)), encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, "", "")

        with tempfile.TemporaryDirectory() as temp:
            args = build_parser().parse_args(["campaign", "propose", "--evidence", str(FIXTURE),
                                              "--output-dir", temp])
            with patch("research_factory.model_roles.subprocess.run", side_effect=fake_codex) as cli:
                self.assertEqual(args.handler(args), 0)
                self.assertEqual(cli.call_count, 2)
            record_path, = Path(temp).glob("*/proposal.json")
            record = json.loads(record_path.read_text(encoding="utf-8"))
            self.assertEqual(record["status"], "ready_for_review")
            self.assertFalse(record["execution_authorized"])
            self.assertEqual(record["decision"], DECISION)
            self.assertTrue(all(row["role_sha256"] for row in record["invocations"]))
            self.assertIn(ANALYSIS["findings"][0]["claim"], prompts[1])
            self.assertEqual({p.name for p in record_path.parent.iterdir()},
                             {"proposal.json", "evidence.json", "proposal.md"})
            report = record_path.with_suffix(".md").read_text(encoding="utf-8")
            self.assertIn(ANALYSIS["findings"][0]["claim"], report)
            self.assertIn("## Next-step proposal", report)
            self.assertIn(DECISION["rationale"], report)
            self.assertIn("`pair-23-incomplete`", report)

    def test_stale_unknown_and_out_of_budget_proposals_are_rejected(self):
        snapshot = read_replay(FIXTURE)
        cases = [
            ({"candidate_id": "fabricated"}, snapshot, "not in the snapshot"),
            ({"candidate_id": "higher-budget-pair-24"}, snapshot, "exceeds"),
            ({"evidence_ids": ["fabricated"]}, snapshot, "outside the snapshot"),
            ({}, snapshot.model_copy(update={"remaining_measurements": 0}), "Evidence changed"),
        ]
        for override, second_snapshot, error in cases:
            with self.subTest(error=error), tempfile.TemporaryDirectory() as temp:
                reads = iter([snapshot, second_snapshot])
                with patch("research_factory.proposals.invoke_role",
                           side_effect=[ANALYSIS, {**DECISION, **override}]):
                    path, record = propose(lambda: next(reads), Path(temp))
                self.assertTrue(path.is_file())
                self.assertEqual(record["status"], "rejected")
                self.assertIn(error, record["error"])
                self.assertFalse(record["execution_authorized"])

    def test_ask_and_stop_have_distinct_reviewable_outcomes(self):
        snapshot = read_replay(FIXTURE)
        for action, question in (("ask", "Are the starting designs equivalent?"), ("stop", None)):
            with self.subTest(action=action), tempfile.TemporaryDirectory() as temp:
                decision = {**DECISION, "action": action, "question": question,
                            "candidate_id": None, "expected_outcomes": []}
                with patch("research_factory.proposals.invoke_role", side_effect=[ANALYSIS, decision]):
                    _, record = propose(lambda: snapshot, Path(temp))
                self.assertEqual(record["status"], "ready_for_review")
                self.assertEqual(record["decision"]["action"], action)

    def test_timeout_records_failure_without_calling_proposer(self):
        snapshot = read_replay(FIXTURE)
        with tempfile.TemporaryDirectory() as temp:
            with patch("research_factory.model_roles.subprocess.run",
                       side_effect=subprocess.TimeoutExpired("codex", 300)) as cli:
                path, record = propose(lambda: snapshot, Path(temp))
            self.assertEqual(cli.call_count, 1)
            self.assertEqual(record["status"], "rejected")
            self.assertIn("timed out", record["error"])
            self.assertEqual(record["invocations"][0]["id"], "results_analyst")
            self.assertTrue(path.is_file())
            self.assertIn("timed out", path.with_suffix(".md").read_text(encoding="utf-8"))

    def test_collaborative_follow_up_feeds_revision_to_proposer_and_designer(self):
        snapshot = read_replay(FIXTURE)
        draft = {"methods": ["differential evolution"], "controls": [],
                 "primary_metric": "Best objective", "measurement_budget": 250, "stopping_rule": "250 evaluations"}
        revision = {"verdict": "revise", "findings": [], "requested_changes": ["Fix the seed."],
                    "unresolved_questions": []}
        updated = {**draft, "controls": ["Use seed 23."]}
        ready = {**revision, "verdict": "ready", "requested_changes": []}
        responses = [ANALYSIS, DECISION, draft, revision, DECISION, updated, ready]
        with tempfile.TemporaryDirectory() as temp:
            with patch("research_factory.proposals.invoke_role", side_effect=responses) as invoke:
                path, record = propose(lambda: snapshot, Path(temp), max_iterations=3)
            self.assertEqual(record["status"], "ready_for_review")
            self.assertFalse(record["execution_authorized"])
            self.assertEqual([entry["status"] for entry in record["iterations"]],
                             ["needs_revision", "ready_for_review"])
            self.assertEqual(invoke.call_args_list[4].args[1]["revision"]["previous_review"], revision)
            self.assertEqual(invoke.call_args_list[5].args[1]["revision"]["previous_design"], draft)
            self.assertEqual(invoke.call_count, 7)
            report = path.with_suffix(".md").read_text(encoding="utf-8")
            self.assertIn("## Experimental design", report)
            self.assertIn("Use seed 23.", report)
            self.assertIn("Reviewer verdict `ready`", report)
            self.assertIn("Pass 1 · `needs_revision`", report)
            self.assertIn("A future experiment requires separate approval.", report)

    def test_invalid_model_json_is_saved_without_accepting_decision(self):
        snapshot = read_replay(FIXTURE)

        def fake_codex(argv, **kwargs):
            Path(argv[argv.index("-o") + 1]).write_text('{"findings": []}', encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, "", "")

        with tempfile.TemporaryDirectory() as temp:
            with patch("research_factory.model_roles.subprocess.run", side_effect=fake_codex) as cli:
                _, record = propose(lambda: snapshot, Path(temp))
            self.assertEqual(cli.call_count, 1)
            self.assertEqual(record["status"], "rejected")
            self.assertEqual(record["invocations"][0]["raw_response"], '{"findings": []}')

    def test_open_ended_method_is_advisory_and_requires_permission(self):
        snapshot = read_replay(FIXTURE).model_copy(update={"actions": []})
        method = {"description": "Test a new model configuration on the recorded starting data.",
                  "measurement_cost": 20}
        decision = {**DECISION, "candidate_id": None, "method_proposal": method}
        draft = {"methods": ["new configuration"], "controls": [],
                 "primary_metric": "Best objective", "measurement_budget": 20, "stopping_rule": "20 evaluations"}
        review = {"verdict": "ready", "findings": [], "requested_changes": [], "unresolved_questions": []}
        for permitted in (False, True):
            with tempfile.TemporaryDirectory() as temp, patch(
                "research_factory.proposals.invoke_role", side_effect=[ANALYSIS, decision, draft, review],
            ) as invoke:
                path, record = propose(lambda: snapshot, Path(temp), open_proposals=permitted, max_iterations=3)
                self.assertFalse(record["execution_authorized"])
                if permitted:
                    self.assertEqual(record["status"], "ready_for_review")
                    self.assertEqual(invoke.call_count, 4)
                    self.assertIn(method["description"], path.with_suffix(".md").read_text(encoding="utf-8"))
                else:
                    self.assertEqual(record["status"], "rejected")
                    self.assertEqual(invoke.call_count, 2)

    def test_resume_reviews_saved_zero_acquisition_proposal(self):
        snapshot = read_replay(FIXTURE).model_copy(update={"remaining_measurements": 0, "actions": []})
        decision = {**DECISION, "candidate_id": None, "method_proposal": {
            "description": "Replay the recorded observations.", "measurement_cost": 0,
        }}
        draft = {"methods": ["matched replay"], "controls": [], "primary_metric": "Ranking agreement",
                 "measurement_budget": 0, "stopping_rule": "Review the existing observations once."}
        review = {"verdict": "ready", "findings": [], "requested_changes": [], "unresolved_questions": []}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            prior = root / "rejected.json"
            prior.write_text(json.dumps({
                "status": "rejected", "evidence_mode": "replay", "open_proposals": True,
                "snapshot_sha256": _digest(snapshot), "analysis": ANALYSIS, "decision": decision,
                "invocations": [{"role_id": role, "status": "valid"}
                                for role in ("results_analyst", "next_step_proposer")],
            }), encoding="utf-8")
            with patch("research_factory.proposals.invoke_role", side_effect=[draft, review]) as invoke:
                _, record = propose(lambda: snapshot, root, open_proposals=True, max_iterations=3,
                                    resume_from=prior)
            self.assertEqual([call.args[0] for call in invoke.call_args_list],
                             ["experimental_designer", "plan_reviewer"])
            self.assertEqual(record["status"], "ready_for_review")
            self.assertFalse(record["execution_authorized"])
            self.assertEqual(record["decision"], decision)
            self.assertEqual(record["resumed_from"], str(prior.resolve()))
            with self.assertRaisesRegex(ValueError, "original evidence"):
                changed = snapshot.model_copy(update={"remaining_measurements": 1})
                propose(lambda: changed, root, open_proposals=True, max_iterations=3, resume_from=prior)
