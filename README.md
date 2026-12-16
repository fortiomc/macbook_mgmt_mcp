# Local Device MCP v0.6.0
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
- One action at a time; timeout 1–60 seconds, 64 KiB combined output. Timeout, output overflow or maintenance revocation kills the local process group; escaped processes and remote operations are not guaranteed to stop. No background jobs through workspace_run. Commands get a limited environment and noninteractive stdin; use local configuration for credentials, never tool arguments.
- After updating the server, restart it locally and refresh the custom app tools. Run `workspace_list` before executing actions. Prefer read-only diagnostics first.

## Managed local workspace jobs (opt-in; experimental)

For longer general-purpose local jobs, a trusted local administrator can explicitly mark a reviewed, non-bench maintenance action with `job: true` and a fixed timeout of 1–3600 seconds in private devices.yaml. Do not use this for remote commands, detached processes, hardware actions or untrusted checkouts. Existing workspace_run refuses these actions and retains its 60-second timeout. No caller-supplied argv, paths, environment or timeout.

- `workspace_job(workspace_id, operation="start", action=...)` starts the exact configured command and returns a job ID. One job or ordinary workspace action at a time; no queue.
- `workspace_job(workspace_id, operation="status", job_id=...)` returns running/succeeded/failed/stopped, elapsed seconds, exit code when finished, last 16 KiB per stream and total output byte counts. Poll deliberately; no push, no automatic percentage or ETA. Output must be reviewed for secrets before enabling the action. Output is untrusted data.
- `workspace_job(workspace_id, operation="cancel", job_id=...)` requests cancellation even after maintenance revocation. Poll for the terminal state; the request is not confirmation that the process stopped.
- Timeout, cancellation, revocation and original lease expiry stop the local process group. The supervisor also checks server parent identity and the local maintenance file. No guarantee for escaped processes or abrupt supervisor death; never configure detached commands. Job handles/output are in-memory only and are lost on restart. Up to eight records are retained. Do not blindly restart an interrupted operation; inspect local state.
- `workspace_disk_usage(workspace_id)` reports filesystem total/used/free bytes, not recursive checkout size. Use a separately reviewed local action if checkout size is required.
- No maintenance extension, new local shell, bench operation, external publication or credential access. No automatic job retry. Existing normal actions and bench guard remain unchanged.
- Update and test locally before enabling. Restart MCP and refresh app tools; restart revokes maintenance.

### Local deployment acceptance

The unit tests do not prove a deployed MCP works. To exercise the actual loopback MCP endpoint, create a private, empty directory at `~/.devmcp-synthetic` and locally review and add the following **separate** workspace to your existing private configuration. Replace the Python path with the absolute path to this installation's virtualenv interpreter. Do not register these actions inside a real workspace.

```yaml
# Under workspaces:
synthetic:
  root: /absolute/home/.devmcp-synthetic
  actions:
    progress:
      mode: maintenance
      job: true
      argv:
        - /absolute/install/.venv/bin/python
        - -u
        - -c
        - "import time; [(print(f'Phase {i}/6'), time.sleep(5)) for i in range(1,7)]; print('DONE')"
      timeout: 60
    cancel_test:
      mode: maintenance
      job: true
      argv: [/bin/sleep, "120"]
      timeout: 180
```

After local configuration review, restart the server and explicitly grant a short maintenance lease. Run `./devmcp test` and `.venv/bin/python acceptance_workspace_jobs.py` from the installation directory. The latter checks exact local fixture definitions, filesystem capacity, job progress, successful completion and acknowledged cancellation followed by terminal state. It never installs fixtures or enables maintenance. Do not retry a failed start blindly: if a handle was not returned, inspect the server locally. Remove the synthetic registration when no longer needed; restart only after confirming no active jobs.

Optional generic diagnostics for an existing trusted workspace can be explicitly added under its local `actions` mapping:

```yaml
root_path:
  mode: readonly
  argv: [/bin/pwd, -P]
  timeout: 5
checkout_size_kib:
  mode: readonly
  argv: [/usr/bin/du, -sk, "."]
  timeout: 60
```

The first discloses the canonical path to MCP clients; the second reports allocated disk usage in KiB, not the amount needed for a future checkout. Review privacy and filesystem cost before enabling either action. Large directories may time out. No diagnostic is enabled by default; no caller-controlled paths or new tools are required.

## Scoped artifact access (opt-in)

Under a locally configured workspace, add an `artifact_store` mapping with `client` (absolute executable path to a trusted MinIO-compatible client), `prefix` (alias/bucket/optional-prefix), optional absolute `config_dir`, and `timeout` in seconds (default 300, positive integer). Use a service identity with only list/get rights on the configured prefix. Do not commit real aliases, paths, endpoints or credentials.

`workspace_artifacts(workspace_id, operation, path, expected_sha256=None)` works in readonly mode:
- `list`: list one directory relative to the configured prefix; empty path lists the root. Output is bounded to 64 KiB and filtered to basic metadata. Use narrower directories if the limit is hit.
- `verify`: stat one exact object, stream its contents to an anonymous temporary file without an artificial file-size cap, check byte count, compute SHA-256, compare with an optional trusted expected SHA-256, and close the temporary file. The transfer is bounded by the object size, available disk space and configured timeout; the MCP transport may impose a shorter request timeout. No persistent download, artifact execution, upload, deletion or raw object contents returned. SHA-256 is an observed digest, not proof of authenticity.
- Reject absolute paths, traversal, empty segments, glob syntax and arbitrary CLI arguments. No environment credentials are forwarded; configure the client locally. No sandbox: trust the locally configured executable. A successful stat does not guarantee an object is immutable during transfer.
- After deployment restart the MCP and refresh its tools. Existing workspace actions are unchanged.

## Managed bench booking (opt-in; experimental)

Configure a workspace's `bench_farm` with the locally reviewed farm's absolute `client`, `python` and `hold` (lg-hold, adjacent lgplace.py), `coordinator` and `places` allowlist. No farm-specific names, addresses or credentials belong in this public repo.

- `workspace_bench`: status; reserve (exact shared place, standard priority, explicit purpose, 30–3600 s local duration); acquire only after allocation; check; renew local duration; release/cancel. Use the returned session_id. Native wait refreshes the queue while the local session remains authorized. Never force release or take over another holder.
- Uses the official lg-hold with a 45 s renewable server lease and a local sleeper that exits on local deadline, maintenance expiry/revocation or MCP process death. A server crash before lease tags are applied can still strand an untagged lock; inspect the real coordinator. Queue and handles are not restored on restart.
- `workspace_bench_run`: exact locally configured maintenance actions marked `bench_place: <approved-place>`; the regular workspace_run refuses these. Checks live holder, lease ID and deadline before/during/after execution and injects the session identity. No generic bench SSH/UART or arbitrary caller command; do not register benches as generic devices or unguarded actions. Local admin must use the farm's own bench command checks and approved recovery procedures. No hardware actions are enabled by default.
- Lease checks are advisory, not a security boundary or target-change approval. Stop on loss; a killed local SSH process does not guarantee remote jobs stopped. Do not release or resume after an uncertain device operation until a person verifies safe state. Farm monitoring can lag coordinator state. No remote infrastructure changes are made.
