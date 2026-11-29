#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
[[ -f devices.yaml ]] || cp devices.example.yaml devices.yaml
mkdir -p "$HOME/Library/LaunchAgents"
.venv/bin/python - <<'PY'
import pathlib, plistlib
p=pathlib.Path.cwd(); dest=pathlib.Path.home()/'Library/LaunchAgents/local.device.mcp.plist'
with dest.open('wb') as f: plistlib.dump(dict(Label='local.device.mcp',ProgramArguments=[str(p/'.venv/bin/python'),str(p/'server.py')],WorkingDirectory=str(p),StandardOutPath=str(p/'server.log'),StandardErrorPath=str(p/'server.log')),f)
PY
chmod +x devmcp
.venv/bin/python -m unittest discover -v
printf 'Configure devices.yaml and SSH aliases, then run ./devmcp start\n'
