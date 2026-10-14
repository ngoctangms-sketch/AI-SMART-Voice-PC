"""Trusted, stdlib-only deployment engine. Never imports candidate application code."""
import argparse
import ast
from datetime import datetime, timezone
import hashlib
from importlib import metadata
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import uuid

APPLICATION_FILES = (
    'smart_voice_tv.py', 'smart_tv_info.py', 'smart_tv_audio.py',
    'smart_tv_apps.py', 'smart_tv_web.py', 'smart_tv_controls.py',
    'smart_tv_voice.py', 'smart_tv_control_host.ps1', 'smart_tv_control_native.cs',
)
PRIVATE_FILES = ('smart_voice_tv_config.json', 'smart_tv_gold_history.json', 'meomeo_memory.json')
ORIGIN = 'https://github.com/ngoctangms-sketch/AI-SMART-TV.git'


class UpdateError(Exception):
    """A public error code, without secrets, paths or raw subprocess output."""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def local_path(path):
    path = Path(os.path.abspath(path))
    for item in (path, *path.parents):
        if item.exists():
            if item.is_symlink() or (hasattr(item, 'is_junction') and item.is_junction()):
                raise UpdateError('LinkedPath')
            if getattr(item.stat(), 'st_file_attributes', 0) & (0x1000 | 0x40000 | 0x400000):
                raise UpdateError('CloudNotLocal')
    if path.is_file() and path.stat().st_nlink != 1:
        raise UpdateError('MultipleHardLinks')
    return path


def json_read(path):
    return json.loads(local_path(path).read_text(encoding='utf-8-sig'))


def json_new(path, value):
    with local_path(path).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=True, indent=2)


def run_git(repo, *args):
    env = os.environ.copy()
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='Never')
    for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR',
                'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_CONFIG_PARAMETERS'):
        if env.get(key):
            raise UpdateError('GitEnvironmentOverride')
    result = subprocess.run(['git', '--no-replace-objects', '-c', 'core.fsmonitor=false',
                             '-c', 'core.hooksPath=/dev/null', *args], cwd=repo,
                            capture_output=True, env=env, timeout=40)
    if result.returncode:
        raise UpdateError('GitCommandFailed')
    return result.stdout


def verify_repository(repo, commit, live_remote=False):
    repo = local_path(repo)
    if repo.name != 'AI-SMART-TV-GitHub' or not re.fullmatch('[0-9a-f]{40}', commit):
        raise UpdateError('WrongRepositoryOrCommit')
    if Path(run_git(repo, 'rev-parse', '--show-toplevel').decode('utf-8').strip()).resolve() != repo.resolve():
        raise UpdateError('WrongRepository')
    if run_git(repo, 'symbolic-ref', '--short', 'HEAD').strip() != b'main':
        raise UpdateError('WrongBranch')
    if run_git(repo, 'status', '--porcelain=v1', '--untracked-files=all').strip():
        raise UpdateError('DirtyWorkingTree')
    for args in [('config', '--get-all', 'remote.origin.url'), ('remote', 'get-url', '--all', 'origin')]:
        if run_git(repo, *args).decode('utf-8').strip() != ORIGIN:
            raise UpdateError('WrongOrigin')
    if run_git(repo, 'rev-parse', 'refs/remotes/origin/main^{commit}').decode().strip() != commit:
        raise UpdateError('CommitIsNotApprovedMainTip')
    if live_remote:
        refs = run_git(repo, 'ls-remote', 'origin', 'refs/heads/main').decode().splitlines()
        if len(refs) != 1 or refs[0].split() != [commit, 'refs/heads/main']:
            raise UpdateError('RemoteMainChanged')


def fingerprints(target, names):
    return {name: digest(local_path(target / name).read_bytes()) if (target / name).exists() else None
            for name in names}


def check_private(target):
    config = json_read(target / 'smart_voice_tv_config.json')
    if not isinstance(config, dict):
        raise UpdateError('InvalidPrivateConfig')
    location = config.get('weather_location')
    if location is not None:
        if not isinstance(location, dict) or not isinstance(location.get('name'), str) or not location['name'].strip():
            raise UpdateError('InvalidWeatherConfig')
        for key, limit in [('latitude', 90), ('longitude', 180)]:
            value = location.get(key)
            if type(value) not in (int, float) or not -limit <= value <= limit:
                raise UpdateError('InvalidWeatherConfig')
    return fingerprints(target, PRIVATE_FILES)


def validate_candidate(candidate):
    trees = {}
    for name in APPLICATION_FILES:
        path = local_path(candidate / name)
        if not path.is_file():
            raise UpdateError('MissingApplicationFile')
        if name.endswith('.py'):
            trees[path.stem] = ast.parse(path.read_text(encoding='utf-8-sig'), filename=name)
    exports = {}
    for name, tree in trees.items():
        symbols = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef))}
        for node in tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Name):
                        symbols.add(target.id)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                symbols.update(alias.asname or alias.name.split('.')[0] for alias in node.names)
        exports[name] = symbols
    for tree in trees.values():
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith('smart_'):
                if node.module not in exports or any(a.name not in exports[node.module] for a in node.names):
                    raise UpdateError('MissingLocalDependency')
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith('smart_') and alias.name not in exports:
                        raise UpdateError('MissingLocalDependency')
    requirements = local_path(candidate / 'requirements.txt').read_text(encoding='utf-8-sig')
    for line in requirements.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        match = re.fullmatch(r'([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+-]+)', line)
        if not match:
            raise UpdateError('UnsupportedDependencySpecification')
        try:
            installed = metadata.version(match[1])
        except metadata.PackageNotFoundError:
            raise UpdateError('DependencyNotInstalled') from None
        if installed != match[2]:
            raise UpdateError('DependencyVersionMismatch')


def export_candidate(repo, commit, candidate):
    selected = (*APPLICATION_FILES, 'requirements.txt')
    archive = run_git(repo, 'archive', '--format=tar', commit, '--', *selected)
    seen = set()
    with tarfile.open(fileobj=io.BytesIO(archive), mode='r:') as tar:
        for member in tar:
            if member.name not in selected or not member.isfile() or member.size > 10_000_000 or member.name in seen:
                raise UpdateError('UnsafeArchiveEntry')
            seen.add(member.name)
            stream = tar.extractfile(member)
            with (candidate / member.name).open('xb') as output:
                output.write(stream.read())
    if seen != set(selected):
        raise UpdateError('MissingCandidateFile')


def prepare(repo, target, commit):
    repo, target = local_path(repo), local_path(target)
    if target == repo or target.is_relative_to(repo):
        raise UpdateError('ApplicationTargetMustBeSeparate')
    if not (target / 'smart_voice_tv.py').is_file():
        raise UpdateError('ApplicationTargetMissing')
    verify_repository(repo, commit, live_remote=True)
    private = check_private(target)
    state = local_path(repo / '.update-state')
    state.mkdir(exist_ok=True)
    transaction = state / ('deployment-' + uuid.uuid4().hex)
    transaction.mkdir()
    candidate, backup = transaction / 'candidate', transaction / 'backup'
    candidate.mkdir(); backup.mkdir()
    export_candidate(repo, commit, candidate)
    validate_candidate(candidate)
    original = fingerprints(target, APPLICATION_FILES)
    receipt = state / 'installed.json'
    if receipt.exists():
        previous = json_read(receipt)
        if previous.get('target') == str(target) and previous.get('files') != original:
            raise UpdateError('ApplicationChangedSinceLastDeployment')
    for name, value in original.items():
        if value is not None:
            data = local_path(target / name).read_bytes()
            if digest(data) != value:
                raise UpdateError('ApplicationChanging')
            with (backup / name).open('xb') as output:
                output.write(data)
    plan = {'schema': 1, 'commit': commit, 'target': str(target), 'original': original,
            'candidate': fingerprints(candidate, APPLICATION_FILES), 'private': private,
            'requirements_sha256': digest((candidate / 'requirements.txt').read_bytes()),
            'created_utc': datetime.now(timezone.utc).isoformat()}
    json_new(transaction / 'plan.json', plan)
    if private != check_private(target) or original != fingerprints(target, APPLICATION_FILES):
        raise UpdateError('ApplicationChanging')
    return transaction, plan


def load_plan(repo, transaction):
    repo, transaction = local_path(repo), local_path(transaction)
    if transaction.parent != repo / '.update-state' or not re.fullmatch('deployment-[0-9a-f]{32}', transaction.name):
        raise UpdateError('InvalidTransactionPath')
    plan = json_read(transaction / 'plan.json')
    if plan.get('schema') != 1 or set(plan.get('original', {})) != set(APPLICATION_FILES) or set(plan.get('candidate', {})) != set(APPLICATION_FILES):
        raise UpdateError('InvalidManifest')
    target = local_path(plan['target'])
    if target == repo or target.is_relative_to(repo):
        raise UpdateError('InvalidTarget')
    for name, expected in plan['original'].items():
        if expected is not None and digest(local_path(transaction / 'backup' / name).read_bytes()) != expected:
            raise UpdateError('BackupIntegrityFailure')
    return transaction, plan, target


def replace_source(path, data):
    local_path(path)
    temporary = path.with_name('.' + path.name + '.g5-' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()  # Only the unique file just created in this directory.


def restore(repo, transaction):
    transaction, plan, target = load_plan(repo, transaction)
    current = fingerprints(target, APPLICATION_FILES)
    for name, value in current.items():
        if value not in (plan['original'][name], plan['candidate'][name]):
            raise UpdateError('SourceChangedCannotSafelyRestore')
    for name, value in plan['original'].items():
        if current[name] == value:
            continue
        if value is None:
            local_path(target / name).unlink()
        else:
            replace_source(target / name, (transaction / 'backup' / name).read_bytes())
    if fingerprints(target, APPLICATION_FILES) != plan['original']:
        raise UpdateError('RestoreVerificationFailed')
    receipt = local_path(repo / '.update-state' / 'installed.json')
    if receipt.exists() and json_read(receipt).get('transaction') == transaction.name:
        receipt.unlink()  # Own receipt, never application data or immutable backup.
    return plan


def apply(repo, transaction):
    transaction, plan, target = load_plan(repo, transaction)
    verify_repository(repo, plan['commit'], live_remote=True)
    candidate = transaction / 'candidate'
    validate_candidate(candidate)
    if fingerprints(candidate, APPLICATION_FILES) != plan['candidate']:
        raise UpdateError('CandidateChanged')
    if digest((candidate / 'requirements.txt').read_bytes()) != plan['requirements_sha256']:
        raise UpdateError('CandidateChanged')
    if check_private(target) != plan['private'] or fingerprints(target, APPLICATION_FILES) != plan['original']:
        raise UpdateError('ApplicationChangedAfterConfirmation')
    try:
        for name in APPLICATION_FILES:
            if fingerprints(target, (name,))[name] != plan['original'][name]:
                raise UpdateError('ApplicationChanging')
            replace_source(target / name, local_path(candidate / name).read_bytes())
        if fingerprints(target, APPLICATION_FILES) != plan['candidate'] or check_private(target) != plan['private']:
            raise UpdateError('DeploymentVerificationFailed')
        receipt = {'commit': plan['commit'], 'target': str(target), 'files': plan['candidate'],
                   'transaction': transaction.name, 'deployed_utc': datetime.now(timezone.utc).isoformat(),
                   'runtime_microphone_verified': False}
        receipt_path = local_path(repo / '.update-state' / 'installed.json')
        temporary = receipt_path.with_name('receipt-' + uuid.uuid4().hex + '.json')
        json_new(temporary, receipt)
        os.replace(temporary, receipt_path)
    except BaseException:
        try:
            restore(repo, transaction)
        except Exception:
            raise UpdateError('DeploymentFailedRestoreIncompleteKeepBackup') from None
        raise UpdateError('DeploymentFailedRestored') from None
    return plan


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['prepare', 'apply', 'restore'])
    parser.add_argument('--repository', required=True)
    parser.add_argument('--application')
    parser.add_argument('--commit')
    parser.add_argument('--transaction')
    args = parser.parse_args()
    try:
        if args.action == 'prepare':
            transaction, plan = prepare(Path(args.repository), Path(args.application), args.commit)
            result = {'state': 'Prepared', 'transaction': str(transaction), 'commit': plan['commit'],
                      'changed_files': [n for n in APPLICATION_FILES if plan['original'][n] != plan['candidate'][n]],
                      'first_baseline': not (Path(args.repository) / '.update-state' / 'installed.json').exists()}
        else:
            operation = apply if args.action == 'apply' else restore
            plan = operation(Path(args.repository), Path(args.transaction))
            result = {'state': 'Applied' if args.action == 'apply' else 'Restored', 'commit': plan['commit'],
                      'runtime_microphone_verified': False}
        print(json.dumps(result, ensure_ascii=True))
        return 0
    except Exception as error:
        print(json.dumps({'state': 'Stopped', 'code': str(error) if isinstance(error, UpdateError) else 'ValidationOrIOFailed'}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
