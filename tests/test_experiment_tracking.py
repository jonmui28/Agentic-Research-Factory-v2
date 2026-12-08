"""Experiment ticket publication with GitHub calls replaced by fixtures."""

import contextlib
import io
import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

from research_factory.cli import _publish_after_run, build_parser
from research_factory.experiment_source import exact_plan_sources
from research_factory.experiment_tracking import (
    ExperimentTracking, _publish, _verify_repository, load_tracking, publish_campaign, publish_run,
)


class ExperimentTrackingTests(unittest.TestCase):
    def setUp(self):
        sync = patch('research_factory.experiment_tracking.sync_report', return_value={
            'verified_remote_commit': 'f' * 40, 'branch': 'main'})
        self.sync = sync.start()
        self.addCleanup(sync.stop)

    def test_issue_outage_leaves_durable_pending_publication(self):
        from research_factory.repository_sync import require_published
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / '.git').mkdir()
            state = root / 'runs/test'
            state.mkdir(parents=True)
            with patch('research_factory.experiment_tracking._verify_repository', return_value=root), patch(
                'research_factory.experiment_tracking._api', side_effect=RuntimeError('offline')
            ):
                with self.assertRaisesRegex(RuntimeError, 'offline'):
                    _publish(root, ExperimentTracking('owner/problem','http://localhost:5002'),
                             state, 'run:test', 'Test', 'Saved result')
            with self.assertRaisesRegex(RuntimeError, 'experiment publish'):
                require_published(root)
            self.sync.assert_not_called()

    def test_failed_run_publishes_its_failure_without_requiring_finished_mlflow(self):
        run_id = 'd' * 32
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            state = root/'runs'/run_id
            state.mkdir(parents=True)
            (state/'manifest.json').write_text(json.dumps({'run_id':run_id,'status':'FAILED',
                'plan_id':'failed-plan','experiment_id':'toy'}))
            with patch('research_factory.experiment_tracking._publish', return_value='issue') as publish:
                self.assertEqual(publish_run(root, ExperimentTracking('owner/problem','http://localhost:5002'),run_id),'issue')
            self.assertEqual(publish.call_args.kwargs['status'],'failed')

    def test_saved_result_is_pending_if_mlflow_validation_is_offline(self):
        from research_factory.repository_sync import require_published
        run_id = 'e' * 32
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'.git').mkdir()
            state = root/'runs'/run_id
            state.mkdir(parents=True)
            (state/'manifest.json').write_text(json.dumps({'run_id':run_id,'status':'FINISHED',
                'plan_id':'finished-plan','experiment_id':'toy'}))
            with patch('research_factory.experiment_tracking._client',side_effect=RuntimeError('MLflow offline')):
                with self.assertRaisesRegex(RuntimeError,'MLflow offline'):
                    publish_run(root,ExperimentTracking('owner/problem','http://localhost:5002'),run_id)
            with self.assertRaisesRegex(RuntimeError,'publication is pending'):
                require_published(root)

    def test_init_problem_provisions_github_unless_local_only(self):
        variants = [([], "public"), (["--visibility", "private"], "private"), (["--local-only"], None)]
        for flags, visibility in variants:
            with self.subTest(flags=flags), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "P42"
                args = build_parser().parse_args(["init-problem", "P42", "--parent-dir", temp, *flags])
                with patch("research_factory.cli.authenticated_owner", return_value="owner") as owner, patch(
                    "research_factory.scaffold._setup_command"
                ) as git, patch("research_factory.scaffold.push_new_repository", return_value="https://github.com/owner/P42") as push:
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(args.handler(args), 0)
                self.assertTrue((root / ".git").exists())
                charter = json.loads((root / "campaigns/charter.json").read_text(encoding="utf-8"))
                if visibility is None:
                    owner.assert_not_called()
                    push.assert_not_called()
                    self.assertIsNone(load_tracking(root))
                    self.assertFalse(charter["authority"]["github_writes"])
                else:
                    owner.assert_called_once()
                    self.assertEqual(load_tracking(root), ExperimentTracking("owner/P42", "http://127.0.0.1:5002"))
                    self.assertTrue(charter["authority"]["github_writes"])
                    self.assertEqual([call.args[1][1] for call in git.call_args_list], ["add", "commit"])
                    push.assert_called_once_with(root.resolve(), "owner/P42", visibility)

    def test_nested_problem_publishes_using_sidecar_and_enclosing_origin(self):
        with tempfile.TemporaryDirectory() as temp:
            parent = Path(temp)
            root = parent / "benchmarks" / "variant"
            root.mkdir(parents=True)
            project = '[project]\nexperiment_id = "p4"\n'
            (root / "research-factory.toml").write_text(project, encoding="utf-8")
            (root / "experiment-tracking.toml").write_text(
                '[experiment_tracking]\nrepository = "owner/problem"\nmlflow_url = "http://127.0.0.1:5002"\n',
                encoding="utf-8",
            )
            self.assertEqual(load_tracking(root), ExperimentTracking("owner/problem", "http://127.0.0.1:5002"))
            self.assertEqual((root / "research-factory.toml").read_text(encoding="utf-8"), project)
            with patch("research_factory.experiment_tracking._command",
                       side_effect=[str(parent), "https://github.com/owner/problem.git"]):
                _verify_repository(root, "owner/problem")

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
            with patch("research_factory.experiment_tracking._verify_repository", return_value=root), patch(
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
            self.assertEqual(json.loads(receipt.read_text(encoding="utf-8"))["experiment_number"], 1)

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
                        "experiment_id": "toy", "parameters": {"trials": 10}, "metrics": {"best": 2.0},
                        "started_at": "2026-11-30T16:50:23-05:00", "completed_at": "2026-11-30T16:51:06-05:00"}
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
                self.assertIn("Started `2026-11-30T21:50:23Z`", body)
                self.assertIn("Completed `2026-11-30T21:51:06Z`", body)

    def test_campaign_archive_uses_issue_number_and_first_start_on_retry_and_excludes_data(self):
        config = ExperimentTracking("owner/problem", "http://127.0.0.1:5001")
        first_id, second_id = "a" * 32, "b" * 32
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            root = repo / "benchmarks" / "variant"
            state = root / "runs" / "_campaigns" / "demo"
            state.mkdir(parents=True)
            charter_path = root / "charter.json"
            charter_path.write_text("{}", encoding="utf-8")
            charter_sha = sha256(charter_path.read_bytes()).hexdigest()
            (root / "research-factory.toml").write_text(
                '[measurement]\ncommand=["{python}", "measurement.py", "{request}", "{response}"]\n',
                encoding="utf-8")
            worker, score, helper = b"pass\r\n", b"# scorer\n", b"# helper\n"
            (root / "measurement.py").write_bytes(worker)
            (root / "score.py").write_bytes(score)
            (root / "runs" / "helper.py").write_bytes(helper)
            (root / "data.json").write_text('[42]', encoding="utf-8")
            files = {"config": (root / "research-factory.toml").read_bytes(),
                     "measurement": worker, "execution:score": score, "source:runs/helper.py": helper,
                     "source:data.json": b"[42]"}
            (state / "charter.approval.json").write_text(json.dumps({
                "charter_sha256": charter_sha,
                "fingerprints": {key: sha256(data).hexdigest() for key, data in files.items()},
            }), encoding="utf-8")
            charter = {"charter_id": "demo", "experiment_id": "test-problem", "execution": {"score": "score.py"},
                       "goal": {"objective": {"name": "y", "direction": "maximize"}},
                       "policy": {"type": "fixed_schedule"}, "budget": {"max_total_measurements": 2}}
            events = [
                {"type": "started", "at": "2026-11-30T16:50:23.125-05:00"},
                {"type": "completed", "at": "2026-11-30T21:51:06Z", "step": 1,
                 "mlflow_run_id": first_id, "result_sha256": "first"},
            ]
            status = {"status": "ready_for_execution", "completed_steps": 1, "total_measurements": 1,
                      "best_objective": 1}
            issue = {"number": 14, "html_url": "https://github.com/owner/problem/issues/14",
                     "labels": [{"name": "experiment"}]}
            uploads = []

            def api(root, path, *, method="GET", data=None, paginate=False):
                if path.startswith("repos/owner/problem/issues?"):
                    return [[]]
                if path.startswith("repos/owner/problem/labels?"):
                    return [[{"name": "experiment"}]]
                if (method, path) == ("POST", "repos/owner/problem/issues"):
                    issue.update(data, labels=[{"name": "experiment"}])
                elif (method, path) == ("PATCH", "repos/owner/problem/issues/14"):
                    issue.update(data)
                else:
                    self.assertEqual(path, "repos/owner/problem/issues/14")
                return issue

            def get_run(run_id):
                return SimpleNamespace(info=SimpleNamespace(status="FINISHED", experiment_id="5"),
                                       data=SimpleNamespace(tags={"charter_id": "demo", "charter_sha256": charter_sha,
                                                                  "result_sha256": "first" if run_id == first_id else "second"}))

            client = SimpleNamespace(
                get_run=get_run,
                log_artifact=lambda run_id, path, artifact_path: uploads.append((run_id, Path(path), artifact_path)),
                list_artifacts=lambda run_id, path: [
                    SimpleNamespace(path=f"{folder}/{file.name}") for rid, file, folder in uploads if rid == run_id
                ],
            )
            module = "research_factory.experiment_tracking"
            with patch(f"{module}.campaign.load_charter", return_value=charter), patch(
                f"{module}.campaign._events", side_effect=lambda *_: events.copy()
            ), patch(f"{module}.campaign.campaign_status", return_value=status), patch(
                f"{module}._verify_repository", return_value=repo
            ), patch(f"{module}._client", return_value=client), patch(f"{module}._api", side_effect=api):
                self.assertEqual(publish_campaign(charter_path, root, config), issue["html_url"])
                issue["body"] += "\nResearcher's note"
                self.assertIn("Latest completed step `2026-11-30T21:51:06Z`", issue["body"])
                events.extend([{"type": "started", "at": "2026-12-01T17:00:00Z"},
                               {"type": "completed", "at": "2026-12-01T17:00:21Z", "step": 2,
                                "mlflow_run_id": second_id, "result_sha256": "second"}])
                status.update(status="complete", completed_steps=2, total_measurements=2)
                (root / "measurement.py").write_bytes(b"# edited after the experiment\n")
                publish_campaign(charter_path, root, config, historical=True)
            archive = repo / "experiments" / "0014-20261130T215023Z-demo-code.zip"
            self.assertEqual(uploads, [(first_id, archive, "experiment_source")])
            self.assertEqual(list((repo / "experiments").glob("*.zip")), [archive])
            with ZipFile(archive) as saved:
                metadata = json.loads(saved.read("source-manifest.json"))
                self.assertEqual(metadata["issue_number"], 14)
                self.assertEqual(set(metadata["files"]), {"measurement.py", "score.py", "runs/helper.py"})
                self.assertEqual(saved.read("source/measurement.py"), worker)
            self.assertEqual(issue["title"], "[Experiment 1] demo")
            self.assertTrue(issue["body"].endswith("Researcher's note"))
            self.assertIn("Started `2026-11-30T21:50:23Z`", issue["body"])
            self.assertIn("Completed `2026-12-01T17:00:21Z`", issue["body"])
            self.assertIn(archive.name, issue["body"])
            self.assertIn(f"/runs/{first_id}) under `experiment_source/`", issue["body"])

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

    def test_exact_plan_archives_only_matching_plugin_code_inside_problem(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plugin_dir = root / "src" / "problem"
            plugin_dir.mkdir(parents=True)
            worker = plugin_dir / "worker.py"
            source = b"print('approved code')\n"
            worker.write_bytes(source)
            recorded = json.dumps({"code_fingerprints": {
                "project": sha256(b"worker.py\0" + source + b"\0").hexdigest(),
            }}).encode()
            (root / "plan.json").write_bytes(recorded)
            manifest = {"experiment_id": "toy", "plan_sha256": sha256(recorded).hexdigest()}
            module = "research_factory.experiment_source"
            with patch(f"{module}.get_problem", return_value=object()), patch(
                f"{module}.getfile", return_value=str(worker)
            ):
                self.assertEqual(exact_plan_sources(root, root, manifest), {"src/problem/worker.py": source})
                worker.write_bytes(b"print('different code')\n")
                self.assertIsNone(exact_plan_sources(root, root, manifest))
