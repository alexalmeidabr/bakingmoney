# Startup Health and Retry Design

## Intent

Make the Windows launcher truthful about what the installed tunnel client has verified and make a second launch useful after tunnel startup fails, without terminating or guessing about existing processes.

## Goals and constraints

- Identify BakingMoney on port 8080 through a dedicated, static JSON health contract before reusing it.
- Read tunnel-client v0.0.21 `GET /health?details=true`, require schema version 1, and inspect the `control-plane` and `mcp` component evidence instead of treating an open port or `/readyz` alone as success.
- Report the strongest verified statement only. Component observations are historical evidence and cannot prove current ChatGPT connector permissions or a new end-to-end request.
- Reuse a healthy existing BakingMoney server and launch only the tunnel. Reject an unidentified listener on either launcher port with a clear error. Never terminate a process.
- Preserve separate Command Prompt windows, path-safe argument handling, and secret loading/passing exclusively through `.env` or the child environment.

## Non-goals and anti-goals

- Do not probe or configure the ChatGPT connector, kill an old server/tunnel, expose health listeners remotely, or place the control-plane key in arguments, logs, config, tests, or committed files.
- Do not claim that liveness, readiness, or a successful poll alone proves remote MCP usability.

## Approaches considered

1. **TCP checks plus Windows process inspection.** This could compare listener command lines with expected paths, but it is Windows-specific, privilege-sensitive, and still says nothing about application health.
2. **Dedicated app health contract plus tunnel component health (chosen).** Add a static `/api/health` response to BakingMoney and validate the installed tunnel client's documented schema. This directly identifies the app and uses the strongest available tunnel evidence.
3. **Root-page fingerprint plus `tunnel-client health --json`.** This avoids a server change, but HTML is a presentation artifact and the CLI's readiness result does not establish observed stdio discovery.

## Design

`web_server.py` will expose `GET /api/health` with an exact versioned BakingMoney identity and `status: ok`. `start.py` will use bounded loopback HTTP reads that bypass proxy settings. A closed 8080 starts the server; an open 8080 is reused only when this endpoint matches exactly.

Tunnel health uses `GET http://127.0.0.1:8081/health?details=true`. A usable snapshot requires schema 1, live and ready runtime state, successful control-plane polling evidence, and same-child main-channel stdio MCP discovery with a complete tools list. Failed, malformed, unknown, or limited evidence is not accepted. Diagnostics will explain whether only the listener, runtime readiness, control-plane polling, child process, initialization, or tools discovery was observed. Even the strongest result will be described as historical tunnel evidence, not proof of current ChatGPT connector configuration or a new request.

When 8081 is closed, the launcher starts a tunnel console and waits for this evidence. When it is already open, it accepts a fully usable snapshot or reports that the occupied port cannot safely be reused; it never starts a competing tunnel or kills the listener.

