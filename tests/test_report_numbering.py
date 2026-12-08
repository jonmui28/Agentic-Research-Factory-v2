"""Repository-wide report identities and publication retry behavior."""

from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from research_factory.cli import build_parser
from research_factory.experiment_tracking import ExperimentTracking, _publish
from research_factory.report_numbering import recorded_number, reserve_number, write_report


class ReportNumberingTests(unittest.TestCase):
    def setUp(self):
        sync = patch('research_factory.experiment_tracking.sync_report', return_value={
            'verified_remote_commit': 'f' * 40, 'branch': 'main'})
        sync.start()
        self.addCleanup(sync.stop)

    def test_report_cli_syncs_configured_project_unless_explicitly_local(self):
        for local in [False, True]:
            with self.subTest(local=local), TemporaryDirectory() as temp:
                root = Path(temp)
                (root / 'old.md').write_text('# Preserved result\n\nNo gain established.\n')
                (root / 'research-factory.toml').write_text('[experiment_tracking]\nrepository="owner/problem"\nmlflow_url="http://localhost:5002"\nbranch="main"\n')
                command = ['experiment','report','--project-dir',temp,'--key','study:test',
                           '--title','Test','--source','old.md','--include','old.md']
                args = build_parser().parse_args(command + (['--local-only'] if local else []))
                with patch('research_factory.cli._project_root', return_value=root), patch(
                    'research_factory.cli.sync_report', return_value={'verified_remote_commit':'f'*40}
                ) as publish, redirect_stdout(io.StringIO()):
                    self.assertEqual(args.handler(args), 0)
                self.assertEqual(publish.call_count, 0 if local else 1)

    def test_one_sequence_across_run_types_and_retries(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(reserve_number(root, 'campaign:alpha', number=16)['number'], 16)
            self.assertEqual(reserve_number(root, 'record:beta')['number'], 17)
            self.assertEqual(reserve_number(root, 'run:gamma')['number'], 18)
            self.assertEqual(reserve_number(root, 'campaign:alpha')['number'], 16)
            with self.assertRaisesRegex(ValueError, 'different number'):
                reserve_number(root, 'campaign:alpha', number=99)
            with self.assertRaisesRegex(ValueError, 'different experiment key'):
                reserve_number(root, 'study:delta', number=16)

    def test_two_problem_repositories_have_independent_sequences(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for problem in ['first', 'second']:
                self.assertEqual(reserve_number(root / problem, 'study:test')['number'], 1)

    def test_rebase_figures_and_preserve_original_bytes(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'studies/study/FINDINGS.md'
            source.parent.mkdir(parents=True)
            original = '# Findings\n\n![Figure](<figures/a b.png>)\n\n[Details](DETAILS.md#results)\n'
            source.write_text(original, encoding='utf-8')
            report = write_report(root, 'study:location', 'Location', original, number=56,
                                  source_report=source, status='inconclusive')
            self.assertEqual(report.name, '0056-location.md')
            text = report.read_text(encoding='utf-8')
            self.assertTrue(text.startswith('# Experiment 56: Location\n'))
            self.assertIn('../studies/study/figures/a%20b.png', text)
            self.assertIn('../studies/study/DETAILS.md#results', text)
            self.assertIn(sha256(source.read_bytes()).hexdigest(), text)
            self.assertEqual(source.read_text(encoding='utf-8'), original)
            self.assertIn('[Location](0056-location.md)', (root / 'experiments/INDEX.md').read_text())
            write_report(root, 'study:location', 'Location', original, number=56, source_report=source, status='inconclusive')
            self.assertEqual(report.read_text(encoding='utf-8'), text)

    def test_corrupt_index_cannot_silently_reuse_number(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            reserve_number(root, 'study:first')
            path = root / 'experiments/index.json'
            index = json.loads(path.read_text())
            index['experiments'].append({'number': 1, 'key': 'study:second', 'report': '0001-second.md'})
            path.write_text(json.dumps(index))
            with self.assertRaisesRegex(ValueError, 'Duplicate'):
                reserve_number(root, 'study:third')

    def test_legacy_program_number_recovered_in_nested_candidate(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            state = root / 'benchmarks/variant/runs/_campaigns/test'
            state.mkdir(parents=True)
            (state / 'program-authorization.json').write_text(json.dumps({'program_id': 'test-program'}))
            program = root / 'runs/_programs/test-program/state.json'
            program.parent.mkdir(parents=True)
            program.write_text(json.dumps({'runs': [{'charter_id': 'test', 'number': 42}]}))
            self.assertEqual(recorded_number(root, state, 'campaign:test'), 42)

    def test_all_issue_publications_use_experiment_number_not_issue_number(self):
        for key in ['campaign:test', 'run:test', 'record:test']:
            with self.subTest(key=key), TemporaryDirectory() as temp:
                root = Path(temp)
                state = root / 'runs/test'
                state.mkdir(parents=True)
                (state / 'experiment-number.json').write_text(json.dumps({'key': key, 'experiment_number': 12}))
                issue = {'number': 71, 'html_url': 'https://github.com/owner/problem/issues/71',
                         'labels': [{'name': 'experiment'}]}
                posts = []

                def api(_, path, *, method='GET', data=None, **kwargs):
                    if '/issues?' in path:
                        return [[]]
                    if '/labels?' in path:
                        return [[{'name': 'experiment'}]]
                    if method == 'POST':
                        posts.append(data)
                        issue.update(data, labels=[{'name': 'experiment'}])
                    elif method == 'PATCH':
                        issue.update(data)
                    return issue

                with patch('research_factory.experiment_tracking._verify_repository', return_value=root), patch(
                    'research_factory.experiment_tracking._api', side_effect=api
                ):
                    for _ in range(2):
                        _publish(root, ExperimentTracking('owner/problem', 'http://localhost:5002'),
                                 state, key, '[Experiment] Test', 'Recorded result.')
                self.assertEqual(len(posts), 1)
                self.assertEqual(issue['title'], '[Experiment 12] Test')
                self.assertIn('# Experiment 12: Test', issue['body'])
                receipt = json.loads((state / 'github-experiment.json').read_text())
                self.assertEqual((receipt['experiment_number'], receipt['number']), (12, 71))
                report = root / receipt['report']
                self.assertTrue(report.name.startswith('0012-'))
                self.assertIn('separate identifier', report.read_text())

    def test_report_cli_backfills_without_execution_or_github(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'old.md'
            source.write_text('# Old report\n\nA preserved negative result.\n')
            args = build_parser().parse_args(['experiment', 'report', '--project-dir', str(root),
                '--key', 'study:old', '--title', 'Old result', '--source', 'old.md', '--number', '61',
                '--status', 'preflight_stopped'])
            with patch('research_factory.cli._project_root', return_value=root), patch(
                'research_factory.cli.run_approved_plan'
            ) as run, patch('research_factory.experiment_tracking._api') as api, redirect_stdout(io.StringIO()):
                self.assertEqual(args.handler(args), 0)
            run.assert_not_called()
            api.assert_not_called()
            self.assertTrue((root / 'experiments/0061-old.md').is_file())


if __name__ == '__main__':
    unittest.main()
