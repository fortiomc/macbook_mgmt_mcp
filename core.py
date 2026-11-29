import json, os, pathlib, re, subprocess, tempfile, time
ROOT = pathlib.Path(__file__).resolve().parent

def mode():
    try:
        data=json.loads((ROOT/'mode.json').read_text())
        if data['mode']=='maintenance' and time.time()<data['expires']: return 'maintenance'
    except (OSError, ValueError, KeyError, TypeError): pass
    return 'readonly'

def audit(action, target, outcome):
    fd=os.open(ROOT/'audit.jsonl',os.O_WRONLY|os.O_CREAT|os.O_APPEND,0o600)
    with os.fdopen(fd,'a') as f: f.write(json.dumps(dict(time=time.time(),action=action,target=target,outcome=outcome))+'\n')

def ssh_args(alias):
    if not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]*',alias): raise ValueError('Invalid SSH alias')
    return ['/usr/bin/ssh','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=8','-o','ForwardAgent=no','-o','ClearAllForwardings=yes','-o','PermitLocalCommand=no','-o','ControlMaster=no','-o','ControlPath=none',alias]

def run_ssh(alias, command, timeout=20):
    if not 1<=timeout<=60 or not command or len(command)>4096: raise ValueError('Invalid command or timeout')
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        p=subprocess.Popen(ssh_args(alias)+[command],stdin=subprocess.DEVNULL,stdout=out,stderr=err)
        try: p.wait(timeout=timeout); expired=False
        except subprocess.TimeoutExpired: p.kill(); p.wait(); expired=True
        def read(f):
            size=f.tell(); f.seek(0); return f.read(65536).decode('utf-8','replace'),size>65536
        stdout,a=read(out); stderr,b=read(err)
        return dict(exit_code=p.returncode,stdout=stdout,stderr=stderr,truncated=a or b,timeout=expired)
