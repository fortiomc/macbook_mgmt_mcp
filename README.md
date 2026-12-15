# Local Device MCP v0.4.1
macOS, Python 3.10+, OpenSSH. Install into a permanent private folder. Run `./install.sh`, edit `devices.yaml`, then `./devmcp start`. Use `./devmcp status` to verify.

Configure `~/.ssh/config` aliases (Host devmcp-linux, HostName actual address, User actual user, IdentityFile dedicated key). Test each alias manually using `ssh devmcp-linux` and verify host key out of band. BatchMode requires usable noninteractive credentials; launchd may not inherit your SSH agent. Prefer dedicated least-privilege device accounts. Do not add corporate devices without authorization.

`./devmcp mode maintenance` explicitly grants remote arbitrary command execution on registered SSH devices and UART access for up to 8 hours (480 minutes). Use `./devmcp mode maintenance 60` for a shorter one-hour grant, or any integer from 1 through 480. Each local invocation replaces the lease; tool calls never extend it. `./devmcp mode` shows the current mode, remaining time and local expiry. `./devmcp mode readonly` revokes new maintenance calls immediately; SSH/UART sessions are closed on the next cleanup. Stop and restart still revoke the lease. There is no remote method to grant or renew maintenance. Prefer short grants when possible. Running remote commands may continue after timeout or revocation. Read-only uses exact locally configured actions, not command parsing; ensure those actions are non-mutating and do not expose secrets. Audit log contains commands and UART writes, not outputs; avoid sending secrets. Logs are local and not tamper-proof. MCP tool arguments/results travel through OpenAI; avoid sensitive logs. Opening UART may toggle control lines even with DTR/RTS disabled.

Tunnel: create a separate tunnel and profile using `tunnel-client help quickstart` and official onboarding instructions https://github.com/openai/tunnel-client/blob/master/docs/onboarding.md . Choose Streamable HTTP target `http://127.0.0.1:8765/mcp`. Do not reuse SmartBear tunnel ID. Run `tunnel-client doctor --profile local-device --explain` and `tunnel-client run --profile local-device` after creating that profile. Register the resulting tunnel endpoint in ChatGPT custom app. Server is loopback-only, not independently authenticated; local processes can access it. Stop when unused. Do not expose the port externally.

Supports one-shot and interactive SSH, SFTP, persistent UART and managed launchd lifecycle. Stronger per-operation approvals are deferred. UART read consumes data; no background capture. Session IDs are bearer handles shared within this server. No arbitrary local shell tool.

## Local workspace actions (opt-in)

Add a `workspaces` mapping to your private local `devices.yaml`; see the commented example in `devices.example.yaml`. Existing installations have no enabled workspaces until you configure them. Do not commit private repository names, paths, network details or credentials to this public repository.

- `workspace_list` lists configured workspace/action IDs and modes without exposing command lines or paths.
- `workspace_run(workspace_id, action)` runs exactly the locally configured argv in its configured directory; there are no remote parameters, arbitrary commands, shell strings or paths. Use absolute executables. The action defaults to maintenance; only mark actions readonly after reviewing their actual effects and outputs.
- This is an allowlist, **not a sandbox**. A trusted local admin must review scripts, Git configuration, checkout contents, dependencies and output (MCP results leave the machine). Do not configure commands that print credentials, invoke an unrestricted shell, or launch detached jobs. Local scripts can access anything the service account can access. Do not enable an action if the checkout can be modified by untrusted parties.
- One action at a time; timeout 1–60 seconds, 64 KiB combined output. Timeout, output overflow or maintenance revocation kills the local process group; escaped processes and remote operations are not guaranteed to stop. No background jobs. Commands get a limited environment and noninteractive stdin; use local configuration for credentials, never tool arguments.
- After updating the server, restart it locally and refresh the custom app tools. Run `workspace_list` before executing actions. Prefer read-only diagnostics first.

## Scoped artifact access (opt-in)

Under a locally configured workspace, add an `artifact_store` mapping with `client` (absolute executable path to a trusted MinIO-compatible client), `prefix` (alias/bucket/optional-prefix), optional absolute `config_dir`, `max_bytes` (default 32 MiB, hard maximum 256 MiB), and `timeout` (default 30 seconds, maximum 60). Use a service identity with only list/get rights on the configured prefix. Do not commit real aliases, paths, endpoints or credentials.

`workspace_artifacts(workspace_id, operation, path)` works in readonly mode:
- `list`: list one directory relative to the configured prefix; empty path lists the root. Output is bounded to 64 KiB and filtered to basic metadata. Use narrower directories if the limit is hit.
- `verify`: stat one exact object, reject oversized files before download, stream its contents to an anonymous temporary file, check byte count, compute SHA-256, close the temporary file. No persistent download, artifact execution, upload, deletion or raw object contents returned. SHA-256 is an observed digest, not proof of authenticity.
- Reject absolute paths, traversal, empty segments, glob syntax and arbitrary CLI arguments. No environment credentials are forwarded; configure the client locally. No sandbox: trust the locally configured executable. A successful stat does not guarantee an object is immutable during transfer.
- After deployment restart the MCP and refresh its tools. Existing workspace actions are unchanged.
