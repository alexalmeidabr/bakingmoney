# Local ChatGPT subscription controller

The optional Windows controller runs **one authorized supervised read-only author**
per invocation. On the second research launch you may also authorize one
isolated coordinator turn as described below. The controller does not start
with the web server. No endpoint, MCP tool,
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

## Resolve issues within an assignment

The controller can give each author private validation feedback during the
original turn. This option uses one experimental dynamic tool on the local
ChatGPT desktop app server. It makes no paid API requests. Use matching builds
and a fresh, authorized, read-only assignment. Check that the supervised plan
advertises `draft_checks` as `review_draft_checks_v1`. Existing launches keep
their previous behavior without the flag. This is a local drafting aid. It adds
no journal policy, adoption event, retry permission or new execution slot.

```powershell
python -I -B tools/subscription_controller.py launch RUN_ID evidence_assembler --root PRIVATE_FOLDER --file PREPARE.json --execute --resolve-drafts
```

Include the flag on each fresh launch. With `--coordinate-research`, the
second launch also enables checks for the coordinator. A separately authorized
new coordinator can use the same flag with `tools/subscription_research.py`.
Do not add the flag during reconciliation. A positively identified empty
waiting reservation retains the original option. If the desktop protocol
cannot provide the tool, inspect the existing thread and reservation before
any further action. Never resend a committed turn.

The author investigates the disputed data and checks its own proposed final
text. Each turn allows one check and up to two further checks, with a 512 KiB
limit per draft. Keep complete inputs and outputs. A large assignment must
fit both the full response and any repeated draft text in the host context.
The service can consume more subscription capacity and time for drafting.
A model can skip an advisory tool. Every returned original still faces
the ordinary final checks even when the draft was valid.

| Assignment | What the private check covers |
| --- | --- |
| Evidence assembler | Contracted JSON, identity, draft claims, history and cash bridge arithmetic |
| Omission auditor | Original coverage, findings and source references |
| Research coordinator | Both original passes, candidate structure and finding dispositions. Missing page-open signals prompt a reminder during drafting. Final host readback remains mandatory. |
| Independent verifier | Binding and claim coverage. Negative verdicts and correction requests must be retained. |
| Three variable reviewers | Own role, score-blind identity, complete predecessor coverage and required reasoning |
| Five scenario authors | Own original and companion, scenario identity, model arithmetic and run hash |

If the problem concerns a different author's sealed input, identify it with
sources and affected conclusions. Never revise that input. A verifier's
eligible correction request follows the existing [bounded evidence correction
procedure](evidence-correction.md) when already adopted. The coordinator must
use the [continuation procedure](review-continuation.md) for material input
changes. These require the original archive, independent revalidation, budgets
and a trusted adapter for automatic dispatch. Other unresolved objections go
to adjudication. This feature cannot launch another author or clear a block.

The controller saves each check before replying, compares its thread, turn,
call, arguments and result to the host transcript, and preserves the records
inside the archived response. Treat all drafts as confidential peer answers.
Only the author's separate final message can become a checkpoint. An explicit
draft objection or exhausted check budget cannot be silently replaced by a pass.
The terminal reports the check number and outcome. Author progress messages
are best effort and contain no draft content. A lost status update confers no
permission to retry. The graph shows the next handling step for recorded
supervised blockers. None of these observations proves reading or approval.

### Private lead and economic challenge checks in Work

These two roles remain outside subscription author dispatch. While preparing
the original, use the same private working folder and original pinned inputs.
The following local command reads one draft and writes an immutable diagnostic.

```powershell
python -I -B tools/review_prepare.py draft --root PRIVATE_FOLDER --file PLAN.json --output CHECK.json
```

The plan contains exactly `role`, `input` and `draft`. Both file references
are the usual path, SHA-256 and byte-count receipts. For `lead`, use the
original blind input with its variables and a draft containing `lead`,
`key_variables` and `removed_variables`. For `economic_challenger`, use the
pre-challenge `economic_review` and `source_manifest` together in the input,
and the standalone challenge object in the draft. The local helper checks
coverage against the supplied context. Final validation derives the actual
context independently. Preserve each draft and report in the private assignment.
The helper has no host counter or dispatch access. Keep the same three-check
limit within the assignment and preserve any unresolved issue for adjudication.

## Operator sequence

1. Follow [the supervised procedure](work-supervisor.md), including explicit
   authorization, source and capability checks, policy adoption, real host
   capacity, current Base, prior save checks and independent reading obligations.
   Do not migrate existing reviews. Use the existing lead, preflight, economic
   challenge and dry-run procedures. For verifiers first follow [verifier dispatch](verifier-dispatch.md).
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

## Reading a stopped return

After verifying the exact thread, prompt, activation and terminal event, the
controller archives the original response and host receipt. Check the stage
with `plan` and inspect the graph details. The journal keeps a bounded reason.
The archived response retains the complete answer.

| Observation | Meaning and operator action |
| --- | --- |
| Final author message begins with the standalone token `HOLD` | `analytical_validation`. Inspect the stated objection and preserve contrary evidence. Use the existing explicit resolution procedure. |
| Invalid file map, invalid contracted JSON or unusable return | `malformed_output`. Inspect the original and contract. Do not repair the answer by hand or treat it as a transport failure. |
| Verified failed or interrupted turn | `infrastructure_interruption`. Check the original host and existing stop procedure. |
| Host finished, awaiting reconciliation | A bound finish was recorded before a checkpoint or block. Reconcile only the original activation in its original folder. |
| Originals archived, awaiting validation | The complete bundle arrived. Continue the required independent review. |

The journal stage can remain open while the graph shows a finished host.
A missing receipt, a timeout or a lost acknowledgement cannot prove termination.
A hold creates no candidate, resets no budget and grants no retry. If a peer is
still working, preserve its own return separately. The research watcher stops
on the objection and the coordinator cannot accept a partial pair. Historical
journals are never rewritten by viewing them.

For an author HOLD, inspect `author_objection` in the stage plan. The blocker
links the activation, lease, terminal proof and complete response. A late
objection remains visible alongside any earlier operational failure. If the
block update was lost, reconcile the original activation first. A local
`observe_terminal` confirms only the host stop. Retry and invalidation also
require explicit `resolve_blocker` for the recorded ID with a reason and
archived supporting evidence under the [continuation policy](review-continuation.md).
Follow the existing explicit adoption procedure if needed. No policy is
adopted automatically. Resolution preserves the original and grants no extra
attempts or analytical acceptance.

Use the same controller and server build. The pinned dispatch determines the
format of every file. The controller checks all outputs for valid UTF-8 and
canonicalizable JSON where required before writing any contracted output.
Checkpoint, recovery and downstream checks repeat validation against the
archived originals. A malformed coordinator response also stops the handoff
with `malformed_output`. A valid analytical objection and an interrupted
execution retain their separate classifications.

## Automatic research handoff (optional)

For an explicitly authorized **full, supervised, read-only** review, install
the same controller and BakingMoney build and restart the app before the review.
Check that the plan advertises `research_coordination` as `subscription_research_v3`.
Allow capacity for one additional ChatGPT subscription turn. This option
works while the local process stays open. It cannot wake a closed chat or
restart itself after sleep or shutdown.

Use the same pinned inventory for both independent assignments. Each needs
one original JSON answer, all mandatory dependencies and the complete output
contract. Include `growth_trajectory.json` and `cash_reconciliation.json` as
assembler companions. Confirm the full combined package fits before opting in.
Keep three distinct private folders. Launch the first author normally.
Once it has activated, use the fresh revision for the second author's spec.
For example, with the omission auditor second and a new empty COORD_PRIVATE folder, run

```powershell
python -I -B tools/subscription_controller.py launch RUN_ID omission_auditor --root AUDIT_PRIVATE --file AUDIT.json --coordinate-research COORD_PRIVATE --execute
```

The second controller checks the journal at its own checkpoint and then
every ten seconds for up to one hour while waiting for the other checkpoint.
Either author may finish first. A sealed return is shown as awaiting
validation. Host time comes from authenticated milestones when available.
The underlying stage remains open until its review is accepted.

Before dispatch the controller checks all eight coverage topics, original
findings, the dated draft and its claim ledger. For automatic coordination,
the assembler receives the history contract in its original assignment.
Both JSON companions need company, cutoff, `limitations`, and sourced rows
with period, units and location. Explain any short history in `limitations`
using one nonblank string or a nonempty array of nonblank strings. The
controller preserves the supplied format and identifies invalid entries
by their zero-based index. Growth observations distinguish reported
and derived figures. Each cash bridge must reconcile operating cash less
investment to unadjusted FCF, then signed adjustments to adjusted FCF.
Include the separate owner-cash estimate and basis. Keep all other required
methodology detail. A placeholder or a failed check holds automatic work.
Never rewrite existing originals to meet this contract.

Only after both exact bundles arrive does the controller reconstruct and
verify the common package. It claims the pair in the journal before sending
one isolated research coordinator turn. That turn must review the originals,
reopen sources, check cash and growth, and address each finding. A hold,
missing originals, stale Base, a changed assignment or conflicting evidence
stops automatic progression. Inspect the archived result. Never infer that
an author read a document from a checkpoint or search event. The coordinator
must provide structured dispositions, including separate growth and cash
reviews. Each companion review, finding and source check must include an
explicit discrepancies array. Each issue needs a resolved status and
evidence-based treatment, or the coordinator must hold. These explanations
do not resolve journal objections. Every referenced source needs a matching
page open or find action in the returned host history. Missing action details, a failed search or
unresolved dispositions hold the handoff for inspection. These checks do
not establish the truth of a claim.

Success archives the coordinator response, candidate and matching structural
preflight, then completes the two handoffs with their existing leases.
**Stop at independent verification.** Inspect the candidate, pin the cited
passages and follow verifier-dispatch.md. Preparation and activation compare
the complete verifier input against the archived candidate. A bounded
correction must use its explicitly recorded successor. No verification
verdict, finding resolution, scenario work, approval or save is automated here.

### Attaching to an authorized pair or recovering after disconnection

Plan first. Planning does not open a model thread.

```powershell
python -I -B tools/subscription_research.py RUN_ID
```

For two activated authors that have no coordinator claim, the following
command watches that exact pair and may send its first coordinator turn.

```powershell
python -I -B tools/subscription_research.py RUN_ID --pair EXACT_PAIR --root COORD_PRIVATE --execute
```

After a claim, use the same local account and original coordinator folder.
Read the existing thread only, or finish any missing journal completions
from the verified result. An uncertain dispatch, missing terminal proof or
a blocked result requires inspection. Never launch another copy.

```powershell
python -I -B tools/subscription_research.py RUN_ID --pair EXACT_PAIR --root COORD_PRIVATE --execute --reconcile
```

After commitment, manual completion and direct activity edits cannot bypass
the coordinator. Before waiting, the controller archives the original start
and binds the exact turn in the journal. If the start reply was lost, only a
single matching host turn with the original prompt and confirmed terminal
event can supply the missing binding. Reconciliation checks the start and terminal
observations against host readback. Conflicting observations remain held.
Until the original stop is confirmed, ordinary cancellation, retry and
invalidation are held. If you intend to cancel, collect the existing turn
without authorizing either handoff, then request cancellation at the fresh
revision. This is a terminal hold for the pair. Do not use it to resume.

```powershell
python -I -B tools/subscription_research.py RUN_ID --pair EXACT_PAIR --root COORD_PRIVATE --execute --reconcile --collect-only
```

A blocked or failed author still permits receipt-only collection for the
same pair. This leaves both stages and all failures unchanged.
A previously cancelled journal can only collect late evidence. It stays
closed. If the original turn cannot be confirmed, preserve the claim and
investigate the original host. Never infer a stop or resend.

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

Run `python -B -m unittest test_subscription_controller test_subscription_research` from the checkout.
The tests use disposable loopback databases and a synthetic host. They exercise
the CLI and archive, interruption, recovery, overlapping authors and rejection
paths. They do not establish live model capacity, reading, research quality,
or deployment readiness. Validate the integrated controller on a separately
authorized synthetic subscription exercise before company use.

The [Cedar Quay fictional release](../tests/fixtures/subscription_research.json)
provides two standalone quarters in USD millions. Run the positive handoff
and the original negative control with

```powershell
python -B -m unittest test_subscription_research.ResearchTests.test_consistent_synthetic_release test_subscription_controller.Integration.test_explicit_hold
```

The positive test reconciles segment and consolidated profit, tax, operating
cash, capex, the restructuring adjustment, owner cash, closing cash and
dilution. It also checks that changing only the tax note by 0.942 million
breaks the reconciliation. Two synthetic authors and a synthetic coordinator
exercise the real loopback handoff and candidate preflight. Success stops at
`awaiting_verifier`. The test URL and web events are mocks.

For a separately authorized subscription exercise use a **new** disposable
journal, archive and private folders. Never reuse the previous held exercise.
Use the release alone as the fictional source, without test answers. Pin the
exact bytes and a publicly readable URL at the reviewed commit, for example
`https://raw.githubusercontent.com/alexalmeidabr/bakingmoney/<full-commit-sha>/tests/fixtures/subscription_research.json`.
Verify accessibility and byte equality first. Use source ID `q3-release`,
publication date 2026-11-25 and synthetic cutoff 2026-11-30. These dates
describe the example only. Keep the actual host and tool evidence separate.
Require independent native web access to the exact source, all eight audit
topics, complete contracts and both historical companions. Stop if access
fails or a conflict remains. Never substitute the offline test events.
