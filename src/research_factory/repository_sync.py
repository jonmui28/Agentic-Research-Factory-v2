"""Publish only numbered reports/indexes and explicitly declared files.

No directory, report-link or artifact-manifest discovery adds files to a push.
The destination is the configured branch or the current branch's origin upstream.
"""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha1, sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import unquote, urlsplit


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def _root(path: Path) -> Path | None:
    for candidate in (path.resolve(), *path.resolve().parents):
        if (candidate / '.git').exists():
            return candidate
    return None


def _receipt(root: Path, key: str) -> Path:
    return root / 'runs/_publication' / (sha256(key.encode()).hexdigest() + '.json')


def mark_pending(root: Path, key: str, repository: str, *, issue_pending: bool = False) -> dict:
    path = _receipt(root, key)
    record = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    if record and (record.get('key') != key or record.get('repository') != repository):
        raise ValueError('Publication receipt belongs to another experiment or repository.')
    record.update(key=key, repository=repository, status='pending', issue_pending=issue_pending)
    record.pop('error', None)
    _write(path, record)
    return record


def require_published(root: Path) -> None:
    """Do not silently start another experiment after a publication outage."""
    repository = _root(root)
    if repository is None:
        return
    for path in sorted((repository / 'runs/_publication').glob('*.json')):
        record = json.loads(path.read_text(encoding='utf-8'))
        if record.get('status') != 'published':
            command = 'experiment publish' if record.get('issue_pending') else 'experiment sync'
            raise RuntimeError(f"GitHub publication is pending for {record.get('key', path.stem)}. "
                               f'Retry with {command} before another experiment; no measurements need repeating.')


def queue_publication(root: Path, key: str, repository: str) -> None:
    """Queue a saved result before MLflow/source validation or issue API access."""
    if git_root := _root(root):
        mark_pending(git_root, key, repository, issue_pending=True)


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ['git', *args], cwd=root, capture_output=True, encoding='utf-8', errors='replace',
        env={**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'Never'},
        timeout=300 if args and args[0] == 'push' else 90,
    )
    if result.returncode:
        detail = result.stderr.strip().splitlines()
        raise RuntimeError(f'Git {args[0]} failed: {detail[-1] if detail else result.returncode}')
    return result.stdout.rstrip('\r\n')


def _verify_origin(root: Path, repository: str) -> None:
    origin = _git(root, 'remote', 'get-url', 'origin')
    match = re.fullmatch(r'(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)/?', origin)
    if not match or match[1].removesuffix('.git').casefold() != repository.casefold():
        raise ValueError('Publication destination must match this problem GitHub origin.')


@contextmanager
def _locked(root: Path):
    path = root / 'runs/_publication/repository.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.touch(exist_ok=False)
    except FileExistsError as error:
        raise RuntimeError('Another repository publication is active or left a lock.') from error
    try:
        yield
    finally:
        path.unlink()


def _file(root: Path, value: str | Path) -> Path:
    path = Path(value)
    path = path if path.is_absolute() else root / path
    resolved = path.resolve()
    if (not resolved.is_relative_to(root) or resolved != path.absolute()
            or '.git' in resolved.relative_to(root).parts or resolved.is_relative_to(root / 'runs')):
        raise ValueError(f'Publication requires declared non-symlink files inside the repository, outside runs/: {value}')
    if not resolved.is_file():
        raise ValueError(f'Missing declared publication file: {value}')
    if resolved.stat().st_size >= 95 * 1024**2:
        raise ValueError(f'Split declared publication files into parts smaller than 95 MiB: {value}')
    if resolved.name.casefold() in {'.env', 'credentials', 'credentials.json', 'credentials.toml', 'id_rsa', 'id_ed25519'}:
        raise ValueError(f'Private configuration cannot be published: {value}')
    if resolved.suffix.casefold() in {'.md', '.json', '.csv', '.txt', '.py', '.toml', '.yaml', '.yml'}:
        if re.search(rb'-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{25,}|\bgithub_pat_[A-Za-z0-9_]{25,}|\bsk-(?:proj-|svcacct-)[A-Za-z0-9_-]{25,}', resolved.read_bytes()):
            raise ValueError(f'Possible credential in declared publication file: {value}')
    return resolved


def _check_links(root: Path, files: list[Path], remote: str) -> None:
    available = set(_git(root, 'ls-tree', '-r', '--name-only', '-z', remote).split('\0'))
    changed = set(_git(root, 'diff', '--name-only', '-z', remote).split('\0'))
    selected = {path.relative_to(root).as_posix() for path in files}
    for path in files:
        if path.suffix.casefold() != '.md':
            continue
        for match in re.finditer(r'!?\[[^\]\n]*\]\((<[^>]+>|[^\s()]+)\)', path.read_text(encoding='utf-8-sig')):
            target = match[1].strip('<>')
            parts = urlsplit(target)
            if target.startswith('#') or parts.scheme or parts.netloc or not parts.path:
                continue
            linked = (path.parent / unquote(parts.path)).resolve()
            if not linked.is_relative_to(root):
                raise ValueError('A publication link escapes the problem repository.')
            relative = linked.relative_to(root).as_posix()
            if linked.is_dir():
                prefix = relative.rstrip('/') + '/' if relative != '.' else ''
                if any(name.startswith(prefix) for name in available | selected):
                    continue
            if relative not in selected and (relative not in available or relative in changed):
                raise ValueError(f'Declare the new/changed report dependency explicitly with --include: {relative}')


def sync_report(root: Path, repository: str, key: str, *, branch: str | None = None,
                include: tuple[Path, ...] = ()) -> dict:
    """Commit/push the exact publication allowlist, preserving unrelated work."""
    root = root.resolve()
    if _root(root) != root:
        raise ValueError('Synchronize from the problem Git repository root.')
    previous = _receipt(root, key)
    if previous.exists() and json.loads(previous.read_text(encoding='utf-8')).get('issue_pending'):
        raise RuntimeError('Retry experiment publish first: its GitHub issue update is still pending.')
    record = mark_pending(root, key, repository)
    path = _receipt(root, key)
    try:
        with _locked(root):
            _verify_origin(root, repository)
            branch = branch or record.get('branch')
            if branch is None:
                upstream = _git(root, 'rev-parse', '--symbolic-full-name', '@{upstream}')
                if not upstream.startswith('refs/remotes/origin/'):
                    raise ValueError('Configure experiment_tracking.branch or an origin upstream before automatic publication.')
                branch = upstream.removeprefix('refs/remotes/origin/')
            _git(root, 'check-ref-format', 'refs/heads/' + branch)
            if record.get('branch') and record['branch'] != branch:
                raise ValueError('The recorded publication branch changed; reconcile its receipt before retrying.')
            record['branch'] = branch
            index = json.loads((root / 'experiments/index.json').read_text(encoding='utf-8'))
            row, = [item for item in index['experiments'] if item['key'] == key]
            if include:
                record['include'] = [str(item) for item in include]
            else:
                include = tuple(Path(item) for item in record.get('include', []))
            generated = [root / 'experiments' / row['report'], root / 'experiments/index.json', root / 'experiments/INDEX.md']
            files = sorted({_file(root, name) for name in [*generated, *include]})
            latest = root / 'experiments/LATEST.md'
            if latest.exists() and _git(root, 'status', '--porcelain', '--untracked-files=all', '--', 'experiments/LATEST.md'):
                expected = record.get('files', {}).get('experiments/LATEST.md', {}).get('sha256')
                if sha256(latest.read_bytes()).hexdigest() != expected:
                    raise RuntimeError('The managed latest-publication pointer has local edits; preserve them before retrying.')
            latest.write_text(f"# Latest experiment publication\n\n"
                              f"[Experiment {row['number']}: {row.get('title', key)}]({row['report']})\n\n"
                              f"Recorded status: `{row.get('status', 'recorded')}`.\n\n"
                              'See the numbered report for conclusions, uncertainty and evidence.\n', encoding='utf-8')
            files.append(latest)
            paths = sorted({item.relative_to(root).as_posix() for item in files})
            record.update(paths=paths, experiment_number=row['number'])
            record['files'] = {item.relative_to(root).as_posix(): {
                'bytes': item.stat().st_size, 'sha256': sha256(item.read_bytes()).hexdigest()} for item in files}
            _write(path, record)
            ref = 'refs/heads/' + branch
            remote_info = _git(root, 'ls-remote', 'origin', ref).split()
            if not remote_info:
                raise RuntimeError('The configured publication branch must already exist on origin.')
            remote = remote_info[0]
            _git(root, 'fetch', '--no-tags', 'origin', ref)
            if _git(root, 'rev-parse', 'FETCH_HEAD') != remote:
                raise RuntimeError('Remote branch changed during publication; retry without rerunning science.')
            head = _git(root, 'rev-parse', 'HEAD')
            ahead = _git(root, 'rev-list', f'{remote}..{head}').splitlines()
            if head != remote and (not ahead or not set(ahead) <= set(record.get('commits', []))
                                   or _git(root, 'merge-base', remote, head) != remote):
                raise RuntimeError('Local HEAD and GitHub differ beyond recorded publication commits. '
                                   'Reconcile the checkout before retrying; no automatic merge or force-push is performed.')
            _check_links(root, files, remote)
            staged = set(_git(root, 'diff', '--cached', '--name-only', '-z').split('\0')) & set(paths)
            if staged and _git(root, 'diff', '--name-only', '-z', '--', *sorted(staged)):
                raise RuntimeError('A publication file is partially staged. Preserve or finish that staging before retrying.')
            with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.paths', delete=False) as stream:
                pathspec = Path(stream.name)
                stream.write(b''.join((':(literal)' + item).encode('utf-8') + b'\0' for item in paths))
            try:
                _git(root, 'add', f'--pathspec-from-file={pathspec}', '--pathspec-file-nul')
                changes = set(_git(root, 'diff', '--cached', '--name-only', '-z').split('\0')) & set(paths)
                if changes:
                    _git(root, 'commit', '--only', f'--pathspec-from-file={pathspec}', '--pathspec-file-nul',
                         '-m', f"Publish experiment {row['number']}: {row.get('title', key)}")
                    head = _git(root, 'rev-parse', 'HEAD')
                    changed = set(_git(root, 'diff-tree', '--no-commit-id', '--name-only', '-r', '-z', head).split('\0')) - {''}
                    if not changed <= set(paths):
                        raise RuntimeError('The publication commit contains unexpected paths; it was not pushed.')
                    record.setdefault('commits', []).append(head)
                    _write(path, record)
            finally:
                pathspec.unlink()
            record['commit'] = head
            blobs = {}
            for entry in _git(root, 'ls-tree', '-r', '-z', head).split('\0'):
                if not entry:
                    continue
                metadata, name = entry.split('\t', 1)
                blobs[name] = metadata.split()[2]
            for item in files:
                name = item.relative_to(root).as_posix()
                data = item.read_bytes()
                if sha256(data).hexdigest() != record['files'][name]['sha256']:
                    raise RuntimeError('A publication file changed while committing; inspect it before retrying.')
                record['files'][name]['git_blob'] = blobs[name]
                if item.suffix.casefold() in {'.zip', '.npz', '.png', '.jpg', '.pdf'}:
                    expected = sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
                    if blobs[name] != expected:
                        raise RuntimeError('Git filters changed a declared binary artifact; preserve its bytes before retrying.')
            _write(path, record)
            _git(root, 'push', 'origin', f'{head}:{ref}')
            if _git(root, 'ls-remote', 'origin', ref).split()[0] != head:
                raise RuntimeError('GitHub does not report the exact publication commit.')
            record.update(status='published', verified_remote_commit=head,
                          verification='Configured origin branch equals the local publication commit.')
            record.pop('error', None)
            _write(path, record)
            return record
    except Exception as error:
        record.update(status='pending', error=str(error))
        _write(path, record)
        raise
