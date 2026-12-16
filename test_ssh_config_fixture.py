"""Offline OpenSSH config regression checks (no connections, no user config).

Run with python3 -m unittest -v test_ssh_config_fixture.
Requires OpenSSH. A resolved alias does not establish DNS, reachability,
authentication, authorization, or an active lease.
"""
import pathlib
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which('ssh'), 'OpenSSH client is unavailable')
class LocalSSHConfigFixtureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.include = self.root / 'aliases.conf'
        self.include.write_text(
            'Host fixture-resource\n'
            '    HostName fixture-resource.invalid\n'
            '    User fixture-user\n'
            '    IdentitiesOnly yes\n'
            '    StrictHostKeyChecking yes\n', encoding='utf-8')
        self.config = self.root / 'config'
        self.config.write_text(
            f'Include "{self.include}"\n'
            'Host *\n'
            '    User default-user\n', encoding='utf-8')

    def effective(self, name):
        p = subprocess.run(
            [shutil.which('ssh'), '-G', '-F', str(self.config), name],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            timeout=5, check=True,
        )
        return dict(line.split(' ', 1) for line in p.stdout.splitlines() if ' ' in line)

    def test_expands_alias_without_network_connection(self):
        cfg = self.effective('fixture-resource')
        self.assertEqual(cfg['hostname'], 'fixture-resource.invalid')
        self.assertEqual(cfg['user'], 'fixture-user')
        self.assertEqual(cfg['identitiesonly'], 'yes')
        self.assertIn(cfg['stricthostkeychecking'], ('yes', 'true'))

    def test_unrelated_alias_keeps_default_identity(self):
        cfg = self.effective('unrelated.invalid')
        self.assertEqual(cfg['hostname'], 'unrelated.invalid')
        self.assertEqual(cfg['user'], 'default-user')

    def test_missing_include_does_not_prove_alias_exists(self):
        self.include.unlink()
        cfg = self.effective('fixture-resource')
        self.assertEqual(cfg['hostname'], 'fixture-resource')
        self.assertEqual(cfg['user'], 'default-user')


if __name__ == '__main__':
    unittest.main()
