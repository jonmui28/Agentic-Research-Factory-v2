"""Exercise the new planning command without real model calls."""

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from research_factory.cli import build_parser
from research_factory.model_roles import load_role


BRIEF = {"question": "Which method reaches the target in fewer measurements?",
         "hypotheses": ["Grid search may require fewer measurements."],
         "constraints": [], "open_questions": []}
DESIGN = {"methods": ["grid", "random"], "controls": ["Equal measurement budgets and starting bounds."],
          "primary_metric": "Measurements to target", "measurement_budget": 12,
          "stopping_rule": "Stop each arm after reaching the target or spending six measurements."}
REVIEW = {"verdict": "ready", "findings": ["The methods use equal budgets."], "requested_changes": []}


class PlanningTests(unittest.TestCase):
    def test_cli_passes_data_through_all_three_role_contracts(self):
        roles = ["research_intake", "experimental_designer", "plan_reviewer"]
        responses = iter(zip(roles, [BRIEF, DESIGN, REVIEW], strict=True))
        packets = []

        def fake_codex(argv, **kwargs):
            role_id, response = next(responses)
            role = load_role(role_id)
            self.assertEqual(argv[argv.index("-m") + 1], role.metadata.model)
            self.assertIn(f'model_reasoning_effort="{role.metadata.reasoning_effort}"', argv)
            self.assertTrue(kwargs["input"].startswith(role.instructions))
            packets.append(json.loads(kwargs["input"].rsplit("\n\n", 1)[-1]))
            Path(argv[argv.index("-o") + 1]).write_text(json.dumps(response), encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, "", "")

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            request = root / "request.json"
            request.write_text(json.dumps({"question": BRIEF["question"], "context": "Synthetic example",
                                           "constraints": ["No external services."]}), encoding="utf-8")
            args = build_parser().parse_args([
                "campaign", "design", "--request", str(request), "--project-dir", temp,
                "--method", "grid", "--method", "random", "--max-measurements", "12",
            ])
            with patch("research_factory.model_roles.subprocess.run", side_effect=fake_codex):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(args.handler(args), 0)
            record_path, = (root / "plans").glob("_designs/*/design.json")
            record = json.loads(record_path.read_text(encoding="utf-8"))
            self.assertEqual([item["id"] for item in record["invocations"]], roles)
            self.assertEqual(record["status"], "ready_for_review")
            self.assertFalse(record["execution_authorized"])
            self.assertEqual(packets[0]["context"], "Synthetic example")
            self.assertEqual(packets[1]["brief"]["constraints"],
                             ["No external services.", "Use at most 12 measurements."])
            self.assertEqual(packets[1]["available_methods"], ["grid", "random"])
            self.assertEqual(packets[2]["design"], DESIGN)
            self.assertFalse((root / "runs").exists())
            self.assertFalse((root / "mlflow").exists())

    def test_out_of_scope_design_is_saved_without_calling_reviewer(self):
        for change, error in [
            ({"measurement_budget": 13}, "outside the requested limits"),
            ({"methods": ["off-list"]}, "outside the supplied list"),
        ]:
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                args = build_parser().parse_args([
                    "campaign", "design", "--question", BRIEF["question"], "--project-dir", temp,
                    "--method", "grid", "--method", "random", "--max-measurements", "12",
                ])
                with patch("research_factory.planning.invoke_role", side_effect=[BRIEF.copy(), {**DESIGN, **change}]) as roles:
                    with contextlib.redirect_stderr(io.StringIO()):
                        self.assertEqual(args.handler(args), 1)
                self.assertEqual(roles.call_count, 2)
                record_path, = Path(temp).glob("plans/_designs/*/design.json")
                record = json.loads(record_path.read_text(encoding="utf-8"))
                self.assertEqual(record["status"], "rejected")
                self.assertIn(error, record["error"])

    def test_human_review_required_when_reviewer_or_intake_flags_a_gap(self):
        cases = [
            (BRIEF, {**REVIEW, "verdict": "revise"}, "needs_revision"),
            (BRIEF, {**REVIEW, "requested_changes": ["Specify the target."]}, "needs_revision"),
            ({**BRIEF, "open_questions": ["How was the target set?"]}, REVIEW, "needs_clarification"),
        ]
        for brief, review, status in cases:
            with self.subTest(status=status), tempfile.TemporaryDirectory() as temp:
                request = Path(temp) / "request.md"
                request.write_text("# Research question\n\n" + BRIEF["question"], encoding="utf-8")
                args = build_parser().parse_args(["campaign", "design", "--request", str(request), "--project-dir", temp])
                output = io.StringIO()
                with patch("research_factory.planning.invoke_role", side_effect=[brief.copy(), DESIGN, review]):
                    with contextlib.redirect_stdout(output):
                        self.assertEqual(args.handler(args), 2)
                self.assertEqual(json.loads(output.getvalue())["status"], status)
