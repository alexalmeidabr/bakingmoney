# Windows launcher health

Run `py start.py` from the BakingMoney checkout. The launcher identifies the app
and reads the tunnel's local health snapshot without sending discovery requests.
It reuses existing listeners and never terminates them.

- **Verified historical evidence:** successful polling, same-child BakingMoney MCP
  initialization, complete tool discovery and accepted response delivery were
  observed. This does not certify a new ChatGPT request or connector permissions.
- **Startup complete; verification pending:** the runtime is live and ready, but
  its first poll is still awaiting success without a recorded failure, or MCP
  discovery has not been observed. A newly initialized session can have no new
  `tools/list` observation even while responses are being delivered. Keep the
  tunnel open; missing observations alone do not require restarting it. The
  launcher returns zero but does not label the remote path verified. Rerunning
  the launcher later only rechecks the observations.
  Unobserved delivery requires a details object with the `not_observed`
  disposition, integer zero activity/delivery/failure counters, and no prior
  acceptance or completion timestamps. Missing or contradictory details are errors.
- **Error:** missing identity, unsupported/malformed health data, degraded polling,
  a stopped MCP child, incomplete/limited discovery evidence, or failed delivery
  still prevent verification and return a nonzero exit code. A first poll past
  its reported deadline is not classified as pending.

The default startup wait is 30 seconds; the tunnel can report a 30-second long
poll with a 35-second deadline. Expiry of the launcher's wait alone does not
establish that the tunnel failed. No timeout increase or active connector probe
is needed to distinguish pending evidence from an error.

For diagnosis, run while the tunnel is open:

```powershell
curl.exe --noproxy "*" "http://127.0.0.1:8081/health?details=true"
```

A successful ChatGPT MCP tool call confirms that particular request worked. Its
success does not replace the launcher's separate discovery evidence checks.

## HTTP 409: MCP server is not initialized

`mcp_initialization_required` / JSON-RPC `-32002` with origin `tunnel-client`
is a stdio protocol handshake rejection. It does not mean the BakingMoney HTTP
server is down or busy. In tunnel-client v0.0.21, legacy operational requests
are rejected before reaching the bridge until both `initialize` succeeds and
`notifications/initialized` is delivered. A later `initialize` resets that gate.
Self-contained modern protocol requests use a separate path, so successful
reads or journal writes do not establish readiness for every other request.

The generated config enables `mcp.stdio_send_initialized_notification: true`.
The tunnel sends the notification after a successful initialize response,
before returning that response upstream; a late duplicate notification is
suppressed. This uses the tunnel's supported compatibility option, preserves
the initial handshake requirement and does not retry application writes.
See the [v0.0.21 transport implementation](https://github.com/openai/tunnel-client/blob/714f2d67844b660af25754f1d19b0360b346b13b/pkg/mcpclient/serialized_forwarding_transport.go)
and its [initialization regression tests](https://github.com/openai/tunnel-client/blob/714f2d67844b660af25754f1d19b0360b346b13b/pkg/mcpclient/stdio_initialization_test.go).

After updating to this fix, let active operations settle, close the existing
**MCP Tunnel** window once, and run `py start.py`. The running application can
stay open. Config generation does not reconfigure a tunnel already running;
the launcher deliberately reuses it. Avoid an environment override setting
`MCP_STDIO_SEND_INITIALIZED_NOTIFICATION=false`.

The December 26 GOOGL challenge report recorded this exact rejection during
archive publication while other operations succeeded. An isolated regression
with the installed v0.0.21 binary reproduces it with a running child after
reinitialization without the notification; the generated corrected config
allows named and generic uploads after each initialize. The incident's precise
trigger (for example, another connector initialization or a child restart)
cannot be established from the challenge report alone. Server load is not
evidenced as its cause.

If the error recurs, capture `/health?details=true` and export the recent local
redacted logs **before restarting**:

```powershell
curl.exe --noproxy "*" -fsSJO "http://127.0.0.1:8081/api/logs/export?minutes=30"
```

Keep the request ID, error origin/code, child generation and initialize epoch
with the incident. Logs may contain project details; share only what is needed.
Reconcile an uncertain archive write by its manifest and exact file readback
before replaying the same bytes. Preserve blocked workflow outputs and resume
verified work; a transport recovery is not grounds to restart the analysis or
save a duplicate valuation.

The real-binary regression is opt-in and uses only a local in-memory control
plane and a fake API boundary:

```powershell
$env:BAKINGMONEY_TUNNEL_CLIENT_TEST_EXE = "$HOME/Documents/tunnel-client/tunnel-client.exe"
python -m unittest test_tunnel_initialization -v
```
