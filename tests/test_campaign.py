"""Decision and authorization checks for the local pilot campaign runner."""

from __future__ import annotations

import unittest
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from research_factory.approval import sha256_file
from research_factory.campaign import _next_action, run_campaign
from research_factory.plugins import code_fingerprints


class CampaignDecisionTests(unittest.TestCase):
    def test_p0_shared_start_branches(self) -> None:
        charter = {"design": {"type": "branched_refinement", "trials_per_step": 250,
                              "blocks": [{"initial_seed": 101, "refine_seed": 102, "global_seed": 103},
                                         {"initial_seed": 104, "refine_seed": 105, "global_seed": 106},
                                         {"initial_seed": 107, "refine_seed": 108, "global_seed": 109}]}}
        completed: dict[str, dict] = {}
        expected = [
            "block-1-initial", "block-1-refine", "block-1-global",
            "block-2-initial", "block-2-refine", "block-2-global",
            "block-3-initial", "block-3-refine", "block-3-global",
        ]
        for step_id in expected:
            action = _next_action(charter, completed)
            self.assertEqual(action["step_id"], step_id)
            self.assertEqual(action["trials"], 250)
            completed[step_id] = {"best_objective": 0.5}
        self.assertIsNone(_next_action(charter, completed))


class _FakeP1Plugin:
    experiment_id = "ackley-optimization"
    max_evaluations = 2000
    scope_note = "Synthetic test plugin"

    def review_methods(self, intake, trials):
        return {"status": "eligible", "checks": {"supported_method": True}, "findings": []}

    def design_protocol(self, intake, review, trials, seed, suggestion):
        return {"experiment_id": self.experiment_id, "algorithm": suggestion["algorithm"] if suggestion else "uniform_random",
                "search_bounds": {"x": [-5.0, 5.0], "y": [-5.0, 5.0]}, "trials": trials,
                "seed": seed, "method": "test method",
                "resource_limits": {"max_evaluations": 2000, "network_access": False}}

    def protocol_checks(self, intake, review, protocol, suggestion):
        return {"valid": True}

    def run(self, protocol, output_dir):
        (output_dir / "results.csv").write_text("evaluation,objective\n1,2.0\n")
        return {"best_objective": 2.0, "evaluations": float(protocol["trials"])}

    def analyze_results(self, metrics, plan):
        return "Synthetic campaign runner integration test.\n"


class CampaignExecutionGateTests(unittest.TestCase):
    def _project(self, root: Path) -> Path:
        project = root / "P1"
        (project / "campaigns").mkdir(parents=True)
        (project / "requests").mkdir()
        (project / "research-factory.toml").write_text('[project]\nexperiment_id = "ackley-optimization"\n')
        (project / "requests" / "request.md").write_text(
            "Experiment: ackley-optimization\n\n## Hypothesis\nTest search.\n\n"
            "## Proposed method\nUniform random search and differential evolution.\n"
        )
        charter = {
            "schema_version": 1, "framework_version": "0.4.0",
            "charter_id": "p1-test-pilot", "experiment_id": "ackley-optimization",
            "request_path": "requests/request.md",
            "goal": {"question": "Which method wins?", "primary_metric": "best_objective",
                     "interpretation_limit": "Pilot only."},
            "authority": {"execution": "local", "network_access": False,
                          "remote_execution": False, "source_changes": False,
                          "github_writes": False,
                          "methods": ["uniform_random", "differential_evolution"],
                          "bounds": {"x": [-5.0, 5.0], "y": [-5.0, 5.0]}},
            "limits": {"max_runs": 8, "max_total_evaluations": 2500,
                       "max_evaluations_per_run": 500},
            "design": {"type": "paired_methods", "seeds": [21, 22, 23],
                       "trials_per_method": 250, "diagnostic_seed": 24,
                       "diagnostic_trials": 500, "clear_pilot_gap": 0.5},
        }
        path = project / "campaigns" / "charter.json"
        path.write_text(json.dumps(charter))
        return path

    def test_unapproved_charter_cannot_call_runner(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            charter = self._project(Path(temp))
            with patch("research_factory.campaign.get_problem", return_value=_FakeP1Plugin()), \
                 patch("research_factory.campaign.run_approved_plan") as runner:
                with self.assertRaisesRegex(ValueError, "not approved"):
                    run_campaign(charter, charter.parents[1], 1)
                runner.assert_not_called()

    def test_approved_charter_prepares_direct_de_plan(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            charter = self._project(Path(temp))
            project = charter.parents[1]
            state = project / "runs" / "_campaigns" / "p1-test-pilot"
            state.mkdir(parents=True)
            fingerprint = {"framework": "test", "project": "test"}
            (state / "charter.approval.json").write_text(json.dumps({
                "charter_id": "p1-test-pilot", "charter_sha256": sha256_file(charter),
                "request_sha256": sha256_file(project / "requests" / "request.md"),
                "code_fingerprints": fingerprint, "approved_at": "2026-11-29T00:00:00+00:00",
                "approved_by_local_account": "test",
            }))
            run_id = "a" * 32
            (state / "events.jsonl").write_text(
                json.dumps({"type": "started", "step_id": "pair-1-uniform_random"}) + "\n"
                + json.dumps({"type": "completed", "step_id": "pair-1-uniform_random",
                              "run_id": "b" * 32, "trials": 250,
                              "best_objective": 3.0}) + "\n"
            )

            def fake_runner(plan_path, plan, project_root, authorization):
                self.assertEqual(plan["protocol"]["algorithm"], "differential_evolution")
                self.assertEqual(plan["protocol"]["seed"], 21)
                self.assertEqual(authorization["authorization_type"], "campaign")
                run_dir = project / "runs" / run_id
                run_dir.mkdir()
                (run_dir / "manifest.json").write_text(json.dumps({"metrics": {"best_objective": 2.0}}))
                return run_dir

            with patch("research_factory.campaign.get_problem", return_value=_FakeP1Plugin()), \
                 patch("research_factory.agents.get_problem", return_value=_FakeP1Plugin()), \
                 patch("research_factory.campaign.code_fingerprints", return_value=fingerprint), \
                 patch("research_factory.campaign._reconcile"), \
                 patch("research_factory.campaign.campaign_status", return_value={"done": True}), \
                 patch("research_factory.campaign.run_approved_plan", side_effect=fake_runner):
                self.assertEqual(run_campaign(charter, project, 1), {"done": True})
            events = (state / "events.jsonl").read_text()
            self.assertIn('"step_id": "pair-1-differential_evolution"', events)

    def test_temp_project_run_reconciles_with_local_mlflow(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            charter = self._project(Path(temp))
            project = charter.parents[1]
            plugin = _FakeP1Plugin()
            state = project / "runs" / "_campaigns" / "p1-test-pilot"
            state.mkdir(parents=True)
            (state / "charter.approval.json").write_text(json.dumps({
                "charter_id": "p1-test-pilot", "charter_sha256": sha256_file(charter),
                "request_sha256": sha256_file(project / "requests" / "request.md"),
                "code_fingerprints": code_fingerprints(plugin),
                "approved_at": "2026-11-29T00:00:00+00:00", "approved_by_local_account": "test",
            }))
            child_code = """
import json, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
from test_campaign import _FakeP1Plugin
from research_factory.campaign import run_campaign
plugin = _FakeP1Plugin()
charter = Path(sys.argv[2])
with patch('research_factory.campaign.get_problem', return_value=plugin), \\
     patch('research_factory.agents.get_problem', return_value=plugin), \\
     patch('research_factory.runner.get_problem', return_value=plugin):
    print(json.dumps(run_campaign(charter, charter.parents[1], 1)))
"""
            process = subprocess.run(
                [sys.executable, "-c", child_code, str(Path(__file__).parent), str(charter)],
                capture_output=True, text=True, timeout=90,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "MLFLOW_DISABLE_AGENT_HINT": "1"},
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            result = json.loads(process.stdout.strip().splitlines()[-1])
            self.assertEqual(result["completed_steps"], 1)
            self.assertEqual(result["evaluations_used"], 250)
            self.assertTrue((project / "mlflow" / "tracking.db").is_file())

    def test_p1_clear_signal_stops_before_diagnostic(self) -> None:
        charter = {"design": {"type": "paired_methods", "seeds": [21, 22, 23],
                              "trials_per_method": 250, "diagnostic_seed": 24,
                              "diagnostic_trials": 500, "clear_pilot_gap": 0.5}}
        completed = {}
        for index in range(1, 4):
            completed[f"pair-{index}-uniform_random"] = {"best_objective": 2.0}
            completed[f"pair-{index}-differential_evolution"] = {"best_objective": 1.0}
        self.assertIsNone(_next_action(charter, completed))

    def test_p1_conflicting_signal_triggers_matched_budget_diagnostic(self) -> None:
        charter = {"design": {"type": "paired_methods", "seeds": [21, 22, 23],
                              "trials_per_method": 250, "diagnostic_seed": 24,
                              "diagnostic_trials": 500, "clear_pilot_gap": 0.5}}
        completed = {}
        for index, (uniform, evolution) in enumerate(((2.0, 1.0), (1.0, 2.0), (2.0, 1.5)), 1):
            completed[f"pair-{index}-uniform_random"] = {"best_objective": uniform}
            completed[f"pair-{index}-differential_evolution"] = {"best_objective": evolution}
        action = _next_action(charter, completed)
        self.assertEqual(action["step_id"], "diagnostic-uniform_random")
        self.assertEqual(action["trials"], 500)
        completed[action["step_id"]] = {"best_objective": 0.8}
        self.assertEqual(_next_action(charter, completed)["step_id"], "diagnostic-differential_evolution")
        completed["diagnostic-differential_evolution"] = {"best_objective": 0.7}
        self.assertIsNone(_next_action(charter, completed))


if __name__ == "__main__":
    unittest.main()
