import importlib.util
import json
from pathlib import Path
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch
import zipfile

SPEC = importlib.util.spec_from_file_location('support', Path(__file__).resolve().parents[1] / 'installer-support.py')
support = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(support)


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def original(self):
        for name, body in {'server.jar': b'old runtime', 'world/level.dat': b'world',
                           'plugins/custom.jar': b'plugin', '.multiversion-version': b'1.20.1',
                           '.hexminecraftmodpacks-installed.json': b'{"protocol":2}',
                           'custom-world/region/a.mca': b'custom world'}.items():
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        return self.snapshot()

    def snapshot(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def stage(self, preserve=False):
        stage = support.prepare(self.root, preserve)
        (stage / 'server.jar').write_bytes(b'new runtime')
        (stage / '.multiversion-version').write_bytes(b'1.21.1')
        return stage

    def test_preserve_only_changes_staging_until_commit(self):
        before = self.original()
        stage = self.stage(True)
        self.assertEqual((self.root / 'server.jar').read_bytes(), before['server.jar'])
        self.assertEqual((stage / 'world/level.dat').read_bytes(), before['world/level.dat'])
        support.commit(self.root)
        after = self.snapshot()
        for name in ('world/level.dat', 'custom-world/region/a.mca', 'plugins/custom.jar'):
            self.assertEqual(before[name], after[name])
        self.assertEqual(after['server.jar'], b'new runtime')
        self.assertFalse((self.root / support.TRANSACTION).exists())

    def test_wipe_only_removes_data_after_success(self):
        self.original()
        self.stage()
        self.assertTrue((self.root / 'world/level.dat').exists())
        support.commit(self.root)
        self.assertFalse((self.root / 'world').exists())
        self.assertEqual((self.root / 'server.jar').read_bytes(), b'new runtime')

    def test_failed_download_restores_identical_tree(self):
        before = self.original()
        self.stage(True)
        support.recover(self.root)
        self.assertEqual(self.snapshot(), before)

    def test_concurrent_module_write_aborts_promotion(self):
        self.original()
        self.stage(True)
        (self.root / 'world/level.dat').write_bytes(b'world updated by another operation')
        with self.assertRaises(ValueError):
            support.commit(self.root)
        support.recover(self.root)
        self.assertEqual((self.root / 'world/level.dat').read_bytes(), b'world updated by another operation')
        self.assertEqual((self.root / 'server.jar').read_bytes(), b'old runtime')

    def test_full_disk_copy_failure_leaves_live_data(self):
        before = self.original()
        with patch.object(shutil, 'copytree', side_effect=OSError('No space left')):
            with self.assertRaises(OSError):
                support.prepare(self.root, True)
        support.recover(self.root)
        self.assertEqual(self.snapshot(), before)

    def test_crash_after_every_promotion_rename(self):
        # Four old entries + two new entries + cleanup rename: use dynamic lists.
        before = self.original()
        stage = self.stage()
        renames = len(list(self.root.iterdir())) - 1 + len(list(stage.iterdir()))
        support.recover(self.root)
        for stop_at in range(1, renames + 1):
            with self.subTest(rename=stop_at):
                self.stage()
                original_move = support.move
                count = 0

                def interrupt(source, destination):
                    nonlocal count
                    original_move(source, destination)
                    count += 1
                    if count == stop_at:
                        raise KeyboardInterrupt('simulated SIGKILL after rename')

                with patch.object(support, 'move', side_effect=interrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        support.commit(self.root)
                support.recover(self.root)
                self.assertEqual(self.snapshot(), before)
                support.recover(self.root)  # Recovery is idempotent.

    def test_crash_after_commit_retains_new_tree(self):
        self.original()
        self.stage()
        original_save = support.save

        def interrupt(tx, state):
            original_save(tx, state)
            if state['phase'] == 'committed':
                raise KeyboardInterrupt()

        with patch.object(support, 'save', side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                support.commit(self.root)
        support.recover(self.root)
        self.assertEqual((self.root / 'server.jar').read_bytes(), b'new runtime')

    def test_crash_during_rollback_can_resume(self):
        before = self.original()
        self.stage()
        original_save = support.save

        def interrupt(tx, state):
            original_save(tx, state)
            if state['phase'] == 'installing':
                raise KeyboardInterrupt()

        with patch.object(support, 'save', side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                support.commit(self.root)
        original_move = support.move

        def fail_restore(src, dst):
            original_move(src, dst)
            raise KeyboardInterrupt()

        with patch.object(support, 'move', side_effect=fail_restore):
            with self.assertRaises(KeyboardInterrupt):
                support.recover(self.root)
        support.recover(self.root)
        self.assertEqual(self.snapshot(), before)

    def test_invalid_journal_never_deletes_live_files(self):
        before = self.original()
        self.stage()
        tx = self.root / support.TRANSACTION
        support.save(tx, {'phase': 'installing', 'old': [], 'new': ['../outside']})
        with self.assertRaises(ValueError):
            support.recover(self.root)
        for name, body in before.items():
            self.assertEqual((self.root / name).read_bytes(), body)

    def test_paths_reject_escape_root_options_and_controls(self):
        for name in ('', '.', '..', '../x', '/etc/passwd', '-rf', 'a/../b', 'a//b', 'a\\b', 'a\nb', 'C:/x'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                support.safe_path(self.root, name)
        self.assertEqual(support.safe_path(self.root, 'mods/custom.jar'), self.root / 'mods/custom.jar')
        self.assertEqual(support.safe_path(self.root, '.', dot=True), self.root)

    def test_unknown_recipe_rejected_before_any_download(self):
        download = {'type': 'download', 'file': 'server.jar', 'url': 'https://example.com/server.jar'}
        self.assertEqual(len(support.recipe(self.root, {'build': {'installation': [[download]]}})), 1)
        for extra in ({'type': 'execute'}, {'type': 'remove', 'location': '.'},
                      {'type': 'download', 'file': 'ok.jar', 'url': 'file:///etc/passwd'}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                support.recipe(self.root, {'build': {'installation': [[download, extra]]}})
        self.assertFalse((self.root / 'server.jar').exists())

    def test_zip_rejects_traversal_symlinks_and_duplicate_names(self):
        for name in ('../outside', '/absolute', 'dir/../../outside', 'dir\\outside'):
            with zipfile.ZipFile(self.root / 'pack.zip', 'w') as bundle:
                bundle.writestr(name, b'bad')
            if name == 'dir\\outside':
                archive = self.root / 'pack.zip'
                archive.write_bytes(archive.read_bytes().replace(b'dir/outside', b'dir\\outside'))
            with self.subTest(name=name), self.assertRaises(ValueError):
                support.extract(self.root, 'pack.zip', '.')
        with zipfile.ZipFile(self.root / 'pack.zip', 'w') as bundle:
            link = zipfile.ZipInfo('link')
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            bundle.writestr(link, '../outside')
        with self.assertRaises(ValueError):
            support.extract(self.root, 'pack.zip', '.')

    def test_zip_extract_and_runtime_validation(self):
        with zipfile.ZipFile(self.root / 'runtime.jar', 'w') as bundle:
            bundle.writestr('META-INF/MANIFEST.MF', 'Manifest-Version: 1.0\nMain-Class: net.example.Main\n')
        with zipfile.ZipFile(self.root / 'pack.zip', 'w') as bundle:
            bundle.write(self.root / 'runtime.jar', 'server.jar')
        support.extract(self.root, 'pack.zip', '.')
        support.runtime(self.root, 'server.jar')
        (self.root / 'server.jar').write_bytes(b'<html>download failed</html>')
        with self.assertRaises(ValueError):
            support.runtime(self.root, 'server.jar')

    def test_symlink_cannot_write_into_live_tree(self):
        self.original()
        stage = self.stage()
        try:
            (stage / 'link').symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest('This host does not permit symlinks; Linux CI must run this test.')
        with self.assertRaises(ValueError):
            support.safe_path(stage, 'link/server.jar')
        with self.assertRaises(ValueError):
            support.commit(self.root)
        support.recover(self.root)
        self.assertEqual((self.root / 'server.jar').read_bytes(), b'old runtime')


if __name__ == '__main__':
    unittest.main()
