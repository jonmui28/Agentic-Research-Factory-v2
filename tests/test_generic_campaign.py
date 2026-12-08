"""Contract and approval checks for schema 2 campaigns."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from research_factory import __version__, tracking
from research_factory.approval import sha256_file
from research_factory.cli import build_parser
from research_factory.experiment_report import render_experiment_report
from research_factory.generic_campaign import load_charter, run_campaign
from research_factory.proposals import read_replay
import research_factory.generic_campaign as generic_campaign


class GenericCampaignTests(unittest.TestCase):
    def _project(self, root: Path) -> Path:
        project = root / "problem"
        (project / "campaigns").mkdir(parents=True)
        (project / "research-factory.toml").write_text(
            f'[project]\nexperiment_id = "test-problem"\nframework_version = "{__version__}"\n'
            '[measurement]\ncommand = ["{python}", "measurement.py", "{request}", "{response}"]\n'
            'timeout_seconds = 20\n', encoding="utf-8")
        (project / "measurement.py").write_text(
            'import json, sys\nfrom pathlib import Path\n'
            'request = json.loads(Path(sys.argv[1]).read_text())\n'
            'x = request["inputs"]["x2"]\n'
            'Path(sys.argv[2]).write_text(json.dumps({"measurement_id": request["measurement_id"], '
            '"observations": {"x1": 2*x, "y": -(x-0.7)**2}}))\n', encoding="utf-8")
        (project / "initial.csv").write_text("x2,x1,y\n0,0,-0.49\n0.5,1,-0.04\n", encoding="utf-8")
        charter = {"schema_version": 2, "charter_id": "test-campaign", "experiment_id": "test-problem",
                   "framework_version": __version__, "goal": {"question": "Where is y maximized?",
                   "objective": {"name": "y", "direction": "maximize"}},
                   "inputs": {"x2": [0, 1]}, "observations": ["x1", "y"],
                   "initial_dataset": "initial.csv",
                   "budget": {"max_total_measurements": 4, "max_new_measurements": 2},
                   "policy": {"type": "gp_expected_improvement", "seed": 3},
                   "authority": {"execution": "local", "network_access": False,
                                 "remote_execution": False, "source_changes": False, "github_writes": False}}
        path = project / "campaigns" / "charter.json"
        path.write_text(json.dumps(charter), encoding="utf-8")
        return path

    def test_approval_required_and_bounds_validated(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._project(Path(temp))
            self.assertEqual(load_charter(path, path.parents[1])["inputs"], {"x2": [0, 1]})
            with self.assertRaisesRegex(ValueError, "not approved"):
                run_campaign(path, path.parents[1], 1)
            self.assertFalse((path.parents[1] / "mlflow").exists())

    def test_live_proposal_uses_initial_data_without_creating_execution_state(self):
        with tempfile.TemporaryDirectory() as temp:
            charter = self._project(Path(temp))
            project = charter.parents[1]
            analysis = {"findings": [], "uncertainties": ["Only initial observations."],
                        "competing_explanations": []}
            decision = {"action": "ask", "candidate_id": None, "question": "Which comparison is in scope?",
                        "rationale": "No candidate catalog was supplied.", "evidence_ids": [],
                        "expected_outcomes": []}
            args = build_parser().parse_args(
                ["campaign", "propose", "--charter", str(charter), "--project-dir", str(project)]
            )
            with patch("research_factory.proposals.invoke_role", side_effect=[analysis, decision]):
                self.assertEqual(args.handler(args), 0)
            state = project / "runs" / "_campaigns" / "test-campaign"
            record_path, = state.glob("proposals/*/proposal.json")
            packet = read_replay(record_path.with_name("evidence.json"))
            self.assertEqual(packet.remaining_measurements, 2)
            self.assertEqual([row.id for row in packet.evidence], ["initial:1", "initial:2"])
            self.assertEqual({p.name for p in state.iterdir()}, {"proposals"})
            self.assertFalse((project / "mlflow").exists())

    def test_approved_generic_measurement_logs_mlflow(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._project(Path(temp))
            project = path.parents[1]
            charter = json.loads(path.read_text(encoding="utf-8"))
            charter["authority"]["github_writes"] = True
            path.write_text(json.dumps(charter), encoding="utf-8")
            with (project / "research-factory.toml").open("a", encoding="utf-8") as config:
                config.write('\n[experiment_tracking]\nrepository = "test-owner/test-problem"\n'
                             'mlflow_url = "http://127.0.0.1:5000"\n')
            state = project / "runs" / "_campaigns" / "test-campaign"
            state.mkdir(parents=True)
            (state / "charter.approval.json").write_text(json.dumps({
                "charter_id": "test-campaign", "charter_sha256": sha256_file(path),
                "fingerprints": {"config": sha256_file(project / "research-factory.toml"),
                                 "measurement": sha256_file(project / "measurement.py"),
                                 "framework_runner": sha256_file(Path(generic_campaign.__file__)),
                                 "framework_tracking": sha256_file(Path(tracking.__file__)),
                                 "initial_dataset": sha256_file(project / "initial.csv")},
                "approved_at": "2026-11-29T00:00:00+00:00", "approved_by_local_account": "test"
            }), encoding="utf-8")
            child = """
import json
import sys
from pathlib import Path
from unittest.mock import patch
from research_factory.cli import build_parser

path = Path(sys.argv[1])
args = build_parser().parse_args(["campaign", "run", "--charter", str(path),
                                  "--project-dir", str(path.parents[1]), "--max-steps", "2"])

def fake_issue(root, config, state, key, title, summary, *, source, status):
    (state / "published-summary.md").write_text(summary, encoding="utf-8")
    assert config.repository == "test-owner/test-problem"
    assert key == "campaign:test-campaign"
    assert source.started is not None
    assert source.files["measurement.py"] == (root / "measurement.py").read_bytes()
    return "https://github.com/test-owner/test-problem/issues/1"

with patch("research_factory.experiment_tracking._publish", side_effect=fake_issue) as publisher:
    assert args.handler(args) == 0
    assert publisher.call_count == 1
"""
            result = subprocess.run([sys.executable, "-c", child, str(path)], capture_output=True,
                                    text=True, timeout=120, cwd=project,
                                    env={**os.environ, "MLFLOW_DISABLE_AGENT_HINT": "1",
                                         "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")})
            self.assertEqual(result.returncode, 0, result.stderr)
            status = json.loads(result.stdout)
            self.assertEqual(status["completed_steps"], 2)
            self.assertEqual(status["total_measurements"], 4)
            self.assertEqual(status["status"], "complete")
            self.assertEqual(status["github_issue"], "https://github.com/test-owner/test-problem/issues/1")
            report = Path(status["experiment_report"])
            self.assertEqual(report, state / "test-campaign.md")
            self.assertIn("## Experiment design", report.read_text(encoding="utf-8"))
            self.assertTrue((project / "mlflow" / "tracking.db").is_file())
            self.assertTrue((state / "steps" / "0002" / "result.json").is_file())
            last = json.loads((state / "steps" / "0002" / "result.json").read_text(encoding="utf-8"))
            gp = last["gp_diagnostics"]
            self.assertEqual(gp["length_scale_mode"], "fixed_shared")
            self.assertAlmostEqual(gp["prediction_error"], last["observations"]["y"] - gp["predicted_mean"])
            events = [json.loads(line) for line in (state / "events.jsonl").read_text(encoding="utf-8").splitlines()]
            summary = (state / "published-summary.md").read_text(encoding="utf-8")
            for event in (e for e in events if e["type"] == "completed"):
                self.assertRegex(summary, rf"http://127\.0\.0\.1:5000/#/experiments/\d+/runs/{event['mlflow_run_id']}")

    def test_experiments_get_separate_reports_and_keep_their_protocol(self):
        with tempfile.TemporaryDirectory() as temp:
            charter_path = self._project(Path(temp))
            root = charter_path.parents[1]
            charter = json.loads(charter_path.read_text(encoding="utf-8"))
            row = {"inputs": {"x2": 0.5}, "observations": {"x1": 1, "y": 4}}
            status = {"status": "complete", "completed_steps": 1, "total_measurements": 1}
            reports = []
            for name in ("first-experiment", "second-experiment"):
                charter["charter_id"] = name
                charter["goal"]["hypothesis"] = f"Hypothesis for {name}"
                path = charter_path.with_name(f"{name}.json")
                path.write_text(json.dumps(charter), encoding="utf-8")
                (root / "protocol.md").write_text(f"Protocol for {name}", encoding="utf-8")
                state = generic_campaign._state(root, charter)
                generic_campaign._append(root, charter, {"type": "started", "step": 1})
                generic_campaign._append(root, charter, {"type": "completed", "step": 1,
                                                        "mlflow_run_id": "run", "result_sha256": "hash"})
                with patch("research_factory.experiment_report.campaign._history", return_value=[row]):
                    report = render_experiment_report(path, root, status)
                self.assertEqual(report, state / f"{name}.md")
                reports.append((path, report, name))
            path, report, name = reports[0]
            with patch("research_factory.experiment_report.campaign._history", return_value=[row]):
                render_experiment_report(path, root, status)
            for _, report, name in reports:
                text = report.read_text(encoding="utf-8")
                self.assertIn(f"Hypothesis for {name}", text)
                self.assertIn(f"Protocol for {name}", text)
            path, old_report, name = reports[0]
            receipt = old_report.with_name("github-experiment.json")
            receipt.write_text(json.dumps({"key": f"campaign:{name}", "number": 40,
                                           "url": "https://github.com/example/problem/issues/40"}), encoding="utf-8")
            with patch("research_factory.experiment_report.campaign._history", return_value=[row]):
                report = render_experiment_report(path, root, status)
            self.assertEqual(report, old_report.with_name(f"0040-{name}.md"))
            self.assertIn("GitHub experiment issue #40", report.read_text(encoding="utf-8"))
            self.assertIn(f"({report.name})", old_report.read_text(encoding="utf-8"))

    def test_approved_measurement_source_is_immutable(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._project(Path(temp))
            project = path.parents[1]
            state = project / "runs" / "_campaigns" / "test-campaign"
            state.mkdir(parents=True)
            (state / "charter.approval.json").write_text(json.dumps({
                "charter_id": "test-campaign", "charter_sha256": sha256_file(path),
                "fingerprints": {"config": sha256_file(project / "research-factory.toml"),
                                 "measurement": sha256_file(project / "measurement.py"),
                                 "framework_runner": sha256_file(Path(generic_campaign.__file__)),
                                 "framework_tracking": sha256_file(Path(tracking.__file__)),
                                 "initial_dataset": sha256_file(project / "initial.csv")}}), encoding="utf-8")
            with (project / "measurement.py").open("a", encoding="utf-8") as file:
                file.write("\n# changed after approval\n")
            with self.assertRaisesRegex(ValueError, "changed"):
                run_campaign(path, project, 1)
            self.assertFalse((project / "mlflow").exists())

    def test_unavailable_shared_store_does_not_start_measurement_or_fall_back(self):
        with tempfile.TemporaryDirectory() as temp:
            path = self._project(Path(temp))
            project = path.parents[1]
            with (project / "research-factory.toml").open("a", encoding="utf-8") as config:
                config.write('\n[mlflow]\ntracking_uri = "http://127.0.0.1:5002"\nexperiment_name = "Test"\n')
            charter = load_charter(path, project)
            state = generic_campaign._state(project, charter)
            state.mkdir(parents=True)
            (state / "charter.approval.json").write_text(json.dumps({
                "charter_id": charter["charter_id"], "charter_sha256": sha256_file(path),
                "fingerprints": generic_campaign._fingerprints(project, charter),
            }), encoding="utf-8")
            with patch("research_factory.tracking.urlopen", side_effect=ConnectionRefusedError):
                with self.assertRaisesRegex(RuntimeError, "Shared MLflow is unavailable"):
                    run_campaign(path, project, 1)
            self.assertFalse((project / "mlflow").exists())
            self.assertFalse((state / "events.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
