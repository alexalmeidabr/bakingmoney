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
