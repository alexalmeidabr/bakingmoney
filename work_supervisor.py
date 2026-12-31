"""Supervised Work queue. The journal is the only durable scheduler state.

No browser/session control, network dispatch, author simulation or model calls.
Rebuild the queue from the same revision after restart, never from a UI timer.
"""
import base64
import hashlib
import json
import re
from pathlib import Path

from agentic_review_provenance import canonical_hash
from economic_contract_compatibility import required_dependencies as economic_dependencies
from economic_review import METHOD_FILES
from evaluation_archive import CHUNK_BYTES
from review_continuation import check_budget, check_gate, check_host_certainty, required_dependencies
from review_correction import check_gate as correction_gate, current
from review_preparation import _json, DISPATCH_ROLES
from review_recovery import RECOVERABLE_FAILURES, binding, check_file, pins, validate_upload
from review_reservations import AUTHOR_STAGES, activation_evidence, matching_author_activity, used
from review_runs import RunConflict, STAGES
from review_workflow import dependent_activities, execution_timings, receipt, stage_node_id, timing_markers

VERSION = 'work_supervisor_v1'
SCENARIOS = tuple(STAGES['scenario_validation'])
VARIABLES = tuple(STAGES['lead'])
SEARCH = tuple(STAGES['evidence_verifier'])


def global_hold(run, *, deciding_challenge=False, allow_research=False):
    if run.get('abandonment') or run['status'] in {'completed','cancelled','historical'}:
        return 'Review closed'
    if run.get('restore_reconciliation_required'):
        return 'Reconcile restored state first'
    infra = run.get('infrastructure_recovery')
    if infra and infra.get('state') != 'resolved_manually':
        return 'Infrastructure recovery pending'
    try:
        check_host_certainty(run, allow_research=allow_research)
    except RunConflict as exc:
        return str(exc)
    if run.get('fresh'):
        from fresh_review import hold
        return hold(run)
    if not deciding_challenge and run.get('targeted'):
        from targeted_review import hold
        return hold(run)
    if not deciding_challenge and run.get('review_kind') == 'challenge' and not run.get('challenge_decision'):
        return 'Record the independent challenge disposition first'
    return None


def check_activities(run):
    for activity in run.get('activities', {}).values():
        if activity.get('historical'):
            continue
        if activity.get('failure', {}).get('kind') == 'analytical_validation':
            raise RunConflict('Resolve the analytical finding before proceeding')
        if activity.get('status') == 'completed':
            continue
        if (activity.get('kind') == 'agent' or activity.get('phase') == 'economic_challenge'
                or (activity.get('stage') == 'scenario_validation'
                    and activity.get('status') in {'failed', 'blocked'})):
            raise RunConflict('Complete or resolve outstanding review activities first')


def has_record_content(raw):
    """Exclude blank documents and empty JSON placeholders without imposing a report schema."""
    try:
        text = raw.decode('utf-8-sig').strip()
    except UnicodeDecodeError:
        return bool(raw.strip())  # Binary supporting documents retain their exact receipt.
    if not text or text == 'null':
        return False
    if (text[0], text[-1]) in {('{', '}'), ('[', ']')}:
        return bool(text[1:-1].strip())
    if text.startswith('"'):
        try:
            return bool(json.loads(text).strip())
        except json.JSONDecodeError:
            pass  # A plain text report can start with a quotation.
    return True


def review_document_hashes(run):
    documents = {run['input_hashes'][name] for name in METHOD_FILES}
    if run.get('fresh_policy'):
        documents.add(run['fresh_policy']['sha256'])
    if run.get('targeted_policy'):
        documents.add(run['targeted_policy']['sha256'])
    support = run.get('supporting_hashes')
    documents.update((support if support is not None else supporting_hashes()).values())
    for key in ('continuation', 'evidence_correction', 'economic_contract', 'verifier_dispatch'):
        if run.get(key):
            documents.add(run[key]['document']['sha256'])
    return documents


def prior_evidence_inputs(archive, run):
    """A review answer remains a review answer even before sealing or after retirement."""
    excluded = set()
    files = archive.get(run['symbol'], run['id'])['files']
    roles = SEARCH + ('evidence_verifier',)
    states = [run['stages'][role] for role in roles]
    states.extend(h['state'] for h in run.get('stage_history', []) if h['stage'] in roles)
    for state in states:
        sealed = {p['path']: p for p in state.get('output_bundle', {}).get('files', [])}
        for item in state.get('output_contract', {}).get('outputs', []):
            if item['kind'] != 'output':
                continue
            archived = sealed.get(item['path']) or files.get(item['path'])
            if not archived:
                continue
            pin = {k: archived[k] for k in ('path', 'sha256', 'bytes')}
            raw = check_file(archive, run, pin)
            excluded.add(pin['sha256'])
            try:
                report = _json(raw)
                answer = report.get('output') if isinstance(report, dict) else None
                for value in (report, answer):
                    if isinstance(value, (dict, list)):
                        excluded.add(canonical_hash(value))
                    if isinstance(value, dict) and isinstance(value.get('draft_pack'), dict):
                        excluded.add(canonical_hash(value['draft_pack']))
            except ValueError:
                # Interrupted or non-JSON originals still have a byte identity.
                continue
    for item in run.get('stage_history', []):
        stage, state = item['stage'], item['state']
        if stage not in SEARCH and stage != 'evidence_verifier':
            continue
        if state.get('input_hash'):
            excluded.add(state['input_hash'])
        pin = state.get('package', {}).get('input')
        if stage == 'evidence_verifier' and pin:
            candidate = _json(check_file(archive, run, pin))
            excluded.add(canonical_hash(candidate['core_evidence_pack']))
    for amendment in run.get('continuation', {}).get('amendments', []):
        for key in ('prior_pack', 'proposed_pack'):
            excluded.add(canonical_hash(_json(check_file(archive, run, amendment[key]))))
    return excluded


def check_source_bytes(run, pin, raw, excluded_json):
    """Exclude known review inputs without claiming to verify the source's facts."""
    if not has_record_content(raw):
        raise ValueError('Nonempty archived source bytes required for each factual change')
    documents = review_document_hashes(run)
    inventory = run['stages']['evidence_assembler'].get('input_hash')
    digest = json_digest(raw, pin, interrupted=True)
    if (pin['sha256'] in documents or supporting_digest(raw) in documents
            or pin['sha256'] in excluded_json or digest in excluded_json or (inventory and digest == inventory)):
        raise ValueError('Review documents, peer answers and candidate inputs cannot serve as source evidence')


def check_host_measurement(archive, run, target, event):
    """Validate the original execution record against the current invocation, even on local calls."""
    from review_recovery import same_binding
    activity = target['id'] if target['origin'] == 'activity' else None
    expected = binding(run, target.get('stage'), activity)
    source = {'host_receipt': 'host_controller', 'tool_receipt': 'tool'}[event['source']]
    found = None
    for pin in event['artifacts']:
        raw = check_file(archive, run, pin)
        try:
            record = _json(raw)
        except ValueError:
            continue  # Supplemental files are checked, but cannot establish host time.
        if not isinstance(record, dict) or 'host_event_id' not in record:
            continue
        identity = record['host_event_id']
        if (found is not None or not isinstance(identity, str) or not identity.strip()
                or record.get('receipt_source') != source or record.get('milestone') != event['milestone']
                or type(record.get('occurred_at')) not in (int, float)
                or record['occurred_at'] != event['occurred_at']
                or not same_binding(record.get('binding'), expected)):
            raise RunConflict('Require one matching host measurement record')
        if event['milestone'] == 'host_finished':
            from subscription_evidence import check_terminal
            check_terminal(run, expected, record)
        found = identity
    if not found or any(marker.get('host_event_id') == found and marker['source'] == event['source']
                        for markers in run['execution_measurements'].values() for marker in markers.values()):
        raise RunConflict('A distinct archived host measurement event is required')
    return found


def check_record(archive, run, artifacts, label, *, exclude_documents=False):
    # Verify every receipt even after finding a usable document.
    found = False
    documents = review_document_hashes(run) if exclude_documents else set()
    for pin in artifacts:
        raw = check_file(archive, run, pin)
        if documents and (pin['sha256'] in documents or supporting_digest(raw) in documents):
            continue
        found = found or has_record_content(raw)
    if not found:
        raise RunConflict(f'Nonempty {label} required')


def check_challenge_decision(store, run, reviewers, artifacts, decision):
    """Check durable reviewer evidence at the irreversible disposition boundary."""
    hold = global_hold(run, deciding_challenge=True)
    if hold:
        raise RunConflict(hold)
    require_current(store, run)
    # An independent resolution releases only its named hold. The remaining
    # assignments still have to finish before the next targeted decision.
    if decision not in ('re_evaluate', 'resolve_targeted_hold'):
        check_activities(run)
    if any(a['agent_id'] != a['agent_id'].strip() for a in reviewers):
        raise RunConflict('Require exact independent challenge reviewer IDs')
    from review_recovery import check_archive_identity, read_bundle
    try:
        manifest = store.archive.get(run['symbol'], run['id'])
        check_archive_identity(run, manifest)
        check_impact_independence(store.archive, run, reviewers, manifest['files'])
        for reviewer in reviewers:
            if reviewer.get('output_contract'):
                read_bundle(store.archive, run, reviewer.get('stage'),
                            reviewer['output_bundle']['manifest'], reviewer['id'])
        check_record(store.archive, run, artifacts, 'challenge disposition evidence', exclude_documents=True)
    except RunConflict:
        raise
    except (KeyError, OSError, ValueError) as exc:
        raise RunConflict('Restore the original challenge archive, reviews and disposition artifacts') from exc


def check_impact_independence(archive, run, reviewers, files):
    """Reject recorded sharing of first passes without inferring who read them."""
    def read_pin(pin):
        return check_file(archive, run, pin)

    documents = review_document_hashes(run)
    cache, owners, reports = {}, {}, {}
    for reviewer in reviewers:
        contract = reviewer.get('output_contract')
        declared = {p['path'] for p in contract['outputs'] if p['kind'] == 'output'} if contract else None
        reports[reviewer['id']] = set()
        for pin in reviewer['artifacts']:
            raw = read_pin(pin)
            if (not has_record_content(raw) or pin['sha256'] in documents
                    or supporting_digest(raw) in documents):
                continue
            key = (pin['path'], pin['sha256'], pin['bytes'])
            cache[key] = json_digest(raw, pin)
            identity = cache[key] or pin['sha256']
            owners.setdefault(identity, set()).add(reviewer['id'])
            if ((declared is None or pin['path'] in declared)
                    and reviewer['input_hash'] not in (identity, pin['sha256'])):
                reports[reviewer['id']].add(identity)
    for reviewer in reviewers:
        peers = [other for other in reviewers if other['id'] != reviewer['id']]
        contract = reviewer.get('output_contract')
        inputs = reviewer.get('inputs', [])
        if any(ref['node_id'] == peer['id'] for ref in inputs for peer in peers):
            raise RunConflict('An independent challenge reviewer cannot receive a peer handoff')
        dependencies = [pin for ref in inputs for pin in ref['artifacts']]
        if contract:
            dependencies.extend(contract['dependencies'])
        # A brief or incoming handoff remains an input even under a new output name.
        candidates = reports[reviewer['id']]
        for pin in dependencies:
            key = (pin['path'], pin['sha256'], pin['bytes'])
            if key not in cache:
                cache[key] = json_digest(read_pin(pin), pin)
            candidates.discard(cache[key] or pin['sha256'])
        if not any(len(owners[key]) == 1 for key in candidates):
            raise RunConflict('Each independent challenge reviewer needs a separate nonempty report')
        if dependencies:
            check_peer_files(read_pin, dependencies, files, [(peer, False) for peer in peers], cache)


def check_economic_reviewer(run, reviewer):
    agent = reviewer['agent_id']
    authors = [run['stages'][stage] for stage in SCENARIOS]
    authors.extend(h['state'] for h in run.get('stage_history', []) if h['stage'] in SCENARIOS)
    if agent != agent.strip() or any(
            state.get('reservation', {}).get('activation') and state['agent_id'].strip() == agent
            for state in authors):
        raise RunConflict('Require an independent economic challenger with an exact distinct ID')


def current_economic_challenge(run):
    """Count independent reviews before matching the submitted reviewer or input."""
    challenges = [a for a in run.get('activities', {}).values() if not a.get('historical')
                  and a.get('phase') == 'economic_challenge' and a.get('kind') == 'agent']
    if len(challenges) != 1:
        raise RunConflict('Require exactly one current independent economic challenge')
    check_economic_reviewer(run, challenges[0])
    return challenges[0]


def check_proposal_reviews(run):
    check_activities(run)
    current_economic_challenge(run)


def current_research_claims(run):
    # A verifier-only reset must not detach a hold from unchanged authors.
    for key in run.get('research_claims', {}):
        claim = run.get('activities', {}).get(key, {})
        if not claim.get('historical') or all(
                stage_node_id(s, run['stages'][s]) in claim.get('depends_on', []) for s in SEARCH):
            yield key, claim


def check_research_gate(run, stage):
    if stage != 'evidence_verifier':
        return
    for key, claim in current_research_claims(run):
        if (claim.get('status') != 'completed' or key not in run.get('research_terminals', {})
                or claim.get('failure') or any(run['stages'][s]['status'] != 'completed' for s in SEARCH)):
            raise RunConflict('Finish research reconciliation before independent verification')


def eligible(run, stage, *, deciding_targeted=False):
    check_research_gate(run, stage)
    hold = global_hold(run)
    if hold:
        raise RunConflict(hold)
    states = run['stages']
    if any(states[s]['status'] != 'completed' for s in STAGES[stage]):
        raise RunConflict('Predecessors incomplete')
    if run.get('fresh') and stage in VARIABLES and not run.get('fresh_candidates'):
        raise RunConflict('Freeze the common fresh candidates first')
    if run.get('targeted') and stage in (*SCENARIOS, 'scenario_validation') and not deciding_targeted:
        from targeted_review import check_group
        check_group(run)
    if run.get('economic_contract'):
        from economic_contract_compatibility import needs_revalidation
        for predecessor in STAGES[stage]:
            if needs_revalidation(run, predecessor):
                raise RunConflict('Fresh post-adoption work required for ' + predecessor)
    check_gate(run, stage, STAGES)
    correction_gate(run, stage, 'reserve' if stage in AUTHOR_STAGES else 'start')
    check_budget(run, stage)
    if stage in {'scenario_validation', 'save'} and any(
            b['status'] == 'recovery_started' for b in run.get('blockers', {}).values()):
        raise RunConflict('Resolve recovered blockers with archived evidence first')
    if stage == 'save':
        check_proposal_reviews(run)
        if not run['save_required']:
            raise RunConflict('Read-only review')
        proposal = states['scenario_validation'].get('proposal', {})
        if proposal.get('decision', {}).get('outcome') != 'approve':
            raise RunConflict('Exact proposal requires local approval')


def assignment(run, stage, state, now):
    from review_presentation import node_presentation
    from review_recovery import operational_hold, validation_guidance
    node = dict(state, id=stage_node_id(stage, state))
    activation = state.get('reservation', {}).get('activation')
    bundle = state.get('output_bundle')
    markers = timing_markers(run, stage_node_id(stage, state))
    times = execution_timings(markers)
    from subscription_evidence import objection
    finding = objection(run, state)
    if finding and finding['status'] != 'resolved':
        action = 'resolve_finding'
    elif finding and state.get('failure', {}).get('blocker_id') == finding['id']:
        action = 'inspect_recovery' if state.get('terminal_observation') else 'reconcile_delivery'
    elif state.get('failure', {}).get('kind') == 'analytical_validation':
        action = 'resolve_finding'
    elif state.get('failure', {}).get('kind') == 'malformed_output':
        action = 'inspect_malformed_output'
    elif node_presentation(node, run, now) == 'awaiting_reconciliation':
        action = 'reconcile_delivery'
    elif state.get('reservation', {}).get('phase') == 'reserved' and activation_evidence(run, stage, state):
        action = 'reconcile_delivery'
    elif state.get('reservation', {}).get('release_approved'):
        action = 'cancel_reservation'
    elif stage == 'save':
        action = validation_guidance(run, stage, 'reconcile_commit') if bundle else 'reconcile_commit'
    elif state['status'] in {'blocked','failed'}:
        if state.get('reservation', {}).get('phase') == 'reserved':
            action = 'verify_never_activated'
        elif stage == 'readback' and state.get('failure', {}).get('kind') in RECOVERABLE_FAILURES:
            action = validation_guidance(run, stage, 'reconcile_readback') if bundle else 'reconcile_readback'
        else:
            action = validation_guidance(run, stage, 'inspect_recovery') if bundle else 'reconcile_delivery'
    elif bundle:
        action = validation_guidance(run, stage, 'validate_originals')
    elif activation:
        action = 'await_originals' if 'host_started' in markers else 'reconcile_delivery'
    elif state['status'] == 'reserved':
        action = operational_hold(run) or ('check_activation' if state.get('output_contract') else 'finish_contract')
        if waiting_package_issue(run, stage, state):
            action = 'verify_never_activated'
    else:
        action = 'continue_current_task'
    return dict(stage=stage, status=state['status'], next=action,
                activation_id=activation and activation['id'], lease_id=state.get('lease_id'),
                stale=node_presentation(node, run, now) == 'running_progress_warning',
                observed_host_seconds=times['observed_host_span']['seconds'],
                archive_verified_at=bundle and bundle['verified_at'],
                execution_count=used(state))


def plan(run, now):
    from economic_contract_compatibility import needs_revalidation
    ready, held, tasks = [], {}, []
    states = run['stages']
    hold = global_hold(run)
    closed = run.get('abandonment') or run['status'] in {'completed', 'cancelled', 'historical'}
    for name, state in states.items():
        if closed or state['status'] == 'completed' or not run['save_required'] and name in ('save','readback'):
            continue
        if state['status'] != 'pending':
            tasks.append(assignment(run, name, state, now))
        elif all(states[s]['status']=='completed' for s in STAGES[name]):
            try:
                eligible(run, name)
            except ValueError as exc:
                held[name] = str(exc)
            else:
                ready.append(name)
    cycle = current(run)
    proposal = states['scenario_validation'].get('proposal', {})
    decision = proposal.get('decision', {}).get('outcome')
    if run['status'] == 'completed' and proposal and not run['save_required']:
        summary = 'Read-only dry run complete'
    elif run['status'] == 'completed' and run.get('targeted'):
        summary = run['scenario_decision']['reason']
    elif run.get('targeted') and not hold and states['variables_preflight']['status'] == 'completed' and not run.get('scenario_decision'):
        summary = 'Record the verified targeted scenario decision'
    elif hold:
        summary = hold
    elif run.get('fresh') and run.get('routing', {}).get('next_step'):
        summary = run['routing']['next_step']
    elif cycle and cycle['status'] not in {'accepted','superseded'}:
        summary = {'queued': 'Awaiting upstream evidence correction',
                   'verifying': 'Revalidating corrected evidence independently'}.get(
                       cycle['status'], 'Evidence correction ' + cycle['status'])
        if cycle['status'] == 'queued' and run.get('verifier_dispatch'):
            summary += ' — require original verifier host stop proof before reassignment'
    elif proposal and needs_revalidation(run, 'scenario_validation'):
        summary = 'Fresh post-adoption work required before proposal approval or save'
    elif proposal and not decision:
        try:
            check_proposal_reviews(run)
        except RunConflict as exc:
            summary = str(exc)
        else:
            summary = 'Awaiting local approval of the exact proposal'
    elif decision == 'reject':
        summary = 'Proposal rejected. Preserve the review and resolve requested changes.'
    elif ready:
        summary = 'Next eligible work — ' + ', '.join(k.replace('_',' ') for k in ready)
    elif tasks:
        summary = 'Current work — ' + ', '.join(t['stage'].replace('_',' ') + ' / ' +
                                                t['next'].replace('_',' ') for t in tasks)
    else:
        summary = next(iter(held.values()), 'Inspect journal')
    # Count committed invocations once, keeping unknown host measurements null.
    timings = {}
    for stage in sorted(AUTHOR_STAGES):
        state = states[stage]
        if not state.get('lease_id'):
            continue
        key = stage_node_id(stage, state)
        spans = execution_timings(timing_markers(run, key))
        timings[key] = dict(host_seconds=spans['observed_host_span']['seconds'],
                            dispatch_wait_seconds=spans['dispatch_to_host_start']['seconds'],
                            package_bytes=state.get('package', {}).get('dependency_bytes'),
                            output_bytes=state.get('checkpoint', {}).get('bytes'))
    from subscription_research import VERSION as research_version
    from review_drafts import VERSION as draft_version
    return dict(version=VERSION, revision=run['revision'], ready=ready, held=held,
                research_coordination=research_version, draft_checks=draft_version,
                current_author_measurements=timings,
                assignments=tasks, summary=summary, proposal_id=proposal.get('id'),
                decision=decision, correction=cycle and dict(id=cycle['id'],status=cycle['status']),
                author_executions=sum(used(states[s]) for s in AUTHOR_STAGES),
                scope='Dependency eligibility only. Check actual saves, archive and host. Never resend on timeout.')


def require_current(store, run, *, blind_input=None):
    if not store.archive or not store.unsaved_validator or not store.base_validator:
        raise RunConflict('Managed archive and actual saved-result check required')
    if not run.get('fresh'):
        store.unsaved_validator(run)
    if run.get('fresh'):
        from fresh_review import current
        current(store, run)
        if blind_input is not None and run.get('fresh_candidates', {}).get('input_hash') != canonical_hash(blind_input):
            raise RunConflict('Require the exact run-local fresh candidate set')
    elif blind_input is None:
        store.base_validator(run['symbol'], run['base_version_id'])
    else:
        store.base_validator(run['symbol'], run['base_version_id'], blind_input=blind_input)


def check_research_input(run, obj, read_pin):
    # The verifier must receive this exact inventory, with no added or removed keys.
    from evidence_provenance import _iso_date, validate_source_inventory
    if (not isinstance(obj, dict) or set(obj) != {'symbol', 'as_of', 'source_manifest'}
            or obj['symbol'] != run['symbol'] or not obj['source_manifest']):
        raise RunConflict('Require the complete research inventory for the pinned company')
    cutoff = _iso_date(obj['as_of'], 'Initial research cutoff')
    try:
        validate_source_inventory(obj['source_manifest'], cutoff)
    except ValueError as exc:
        raise RunConflict(f'Invalid research inventory: {exc}') from exc
    amendments = run.get('continuation', {}).get('amendments', [])
    if amendments:
        # The proposal can be revised by independent research. Its cutoff cannot.
        original = _json(read_pin(amendments[0]['prior_pack']))
        if obj['as_of'] != original.get('as_of'):
            raise RunConflict('Fresh research must preserve the original amendment cutoff')


def check_verifier_candidate(run, obj, read_pin):
    from evidence_provenance import validate_evidence_candidate, validate_supervised_draft, validate_supervised_pack
    validate_supervised_pack(obj.get('core_evidence_pack'), run['symbol'])
    validate_evidence_candidate(obj)
    validate_supervised_draft(obj['assembler'])
    check_research_input(run, obj['research_input'], read_pin)


def check_reconciled_candidate(run, obj, read_pin):
    """Bind the initial verifier and any explicitly corrected successor."""
    for _, claim in current_research_claims(run):
        artifacts = claim.get('artifacts', [])
        if claim.get('status') != 'completed' or len(artifacts) != 3:
            raise RunConflict('Missing reconciled candidate')
        expected = _json(read_pin(artifacts[1]))
        cycle = current(run)
        if cycle and cycle['status'] in ('verifying', 'accepted'):
            # correction_candidate already validated this bounded change.
            # A bare retry/invalidation input hash cannot substitute for it.
            expected = _json(read_pin(cycle['proposed_candidate']))
            if canonical_hash(expected) != cycle['new_input_hash']:
                raise RunConflict('Changed correction candidate')
        if canonical_hash(obj) != canonical_hash(expected):
            raise RunConflict('Verifier must use the exact reconciled candidate')


def check_author_input(store, run, stage, obj):
    blind = obj if stage in VARIABLES else None
    if stage in SCENARIOS:
        # The version ID can remain unchanged after editing a predecessor in place.
        pin = run['stages']['variable_evidence']['package']['input']
        blind = _json(check_file(store.archive, run, pin))
    require_current(store, run, blind_input=blind)

    def read_pin(pin):
        return check_file(store.archive, run, pin)

    check_completed_transfers(store, run)

    if stage in SEARCH:
        check_research_input(run, obj, read_pin)
    elif stage == 'evidence_verifier':
        from review_proposal import verify_research_inputs
        check_reconciled_candidate(run, obj, read_pin)
        check_verifier_candidate(run, obj, read_pin)
        verify_research_inputs(run, store.archive, obj)
    elif stage in VARIABLES:
        from review_proposal import verify_variable_evidence
        verify_variable_evidence(run, store.archive, obj)


def check_completed_transfers(store, run):
    """A recorded peer handoff may arrive after completion, before the next consumer."""
    def read_pin(pin):
        return check_file(store.archive, run, pin)

    from subscription_evidence import check_outputs
    files = None
    identities = {}
    for role in SEARCH + ('evidence_verifier',) + VARIABLES + SCENARIOS:
        state = run['stages'][role]
        if state['status'] != 'completed':
            continue
        check_outputs(store.archive, run, role, state.get('output_bundle', {}).get('files', []))
        if role == 'evidence_verifier':
            continue
        refs = author_dependencies(run, role, state['agent_id'], [])
        if refs:
            if files is None:
                files = store.archive.get(run['symbol'], run['id'])['files']
            check_peer_files(read_pin, refs, files, peer_states(run, role), identities)


def check_publication_findings(run, stage, action):
    # An operational reset must not archive an objection while retaining the
    # same approval. Before save, invalidate validation (or its inputs).
    affected = {stage}
    if stage == 'save' and action == 'invalidate':
        affected.add('readback')
    records = [run['stages'][key] for key in affected]
    records.extend(dependent_activities(run, affected))
    for record in records:
        failure = record.get('failure', {})
        if failure.get('kind') != 'analytical_validation':
            continue
        if stage == 'readback' and action == 'retry':
            # A committed version can only be read back. Require a resolution
            # linked to this failure, not an older disposition with similar text.
            blocker = run.get('blockers', {}).get(failure.get('blocker_id'), {})
            if (blocker.get('status') == 'resolved' and blocker['category'] == 'analytical_validation'
                    and blocker['stage'] == stage and blocker['lease_id'] == run['stages'][stage]['lease_id']
                    and blocker['reason'] == failure['reason']):
                continue
        raise RunConflict('Resolve the analytical finding before proceeding. Revalidate before a new save')


def before(store, run, e):
    action, stage = e.get('action'), e.get('stage')
    if 'research_coordination' in e:
        from subscription_research import check_event
        check_event(store, run, e)
    elif run.get('research_claims'):
        if action == 'activity' and isinstance(e.get('activity'), dict):
            key = e['activity'].get('id')
            if isinstance(key, str) and key in run['research_claims']:
                raise RunConflict('Committed research review requires a checked coordinator response')
        if action == 'complete' and stage in SEARCH and any(current_research_claims(run)):
            raise RunConflict('Use checked research handoff completion for this pair')
        if action in ('complete', 'retry', 'invalidate'):
            check_research_gate(run, stage)
        if action in ('cancel', 'retry', 'invalidate', 'evidence_amendment', 'adopt_economic_contract'):
            check_host_certainty(run)
    if stage is not None and not isinstance(stage, str):
        raise ValueError('Stage must be a string when supplied')
    if not e.get('event_id') or not e['event_id'].strip():
        raise ValueError('Stable event_id required for supervised work')
    if 'failure_kind' in e and action not in {'block', 'fail', 'activity', 'recover_legacy_output'}:
        raise ValueError('Record failure_kind with a blocked or failed invocation before continuing')
    if stage in {'save', 'readback'} and action in {'invalidate', 'retry', 'complete', 'reconcile_save', 'reconcile_readback'}:
        check_publication_findings(run, stage, action)
    if action in {'complete', 'reconcile_save', 'reconcile_readback'} and stage in STAGES:
        # A dispatch claim leaves the original lease running while delivery is
        # unknown. Don't let completion retire that lease before its receipt.
        if stage in {'save', 'readback'}:
            check_host_certainty(run)
        elif any(d['state'] == 'committed' and d['binding']['stage'] == stage
                 for d in run.get('recovery_dispatches', {}).values()):
            raise RunConflict('Reconcile committed host dispatch before stage completion')
        if stage == 'readback' and any(b['status'] == 'recovery_started'
                                       for b in run.get('blockers', {}).values()):
            raise RunConflict('Resolve recovered blockers with archived evidence before closing readback')
    if action == 'challenge_decision' and run.get('challenge_decision'):
        raise RunConflict('Challenge disposition already recorded. Continue the required re-evaluation.')
    if (run.get('recovery_dispatches') and action in {'cancel', 'retry', 'invalidate', 'evidence_amendment',
                                                       'adopt_economic_contract', 'recover_output'}
            and not (action == 'recover_output' and e.get('activity_id'))):
        from review_continuation import descendants
        from review_correction import verify_recovery_validators_stopped
        affected = (descendants(stage, STAGES) if action == 'invalidate' and stage in STAGES else
                    {stage} if action in {'retry', 'recover_output'} else STAGES)
        stops = e.get('host_stops', {})
        if not isinstance(stops, dict):
            raise ValueError('Exact recovery-validator stop receipt map required')
        verify_recovery_validators_stopped(store, run, affected, stops, unfinished_only=True)
    if action in {'recover_output', 'recover_legacy_output', 'recovery_dispatch'}:
        # These events resume validation. A later host receipt must still be
        # recordable even if the Base has changed since dispatch.
        from review_recovery import check_archive_identity
        check_host_certainty(run)
        if stage not in {'save', 'readback'}:
            require_current(store, run)
        if not store.archive:
            raise RunConflict('Recover the original managed archive first')
        try:
            check_archive_identity(run, store.archive.get(run['symbol'], run['id']))
            if run.get('continuation'):
                check_file(store.archive, run, run['continuation']['document'])
        except (KeyError, OSError, ValueError) as exc:
            raise RunConflict('Restore the original recovery archive and adopted policy') from exc
    if action in {'start','reserve','activate'}:
        if stage not in STAGES:
            raise ValueError('Unknown stage')
        if action == 'start' and stage in AUTHOR_STAGES:
            raise RunConflict('Use prepare_assignment for supervised authors')
        if action == 'reserve':
            raise RunConflict('Register a complete package with prepare_assignment')
        eligible(run, stage)
        if action == 'activate' and stage in AUTHOR_STAGES:
            pin = run['stages'][stage].get('package', {}).get('input')
            if not pin or not store.archive:
                raise RunConflict('Require the original supervised assignment before activation')
            check_author_input(store, run, stage, _json(check_file(store.archive, run, pin)))
        elif stage != 'readback':
            require_current(store, run)
            if stage in {'scenario_validation', 'save'}:
                check_completed_transfers(store, run)
        if action == 'activate':
            for other in [*run['stages'].values(), *(h['state'] for h in run.get('stage_history', []))]:
                if other.get('reservation', {}).get('activation', {}).get('id') == e.get('activation_id'):
                    raise RunConflict('Activation ID already committed. Reconcile delivery, never resend.')
    if action in {'cancel','retry','invalidate','evidence_amendment','adopt_economic_contract'}:
        from review_continuation import descendants
        affected = descendants(stage, STAGES) if action in {'retry','invalidate'} and stage in STAGES else STAGES
        for key in affected:
            s = run['stages'][key]
            reservation = s.get('reservation', {})
            if action == 'cancel' and reservation.get('phase') == 'reserved':
                raise RunConflict('Reconcile each waiting reservation before cancelling the review')
            if reservation.get('activation') and not s.get('output_bundle'):
                observation = s.get('terminal_observation')
                if not observation:
                    raise RunConflict('Reconcile uncertain author delivery before retiring an assignment')
                from review_proposal import verify_terminal
                record = verify_terminal(store, run, key, observation['proof'])
                if action in ('retry', 'invalidate'):
                    from subscription_evidence import check_retirement
                    check_retirement(store.archive, run, key, observation['proof'], record)
        if action == 'cancel':
            if not store.unsaved_validator:
                raise RunConflict('Actual result reconciliation required')
            store.unsaved_validator(run)
        elif stage != 'readback' or action != 'retry':
            require_current(store, run)
    if action == 'invalidate' and stage == 'all':
        raise RunConflict('Supervised runs retain their original release pins')


def supporting_digest(raw):
    # Supporting documents can be checked out with LF or CRLF. The archive
    # still verifies and preserves the exact original bytes independently.
    return hashlib.sha256(raw.replace(b'\r\n', b'\n')).hexdigest()


def supporting_hashes():
    docs = Path(__file__).resolve().parent / 'docs'
    return {name: supporting_digest((docs / name).read_bytes())
            for name in sorted(set(DISPATCH_ROLES.values()))}


def check_supporting_document(run, role, raw):
    name = DISPATCH_ROLES[role]
    approved = run.get('supporting_hashes')
    if approved is None:  # Older supervised journals have no separate supporting pins.
        approved = supporting_hashes()
    if not raw.strip() or supporting_digest(raw) != approved.get(name):
        raise RunConflict('Require the complete approved supporting contract for ' + role)


def reserved_document_check(run, path, digest):
    """Protect documents needed later, before a new archive name becomes immutable."""
    if run.get('fresh'):
        from fresh_review import POLICY
        if path.casefold() == POLICY.casefold() and (path != POLICY or digest != run['fresh']['policy_sha256']):
            raise RunConflict('Filename reserved for the exact fresh review policy')
    if run.get('targeted'):
        from targeted_review import POLICY
        if path.casefold() == POLICY.casefold() and (path != POLICY or digest != run['targeted']['policy_sha256']):
            raise RunConflict('Filename reserved for the exact targeted review policy')
    for name in METHOD_FILES:
        if path.casefold() == name.casefold():
            if path != name or digest != run['input_hashes'][name]:
                raise RunConflict('Filename reserved for the exact pinned methodology: ' + name)
            return None
    for role, name in DISPATCH_ROLES.items():
        if path.casefold() == name.casefold():
            if path != name:
                raise RunConflict('Filename reserved for the supporting contract: ' + name)
            # LF and CRLF are both valid. Check the assembled original, including
            # when multiple upload requests contributed to it.
            return lambda raw: check_supporting_document(run, role, raw)
    return None


def check_existing_documents(archive, run, manifest):
    """Apply supervised upload checks to mandatory files archived before opt-in."""
    reserved = {name.casefold() for name in (*METHOD_FILES, *DISPATCH_ROLES.values())}
    if run.get('fresh'):
        from fresh_review import POLICY
        reserved.add(POLICY.casefold())
    if run.get('targeted'):
        from targeted_review import POLICY
        reserved.add(POLICY.casefold())
    for name, pin in manifest['files'].items():
        if name.casefold() not in reserved:
            continue
        check = reserved_document_check(run, name, pin['sha256'])
        try:
            raw, _ = archive.read(run['symbol'], run['id'], name)
        except (KeyError, OSError, ValueError) as exc:
            raise RunConflict('Restore the original archive document ' + name) from exc
        if check:
            check(raw)


def check_author_contract(archive, run, role, contract):
    name = DISPATCH_ROLES[role]
    pin = next((p for p in contract['dependencies'] if p['path'] == name), None)
    if not pin:
        raise RunConflict('Missing supporting contract for ' + role)
    check_supporting_document(run, role, check_file(archive, run, pin))
    check_author_outputs(role, contract['outputs'])


def check_author_outputs(role, outputs):
    kinds = ('output', 'companion') if role in SCENARIOS else ('output',)
    for kind in kinds:
        names = [p['path'] for p in outputs
                 if p['kind'] == kind and p['path'].lower().endswith('.json')]
        if len(names) != 1:
            raise RunConflict(f'{role} requires exactly one JSON {kind} original')


def author_dependencies(run, stage, agent, dependencies, input_hash=None):
    """Include recorded transfers for isolation checks without expanding the dispatch package."""
    refs = list(dependencies)
    if input_hash is None:
        input_hash = run['stages'][stage].get('input_hash')
    for activity in run.get('activities', {}).values():
        if matching_author_activity(activity, stage, agent, input_hash):
            for handoff in activity.get('inputs', []):
                refs.extend(handoff['artifacts'])
            refs.extend(activity.get('output_contract', {}).get('dependencies', []))
    return refs


def check_peer_dependencies(archive, run, stage, dependencies, files, cache=None, *, agent=None):
    if agent is None:
        agent = run['stages'][stage].get('agent_id')
    refs = author_dependencies(run, stage, agent, dependencies)
    check_peer_files(lambda pin: check_file(archive, run, pin), refs, files, peer_states(run, stage), cache)


def peer_states(run, stage):
    group = next((g for g in (SEARCH, VARIABLES, SCENARIOS) if stage in g), ())
    if not group:
        return []
    return _author_states(run, set(group) - {stage})


def _author_states(run, peers):
    states = [(run['stages'][name], False) for name in peers]
    states.extend((h['state'], True) for h in run.get('stage_history', []) if h['stage'] in peers)
    states.extend((a, bool(a.get('historical'))) for a in run.get('activities', {}).values()
                  if a.get('kind') == 'agent' and isinstance(a.get('stage'), str) and a['stage'] in peers)
    return states


def json_digest(raw, pin, interrupted=False):
    try:
        value = _json(raw)
    except ValueError:
        # Rejected originals can be truncated, ambiguous or nonfinite.
        # Never reinterpret them with a permissive parser. Their paths and
        # raw digests remain excluded, even when no JSON identity exists.
        if interrupted or not pin['path'].lower().endswith('.json'):
            return None
        raise
    try:
        return canonical_hash(value) if isinstance(value, (dict, list)) else None
    except ValueError:
        if interrupted:  # e.g. a numeric exponent overflowing to infinity
            return None
        raise


def controller_answers(raw, outputs):
    """Include returned messages and contracted originals even before sealing."""
    envelope = _json(raw)
    messages = envelope.get('messages') if isinstance(envelope, dict) else None
    if not isinstance(messages, list):
        return
    names = {p['path'] for p in outputs}
    # Rejected drafts remain private peer answers, including their individual files.
    if any(not isinstance(envelope.get(key, []), list) for key in ('draft_checks', 'draft_calls')):
        raise RunConflict('Malformed private draft history in the archived response')
    drafts = [row['arguments'].get('draft') for key in ('draft_checks', 'draft_calls')
              for row in envelope.get(key, []) if isinstance(row, dict)
              and isinstance(row.get('arguments'), dict)]
    for message in [*messages, *drafts]:
        if not isinstance(message, str) or not message.strip():
            continue
        yield message
        try:
            answer = _json(message.encode('utf-8'))
        except ValueError:
            continue  # Preserve truncated originals by byte identity only.
        if isinstance(answer, dict):
            for name in names.intersection(answer):
                text = answer[name]
                if isinstance(text, str) and text.strip():
                    yield text


def contains_answer(raw, digests, identities):
    """A JSON attachment can embed a whole answer as text or as a file map."""
    try:
        pending = [_json(raw)]
    except ValueError:
        return False
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            data = item.encode('utf-8')
            if hashlib.sha256(data).hexdigest() in digests or (
                    item.lstrip().startswith(('{', '[')) and json_digest(data, {}, True) in identities):
                return True
        elif isinstance(item, (dict, list)):
            if item and canonical_hash(item) in identities:
                return True
            pending.extend(item.values() if isinstance(item, dict) else item)
    return False


def check_peer_files(read_pin, dependencies, files, states, cache=None):
    # Keep only digests, scoped to one preflight or locked archive check.
    if cache is None:
        cache = {}

    def json_identity(pin, *, interrupted=False):
        key = (pin['path'], pin['sha256'], pin['bytes'])
        if key not in cache:
            cache[key] = json_digest(read_pin(pin), pin, interrupted)
        return cache[key]

    from subscription_evidence import activation_id
    paths, digests, identities = set(), set(), set()
    answers, answer_json = set(), set()
    for state, retired in states:
        # Sealing proves preservation only. A rejected original can still be
        # truncated. Keep checking every receipt and rejecting byte-for-byte copies.
        interrupted = (retired and state.get('status') in {'blocked', 'failed', 'cancelled', 'running'}
                       and (not state.get('output_bundle')
                            or state.get('failure', {}).get('kind') == 'analytical_validation'))
        # Include originals already uploaded before the peer seals its bundle.
        bundle = state.get('output_bundle', {})
        outputs = (state.get('output_contract', {}).get('outputs', []) +
                   bundle.get('files', []) + state.get('artifacts', []))
        # The controller preserves the full answer separately, even before a
        # handoff is possible. Treat that envelope like every other peer original.
        activation = activation_id(state)
        if activation:
            path = activation + '-response.json'
            outputs.append(dict(path=path))
            if path in files:
                pin = {k: files[path][k] for k in ('path', 'sha256', 'bytes')}
                for text in controller_answers(read_pin(pin), state.get('output_contract', {}).get('outputs', [])):
                    data = text.encode('utf-8')
                    answers.add(hashlib.sha256(data).hexdigest())
                    identity = json_digest(data, pin, interrupted=True)
                    if identity:
                        answer_json.add(identity)
        if bundle:
            outputs.append(bundle['manifest'])
        for pin in outputs:
            paths.add(pin['path'].casefold())
            archived = pin if 'sha256' in pin else files.get(pin['path'])
            if archived:
                digests.add(archived['sha256'])
                identity = json_identity({k: archived[k] for k in ('path', 'sha256', 'bytes')},
                                         interrupted=interrupted)
                if identity:
                    identities.add(identity)
    digests.update(answers)
    identities.update(answer_json)
    if any(p['path'].casefold() in paths or p['sha256'] in digests
           or (identities and json_identity(p) in identities)
           or (answers and contains_answer(read_pin(p), answers, answer_json)) for p in dependencies):
        raise RunConflict('Independent author dependencies cannot include peer outputs or copies')


def check_assignment(run, stage, agent, digest):
    """Reject stale or non-independent assignments before transfer and again under lock."""
    check_research_gate(run, stage)
    required = run['stages'][stage].get('required_input_hash')
    if required and required != digest:
        raise RunConflict('Reservation must retain the pinned stage input')
    if not isinstance(agent, str) or not agent or agent != agent.strip():
        raise ValueError('Require the exact nonblank author ID without surrounding whitespace')
    if any(intent['thread'] == agent for intent in run.get('research_claims', {}).values()):
        raise RunConflict('Research coordinator cannot author an independent assignment')
    if run.get('evidence_correction'):
        from review_correction import check_coordinator
        check_coordinator(run, run['evidence_correction']['coordinator_id'], stage=stage, agent=agent)
        if stage == 'evidence_verifier':
            correction_gate(run, stage, 'reserve', dict(agent_id=agent))
    # Only a committed activation counts here. A cancelled reservation can
    # carry forward earlier attempts by a different author.
    family = next(g for g in (SEARCH + ('evidence_verifier',), VARIABLES, SCENARIOS) if stage in g)
    if any(h['stage'] in family and h['stage'] != stage
           and h['state'].get('reservation', {}).get('activation')
           and h['state']['agent_id'].strip() == agent for h in run.get('stage_history', [])):
        raise RunConflict('Independent peers require distinct authors across attempts')
    for group in (SEARCH, VARIABLES, SCENARIOS):
        if stage not in group:
            continue
        for peer in group:
            other = run['stages'][peer]
            if peer == stage:
                continue
            # A released or retried peer can retain its frozen input without
            # having a new worker yet. Invalidation may also set a future pin.
            expected = other.get('input_hash') or other.get('required_input_hash')
            if (expected and expected != digest) or other.get('agent_id', '').strip() == agent:
                raise RunConflict('Independent peers require the same frozen input and distinct authors')
    if stage == 'evidence_verifier' and agent in {
            run['stages'][s]['agent_id'].strip() for s in SEARCH}:
        raise RunConflict('Independent verifier required')


def adopted_dependencies(run):
    policies = [run['continuation']['document']] if run.get('continuation') else []
    if run.get('fresh_policy'):
        policies.append(run['fresh_policy'])
    if run.get('targeted_policy'):
        policies.append(run['targeted_policy'])
    return policies + required_dependencies(run) + economic_dependencies(run)


def check_mandatory_dependencies(archive, run, action):
    """Reject a transition that would make a mandatory author contract impossible."""
    from review_recovery import MAX_FILES
    dependencies = adopted_dependencies(run)
    common = set(METHOD_FILES) | {pin['path'] for pin in dependencies}
    cycle = current(run)
    # A fresh verifier's assessment will become a new dependency before
    # variable and scenario work. Allow for the distinct role input as well.
    assessment = int(bool(cycle and cycle['status'] == 'verifying'))
    for role in VARIABLES + SCENARIOS:
        if len(common | {DISPATCH_ROLES[role]}) + assessment + 1 > MAX_FILES:
            raise RunConflict(f'Mandatory {role} files would exceed the {MAX_FILES}-file dependency limit')

    def read_pin(pin):
        return check_file(archive, run, pin)

    # Contract registration parses every JSON dependency, including policy
    # documents and source files. Fail while the coordinator can still correct it.
    for pin in dependencies:
        if pin['path'].lower().endswith('.json'):
            try:
                canonical_hash(_json(read_pin(pin)))
            except ValueError as exc:
                raise RunConflict('Invalid mandatory JSON dependency: ' + pin['path']) from exc
    if action in {'evidence_amendment', 'correction_candidate'}:
        # Every member of each rebuilt group receives these files. Any peer
        # answer in that shared set would make at least one assignment impossible.
        groups = VARIABLES + SCENARIOS
        if action == 'evidence_amendment':
            groups += SEARCH
        files = archive.get(run['symbol'], run['id'])['files']
        check_peer_files(read_pin, dependencies, files, _author_states(run, set(groups)))


def waiting_package_issue(run, stage, state):
    """Use the same current policy and peer pins for guidance and activation."""
    contract = state.get('output_contract')
    if not contract:
        return None
    if any(pin not in contract['dependencies'] for pin in adopted_dependencies(run)):
        return 'Release and prepare a fresh assignment with the current policy and adopted dependencies'
    try:
        check_assignment(run, stage, state['agent_id'], state['input_hash'])
    except ValueError as exc:
        return str(exc)
    return None


def assignment_dependencies(run, common, supplied):
    """Apply the same expansion and receipt limit locally and under the journal lock."""
    adopted = adopted_dependencies(run)
    refs = {}
    for item in common + adopted + supplied:
        pin = receipt(item)
        if refs.setdefault(pin['path'], pin) != pin:
            raise ValueError('Conflicting dependency pins')
    return pins(list(refs.values()))


def prepare(store, run, event, now):
    """Expand immutable common pins without exposing other authors' work."""
    stage = event.get('stage')
    if stage not in AUTHOR_STAGES or event.get('activity_id') is not None:
        raise ValueError('Tracked author required')
    eligible(run, stage)
    if not store.archive:
        raise RunConflict('Managed archive required for supervised assignments')
    role = receipt(event.get('role_input'))
    if not role['path'].lower().endswith('.json'):
        raise ValueError('Complete JSON role input required')
    obj = _json(check_file(store.archive, run, role))
    if not isinstance(obj, dict) or not obj:
        raise ValueError('Complete role input object required')
    check_author_input(store, run, stage, obj)
    digest = canonical_hash(obj)
    check_assignment(run, stage, event.get('agent_id'), digest)
    m = store.archive.get(run['symbol'], run['id'])
    if not set(METHOD_FILES) <= set(m['files']):
        raise RunConflict('Archive all ten original methodology files first')
    deps = [dict(path=n, sha256=run['input_hashes'][n], bytes=m['files'][n]['bytes'])
            for n in sorted(METHOD_FILES)]
    extra = event.get('dependencies')
    if not isinstance(extra, list):
        raise ValueError('Include all additional role dependencies explicitly')
    refs = assignment_dependencies(run, deps, [role] + extra)
    cycle = current(run)
    capture_map = None
    if (stage == 'evidence_verifier' and run.get('verifier_dispatch')
            and not (cycle and cycle['status'] == 'verifying')):
        from verifier_dispatch import prepare as prepare_sources
        capture_map = prepare_sources(store, run, obj, event.get('source_captures'), refs)
    elif 'source_captures' in event:
        raise ValueError('Source captures require an adopted initial verifier assignment')
    dispatch = receipt(event['dispatch']) if 'dispatch' in event else None
    if dispatch and dispatch not in refs:
        raise ValueError('Include the dispatch receipt in the assignment dependencies')
    if run.get('fresh'):
        from fresh_inputs import supporting_inputs
        supporting_inputs(store, run, event, refs, capture_map, dispatch)
    reserve = dict(action='reserve', stage=stage, event_id=event['event_id'],
                   input_hash=digest, agent_id=event.get('agent_id'))
    store._transition(run, reserve, now)
    state = run['stages'][stage]
    store._transition(run, dict(action='output_contract', stage=stage, lease_id=state['lease_id'],
                                dependencies=refs, outputs=event.get('outputs')), now)
    state['package'] = dict(input=role, prepared_at=now, dependency_count=len(refs),
                            dependency_bytes=sum(p['bytes'] for p in refs))
    if capture_map:
        state['package']['source_captures'] = capture_map
    if dispatch:
        state['package']['dispatch'] = dispatch


def checkpoint(store, run, event, now):
    """Seal producer receipts using a deterministic, retryable manifest."""
    stage, aid = event.get('stage'), event.get('activity_id')
    if stage not in STAGES and not (aid and stage is None):
        raise ValueError('Unknown stage')
    from review_recovery import target, check_archive_identity
    check_archive_identity(run, store.archive.get(run['symbol'], run['id']))
    if not target(run, stage, aid).get('output_contract'):
        raise RunConflict('Register the output contract before checkpointing')
    identity = binding(run, stage, aid)
    if event.get('lease_id') != identity['lease_id']:
        raise RunConflict('Stale assignment')
    state = run['activities'][aid] if aid else run['stages'][stage]
    contract = state.get('output_contract')
    if not contract or contract['binding'] != identity or state.get('output_bundle'):
        raise RunConflict('Exact unsealed output contract required')
    files = pins(event.get('files'))
    if not {p['path'] for p in contract['outputs']} <= {p['path'] for p in files}:
        raise ValueError('All required originals and companions must be present')
    for pin in files:
        validate_upload(run, pin['path'], identity)
        check_file(store.archive, run, pin)
    if not aid:
        from subscription_evidence import check_outputs
        check_outputs(store.archive, run, stage, files)
    body = dict(version='review_output_bundle_v1', binding=identity, contract=contract, files=files)
    raw = json.dumps(body, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    digest = hashlib.sha256(raw).hexdigest()
    path = 'bundle-' + digest + '.json'
    validate_upload(run, path, identity)
    if path in {p['path'] for p in files}:
        raise ValueError('Manifest cannot include itself')
    for offset in range(0, len(raw), CHUNK_BYTES):
        store.archive.upload(run['symbol'], run['id'], path, digest, len(raw), offset,
                             base64.b64encode(raw[offset:offset+CHUNK_BYTES]).decode(), 'audit')
    manifest = dict(path=path, sha256=digest, bytes=len(raw))
    store._transition(run, dict(action='output_bundle', stage=stage, activity_id=aid,
                                event_id=event['event_id'], lease_id=identity['lease_id'],
                                manifest=manifest), now)
    state['checkpoint'] = dict(files=len(files), bytes=sum(p['bytes'] for p in files),
                               verified_at=now, manifest=manifest)
