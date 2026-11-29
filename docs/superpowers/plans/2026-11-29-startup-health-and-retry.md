# Startup Health and Retry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `start.py` validate real BakingMoney and tunnel health evidence while allowing tunnel-only retries after the server is already healthy.

**Architecture:** Add a static BakingMoney health identity to the existing HTTP handler. Replace launcher TCP-only success with loopback JSON probes and explicit state classification, then branch startup based on whether each listener is absent, safely reusable, or occupied by something unusable.

**Tech Stack:** Python standard library (`http.server`, `urllib`, `json`), `unittest`, Windows `cmd.exe`, tunnel-client v0.0.21 health schema 1.

**Spec:** `docs/superpowers/specs/2026-11-29-startup-health-and-retry-design.md`

## Global Constraints

- Keep the server and tunnel in separate Command Prompt windows and preserve paths containing spaces.
- Load `CONTROL_PLANE_API_KEY` only from the environment or local git-ignored `.env`; never include it in arguments, logs, tests, or committed files.
- Never terminate a process or identify an arbitrary listener as BakingMoney.
- Do not claim current ChatGPT availability from historical local health observations.

## Review Focus

- A loopback HTTP request must ignore configured HTTP proxies and remain bounded by a short timeout.
- Malformed JSON, unsupported schema versions, missing component fields, and HTTP errors must be treated as unverified rather than crash the launcher.
- A ready stdio tunnel with MCP `not_observed` must not be reported as remotely usable.
- A fully discovered MCP snapshot with degraded control-plane polling must be rejected.
- An already healthy tunnel listener must be reused without opening another console.

---

### Task 1: BakingMoney identity and tunnel health classification

**Files:**
- Modify: `web_server.py`
- Modify: `start.py`
- Create: `test_start.py`

**Interfaces:**
- Produces: `GET /api/health`; `bakingmoney_health() -> HealthResult`; `tunnel_health() -> HealthResult`; `wait_for_health(check) -> HealthResult`.

- [ ] Write focused tests for the exact BakingMoney identity, a healthy detailed tunnel snapshot, malformed/partial snapshots, proxy-free loopback HTTP, and existing healthy tunnel reuse.
- [ ] Run `venv\Scripts\python.exe -m unittest test_start.py -v` and confirm the new tests fail for missing behavior.
- [ ] Add the static health route and minimal launcher health result/probe/classification helpers.
- [ ] Run `venv\Scripts\python.exe -m unittest test_start.py -v` and confirm the task passes.
- [ ] Commit the task.

### Task 2: Retry-safe startup orchestration

**Files:**
- Modify: `start.py`
- Modify: `test_start.py`

**Interfaces:**
- Consumes: Task 1 health classifiers and wait helper.
- Produces: `main() -> int` startup branching for absent, reusable, and unidentified listeners.

- [ ] Add tests for healthy cold startup, failed tunnel startup followed by a server-reusing retry, unrelated port-8080 listener rejection, and an occupied tunnel listener whose component health is unusable.
- [ ] Run `venv\Scripts\python.exe -m unittest test_start.py -v` and confirm each orchestration test fails for the intended missing branch.
- [ ] Update `main()` to start only missing healthy components, reject unidentified occupied ports, and print evidence-scoped status messages.
- [ ] Run `venv\Scripts\python.exe -m unittest test_start.py -v`, then the repository's full Python unittest suite, and confirm both pass.
- [ ] Commit the task and update PR #55 without merging.

