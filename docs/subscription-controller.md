# Local ChatGPT subscription controller

The optional Windows controller runs **one authorized supervised read-only author**
per invocation. It does not start with the web server. No endpoint, MCP tool,
scheduler, model message or review event can invoke it. It cannot change a
valuation, approve a proposal, retire a finding, adopt a policy, retry a stage,
raise an execution budget or wake the original Work conversation.

Use a trusted local machine and Codex desktop installation, Python 3.11+ and
a signed-in ChatGPT account. The controller starts a private stdio app server,
requires ChatGPT authentication, checks the visible default model and verifies
a fresh read-only thread. API key and provider overrides cause a hold.
It disables MCP servers, apps, hooks, plugins, shell, memories, project file
injection and delegation for this process. A profile containing global
`AGENTS.md`, `AGENTS.override.md` or custom instruction settings is refused
because these can supply context outside the pinned package. Use a clean
ChatGPT profile and keep it stable. The controller does not change settings
or copy authentication files. Native public web search is enabled
for independent research. The complete package goes to the signed-in service
and Codex retains the thread locally. Only use approved inputs. Keep each
author's private working folder outside the repository and out of shared
folders. Treat the working folder, host history and managed archive as
sensitive. Never include credentials.

## Operator sequence

1. Follow [the supervised procedure](work-supervisor.md), including explicit
   authorization, source and capability checks, policy adoption, real host
   capacity, current Base, prior save checks and independent reading obligations.
   Do not migrate existing reviews. Use the existing lead, preflight, economic
   challenge and dry-run procedures. This tool is limited to the independent
   author stages. For verifiers first follow [verifier dispatch](verifier-dispatch.md).
2. Inspect the current queue. Planning contacts only the loopback journal.
   Use the actual authorized run ID and stage in place of these placeholders.

   ```powershell
   python tools/subscription_controller.py plan RUN_ID evidence_assembler
   ```

3. Prepare the existing review_control **prepare_assignment** spec, omitting
   agent_id. Include the current expected_revision, unique event_id and report
   name, full dispatch plan, additional pins, kinds, and required source captures.
   Use UTF-8 dependencies and JSON or text outputs. Review every file and
   confirm the entire assignment fits the host. Never trim required context.
   Use a new folder for each generation. Do not separately reserve or activate.

   ```powershell
   python tools/subscription_controller.py launch RUN_ID evidence_assembler --root PRIVATE_FOLDER --file PREPARE.json --execute
   ```

   The waiting thread ID becomes the author ID. The controller uses the existing
   transfer checks, independently reads the accepted dependencies, and writes
   the exact binding and prompt digest before committing activation. Only the
   process that commits a fresh activation may send the turn. Watch the
   journal for activation before planning another ready author against a fresh
   revision. Never send a peer's answer. Hosts can overlap without a shared
   thread, prompt history or model workspace. Concurrent revision conflicts hold.
   Full controller responses are protected peer answers, including historical
   responses and copies. Never add one to an independent peer's inputs.
4. An accepted response maps each contracted filename to its full text string.
   The controller preserves the returned messages, writes original file bytes
   without reformatting, and uses the existing handoff and checkpoint path.
   A bundle only establishes delivery. Check the original files promptly,
   independently verify the research and mandatory reading, and follow all
   existing validation and completion gates. Five scenario authors remain
   mandatory. A HOLD, invalid file, missing companion or insufficient evidence
   needs review. No substitute answer or automatic second turn is generated.

## Waiting reservation after a preparation conflict

First run `plan` again. If the assignment is still reserved without an
activation, use the same private folder, account and exact lease. This
command can send the **first** turn and requires the original authorization.

```powershell
python tools/subscription_controller.py continue-waiting RUN_ID evidence_assembler --root PRIVATE_FOLDER --lease EXACT_LEASE --execute
```

The controller checks the local waiting record, original dispatch report and
current lease. It reopens only the exact empty thread with the same model
and rechecks isolation and all dependencies. The server validates the fresh
revision, budget and eligibility before committing activation. An active,
occupied or missing thread cannot be replaced. If the host cannot establish
the original waiting state, use the existing reservation reconciliation
procedure. Never infer non-delivery from a lost reply.

## Disconnects and stops

During a confirmed running turn, Ctrl+C requests an interrupt for that thread
and turn. Acknowledgement, timeout, server exit and an empty thread cannot
prove termination. Use plan to find the current activation. After a lost
response or restart, keep the same folder and account. Reconcile only the
exact activation after verifying host availability.

```powershell
python tools/subscription_controller.py reconcile RUN_ID evidence_assembler --root PRIVATE_FOLDER --activation EXACT_ID --execute
```

Reconciliation reads the host without dispatching. It can write verified
receipts and checkpoint the original answer in BakingMoney. The sole stored
turn must match the committed prompt, binding, package and known turn ID.
If the acknowledgement was lost, the exact single matching host turn can
supply the missing ID. Missing local intent, missing host history, conflicting
IDs or uncertain delivery require manual investigation. Never resend. A
waiting reservation without activation follows the separate procedure above.
Recover infrastructure holds under the existing policies.

A matching completed response can checkpoint an explicitly recoverable blocked
or failed assignment without clearing its failure or advancing validation.
Analytical failures remain held. If a bundle already exists, reconciliation
reads its manifest and compares every contracted file byte for byte with the
host response. The journal also checks the bound terminal receipt, its pinned
response and every authored file at checkpoint, recovery, completion and
consumption. This includes manually submitted bundles. The separate administrative
handoff must identify the same dispatch and files. Any difference requires
investigation. Preserve both originals. Keep all author messages private from
independent peers, including extracted or reformatted copies and partial answers.

The controller records available host start evidence on the bound start
notification, before waiting for completion. An in-progress readback can recover
the start marker without manufacturing a finish. A second app server can report
an interruption while the owner is still running. A thread status or timestamp
alone cannot establish a stop. The controller checks the owner's matching
completion notification against readback. After restart it checks the exact
thread's persisted start and terminal events under the same Codex profile's
sessions directory. It does not upload the session log. Missing or conflicting
proof holds reconciliation before writing a terminal receipt or response.
Older receipts without that proof cannot release a subscription assignment.
Missing times stay unknown. Keep the
returned terminal pin for the existing stopped-author procedure where needed.
Verify its origin independently against the original host. A terminal receipt
does not by itself authorize release, resolution, replacement or a retry.
An interrupted or failed turn exits with a hold. After an archive or journal
conflict, inspect actual state before repeating reconciliation.

## Synthetic checks

Run `python -B -m unittest test_subscription_controller` from the checkout.
The tests use disposable loopback databases and a synthetic host. They exercise
the CLI and archive, interruption, recovery, overlapping authors and rejection
paths. They do not establish live model capacity, reading, research quality,
or deployment readiness. Validate the integrated controller on a separately
authorized synthetic subscription exercise before company use.
