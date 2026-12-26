# Windows launcher and MCP recovery

Run `py start.py` from the BakingMoney checkout. The launcher checks the app
identity, its stateless MCP endpoint and the tunnel's local health snapshot.
It reuses compatible listeners and never terminates them.

The generated tunnel config binds the main channel to
`http://127.0.0.1:8080/mcp`, served by the existing BakingMoney app. No separate
stdio child or persistent MCP session is needed. Tool names, schemas, API
allowlists, size limits and application validation remain the same. The local
envelope accepts only loopback peers and local Host headers, rejects browser
Origins and bounds request bodies. It delegates each operation once to the
existing API; API admission, business leases and backup exclusion apply there.

## First update from the stdio transport

Let active operations settle. After pulling this update, close the existing
**BakingMoney Server** and **MCP Tunnel** windows once, then run `py start.py`.
The app must reload the new endpoint and the tunnel must reload its generated
configuration. No executable replacement or connector/tool schema change is
required for the tested tunnel-client v0.0.21.

The launcher rejects an old app missing `/mcp/health` or a tunnel still using
stdio, with restart guidance. Rewriting the config alone cannot reconfigure a
running tunnel. Remove environment overrides such as `MCP_COMMAND` or
`MCP_SERVER_URL` that select a different transport/target.

## Health evidence

- **Local endpoint available:** `/mcp/health` returns the exact BakingMoney
  stateless transport identity. This is a local check, not an end-to-end call.
- **Startup complete; remote verification pending:** the runtime is live and
  ready and its HTTP MCP startup probe succeeded. Tunnel-client v0.0.21 does
  not observe forwarded discovery for HTTP (`same_child_evidence_unavailable`),
  so the launcher deliberately keeps full remote-path verification pending,
  even after successful calls. Missing discovery observations alone are not a
  reason to restart. A successful ChatGPT MCP call confirms that request worked.
- **Error:** missing identity, incompatible transport, unsupported/malformed
  health data, failed HTTP probe, degraded polling or failed response delivery
  prevents startup verification. The launcher never labels these as pending.

The first control-plane poll may still be in flight during the default
30-second startup wait. An unknown first poll with no recorded failures is
pending only within its reported deadline. Unobserved response delivery needs
explicit zero counters and no prior acceptance/completion. Failed or malformed
evidence remains an error. Historical delivery does not certify connector
permissions or a new operation.

```powershell
curl.exe --noproxy "*" "http://127.0.0.1:8080/mcp/health"
curl.exe --noproxy "*" "http://127.0.0.1:8081/health?details=true"
```

## Interrupted connections and the original HTTP 409

The December 26 GOOGL challenge report recorded `mcp_initialization_required`,
JSON-RPC `-32002`, origin `tunnel-client`, during archive publication while
other operations succeeded. This is a stdio protocol gate, not evidence that
the BakingMoney HTTP server was down or busy. The incident report alone does
not establish what reset or omitted its handshake.

The stdio notification option alone was insufficient: a restarted child needs
a fresh initialize, and modern reads can succeed while legacy uploads remain
blocked. The replacement stateless HTTP binding removes that generation-bound
gate. Once the app endpoint returns after a restart, a retained connector can
make modern reads and legacy uploads without a new initialize. The installed
binary regression covers this with the same tunnel and no tool refresh.

An operation interrupted while the endpoint is unavailable still fails. An
uncertain write is reported and **never automatically replayed**, including
when the API returns HTTP 409/502. Reconcile its manifest/version and exact file
readback before resending. Preserve blocked workflow outputs and resume verified
work; recovery must not restart analytical authors or save another valuation.

Capture the health snapshot and recent redacted logs before restarting when
investigating an unexpected transport failure:

```powershell
curl.exe --noproxy "*" -fsSJO "http://127.0.0.1:8081/api/logs/export?minutes=30"
```

The real-binary regression uses only a local in-memory control plane and an
isolated app/API boundary. It checks endpoint restart with retained caller
state, concurrent named/generic uploads and an uncertain write recorded once.

```powershell
$env:BAKINGMONEY_TUNNEL_CLIENT_TEST_EXE = "$HOME/Documents/tunnel-client/tunnel-client.exe"
python -m unittest test_mcp_http test_tunnel_initialization test_start -v
```
