#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
[[ -f devices.yaml ]] || cp devices.example.yaml devices.yaml
chmod 600 devices.yaml
mkdir -p "$HOME/Library/LaunchAgents"
.venv/bin/python -m unittest discover -v
.venv/bin/python - <<'PY'
import pathlib, plistlib, shutil, os
p=pathlib.Path.cwd()
tunnel=shutil.which('tunnel-client')
if not tunnel: raise SystemExit('tunnel-client not found in PATH')
for label,args,log in [
 ('local.device.mcp',[str(p/'.venv/bin/python'),str(p/'server.py')],'server.log'),
 ('local.device.mcp.tunnel',[str(p/'run-tunnel'),tunnel],'tunnel.log')]:
 dest=pathlib.Path.home()/'Library/LaunchAgents'/ (label+'.plist')
 tmp=dest.with_suffix('.tmp')
 with tmp.open('wb') as f:
  plistlib.dump(dict(Label=label,ProgramArguments=args,WorkingDirectory=str(p),RunAtLoad=True,KeepAlive=True,ThrottleInterval=15,StandardOutPath=str(p/log),StandardErrorPath=str(p/log)),f)
 os.replace(tmp,dest)
PY
chmod +x devmcp run-tunnel
echo 'Install complete. Existing processes have not been restarted.'
