# v0.2.0 infrastructure milestone

Before migration create a generic password in macOS Keychain Access (login keychain), item name macbook-mgmt-runtime, account name equal to the output of whoami, password the existing tunnel runtime key. Do not put the key in shell history or Git. macOS may prompt to allow /usr/bin/security access; grant only if appropriate. The tunnel process receives the key in its environment; local processes with sufficient privileges may access it.

From the existing checkout:
1. git pull --ff-only
2. ./install.sh (preserves devices.yaml; regenerates both agent plists but does not restart)
3. ./devmcp mode readonly
4. Stop only the old screen: screen -S macbook-mgmt -X quit (if present). Verify port 8082 no longer listening. Do not stop other profiles.
5. ./devmcp restart
6. ./devmcp status; ./devmcp test; ./devmcp doctor

Both agents use RunAtLoad and KeepAlive while loaded. stop unloads both, revokes maintenance. Agents may start at subsequent login because plists remain in LaunchAgents. Existing profile macbook-mgmt must be present; no new tunnel or ChatGPT app required. If start fails, inspect logs; a partial start can leave server loaded. Rollback: ./devmcp stop, git switch --detach 7549521, ./install.sh, remove only ~/Library/LaunchAgents/local.device.mcp.tunnel.plist, ./devmcp start, launchctl kickstart -k gui/$(id -u)/local.device.mcp, restart old tunnel manually with runtime key.

Scope: infrastructure, local smoke test, TTL unit test. Persistent SSH, SFTP, per-device permissions, remote process cancellation and UART hardware testing remain deferred. Existing SSH/UART tool schema unchanged. TTL unit test is not a live 15-minute integration test. Audit behavior unchanged. See original README security caveats.
