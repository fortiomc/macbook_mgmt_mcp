"""Bounded interactive OpenSSH and small SFTP transfers."""
import base64
import binascii
import os
import pathlib
import re
import secrets
import select
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from core import ssh_args, mode, audit

MAX_BYTES = 65536
MAX_WRITE = 4096
IDLE = 300

def require_maintenance():
    if mode() != 'maintenance':
        raise PermissionError('Enable maintenance locally with devmcp mode maintenance')

def remote_path(value):
    # No SFTP globbing, shell expansion, escapes, traversal, or option injection.
    if not isinstance(value, str) or len(value)>1024 or not re.fullmatch(r'/[A-Za-z0-9_./-]+', value):
        raise ValueError('Use an absolute remote path with letters, digits, underscores, dots, slashes and hyphens')
    if any(part in ('', '.', '..') for part in value[1:].split('/')):
        raise ValueError('Invalid path component')
    return value

def decode_payload(value):
    if len(value)>4*((MAX_BYTES+2)//3):
        raise ValueError('File exceeds 64 KiB limit')
    try:
        data=base64.b64decode(value,validate=True)
    except (ValueError,binascii.Error) as exc:
        raise ValueError('Invalid base64 payload') from exc
    if len(data)>MAX_BYTES:
        raise ValueError('File exceeds 64 KiB limit')
    return data

@dataclass
class Session:
    process: object
    device: str
    touched: float

class SSHSessions:
    def __init__(self):
        self.lock=threading.RLock()
        self.sessions={}

    def _close(self,key):
        s=self.sessions.pop(key)
        p=s.process
        try:
            if p.poll() is None:
                p.terminate()
                try: p.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    p.kill(); p.wait(timeout=2)
        finally:
            if p.stdin: p.stdin.close()
            if p.stdout: p.stdout.close()

    def clean(self):
        with self.lock:
            now=time.monotonic()
            for key,s in list(self.sessions.items()):
                if mode()!='maintenance' or now-s.touched>=IDLE:
                    self._close(key)

    def open(self,device,alias):
        with self.lock:
            require_maintenance()
            self.clean()
            if len(self.sessions)>=4: raise RuntimeError('SSH session limit reached')
            args=ssh_args(alias)
            args=args[:-1]+['-tt','-e','none','-o','ForwardX11=no',args[-1]]
            audit('ssh_session_open',device,'attempt')
            p=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,bufsize=0,start_new_session=True)
            try:
                os.set_blocking(p.stdin.fileno(),False)
                os.set_blocking(p.stdout.fileno(),False)
                key=secrets.token_urlsafe(18)
                self.sessions[key]=Session(p,device,time.monotonic())
                return key
            except BaseException:
                p.kill(); p.wait(); p.stdin.close(); p.stdout.close()
                raise

    def _get(self,key):
        self.clean()
        require_maintenance()
        if key not in self.sessions: raise KeyError('Unknown or expired SSH session')
        return self.sessions[key]

    def read(self,key,seconds):
        if not 0.1<=seconds<=5: raise ValueError('seconds must be 0.1 to 5')
        with self.lock:
            s=self._get(key); p=s.process
            fd=p.stdout.fileno(); end=time.monotonic()+seconds
            data=bytearray(); eof=False
            while len(data)<MAX_BYTES and time.monotonic()<end:
                if mode()!='maintenance':
                    self._close(key); raise PermissionError('Maintenance revoked')
                ready,_,_=select.select([fd],[],[],min(.2,max(0,end-time.monotonic())))
                if not ready: continue
                try: chunk=os.read(fd,min(8192,MAX_BYTES-len(data)))
                except BlockingIOError: continue
                if not chunk: eof=True; break
                data.extend(chunk)
            s.touched=time.monotonic()
            code=p.poll()
            return {'text':data.decode('utf-8','replace'),'base64':base64.b64encode(data).decode('ascii'),'eof':eof,'exit_code':code,'limit_reached':len(data)==MAX_BYTES}

    def write(self,key,data):
        if not data or len(data)>MAX_WRITE: raise ValueError('Write must be 1 to 4096 bytes')
        with self.lock:
            s=self._get(key); p=s.process
            if p.poll() is not None: raise RuntimeError('SSH process exited')
            fd=p.stdin.fileno(); sent=0; end=time.monotonic()+2
            audit('ssh_session_write',s.device,f'{len(data)} bytes')
            while sent<len(data) and time.monotonic()<end:
                if mode()!='maintenance': break
                _,ready,_=select.select([], [fd], [], min(.2,max(0,end-time.monotonic())))
                if not ready: continue
                try: sent+=os.write(fd,data[sent:])
                except BlockingIOError: continue
                except BrokenPipeError: break
            s.touched=time.monotonic()
            return {'bytes_written':sent,'complete':sent==len(data)}

    def close(self,key):
        with self.lock:
            s=self.sessions.get(key)
            if s is None: raise KeyError('Unknown SSH session')
            audit('ssh_session_close',s.device,'attempt')
            self._close(key)
            return 'closed'

    def close_all(self):
        with self.lock:
            for key in list(self.sessions):
                self._close(key)

def sftp_args(alias):
    args=ssh_args(alias)
    return ['/usr/bin/sftp','-q','-b','-']+args[1:-1]+['-o','ForwardX11=no',alias]

def _batch(alias, command, timeout):
    if not 1<=timeout<=30: raise ValueError('timeout must be 1 to 30 seconds')
    require_maintenance()
    # Fixed shell script, no interpolation of user-supplied values.
    # POSIX ulimit -f bounds files written by sftp (including redirected output).
    argv=['/bin/sh','-c','ulimit -f 128 || exit 125; exec "$@"','devmcp-sftp']+sftp_args(alias)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        p=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=out,stderr=err,start_new_session=True)
        deadline=time.monotonic()+timeout
        first=True
        try:
            while True:
                if mode()!='maintenance': raise PermissionError('Maintenance revoked')
                left=deadline-time.monotonic()
                if left<=0: raise TimeoutError('SFTP timeout; remote write may be partial')
                try:
                    p.communicate(input=command.encode() if first else None,timeout=min(.25,left))
                    break
                except subprocess.TimeoutExpired:
                    first=False
            if p.returncode:
                err.seek(0)
                raise RuntimeError(f'SFTP failed ({p.returncode}): '+err.read(4096).decode('utf-8','replace'))
        finally:
            if p.poll() is None:
                # Kill the local sftp process group, not unrelated SSH processes.
                try: os.killpg(p.pid,9)
                except ProcessLookupError: pass
                p.wait()
            if p.stdin: p.stdin.close()

def download(device,alias,path,timeout=20):
    require_maintenance(); path=remote_path(path)
    audit('file_download',device,path)
    with tempfile.TemporaryDirectory(prefix='devmcp-') as folder:
        local=pathlib.Path(folder)/'payload'
        _batch(alias,f'get "{path}" "{local}"\n',timeout)
        with local.open('rb') as f: data=f.read(MAX_BYTES+1)
        if len(data)>MAX_BYTES: raise ValueError('Remote file exceeds 64 KiB limit')
        return {'bytes':len(data),'base64':base64.b64encode(data).decode('ascii')}

def upload(device,alias,path,payload,allow_overwrite,timeout=20):
    require_maintenance(); path=remote_path(path); data=decode_payload(payload)
    if not allow_overwrite: raise ValueError('Explicit allow_overwrite=true required; SFTP put can replace existing files')
    audit('file_upload',device,f'{path} ({len(data)} bytes)')
    with tempfile.TemporaryDirectory(prefix='devmcp-') as folder:
        local=pathlib.Path(folder)/'payload'; local.write_bytes(data)
        _batch(alias,f'put "{local}" "{path}"\n',timeout)
    return {'bytes':len(data),'remote_path':path,'uploaded':True}
