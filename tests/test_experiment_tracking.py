"""Experiment ticket publication with GitHub calls replaced by fixtures."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from research_factory.cli import _publish_after_run, build_parser
from research_factory.experiment_tracking import ExperimentTracking, _publish, _verify_repository, publish_run


class ExperimentTrackingTests(unittest.TestCase):
    def test_publish_creates_labeled_issue_and_retries_update_same_issue(self):
        config = ExperimentTracking("owner/problem", "http://127.0.0.1:5001")
        endpoint = "repos/owner/problem"
        issue = {"number": 17, "html_url": "https://github.com/owner/problem/issues/17",
                 "user": {"login": "researcher"}}
        created = []
        updated = []

        def api(root, path, *, method="GET", data=None, paginate=False):
            if path == "user":
                return {"login": "researcher"}
            if path == f"{endpoint}/issues?state=all&per_page=100":
                return [[issue]] if created else [[]]
            if path == f"{endpoint}/labels?per_page=100":
                return [[]]
            if (method, path) == ("POST", f"{endpoint}/labels"):
                self.assertEqual(data["name"], "experiment")
                return data
            if (method, path) == ("POST", f"{endpoint}/issues"):
                created.append(data)
                issue.update(body=data["body"], labels=[{"name": "experiment"}])
                return issue
            if (method, path) == ("PATCH", f"{endpoint}/issues/17"):
                updated.append(data)
                issue.update(data)
                return issue
            if path == f"{endpoint}/issues/17":
                return issue
            self.fail(f"Unexpected GitHub request {method} {path}")

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            receipt = root / "github-experiment.json"
            with patch("research_factory.experiment_tracking._verify_repository"), patch(
                "research_factory.experiment_tracking._api", side_effect=api
            ):
                self.assertEqual(_publish(root, config, root, "campaign:demo", "[Experiment] demo", "Step 1"),
                                 issue["html_url"])
                self.assertEqual(created[0]["labels"], ["experiment"])
                issue["body"] = "Researcher's note\n\n" + issue["body"]
                # An interrupted first publication can leave an issue without a local receipt.
                receipt.unlink()
                _publish(root, config, root, "campaign:demo", "[Experiment] demo", "Step 2")
                _publish(root, config, root, "campaign:demo", "[Experiment] demo", "Step 2")
            self.assertEqual(len(created), 1)
            self.assertEqual(len(updated), 1)
            self.assertTrue(updated[0]["body"].startswith("Researcher's note"))
            self.assertEqual(json.loads(receipt.read_text(encoding="utf-8"))["number"], 17)

    def test_problem_repo_must_match_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch("research_factory.experiment_tracking._command",
                       side_effect=[str(root), "git@github.com:owner/problem.git"]):
                _verify_repository(root, "owner/problem")
            with patch("research_factory.experiment_tracking._command",
                       side_effect=[str(root), "https://github.com/owner/problem.git"]):
                with self.assertRaisesRegex(ValueError, "must match"):
                    _verify_repository(root, "owner/framework")

    def test_exact_plan_issue_links_its_finished_mlflow_run(self):
        run_id = "a" * 32
        config = ExperimentTracking("owner/problem", "http://127.0.0.1:5001")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            state = root / "runs" / run_id
            state.mkdir(parents=True)
            manifest = {"run_id": run_id, "status": "FINISHED", "plan_id": "plan-123",
                        "experiment_id": "toy", "parameters": {"trials": 10}, "metrics": {"best": 2.0}}
            (state / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            tracked = SimpleNamespace(info=SimpleNamespace(status="FINISHED", experiment_id="7"),
                                      data=SimpleNamespace(tags={"plan_id": "plan-123"}))
            client = SimpleNamespace(get_run=lambda requested_id: tracked if requested_id == run_id else None)
            with patch("research_factory.experiment_tracking._client", return_value=client), patch(
                "research_factory.experiment_tracking._publish", return_value="issue-url"
            ) as create:
                self.assertEqual(publish_run(root, config, run_id), "issue-url")
                key, title, body = create.call_args.args[-3:]
                self.assertEqual((key, title), (f"run:{run_id}", "[Experiment] plan-123"))
                self.assertIn(f"http://127.0.0.1:5001/#/experiments/7/runs/{run_id}", body)
                self.assertIn('"best": 2.0', body)

    def test_publication_failure_preserves_result_and_has_manual_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "research-factory.toml").write_text(
                '[experiment_tracking]\nrepository = "owner/problem"\nmlflow_url = "https://tracking.example.com"\n',
                encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()) as messages:
                def fail():
                    raise RuntimeError("offline")

                self.assertIsNone(_publish_after_run(fail))
            self.assertIn("Retry with experiment publish", messages.getvalue())

            args = build_parser().parse_args(["experiment", "publish", "--run-id", "a" * 32,
                                              "--project-dir", temp])
            with patch("research_factory.cli.publish_run",
                       return_value="https://github.com/owner/problem/issues/17") as publish, \
                 patch("research_factory.cli.run_approved_plan") as run:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(args.handler(args), 0)
                publish.assert_called_once_with(root.resolve(), ExperimentTracking(
                    "owner/problem", "https://tracking.example.com"), "a" * 32)
                run.assert_not_called()
