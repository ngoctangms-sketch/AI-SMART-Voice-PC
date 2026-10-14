"""Fixture-only deployment/rollback tests, contained in ignored workspace state."""
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest import mock

import safe_update_engine as engine

WORKSPACE = Path(__file__).resolve().parents[1]
STATE = WORKSPACE / '.update-state'
COMMIT = 'a' * 40


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        STATE.mkdir(exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix='fixture-', dir=STATE)
        self.base = Path(self.temporary.name).resolve()
        self.assertTrue(self.base.is_relative_to(WORKSPACE))
        self.repo = self.base / 'AI-SMART-TV-GitHub'
        self.target = self.base / 'application'
        self.repo.mkdir(); self.target.mkdir()
        for name in engine.APPLICATION_FILES:
            (self.target / name).write_bytes(b'VALUE = "old fixture"\n')
        self.private_data = {'weather_location': {'name': 'Fixture location', 'latitude': 0, 'longitude': 0}, 'fixture': 'keep'}
        (self.target / 'smart_voice_tv_config.json').write_text(json.dumps(self.private_data), encoding='utf-8')
        (self.target / 'smart_tv_gold_history.json').write_text('[]', encoding='utf-8')
        (self.target / 'meomeo_memory.json').write_text('{"fixture":true}', encoding='utf-8')
        self.private = engine.fingerprints(self.target, engine.PRIVATE_FILES)
        self.original = engine.fingerprints(self.target, engine.APPLICATION_FILES)
        self.git_patch = mock.patch.object(engine, 'verify_repository')
        self.git_patch.start()
        self.export_patch = mock.patch.object(engine, 'export_candidate', side_effect=self.export)
        self.export_patch.start()

    def export(self, repo, commit, candidate):
        for name in engine.APPLICATION_FILES:
            (candidate / name).write_bytes(b'VALUE = "new fixture"\n')
        (candidate / 'requirements.txt').write_text('# fixture: no external requirements\n', encoding='utf-8')

    def tearDown(self):
        self.export_patch.stop(); self.git_patch.stop()
        # Verify the exact cleanup target before recursive TemporaryDirectory cleanup.
        self.assertTrue(self.base.resolve().is_relative_to(WSPACE := WORKSPACE.resolve()))
        self.assertNotEqual(self.base.resolve(), WSPACE)
        self.temporary.cleanup()

    def prepare(self):
        return engine.prepare(self.repo, self.target, COMMIT)

    def test_prepare_only_backs_up_and_never_changes_application(self):
        transaction, plan = self.prepare()
        self.assertEqual(engine.fingerprints(self.target, engine.APPLICATION_FILES), self.original)
        self.assertEqual(engine.fingerprints(self.target, engine.PRIVATE_FILES), self.private)
        self.assertEqual(engine.fingerprints(transaction / 'backup', engine.APPLICATION_FILES), self.original)
        self.assertFalse((transaction / 'backup' / 'smart_voice_tv_config.json').exists())

    def test_apply_and_restore_preserve_all_private_data(self):
        transaction, plan = self.prepare()
        engine.apply(self.repo, transaction)
        self.assertEqual(engine.fingerprints(self.target, engine.APPLICATION_FILES), plan['candidate'])
        self.assertFalse(engine.json_read(self.repo / '.update-state' / 'installed.json')['runtime_microphone_verified'])
        engine.restore(self.repo, transaction)
        self.assertEqual(engine.fingerprints(self.target, engine.APPLICATION_FILES), self.original)
        self.assertEqual(engine.fingerprints(self.target, engine.PRIVATE_FILES), self.private)

    def test_second_file_failure_automatically_restores(self):
        transaction, plan = self.prepare()
        original_replace = engine.replace_source
        count = 0
        def fail_once(path, data):
            nonlocal count
            count += 1
            if count == 2:
                raise OSError('fixture failure')
            original_replace(path, data)
        with mock.patch.object(engine, 'replace_source', side_effect=fail_once):
            with self.assertRaisesRegex(engine.UpdateError, '^DeploymentFailedRestored$'):
                engine.apply(self.repo, transaction)
        self.assertEqual(engine.fingerprints(self.target, engine.APPLICATION_FILES), self.original)
        self.assertEqual(engine.fingerprints(self.target, engine.PRIVATE_FILES), self.private)

    def test_receipt_failure_also_restores_source(self):
        transaction, _ = self.prepare()
        original_json_new = engine.json_new
        def fail_receipt(path, value):
            if path.name.startswith('receipt-'):
                raise OSError('fixture receipt failure')
            original_json_new(path, value)
        with mock.patch.object(engine, 'json_new', side_effect=fail_receipt):
            with self.assertRaisesRegex(engine.UpdateError, '^DeploymentFailedRestored$'):
                engine.apply(self.repo, transaction)
        self.assertEqual(engine.fingerprints(self.target, engine.APPLICATION_FILES), self.original)

    def test_private_edit_during_apply_is_preserved_when_source_rolls_back(self):
        transaction, _ = self.prepare()
        original_replace = engine.replace_source
        def private_edit(path, data):
            original_replace(path, data)
            (self.target / 'meomeo_memory.json').write_text('{"fixture":"user changed"}', encoding='utf-8')
        with mock.patch.object(engine, 'replace_source', side_effect=private_edit):
            with self.assertRaisesRegex(engine.UpdateError, '^DeploymentFailedRestored$'):
                engine.apply(self.repo, transaction)
        self.assertEqual(engine.fingerprints(self.target, engine.APPLICATION_FILES), self.original)
        self.assertEqual(json.loads((self.target / 'meomeo_memory.json').read_text())['fixture'], 'user changed')

    def test_candidate_tampering_stops_before_write(self):
        transaction, _ = self.prepare()
        (transaction / 'candidate' / 'smart_voice_tv.py').write_text('VALUE = "tampered"', encoding='utf-8')
        with self.assertRaisesRegex(engine.UpdateError, 'CandidateChanged'):
            engine.apply(self.repo, transaction)
        self.assertEqual(engine.fingerprints(self.target, engine.APPLICATION_FILES), self.original)

    def test_requirements_tampering_stops_before_write(self):
        transaction, _ = self.prepare()
        (transaction / 'candidate' / 'requirements.txt').write_text('# changed\n', encoding='utf-8')
        with self.assertRaisesRegex(engine.UpdateError, 'CandidateChanged'):
            engine.apply(self.repo, transaction)

    def test_source_edit_after_prepare_is_not_overwritten(self):
        transaction, _ = self.prepare()
        path = self.target / 'smart_voice_tv.py'
        path.write_text('VALUE = "user edit"', encoding='utf-8')
        with self.assertRaisesRegex(engine.UpdateError, 'ApplicationChangedAfterConfirmation'):
            engine.apply(self.repo, transaction)
        self.assertIn('user edit', path.read_text(encoding='utf-8'))

    def test_config_edit_after_prepare_is_not_overwritten(self):
        transaction, _ = self.prepare()
        path = self.target / 'smart_voice_tv_config.json'
        path.write_text('{"weather_location":null,"fixture":"edited"}', encoding='utf-8')
        with self.assertRaisesRegex(engine.UpdateError, 'ApplicationChangedAfterConfirmation'):
            engine.apply(self.repo, transaction)
        self.assertEqual(json.loads(path.read_text())['fixture'], 'edited')

    def test_corrupt_backup_is_not_used(self):
        transaction, _ = self.prepare()
        (transaction / 'backup' / 'smart_voice_tv.py').write_bytes(b'corrupt')
        with self.assertRaisesRegex(engine.UpdateError, 'BackupIntegrityFailure'):
            engine.apply(self.repo, transaction)

    def test_restore_refuses_to_overwrite_new_user_source_edit(self):
        transaction, _ = self.prepare()
        engine.apply(self.repo, transaction)
        (self.target / 'smart_voice_tv.py').write_text('VALUE = "user edit"', encoding='utf-8')
        with self.assertRaisesRegex(engine.UpdateError, 'SourceChangedCannotSafelyRestore'):
            engine.restore(self.repo, transaction)

    def test_backup_paths_are_unique_and_old_backup_is_immutable(self):
        first, _ = self.prepare()
        hashes = engine.fingerprints(first / 'backup', engine.APPLICATION_FILES)
        second, _ = self.prepare()
        self.assertNotEqual(first, second)
        self.assertEqual(engine.fingerprints(first / 'backup', engine.APPLICATION_FILES), hashes)

    def test_invalid_private_config_stops_before_backup(self):
        (self.target / 'smart_voice_tv_config.json').write_text('[]', encoding='utf-8')
        with self.assertRaisesRegex(engine.UpdateError, 'InvalidPrivateConfig'):
            self.prepare()

    def test_missing_dependency_stops_before_write(self):
        transaction, _ = self.prepare()
        candidate = transaction / 'candidate'
        (candidate / 'requirements.txt').write_text('fixture-package==1.0\n', encoding='utf-8')
        with mock.patch.object(engine.metadata, 'version', side_effect=engine.metadata.PackageNotFoundError):
            with self.assertRaisesRegex(engine.UpdateError, 'DependencyNotInstalled'):
                engine.validate_candidate(candidate)

    def test_dependency_version_mismatch_is_not_auto_installed(self):
        transaction, _ = self.prepare()
        candidate = transaction / 'candidate'
        (candidate / 'requirements.txt').write_text('fixture-package==1.0\n', encoding='utf-8')
        with mock.patch.object(engine.metadata, 'version', return_value='2.0'):
            with self.assertRaisesRegex(engine.UpdateError, 'DependencyVersionMismatch'):
                engine.validate_candidate(candidate)

    def test_candidate_is_parsed_without_executing_top_level_code(self):
        transaction, _ = self.prepare()
        path = transaction / 'candidate' / 'smart_voice_tv.py'
        path.write_text('raise RuntimeError("must never execute")\n', encoding='utf-8')
        engine.validate_candidate(transaction / 'candidate')

    def test_missing_local_module_is_rejected(self):
        transaction, _ = self.prepare()
        (transaction / 'candidate' / 'smart_voice_tv.py').write_text('from smart_missing_module import missing\n', encoding='utf-8')
        with self.assertRaisesRegex(engine.UpdateError, 'MissingLocalDependency'):
            engine.validate_candidate(transaction / 'candidate')

    def test_syntax_error_is_rejected_without_execution(self):
        transaction, _ = self.prepare()
        (transaction / 'candidate' / 'smart_voice_tv.py').write_text('def broken(:\n', encoding='utf-8')
        with self.assertRaises(SyntaxError):
            engine.validate_candidate(transaction / 'candidate')

    def test_manifest_cannot_name_files_outside_allowlist(self):
        transaction, _ = self.prepare()
        path = transaction / 'plan.json'
        plan = json.loads(path.read_text()); plan['original']['other.json'] = None
        path.write_text(json.dumps(plan), encoding='utf-8')
        with self.assertRaisesRegex(engine.UpdateError, 'InvalidManifest'):
            engine.restore(self.repo, transaction)

    def test_application_must_not_be_the_repository(self):
        with self.assertRaisesRegex(engine.UpdateError, 'ApplicationTargetMustBeSeparate'):
            engine.prepare(self.repo, self.repo, COMMIT)


class ArchiveTests(unittest.TestCase):
    def test_archive_path_traversal_is_rejected(self):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w') as tar:
            member = tarfile.TarInfo('../escaped.py'); member.size = 1
            tar.addfile(member, io.BytesIO(b'x'))
        with mock.patch.object(engine, 'run_git', return_value=data.getvalue()):
            with self.assertRaisesRegex(engine.UpdateError, 'UnsafeArchiveEntry'):
                engine.export_candidate(Path('.'), COMMIT, Path('.'))

    def test_archive_symlink_is_rejected(self):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w') as tar:
            member = tarfile.TarInfo('smart_voice_tv.py'); member.type = tarfile.SYMTYPE; member.linkname = 'outside'
            tar.addfile(member)
        with mock.patch.object(engine, 'run_git', return_value=data.getvalue()):
            with self.assertRaisesRegex(engine.UpdateError, 'UnsafeArchiveEntry'):
                engine.export_candidate(Path('.'), COMMIT, Path('.'))


if __name__ == '__main__':
    unittest.main()
