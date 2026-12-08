"""Real local Git transport exercises publication isolation and outage recovery."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from research_factory import repository_sync as sync
from research_factory.experiment_tracking import _tracking_config
from research_factory.report_numbering import write_report


class RepositorySyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'problem'
        self.remote = self.base / 'origin.git'
        self.root.mkdir()
        self.git('init', '-b', 'main')
        self.git('config', 'user.name', 'Factory test')
        self.git('config', 'user.email', 'factory@example.invalid')
        self.git('config', 'core.autocrlf', 'false')
        (self.root / '.gitignore').write_text('runs/\n')
        (self.root / 'notes.txt').write_text('original user note\n')
        self.git('add', '.')
        self.git('commit', '-m', 'Initial repository')
        subprocess.run(['git', 'init', '--bare', '-b', 'main', str(self.remote)], check=True, capture_output=True)
        self.git('remote', 'add', 'origin', str(self.remote))
        self.git('push', '-u', 'origin', 'main')
        self.initial = self.git('rev-parse', 'HEAD').strip()
        origin = patch('research_factory.repository_sync._verify_origin')
        origin.start()
        self.addCleanup(origin.stop)

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root, text=True, stderr=subprocess.PIPE)

    def remote_git(self, *args):
        return subprocess.check_output(['git', '--git-dir', str(self.remote), *args], text=True)

    def report(self, body='A complete negative result.'):
        return write_report(self.root, 'study:test', 'Test result', body, status='complete')

    def test_pushes_report_and_explicit_binary_preserving_unrelated_staged_work(self):
        figure = self.root / 'figure[1].png'
        figure.write_bytes(b'\x89PNG\r\n\x00evidence')
        self.report('![Figure](../figure%5B1%5D.png)')
        (self.root / 'notes.txt').write_text('user staged note\n')
        self.git('add', 'notes.txt')
        staged = self.git('show', ':notes.txt')
        (self.root / 'unrelated.txt').write_text('never publish this\n')
        receipt = sync.sync_report(self.root, 'owner/problem', 'study:test', include=(figure,))
        self.assertEqual(receipt['status'], 'published')
        self.assertEqual(self.remote_git('rev-parse', 'main').strip(), receipt['verified_remote_commit'])
        self.assertEqual(self.remote_git('show', 'main:notes.txt'), 'original user note\n')
        self.assertEqual(self.git('show', ':notes.txt'), staged)
        self.assertIn('notes.txt', self.git('diff', '--cached', '--name-only'))
        names = self.remote_git('ls-tree', '-r', '--name-only', 'main').splitlines()
        self.assertIn('figure[1].png', names)
        self.assertNotIn('unrelated.txt', names)
        actual = subprocess.check_output(['git', '--git-dir', str(self.remote), 'show', 'main:figure[1].png'])
        self.assertEqual(actual, figure.read_bytes())
        sync.require_published(self.root)

    def test_offline_push_retries_same_commit_without_rerunning_or_losing_allowlist(self):
        data = self.root / 'result.json'
        data.write_text('{"outcome": "negative"}\n')
        self.report('[Result](../result.json)')
        original = sync._git
        def offline(root, *args):
            if args[0] == 'push':
                raise RuntimeError('network unavailable')
            return original(root, *args)
        with patch('research_factory.repository_sync._git', side_effect=offline):
            with self.assertRaisesRegex(RuntimeError, 'network unavailable'):
                sync.sync_report(self.root, 'owner/problem', 'study:test', include=(data,))
        commit = self.git('rev-parse', 'HEAD').strip()
        self.assertNotEqual(commit, self.initial)
        self.assertEqual(self.remote_git('rev-parse', 'main').strip(), self.initial)
        with self.assertRaisesRegex(RuntimeError, 'pending'):
            sync.require_published(self.root)
        recovered = sync.sync_report(self.root, 'owner/problem', 'study:test')
        self.assertEqual(recovered['verified_remote_commit'], commit)
        again = sync.sync_report(self.root, 'owner/problem', 'study:test')
        self.assertEqual(again['verified_remote_commit'], commit)
        sync.require_published(self.root)

    def test_new_dependencies_require_explicit_declaration_and_are_not_discovered(self):
        data = self.root / 'private-data.json'
        data.write_text('{"private": true}')
        self.report('[Data](../private-data.json)')
        with self.assertRaisesRegex(ValueError, '--include'):
            sync.sync_report(self.root, 'owner/problem', 'study:test')
        self.assertEqual(self.git('rev-parse', 'HEAD').strip(), self.initial)
        self.assertEqual(self.remote_git('rev-parse', 'main').strip(), self.initial)

    def test_artifact_manifests_do_not_expand_the_publication_payload(self):
        self.report()
        artifacts = self.root / 'artifacts'
        artifacts.mkdir()
        data = artifacts / 'unreviewed.zip'
        data.write_bytes(b'not automatically public')
        (artifacts / 'manifest.json').write_text(json.dumps({'archives': [{
            'path': 'artifacts/unreviewed.zip', 'bytes': data.stat().st_size,
            'sha256': sha256(data.read_bytes()).hexdigest()}]}))
        sync.sync_report(self.root, 'owner/problem', 'study:test')
        names = self.remote_git('ls-tree', '-r', '--name-only', 'main')
        self.assertNotIn('artifacts/', names)

    def test_existing_directory_link_does_not_upload_its_new_local_contents(self):
        folder = self.root/'reports'
        folder.mkdir()
        (folder/'old.md').write_text('Already published\n')
        self.git('add','reports/old.md')
        self.git('commit','-m','Existing report folder')
        self.git('push')
        (folder/'private-new.txt').write_text('Not declared for publication\n')
        self.report('[Report directory](../reports/)')
        sync.sync_report(self.root,'owner/problem','study:test')
        names = self.remote_git('ls-tree','-r','--name-only','main')
        self.assertNotIn('private-new.txt',names)

    def test_unrelated_unpublished_commit_is_not_pushed(self):
        (self.root / 'notes.txt').write_text('not authorized by publication\n')
        self.git('add', 'notes.txt')
        self.git('commit', '-m', 'Unrelated user commit')
        self.report()
        with self.assertRaisesRegex(RuntimeError, 'beyond recorded'):
            sync.sync_report(self.root, 'owner/problem', 'study:test')
        self.assertEqual(self.remote_git('rev-parse', 'main').strip(), self.initial)

    def test_partially_staged_report_is_preserved(self):
        report = self.report('User staged version.')
        self.git('add', str(report))
        before = self.git('show', ':' + report.relative_to(self.root).as_posix())
        report.write_text(report.read_text() + '\nUser unstaged addition.\n')
        with self.assertRaisesRegex(RuntimeError, 'partially staged'):
            sync.sync_report(self.root, 'owner/problem', 'study:test')
        self.assertEqual(self.git('show', ':' + report.relative_to(self.root).as_posix()), before)
        self.assertIn('User unstaged addition', report.read_text())

    def test_pending_issue_cannot_be_bypassed_by_file_sync(self):
        self.report()
        sync.mark_pending(self.root, 'study:test', 'owner/problem', issue_pending=True)
        with self.assertRaisesRegex(RuntimeError, 'issue update'):
            sync.sync_report(self.root, 'owner/problem', 'study:test')
        with self.assertRaisesRegex(RuntimeError, 'experiment publish'):
            sync.require_published(self.root / 'nested')

    def test_pending_publication_blocks_all_execution_entrypoints(self):
        from research_factory.generic_campaign import run_campaign
        from research_factory.runner import run_approved_plan
        from research_factory.ssh_campaign import run as ssh_run
        sync.mark_pending(self.root, 'study:test', 'owner/problem')
        for call in [lambda: run_campaign(self.root/'missing.json', self.root, 1),
                     lambda: run_approved_plan(self.root/'missing.json', {}, self.root),
                     lambda: ssh_run(self.root/'missing.json', self.root, {})]:
            with self.assertRaisesRegex(RuntimeError, 'publication is pending'):
                call()

    def test_cli_script_extension_is_blocked_before_its_handler(self):
        import contextlib
        import io
        from research_factory.cli import main
        sync.mark_pending(self.root, 'study:test', 'owner/problem')
        with patch('research_factory.cli.build_parser') as parser, patch(
            'research_factory.cli._project_root', return_value=self.root
        ), patch('builtins.print'):
            handler = unittest.mock.Mock()
            parser.return_value.parse_args.return_value = SimpleNamespace(
                experiment_command='run', project_dir=self.root, handler=handler)
            with self.assertRaises(SystemExit) as stopped:
                main()
            self.assertEqual(stopped.exception.code, 1)
            handler.assert_not_called()

    def test_exact_paths_and_branch_configuration(self):
        config = _tracking_config({'repository':'owner/problem', 'mlflow_url':'http://localhost:5002',
                                   'branch':'main', 'publish_paths':['figure.png','artifacts/results-part-01.zip']})
        self.assertEqual(config.publish_paths, ('figure.png','artifacts/results-part-01.zip'))
        for invalid in ['../secret', 'artifacts/*.zip']:
            with self.assertRaises(ValueError):
                _tracking_config({'repository':'owner/problem', 'mlflow_url':'http://localhost:5002',
                                  'publish_paths':[invalid]})


if __name__ == '__main__':
    unittest.main()
