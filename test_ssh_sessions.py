import base64
import subprocess
import unittest
from unittest.mock import patch
from ssh_sessions import remote_path, decode_payload, MAX_BYTES, SSHSessions, sftp_args

class TransferTests(unittest.TestCase):
    def test_paths(self):
        self.assertEqual(remote_path('/tmp/devmcp-test.txt'),'/tmp/devmcp-test.txt')
        for p in ('relative','/tmp/../etc/passwd','/tmp/*','/tmp/a b','/tmp/a\nget','/tmp//x','/'):
            with self.assertRaises(ValueError): remote_path(p)
    def test_payload(self):
        self.assertEqual(decode_payload('aGVsbG8='),b'hello')
        with self.assertRaises(ValueError): decode_payload('!')
        with self.assertRaises(ValueError): decode_payload(base64.b64encode(b'x'*(MAX_BYTES+1)).decode())
    def test_sftp_args(self):
        a=sftp_args('ha-test')
        self.assertEqual(a[-1],'ha-test')
        self.assertIn('StrictHostKeyChecking=yes',a)
        self.assertIn('BatchMode=yes',a)
    @patch('ssh_sessions.mode',return_value='readonly')
    def test_denied(self,_):
        with self.assertRaises(PermissionError): SSHSessions().open('x','x')
    @patch('ssh_sessions.audit')
    @patch('ssh_sessions.mode',return_value='maintenance')
    @patch('ssh_sessions.ssh_args',return_value=['fake','alias'])
    def test_interactive_pipes(self,_args,_mode,_audit):
        # Real local subprocess, no network: exercise session read/write/close.
        real=subprocess.Popen
        with patch('ssh_sessions.subprocess.Popen',side_effect=lambda args,**kw: real(['/bin/cat'],**kw)):
            s=SSHSessions(); key=s.open('test','test')
            try:
                self.assertTrue(s.write(key,b'hello\n')['complete'])
                self.assertEqual(s.read(key,.2)['text'],'hello\n')
                with patch('ssh_sessions.mode',return_value='readonly'):
                    s.clean()
                    self.assertNotIn(key,s.sessions)
            finally: s.close_all()
