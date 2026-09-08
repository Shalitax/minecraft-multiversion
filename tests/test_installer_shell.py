"""Run the real installer in a temporary root with offline download fixtures.

Only apk, the fixed container paths, Python executable and HTTP transport are
substituted. jq, request parsing, recipe execution, staging and traps are real.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

PROJECT = Path(__file__).resolve().parents[1]
BASH = os.environ.get('EGG_TEST_BASH') or shutil.which('bash')
JQ = shutil.which('jq')


@unittest.skipUnless(BASH and JQ, 'Requires Bash and real jq; mandatory in Linux CI')
class ShellTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.root = self.work / 'server'
        self.root.mkdir()
        (self.root / 'world').mkdir()
        (self.root / 'world/level.dat').write_bytes(b'world contents')
        (self.root / 'server.jar').write_bytes(b'old jar')
        (self.root / '.multiversion-version').write_text('1.20.1')
        self.runtime = self.work / 'new.jar'
        with zipfile.ZipFile(self.runtime, 'w') as bundle:
            bundle.writestr('META-INF/MANIFEST.MF', 'Manifest-Version: 1.0\nMain-Class: example.Server\n')
        self.payload = {'success': True, 'version': {'java': 21}, 'build': {
            'id': 42, 'type': 'paper', 'versionId': '1.21.1', 'name': 'build-42',
            'installation': [[{'type': 'download', 'file': 'server.jar', 'url': 'https://example.com/server.jar'}]],
        }}

    def run_installer(self, **variables):
        script = (PROJECT / 'install.sh').read_text(encoding='utf8')
        root = shlex.quote(self.root.as_posix())
        script = script.replace('mkdir -p /mnt/server', 'mkdir -p ' + root)
        script = script.replace('cd /mnt/server', 'cd ' + root)
        script = script.replace('MV_SERVER_ROOT=/mnt/server', 'MV_SERVER_ROOT=' + root)
        script = script.replace('apk add --no-cache --update curl bash ca-certificates jq git unzip python3 >/dev/null', 'true')
        script = script.replace('python3 "${MV_SUPPORT}"', shlex.quote(Path(sys.executable).as_posix()) + ' "${MV_SUPPORT}"')
        script = script.replace('MV_SUPPORT=$(mktemp /tmp/multiversion-support.XXXXXX)',
                                'MV_SUPPORT=' + shlex.quote((self.work / 'support.py').as_posix()))
        script = script.replace('/tmp/mcjars-steps.json', (self.work / 'steps.json').as_posix())
        mock = self.work / 'modpack-installer.sh'
        mock.write_text('#!/bin/bash\n'
                        + 'while [ $# -gt 0 ]; do if [ "$1" = "--directory" ]; then dir="$2"; shift; fi; shift; done\n'
                        + 'cp ' + shlex.quote(self.runtime.as_posix()) + ' "$dir/fabric-server-launch.jar"\n'
                        + 'mkdir -p "$dir/mods"\nprintf new > "$dir/mods/new.jar"\n'
                        + 'exit "${TEST_MODPACK_FAIL:-0}"\n', encoding='utf8', newline='\n')
        digest = hashlib.sha256(mock.read_bytes()).hexdigest()
        script = script.replace('ea443ae5982f00ba292c9cc0cd71d7f60c5544d4440151a7be80144f4feb925a', digest)
        script = script.replace('062bbfcda1c6bad64e481ec396a83b9d27f57ac080363332079bcd47cd962029', digest)
        script = script.replace('/tmp/hex-minecraft-modpack-installer', (self.work / 'downloaded-installer').as_posix())
        response = self.work / 'response.json'
        response.write_text(json.dumps(self.payload), encoding='utf8')
        transport = '''
fetch_meta() { cat %s; }
fetch() {
    [ "${TEST_DOWNLOAD_FAIL:-0}" = "0" ] || return 22
    [ "$1" = "-o" ] || return 2
    case "$2" in *downloaded-installer) cp %s "$2" ;; *) cp %s "$2" ;; esac
}
''' % (shlex.quote(response.as_posix()), shlex.quote(mock.as_posix()), shlex.quote(self.runtime.as_posix()))
        anchor = '# Una build guardada por el modulo de versiones describe la instalacion exacta'
        self.assertIn(anchor, script)
        script = script.replace(anchor, transport + '\n' + anchor)
        script = script.replace('if [ "${SOFTWARE}" = "none" ]; then', transport + '\nif [ "${SOFTWARE}" = "none" ]; then')
        target = self.work / 'install.sh'
        target.write_text(script, encoding='utf8', newline='\n')
        env = {**os.environ, 'SERVER_SOFTWARE': 'paper', 'SERVER_VERSION': '1.21.1',
               'SERVER_JARFILE': 'server.jar', 'HEXMINECRAFTVERSION_BUILD': '42',
               'HEXMINECRAFTMODPACK_REQUEST': '', 'WIPE_ON_INSTALL': '0', 'EULA': '0',
               **variables}
        return subprocess.run([BASH, target.as_posix()], cwd=self.work, env=env,
                              capture_output=True, text=True, timeout=45)

    def assert_original(self):
        self.assertEqual((self.root / 'world/level.dat').read_bytes(), b'world contents')
        self.assertEqual((self.root / 'server.jar').read_bytes(), b'old jar')
        self.assertEqual((self.root / '.multiversion-version').read_text(), '1.20.1')
        self.assertFalse((self.root / '.multiversion-install').exists())

    def test_entrypoint_blocks_interrupted_installation(self):
        (self.root / '.multiversion-install').mkdir()
        script = (PROJECT / 'images/entrypoint.sh').read_text(encoding='utf8')
        script = script.replace('cd /home/container || exit 1', 'cd ' + shlex.quote(self.root.as_posix()) + ' || exit 1')
        target = self.work / 'entrypoint.sh'
        target.write_text(script, encoding='utf8', newline='\n')
        result = subprocess.run([BASH, target.as_posix()], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertIn('instalacion pendiente de recuperacion', result.stderr)
        self.assertEqual((self.root / 'server.jar').read_bytes(), b'old jar')

    def test_none_is_noop_even_with_wipe(self):
        result = self.run_installer(SERVER_SOFTWARE='none', WIPE_ON_INSTALL='1', HEXMINECRAFTVERSION_BUILD='')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_original()

    def test_download_failure_preserves_previous_tree(self):
        result = self.run_installer(TEST_DOWNLOAD_FAIL='1', WIPE_ON_INSTALL='1')
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_original()

    def test_recipe_unknown_step_is_not_success(self):
        self.payload['build']['installation'][0].append({'type': 'execute', 'command': 'untrusted'})
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Tipo de paso no soportado', result.stderr)
        self.assert_original()

    def test_preserve_success_updates_all_version_markers(self):
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.root / 'server.jar').read_bytes(), self.runtime.read_bytes())
        self.assertEqual((self.root / 'world/level.dat').read_bytes(), b'world contents')
        metadata = json.loads((self.root / '.hexminecraftversion-installed.json').read_text())
        self.assertEqual(metadata['protocol'], 1)
        self.assertEqual(metadata['build_id'], 42)
        self.assertEqual(metadata['java'], 21)
        self.assertEqual(metadata['release'], '1.21.1')
        self.assertEqual(metadata['software'], 'paper')
        self.assertFalse((self.root / '.multiversion-install').exists())

    def test_native_wipe_preserves_consumed_nonce(self):
        nonce = 'a' * 32
        (self.root / '.multiversion-consumed-nonce').write_text(nonce)
        result = self.run_installer(WIPE_ON_INSTALL='1')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.root / 'world').exists())
        self.assertEqual((self.root / '.multiversion-consumed-nonce').read_text(), nonce)

    def test_saved_build_outage_never_falls_back(self):
        self.payload = {'success': False}
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('no se pudo reproducir la build guardada', result.stderr)
        self.assert_original()

    def test_corrupt_jar_is_not_promoted(self):
        self.runtime.write_bytes(b'<html>bad gateway</html>')
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_original()

    def modpack_variables(self):
        request = {'protocol': 2, 'nonce': 'b' * 32, 'provider': 'modrinth',
                   'modpack_id': 'pack', 'modpack_name': 'Test', 'modpack_version_id': 'v1',
                   'modpack_version_name': 'v1', 'minecraft_version': '1.21.1',
                   'mode': 'preserve', 'eula': 1}
        return {'SERVER_SOFTWARE': 'none', 'HEXMINECRAFTMODPACK_PROTOCOL': '2',
                'HEXMINECRAFTMODPACK_REQUEST': base64.b64encode(json.dumps(request).encode()).decode()}

    def test_modpack_preserves_worlds_and_plugins_and_publishes_loader(self):
        (self.root / 'plugins').mkdir()
        (self.root / 'plugins/custom.jar').write_bytes(b'custom plugin')
        (self.root / 'mods').mkdir()
        (self.root / 'mods/removed.jar').write_bytes(b'old mod')
        result = self.run_installer(**self.modpack_variables())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.root / 'world/level.dat').read_bytes(), b'world contents')
        self.assertEqual((self.root / 'plugins/custom.jar').read_bytes(), b'custom plugin')
        self.assertFalse((self.root / 'mods/removed.jar').exists())
        self.assertTrue((self.root / 'mods/new.jar').exists())
        metadata = json.loads((self.root / '.hexminecraftmodpacks-installed.json').read_text())
        self.assertEqual(metadata['protocol'], 2)
        self.assertEqual(metadata['loader'], 'fabric')
        self.assertEqual(metadata['minecraft_version'], '1.21.1')
        self.assertEqual(metadata['request_nonce'], 'b' * 32)
        self.assertEqual((self.root / '.multiversion-software').read_text().strip(), 'fabric')
        self.assertEqual((self.root / '.multiversion-version').read_text().strip(), '1.21.1')
        second = self.run_installer(TEST_DOWNLOAD_FAIL='1', **self.modpack_variables())
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertIn('ya fue consumida', second.stdout)

    def test_modpack_installer_failure_restores_previous_data(self):
        result = self.run_installer(TEST_MODPACK_FAIL='1', **self.modpack_variables())
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_original()
        self.assertFalse((self.root / '.multiversion-consumed-nonce').exists())

    def test_invalid_modpack_payload_rejected_by_real_jq(self):
        request = {'protocol': 2, 'nonce': 'a' * 32, 'provider': 'curseforge',
                   'modpack_id': '1', 'modpack_name': 'Test', 'modpack_version_id': '2',
                   'modpack_version_name': 'v2', 'minecraft_version': 'modpack',
                   'mode': 'arbitrary', 'eula': 1}
        encoded = base64.b64encode(json.dumps(request).encode()).decode()
        result = self.run_installer(SERVER_SOFTWARE='none', HEXMINECRAFTMODPACK_PROTOCOL='2',
                                    HEXMINECRAFTMODPACK_REQUEST=encoded)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_original()


if __name__ == '__main__':
    unittest.main()
