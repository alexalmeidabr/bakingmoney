"""Explicit bounded correction. Archive integrity never supplies analytical approval."""
import copy
import sqlite3
from pathlib import Path

from agentic_review_provenance import canonical_hash
from evidence_provenance import pack_claims, validate_evidence_candidate, validate_findings
from review_continuation import (_archive, _policy, _text, _id, check_budget,
                                 check_host_certainty, descendants, host_record_matches, host_stop)
from review_preparation import _json
from review_recovery import binding, check_file, read_bundle, same_binding
from review_workflow import receipt, preserve_attempts

VERSION = 'review_evidence_correction_v1'
MAX_CORRECTIONS = 2
ACTIONS = {'adopt_evidence_correction', 'adopt_verifier_dispatch', 'verification_finding', 'correction_candidate',
           'correction_verification', 'correction_dispatch', 'correction_dispatch_receipt', 'resume_evidence_correction'}
LIVE = {'queued', 'verifying'}


def policy_document():
    return (Path(__file__).parent / 'docs' / 'evidence-correction.md').read_bytes()


def policy(run):
    p = run.get('evidence_correction')
    if not p or p['version'] != VERSION or p['input_hashes'] != run['input_hashes']:
        raise ValueError('Explicit evidence correction adoption with original pins required')
    _policy(run)
    return p


def current(run):
    cycles = run.get('evidence_correction', {}).get('cycles', [])
    return cycles[-1] if cycles else None


def dependencies(run):
    p = run.get('evidence_correction')
    if not p:
        return []
    refs = [p['document']]
    if run.get('verifier_dispatch'):
        refs.append(run['verifier_dispatch']['document'])
    for c in p['cycles']:
        refs += [c['candidate'], c['report']]
        if c.get('source_capture'):
            refs.append(c['source_capture'])
        refs += [c[k] for k in ('manifest', 'proposed_candidate', 'assessment') if k in c]
        if run.get('supervisor_version'):
            refs.extend(c.get('sources', []))
    return list({pin['path']: pin for pin in refs}.values())


def _read(store, run, pin):
    return _json(check_file(store.archive, run, pin))


def _declared_verdict(state):
    declared = [o['path'] for o in state['output_contract']['outputs']
                if o['kind'] == 'output' and o['path'].lower().endswith('.json')]
    if len(declared) != 1:
        raise ValueError('Correction requires the sole declared verifier JSON output')
    return declared[0]


def verifier_output(record, *, submitted=False):
    """Read one authoritative verdict, preserving flat reports and full author records."""
    from review_runs import RunConflict
    if 'output' not in record:
        return record
    output = record['output']
    # A verdict is either flat or wrapped once in the matching author record.
    # Never discard an inner rejection by interpreting its wrapper as a pass.
    # A submitted proof can already have been selected by role. An archived
    # wrapper must identify itself without relying on the proposed submission.
    identified = record.get('role') == 'claim_verifier' or (submitted and 'role' not in record)
    if not identified or not isinstance(output, dict) or 'output' in output:
        raise RunConflict('Invalid archived verifier original')
    for field in ('checks', 'findings', 'outcome', 'correction_requests', 'correction_id',
                  'material_change', 'contrary_evidence_removed', 'remaining_evidence_sufficient',
                  'affected_conclusions_supported', 'rationale', 'verified_source_capture'):
        if field in record and (field not in output or not same_binding(record[field], output[field])):
            raise RunConflict('Conflicting verifier envelope and output: ' + field)
    return output


def _bundle_report(store, run, pin, *, intake=False):
    state = run['stages']['evidence_verifier']
    if not state.get('output_bundle'):
        raise ValueError('Independently read-back complete verifier bundle required')
    bundle = read_bundle(store.archive, run, 'evidence_verifier', state['output_bundle']['manifest'])
    if pin not in bundle['files']:
        raise ValueError('Report must be an original in the current verifier bundle')
    if run.get('supervisor_version') and _declared_verdict(state) != pin['path']:
        raise ValueError('Correction requires the sole declared verifier JSON output')
    report = _read(store, run, pin)
    if not isinstance(report, dict):
        raise ValueError('Verifier report must be an object')
    expected = binding(run, 'evidence_verifier')
    if run.get('supervisor_version'):
        output = verifier_output(report)
        flat = output is report
        if output is not report:
            if (report.get('run_id') != state['agent_id'] or report.get('input_hash') != state['input_hash']
                    or ('binding' in report and not same_binding(report['binding'], expected))):
                raise ValueError('Correction verifier envelope differs from current invocation')
            report = output
        from review_recovery import check_evidence_identity
        from verifier_dispatch import require_verdict_binding
        check_evidence_identity(report, 'claim_verifier', expected)
        require_verdict_binding(state, report, expected)
        # Ordinary first verdicts may be flat. Only the exact supervised package
        # and re-read contract can supply missing identity, never an assessment.
        if (intake and flat and 'binding' not in report and state.get('package', {}).get('input')
                and report.get('version') != 'review_evidence_correction_assessment_v1'
                and state.get('reservation', {}).get('activation')
                and same_binding(bundle['binding'], expected)):
            return report
    actual = report.get('binding')
    legacy = {key: value for key, value in expected.items() if key != 'methodology_hashes'}
    legacy.update(evidence_revision=1 + len(run.get('continuation', {}).get('amendments', [])),
                  lifetime_execution=state.get('execution_attempts', state.get('attempt', 0)))
    # META r95 used this original report envelope. Its complete immutable output
    # contract/bundle above still supplies every original methodology pin. Keep
    # the raw report unchanged; never accept arbitrary subsets or unknown extras.
    if not same_binding(actual, expected) and (run.get('supervisor_version') or not same_binding(actual, legacy)):
        raise ValueError('Verifier report must bind exact current invocation')
    return report


def _unsaved(store, run):
    from review_runs import RunConflict
    if run['stages']['save']['status'] == 'completed' or not store.unsaved_validator:
        raise RunConflict('Durable unsaved-result reconciliation required before correction')
    store.unsaved_validator(run)


def _assessment_issue(report):
    if report.get('correction_requests'):
        return 'Independent assessment still requests correction. Review the archived verdict.'
    try:
        # An omitted list is supported by the correction schema. Any recorded
        # findings must be usable unchanged by ordinary evidence preflight.
        validate_findings(report.get('findings', []), 'Verifier')
    except ValueError as exc:
        return str(exc)
    return None


def check_coordinator(run, coordinator, *, stage=None, agent=None):
    """Keep correction coordination independent on both sides of policy adoption."""
    from review_runs import RunConflict
    if not run.get('supervisor_version'):
        return
    roles = ('evidence_assembler', 'omission_auditor', 'evidence_verifier')
    authors = [run['stages'][name] for name in roles]
    authors.extend(item['state'] for item in run.get('stage_history', []) if item['stage'] in roles)
    active = {s['agent_id'].strip() for s in authors if s.get('reservation', {}).get('activation')}
    cycle = current(run)
    if cycle and cycle['status'] != 'superseded':
        active.add(cycle['original_binding']['agent_id'].strip())
    if stage in roles:
        active.add(agent.strip())
    # Older journals can contain surrounding whitespace. Compare without
    # changing the archived coordinator ID or any existing binding.
    if coordinator.strip() in active:
        raise RunConflict('Correction coordinator cannot serve as an independent evidence author')


def _excluded_verifiers(run, cycle, *, include_hosts):
    excluded = {cycle['coordinator_id'], cycle['original_binding']['agent_id'],
                run['stages']['evidence_assembler'].get('agent_id'),
                run['stages']['omission_auditor'].get('agent_id')}
    if include_hosts:
        excluded.update(d.get('coordinator_host_id') for c in run['evidence_correction']['cycles']
                        for d in c['dispatches'].values())
    if run.get('supervisor_version'):
        excluded.update({name.strip() for name in excluded if isinstance(name, str)})
    return excluded


def _hold_intake(run, now, reason):
    """Preserve the sealed original without authorizing another execution or a correction."""
    state = run['stages']['evidence_verifier']
    if state['status'] == 'running':
        state.update(status='blocked', finished_at=now, message=str(reason)[:2000])
        run['status'] = 'blocked'


def transition(store, run, event, now, stages, *, automatic=False):
    from review_runs import RunConflict
    _id(event.get('event_id'))
    _archive(store, run)
    action = event['action']
    if action == 'adopt_evidence_correction':
        _policy(run)
        pin = receipt(event.get('document'))
        if event.get('policy_version') != VERSION or check_file(store.archive, run, pin) != policy_document():
            raise ValueError('Archive exact supported correction policy bytes before adoption')
        _text(event.get('reason'))
        coordinator = _text(event.get('coordinator_id'))
        if run.get('supervisor_version') and coordinator != coordinator.strip():
            raise ValueError('Exact correction coordinator ID without surrounding whitespace required')
        check_coordinator(run, coordinator)
        if run.get('evidence_correction'):
            if run['evidence_correction']['document'] != pin or (
                    run.get('supervisor_version') and run['evidence_correction']['coordinator_id'] != coordinator):
                raise RunConflict('Correction policy adoption is immutable')
            return
        run['evidence_correction'] = dict(version=VERSION, document=pin, adopted_at=now,
            reason=event['reason'], coordinator_id=coordinator, input_hashes=copy.deepcopy(run['input_hashes']), cycles=[])
        return
    p = policy(run)
    if action == 'adopt_verifier_dispatch':
        from verifier_dispatch import adopt
        adopt(store, run, event, now)
        return
    if action in {'correction_dispatch', 'correction_dispatch_receipt'}:
        dispatch(store, run, event, now)
        return
    if action == 'resume_evidence_correction':
        c = current(run)
        if (not c or event.get('correction_id') != c['id'] or c['status'] != 'held'
                or c.get('hold', {}).get('kind') not in {'host_uncertainty', 'readiness'}):
            raise RunConflict('Only a recorded transient correction hold can be reconsidered')
        _text(event.get('reason'))
        resume_reconciled_hold(store, run, event, now)
        return
    if run.get('supervisor_version') and action in {'verification_finding', 'correction_candidate'}:
        from work_supervisor import require_current
        try:
            require_current(store, run)
        except RunConflict as exc:
            if not automatic:
                raise
            return _hold_intake(run, now, exc)
    else:
        _unsaved(store, run)
    if action == 'verification_finding':
        check_dispatch_certainty(run)
        old = current(run)
        if old and old['status'] in LIVE:
            raise RunConflict('A correction is already active; do not duplicate or loop')
        state = run['stages']['evidence_verifier']
        if (event.get('lease_id') != state.get('lease_id') or not state.get('lease_id')
                or state['status'] not in {'running', 'blocked', 'failed'}):
            raise RunConflict('Exact current independent verifier invocation required')
        candidate_pin, report_pin = receipt(event.get('candidate')), receipt(event.get('report'))
        candidate = _read(store, run, candidate_pin)
        if (candidate_pin not in state['output_contract']['dependencies']
                or canonical_hash(candidate) != state['input_hash']):
            raise ValueError('Complete original verifier candidate and input hash required')
        if run.get('supervisor_version'):
            if candidate_pin != state.get('package', {}).get('input'):
                raise ValueError('Require the exact assigned verifier input receipt')
        report = _bundle_report(store, run, report_pin, intake=True)
        path, finding_id = event.get('path'), event.get('finding_id')
        if not isinstance(path, str) or not isinstance(finding_id, str):
            raise ValueError('Explicit claim path and finding ID required')
        if run.get('supervisor_version'):
            from evidence_provenance import _records
            try:
                findings = validate_findings(report.get('findings'), 'Verifier')
            except ValueError as exc:
                raise ValueError(f'Invalid verifier finding detail: {exc}') from exc
            checks = _records(report.get('checks'), 'path', 'Verifier checks')
            finding, check = findings.get(finding_id), checks.get(path)
        else:
            finding = next((f for f in report.get('findings', []) if f.get('id') == finding_id), None)
            check = next((f for f in report.get('checks', []) if f.get('path') == path), None)
        claim = pack_claims(candidate['core_evidence_pack']).get(path)
        if not finding or not check or check.get('status') not in {'uncertain', 'unsupported'} or not claim:
            raise ValueError('Exact archived unresolved verifier finding, claim and check required')
        coordinator = _text(event.get('coordinator_id'))
        check_coordinator(run, coordinator)
        if coordinator != p['coordinator_id']:
            raise ValueError('Correction coordinator must match explicit policy adoption')
        if coordinator in {state.get('agent_id'), run['stages']['evidence_assembler'].get('agent_id'),
                           run['stages']['omission_auditor'].get('agent_id')}:
            raise ValueError('Coordinator cannot impersonate an independent evidence author')
        extra = {}
        adopted = run.get('verifier_dispatch', {})
        if (adopted.get('original_binding') and same_binding(adopted['original_binding'], binding(run, 'evidence_verifier'))
                and 'source_capture' not in event):
            raise ValueError('Include the exact supplemental source and linked finding before intake')
        if 'source_capture' in event or 'linked_blocker_id' in event:
            if not run.get('verifier_dispatch') or 'source_capture' not in event:
                raise ValueError('Explicit verifier dispatch adoption and supplemental capture required')
            from verifier_dispatch import supplement
            extra = supplement(store, run, event, candidate, checks, findings)
        elif (run.get('supervisor_version') and not adopted
              and (run['save_required'] is False or 'binding' not in report)):
            # Preserve the read-only adoption window and never introduce an
            # unusable flat-report cycle. Bound legacy save workflows continue
            # checking the actual source at correction_candidate as before.
            from verifier_dispatch import has_original_source
            if not has_original_source(store, run, candidate):
                reason = 'Missing original source dependency. Reconcile source coverage before correction intake.'
                if automatic:
                    return _hold_intake(run, now, reason)
                raise RunConflict(reason)
        key = canonical_hash(dict(candidate=candidate_pin, report=report_pin, path=path, finding_id=finding_id))
        if any(c['finding_key'] == key for c in p['cycles']):
            raise RunConflict('Finding already recorded; no automatic replay or allowance refill')
        reason, hold = None, None
        if len(p['cycles']) >= MAX_CORRECTIONS:
            reason = 'Correction budget exhausted; explicit escalation required'
        try:
            check_budget(run, 'evidence_verifier')
        except RunConflict as exc:
            reason, hold = str(exc), dict(kind='budget')
        if hold is None:
            try:
                check_host_certainty(run)
            except RunConflict as exc:
                reason, hold = str(exc), dict(kind='host_uncertainty', resume_status='queued')
        cycle = dict(id=event['event_id'], finding_key=key, at=now, status='held' if reason else 'queued',
            trigger_event_id=event.get('trigger_event_id', event['event_id']),
            original_report_binding=copy.deepcopy(report.get('binding')), **extra,
            reason=reason or 'Independent finding queued for source-backed correction',
            candidate=candidate_pin, report=report_pin, path=path, finding_id=finding_id,
            finding=copy.deepcopy(finding), check=copy.deepcopy(check), prior=claim,
            coordinator_id=coordinator, original_binding=binding(run, 'evidence_verifier'), dispatches={})
        if hold:
            cycle['hold'] = dict(hold, reason=reason, at=now)
        # Exhausted requests are retained once, without increasing the bounded cycle count.
        if len(p['cycles']) >= MAX_CORRECTIONS:
            if p.get('escalation'):
                raise RunConflict('Exhausted correction already escalated; no repeat assignment')
            p['escalation'] = dict(reason=reason, at=now, candidate=candidate_pin, report=report_pin,
                                   trigger_event_id=event.get('trigger_event_id', event['event_id']),
                                   finding=copy.deepcopy(finding), check=copy.deepcopy(check), path=path)
            state.update(status='blocked', finished_at=now, message=reason)
            run['status'] = 'blocked'
            return
        p['cycles'].append(cycle)
        # Operator-supplied IDs share this namespace. Recording a verifier
        # finding must never replace a previous blocker or its resolution.
        blockers = run.setdefault('blockers', {})
        prefix = 'correction-' + canonical_hash(key)[:32]
        blocker_id = prefix
        suffix = 1
        while blocker_id in blockers:
            suffix += 1
            blocker_id = f'{prefix}-{suffix}'
        cycle['blocker_id'] = blocker_id
        blockers[blocker_id] = dict(id=blocker_id,
            category='analytical_validation', owner=coordinator, reason=cycle['reason'],
            remediation='Correct exact claim and independently verify the complete candidate',
            completion_criteria='Independent correction assessment and ordinary evidence preflight',
            evidence=[candidate_pin, report_pin], stage='evidence_verifier', lease_id=state['lease_id'],
            status='open', created_at=now)
        state.update(status='blocked', finished_at=now, message=cycle['reason'])
        run['status'] = 'blocked' if reason else 'running'
        return
    c = current(run)
    if not c or event.get('correction_id') != c['id']:
        raise ValueError('Exact current correction ID required')
    if action == 'correction_candidate':
        if c['status'] != 'queued':
            raise RunConflict('Only one candidate per correction; retain immutable attempts')
        check_host_certainty(run)
        check_budget(run, 'evidence_verifier')
        if run.get('supervisor_version'):
            from review_proposal import verify_archive_originals
            verify_archive_originals(run, store.archive, store=store)
        manifest_pin = receipt(event.get('manifest'))
        m = _read(store, run, manifest_pin)
        keys = {'version', 'run_id', 'base_version_id', 'input_hashes', 'correction_id',
                'candidate', 'mode', 'rationale', 'sources', 'gap'}
        if (not isinstance(m, dict) or set(m) != keys or m['version'] != 'review_evidence_correction_candidate_v1'
                or m['run_id'] != run['id'] or m['base_version_id'] != run['base_version_id']
                or (run.get('supervisor_version') and type(m['base_version_id']) is not int)
                or m['input_hashes'] != run['input_hashes'] or m['correction_id'] != c['id']):
            raise ValueError('Complete correction manifest with original identity and pins required')
        _text(m['rationale'])
        proposed_pin = receipt(m['candidate'])
        proposed, prior = _read(store, run, proposed_pin), _read(store, run, c['candidate'])
        validate_change(prior, proposed, c['path'], m, supervised=bool(run.get('supervisor_version')))
        # A late capture is recorded separately, never backdated into the first assignment.
        capture = c.get('source_capture')
        if capture and (m['mode'] != 'wording' or m['sources'] != [capture]):
            raise ValueError('Supplemental wording requires the exact recorded source capture')
        sources = m['sources']
        if not isinstance(sources, list) or not sources or len(sources) > 500:
            raise ValueError('Existing verified source-byte receipts required')
        if run.get('supervisor_version'):
            from work_supervisor import check_source_bytes, prior_evidence_inputs
            excluded_json = prior_evidence_inputs(store.archive, run)
            from verifier_dispatch import administrative_record, candidate_hashes
            excluded_json.update(candidate_hashes(prior))
            excluded_json.update(candidate_hashes(proposed))
        registered = run['stages']['evidence_verifier'].get('package', {}).get('source_captures')
        if registered:
            claim = next(row for row in prior['claims'] if row['path'] == c['path'])
            allowed = [registered[a['source_id']] for a in claim['anchors']]
            if any(pin not in allowed for pin in sources):
                raise ValueError('Use the pre-dispatch captures for this exact claim')
        for source in sources:
            source = receipt(source)
            if source != capture and source not in run['stages']['evidence_verifier']['output_contract']['dependencies']:
                raise ValueError('New evidence requires broader material amendment review')
            raw = check_file(store.archive, run, source)
            if run.get('supervisor_version'):
                check_source_bytes(run, source, raw, excluded_json)
                if administrative_record(raw):
                    raise ValueError('Review records cannot serve as source evidence')
        affected = descendants('evidence_verifier', stages)
        check_host_certainty(run, affected)
        stops = event.get('host_stops', {})
        if not isinstance(stops, dict):
            raise ValueError('Exact affected-invocation stop receipt map required')
        from review_reservations import requires_stop, used
        worker_keys = set()
        for name in affected:
            s = run['stages'][name]
            if s.get('reservation', {}).get('phase') == 'reserved':
                raise RunConflict('Reconcile waiting reservations before correction')
            if requires_stop(s) or (s.get('lease_id') and s['status'] in {'running', 'blocked', 'failed'}):
                proof = stops.get(name)
                observed = s.get('terminal_observation')
                if run.get('verifier_dispatch') and name == 'evidence_verifier' and observed:
                    from review_proposal import verify_terminal
                    verify_terminal(store, run, name, observed['proof'])
                    if name not in stops:
                        continue
                if run.get('verifier_dispatch') and not proof:
                    raise ValueError('Original host stop receipt required for ' + name)
                record = _read(store, run, proof)
                host_stop(record, binding(run, name), run)
                if run.get('verifier_dispatch') and name == 'evidence_verifier':
                    if record.get('activation_id') != s['reservation']['activation']['id']:
                        raise ValueError('Host stop must identify the exact verifier activation')
                worker_keys.add(name)
        verify_recovery_validators_stopped(store, run, affected, stops)
        # Active dependent activities must also be positively stopped, not inferred.
        probe = copy.deepcopy(run)
        preserve_attempts(probe, affected, now)
        for aid, activity in probe.get('activities', {}).items():
            original = run['activities'][aid]
            uncertain = (run.get('supervisor_version') and original['kind'] == 'agent'
                         and original['status'] in {'blocked', 'failed'})
            if (activity.get('retired_at') == now and not original.get('historical')
                    and (original['status'] == 'running' or uncertain)):
                # A valid activity ID may also be a stage name. Keep the bare
                # key for existing receipts and allow an unambiguous activity key.
                key = 'activity:' + aid
                if not run.get('supervisor_version') or key not in stops:
                    key = aid
                pin = stops.get(key)
                if run.get('supervisor_version') and (not original.get('agent_id') or not original.get('input_hash')):
                    raise RunConflict('Finish or reconcile the active system activity before correction')
                host_stop(_read(store, run, pin), binding(run, original.get('stage'), aid), run)
                worker_keys.add(key)
        if run.get('supervisor_version'):
            check_stop_map(run, stops, worker_keys)
        preserve_attempts(run, affected, now)
        for name in affected:
            s = run['stages'][name]
            run['stages'][name] = dict(status='pending', attempt=s['attempt'], execution_attempts=used(s))
        new_hash = canonical_hash(proposed)
        run['stages']['evidence_verifier']['required_input_hash'] = new_hash
        c.update(status='verifying', manifest=manifest_pin, proposed_candidate=proposed_pin,
                 new_input_hash=new_hash, mode=m['mode'], rationale=m['rationale'], gap=copy.deepcopy(m['gap']),
                 new=pack_claims(proposed['core_evidence_pack']).get(c['path']) if m['mode'] == 'wording' else None,
                 sources=copy.deepcopy(sources), affected_stages=sorted(affected), proposed_at=now)
        run['status'] = 'running'
        return
    if action == 'correction_verification':
        if c['status'] != 'verifying':
            raise RunConflict('A fresh independent correction verification is required')
        state = run['stages']['evidence_verifier']
        if state['status'] not in {'running', 'blocked'} or state.get('input_hash') != c['new_input_hash']:
            raise RunConflict('Current corrected input must have a fresh verifier invocation')
        if run.get('supervisor_version'):
            check_host_certainty(run, {'evidence_verifier'})
        check_coordinator(run, c['coordinator_id'])
        if state.get('agent_id') in _excluded_verifiers(run, c, include_hosts=True):
            raise RunConflict('Distinct independent verifier required; coordinator cannot self-approve')
        pin = receipt(event.get('assessment'))
        a = _bundle_report(store, run, pin)
        if (a.get('version') != 'review_evidence_correction_assessment_v1'
                or a.get('correction_id') != c['id'] or a.get('input_hash') != c['new_input_hash']
                or a.get('outcome') not in {'accepted', 'rejected', 'broader_review'}):
            raise ValueError('Exact bound independent correction assessment required')
        _text(a.get('rationale'))
        candidate = _read(store, run, c['proposed_candidate'])
        expected = pack_claims(candidate['core_evidence_pack'])
        checks = a.get('checks')
        if (not isinstance(checks, list) or len(checks) != len(expected)
                or any(not isinstance(row, dict) for row in checks)
                or {row.get('path') for row in checks} != set(expected)):
            raise ValueError('Independent verifier must assess every final claim')
        passed = (a['outcome'] == 'accepted' and a.get('material_change') is False
                  and a.get('contrary_evidence_removed') is False
                  and a.get('remaining_evidence_sufficient') is True
                  and a.get('affected_conclusions_supported') is True
                  and all(row.get('status') == 'supported' and isinstance(row.get('detail'), str)
                          and row['detail'].strip() for row in checks))
        reason = a['rationale']
        if run.get('supervisor_version') and passed:
            if c.get('source_capture'):
                check_file(store.archive, run, c['source_capture'])
            issue = _assessment_issue(a)
            if c.get('source_capture') and not same_binding(a.get('verified_source_capture'), c['source_capture']):
                issue = 'Fresh independent verification of the exact supplemental source is required'
            if issue:
                passed, reason = False, issue
            elif state.get('failure', {}).get('kind') == 'analytical_validation':
                # Keep the original verdict for review. It cannot clear a later
                # analytical finding, which needs an explicit disposition.
                passed, reason = False, state['failure']['reason']
            elif state['status'] != 'running':
                raise RunConflict('Recover the interrupted verifier before accepting its assessment')
        c.update(status='accepted' if passed else 'held', assessment=pin, assessed_at=now,
                 verification_outcome=a['outcome'], verifier_binding=binding(run, 'evidence_verifier'),
                 reason=reason)
        if passed and run.get('supervisor_version'):
            c['preflight_attempt_at_acceptance'] = run['stages']['evidence_preflight']['attempt']
        if passed and c.get('gap'):
            c['accepted_removal'] = True
        if passed:
            run['blockers'][c['blocker_id']].update(status='resolved', resolved_at=now,
                resolution=dict(reason=a['rationale'], evidence=[pin], verifier_binding=binding(run, 'evidence_verifier')))
        else:
            state.update(status='blocked', finished_at=now, message=reason)
            run['blockers'][c['blocker_id']]['reason'] = reason
            if a['outcome'] == 'broader_review' or a.get('material_change') is True or a.get('contrary_evidence_removed') is True:
                run['blockers'][c['blocker_id']]['category'] = 'evidence_amendment'
        return
    raise ValueError('Unknown correction action')


def validate_change(prior, proposed, path, manifest, *, supervised=False):
    """Lossless narrow edit; materiality still belongs to the fresh verifier."""
    if not isinstance(prior, dict) or not isinstance(proposed, dict) or set(prior) != set(proposed):
        raise ValueError('Complete candidate with unchanged schema required')
    validate_evidence_candidate(proposed)
    mode, gap = manifest['mode'], manifest['gap']
    if mode not in {'wording', 'remove_immaterial'}:
        raise ValueError('Material factual changes require broader amendment review')
    expected = copy.deepcopy(prior)
    parts = path.strip('/').split('/')
    container = expected['core_evidence_pack']
    for part in parts[:-1]:
        container = container[int(part)] if isinstance(container, list) else container[part]
    key = int(parts[-1]) if isinstance(container, list) else parts[-1]
    if mode == 'wording':
        text = pack_claims(proposed['core_evidence_pack']).get(path)
        original = pack_claims(prior['core_evidence_pack'])[path]
        if (not isinstance(text, str) or not text.strip() or text == original or gap is not None
                or supervised and text.split() == original.split()):
            raise ValueError('Actual exact wording correction required')
        container[key] = text
    else:
        if not isinstance(container, list) or not isinstance(gap, dict) or set(gap) != {'id', 'detail', 'modeling_impact'}:
            raise ValueError('Removal requires a list claim and explicit preserved research gap')
        for value in gap.values():
            _text(value)
        del container[key]
    # Keep all untouched ledger rows/anchors identical, with only necessary index shifts.
    rows = []
    for row in expected['claims']:
        row = copy.deepcopy(row)
        if row['path'] == path:
            if mode == 'remove_immaterial':
                continue
            row['text'] = text
        elif mode == 'remove_immaterial' and row['path'].rsplit('/', 1)[0] == path.rsplit('/', 1)[0]:
            index = int(row['path'].rsplit('/', 1)[1])
            if index > key:
                row['path'] = row['path'].rsplit('/', 1)[0] + '/' + str(index - 1)
        rows.append(row)
    expected['claims'] = rows
    # Python equates booleans and numbers. Preserve the JSON types of all
    # untouched evidence under the same numeric normalization as the input pin.
    if expected != proposed or (supervised and canonical_hash(expected) != canonical_hash(proposed)):
        raise ValueError('Unchanged facts, anchors, sources and independent first passes required; use broader amendment')


def check_gate(run, stage, action=None, event=None):
    from review_runs import RunConflict, STAGES
    c = current(run)
    if run.get('evidence_correction', {}).get('escalation'):
        raise RunConflict('Correction budget exhausted; explicit escalation required')
    if not c:
        return
    if action == 'invalidate' and stage in {'evidence_assembler', 'omission_auditor', 'evidence_verifier', 'all'}:
        raise RunConflict('Evidence generation changes after correction require the explicit broader amendment path')
    if c['status'] in {'accepted', 'superseded'}:
        return
    affected = descendants('evidence_verifier', STAGES)
    if action in {'retry', 'invalidate', 'evidence_amendment'}:
        # Broader explicit amendment is permitted after independent rejection, not during uncertain work.
        if action == 'evidence_amendment' and c['status'] == 'held':
            return
        if stage == 'all' or stage in affected or action == 'evidence_amendment':
            raise RunConflict('Use bounded correction disposition; cannot bypass it through retry/invalidation')
    if stage not in affected:
        return
    if c['status'] == 'verifying' and stage == 'evidence_verifier' and action != 'complete':
        if action in {'reserve', 'activate'} and event:
            author = event.get('agent_id') if action == 'reserve' else run['stages'][stage].get('agent_id')
            # A rejected dispatch can name a different host from the coordinator.
            # Apply the final assessment exclusions before spending a supervised attempt.
            if author in _excluded_verifiers(run, c, include_hosts=bool(run.get('supervisor_version'))):
                raise RunConflict('Reserve a distinct independent verifier before consuming execution budget')
        return
    raise RunConflict('Independent evidence correction acceptance required before evidence freeze')


def check_dispatch_certainty(run):
    from review_runs import RunConflict
    for c in run.get('evidence_correction', {}).get('cycles', []):
        if any(d['state'] == 'committed' for d in c['dispatches'].values()):
            raise RunConflict('Reconcile committed correction host acknowledgement; never resend')


def resume_reconciled_hold(store, run, event, now):
    """Requeue only a recorded transient intake hold, never an analytical verdict."""
    from review_runs import RunConflict
    c = current(run)
    if (not c or c['status'] != 'held' or c.get('hold', {}).get('kind') not in {'host_uncertainty', 'readiness'}
            or c.get('assessment') or c.get('manifest') or run.get('restore_reconciliation_required')
            or run.get('abandonment') or run['status'] in {'completed', 'cancelled'}):
        return
    policy(run)
    try:
        check_host_certainty(run)
    except RunConflict:
        return
    budget_reason = None
    try:
        check_budget(run, 'evidence_verifier')
    except RunConflict as exc:
        budget_reason = str(exc)
    readiness_reason = budget_reason
    if not budget_reason:
        try:
            if binding(run, 'evidence_verifier') != c['original_binding']:
                raise RunConflict('Original correction invocation changed; explicit lineage reconciliation required')
            if run.get('supervisor_version'):
                from work_supervisor import require_current
                require_current(store, run)
            else:
                _unsaved(store, run)
            _bundle_report(store, run, c['report'], intake=True)
            if c.get('source_capture'):
                check_file(store.archive, run, c['source_capture'])
        except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
            readiness_reason = ('Correction readiness unavailable: ' + str(exc))[:2000]
    if readiness_reason and c['hold'].get('reason') == readiness_reason:
        return  # Repeated observation is not a new hold or execution.
    # Keep the original hold and a durable server-timed disposition. The finding
    # stays open; only the full independent correction path can accept it.
    c.setdefault('hold_history', []).append(dict(c['hold'], resolved_at=now,
        resolution_event_id=event['event_id'], resolution_action=event['action']))
    c.pop('hold')
    if readiness_reason:
        c['hold'] = dict(kind='budget' if budget_reason else 'readiness', reason=readiness_reason, at=now)
        c['reason'] = readiness_reason
        run['blockers'][c['blocker_id']]['reason'] = readiness_reason
        run['stages']['evidence_verifier']['message'] = readiness_reason
        return  # Preserve real acknowledgements without authorizing unsafe work.
    reason = 'Host uncertainty reconciled; independent finding queued for source-backed correction'
    c.update(status='queued', reason=reason, resumed_at=now)
    run['blockers'][c['blocker_id']]['reason'] = reason
    run['stages']['evidence_verifier']['message'] = reason
    run['status'] = 'running'


def check_stop_map(run, stops, worker_keys=()):
    """Journal only worker stops used here or exact verified validator receipts."""
    verified = run.get('recovery_validator_stops', {})
    for key, pin in stops.items():
        if key in worker_keys:
            continue
        if key not in verified or receipt(pin) != verified[key]:
            raise ValueError('Remove unused stops and retain the original verified validator receipts')


def verify_recovery_validators_stopped(store, run, affected, stops, *, unfinished_only=False):
    """Accepted recovery delivery never proves its validation worker terminated."""
    for dispatch in run.get('recovery_dispatches', {}).values():
        if dispatch['state'] != 'accepted' or dispatch['binding']['stage'] not in affected:
            continue
        if unfinished_only:
            state = run['stages'][dispatch['binding']['stage']]
            if state['status'] == 'completed' or state.get('lease_id') != dispatch['binding']['lease_id']:
                continue
        prior = run.get('recovery_validator_stops', {}).get(dispatch['id'])
        if (run.get('supervisor_version') and prior is not None and dispatch['id'] in stops
                and receipt(stops[dispatch['id']]) != prior):
            raise ValueError('Keep the original recovery-validator stop receipt for this dispatch')
        pin = stops.get(dispatch['id']) or prior
        if pin is None:
            raise ValueError('Exact terminal recovery-validator host receipt required before retiring its binding')
        record = _read(store, run, pin)
        if (not host_record_matches(run, record, dispatch['binding']) or record.get('dispatch_id') != dispatch['id']
                or record.get('host_agent_id') != dispatch['validator_host_id'] or record.get('state') != 'stopped'):
            raise ValueError('Exact terminal recovery-validator host receipt required before retiring its binding')
        run.setdefault('recovery_validator_stops', {})[dispatch['id']] = receipt(pin)


def amendment_supersession(run, manifest, blocker_ids):
    """Bind a broader amendment to the old finding without accepting that finding."""
    from review_runs import RunConflict
    c = current(run)
    link = manifest.get('supersedes_correction')
    if link is not None:
        if (not c or not isinstance(link, dict) or set(link) != {'correction_id', 'reason'}
                or link['correction_id'] != c['id']):
            raise ValueError('Exact current correction and archived supersession reason required')
        _text(link['reason'])
    if not c or c['status'] == 'superseded':
        if link is not None:
            raise RunConflict('Only a current unsuperseded correction can be carried into an amendment')
        return None
    if c['status'] == 'held' and c['blocker_id'] not in blocker_ids and link is None:
        raise RunConflict('Explicitly carry the rejected correction into the broader amendment manifest')
    if c['status'] not in {'held', 'accepted'}:
        raise RunConflict('Finish or reconcile the current correction before broader amendment')
    expected_hash = c.get('new_input_hash', c['original_binding']['input_hash'])
    if run['stages']['evidence_verifier'].get('input_hash') != expected_hash:
        raise RunConflict('Broader amendment must retain the current correction input lineage')
    return dict(correction_id=c['id'], blocker_id=c['blocker_id'], prior_status=c['status'],
                assessment=copy.deepcopy(c.get('assessment')),
                reason=link['reason'] if link else 'Full evidence amendment supersedes the current correction generation')


def dispatch_binding(run, c, task):
    return dict(run_id=run['id'], base_version_id=run['base_version_id'], input_hashes=run['input_hashes'],
                correction_id=c['id'], task=task,
                input_hash=c.get('new_input_hash', c['original_binding']['input_hash']))


def continuation_already_started(run):
    # After manual continuation, the last accepted cycle remains in the journal.
    # It must not be interpreted as a fresh assignment on a later host restart.
    if not run.get('supervisor_version'):
        return False
    preflight = run['stages']['evidence_preflight']
    baseline = current(run).get('preflight_attempt_at_acceptance', 0)
    return preflight['status'] != 'pending' or preflight['attempt'] > baseline


def check_dispatch_ready(run, c, task, *, store=None):
    """Check the journal before host contact and again under the server writer lock."""
    from review_runs import RunConflict
    if run.get('evidence_correction', {}).get('escalation'):
        raise RunConflict('Correction budget exhausted; explicit escalation required')
    check_host_certainty(run)
    if (task == 'correct' and c['status'] != 'queued') or (task == 'continue' and c['status'] != 'accepted'):
        raise RunConflict('Correction phase is not ready for host continuation')
    if task == 'continue' and continuation_already_started(run):
        raise RunConflict('Evidence preflight already started. Do not duplicate continuation.')
    if task == 'continue' and run.get('supervisor_version'):
        # When the archive is available, surface the original unresolved
        # finding before a generic hold on an older, inconsistent journal.
        if store is not None:
            issue = _assessment_issue(_bundle_report(store, run, c['assessment']))
            if issue:
                raise RunConflict(issue)
        # An interruption can arrive between acceptance and stage completion.
        verifier = run['stages']['evidence_verifier']
        if (verifier['status'] not in {'running', 'completed'}
                or not same_binding(c.get('verifier_binding'), binding(run, 'evidence_verifier'))):
            raise RunConflict('Reconcile the accepted verifier invocation before continuing')
    # No unrelated analytical or protocol blocker can be dispatched around.
    allowed = {c['blocker_id']}
    if task == 'correct' and c.get('linked_blocker_id'):
        allowed.add(c['linked_blocker_id'])
    if any(b['status'] in {'open', 'amendment_started'} and b['id'] not in allowed
           for b in run.get('blockers', {}).values()):
        raise RunConflict('Resolve unrelated blockers before automatic continuation')


def dispatch(store, run, event, now):
    from review_runs import RunConflict
    c = (next((c for c in run.get('evidence_correction', {}).get('cycles', [])
               if c['id'] == event.get('correction_id')), None)
         if event['action'] == 'correction_dispatch_receipt' else current(run))
    if not c or c['id'] != event.get('correction_id'):
        raise ValueError('Exact correction ID required')
    task = event.get('task')
    if task not in {'correct', 'continue'}:
        raise ValueError('Known correction host task required')
    old = c['dispatches'].get(task)
    identity = old['binding'] if old else dispatch_binding(run, c, task)
    dispatch_id = 'correction-' + canonical_hash(identity)
    if event.get('dispatch_id') != dispatch_id:
        raise ValueError('Deterministic exact phase dispatch ID required')
    if event['action'] == 'correction_dispatch_receipt':
        if not old or old['state'] != 'committed':
            raise RunConflict('Only a committed phase can receive a host acknowledgement')
        pin = receipt(event.get('host_receipt'))
        record = _read(store, run, pin)
        host = record.get('coordinator_host_id') if isinstance(record, dict) else None
        if (not host_record_matches(run, record, identity) or record.get('dispatch_id') != dispatch_id
                or record.get('status') not in ('accepted', 'rejected') or not host
                or (run.get('supervisor_version') and (not isinstance(host, str) or not host.strip()))):
            raise ValueError('Exact genuine correction host acknowledgement required')
        if record['status'] == 'accepted' and record['coordinator_host_id'] != c['coordinator_id']:
            raise ValueError('Acknowledged coordinator identity must match the correction coordinator')
        old.update(state=record['status'], acknowledgement=pin, acknowledged_at=now,
                   coordinator_host_id=record['coordinator_host_id'])
        return
    if old:
        raise RunConflict('Correction phase already claimed; reconcile, never resend')
    check_dispatch_ready(run, c, task, store=store)
    if run.get('supervisor_version'):
        from work_supervisor import require_current
        require_current(store, run)
        check_coordinator(run, c['coordinator_id'])
        from review_proposal import verify_archive_originals
        verify_archive_originals(run, store.archive, store=store)
    pin = receipt(event.get('assignment'))
    assignment = _read(store, run, pin)
    expected = assignment_record(run, task)
    matches = same_binding(assignment, expected) if run.get('supervisor_version') else assignment == expected
    if not matches:
        raise ValueError('Archive complete current assignment before exclusive dispatch commitment')
    stop = _read(store, run, event.get('host_receipt'))
    if not host_record_matches(run, stop, identity) or stop.get('state') != 'stopped':
        raise ValueError('Positive exact phase host readiness required')
    c['dispatches'][task] = dict(id=dispatch_id, state='committed', binding=identity,
        claimant_id=_id(event.get('claimant_id')), assignment=pin, host_receipt=receipt(event['host_receipt']), committed_at=now)


def assignment_record(run, task):
    # Authoritative fields only: GET-derived clocks/graph/last-100 event tail are
    # volatile. Every complete contract, pin, original and finding is retained.
    keys = ('id', 'symbol', 'base_version_id', 'input_hashes', 'save_required', 'revision',
            'review_kind', 'parent_run_id', 'stages', 'activities', 'stage_history',
            'fresh_id', 'fresh_policy',
            'targeted', 'target_id', 'targeted_policy', 'targeted_baseline', 'screen', 'intake',
            'reconciliation', 'scenario_decision', 'targeted_findings', 'targeted_hold',
            'continuation', 'evidence_correction', 'verifier_dispatch', 'economic_contract',
            'supervisor_version', 'supporting_hashes',
            'blockers', 'execution_measurements',
            'recovery_dispatches', 'reservation_reconciliations', 'challenge_decisions',
            'challenge_decision', 'replaces_run_id', 'restore_reconciliation_required', 'recovery_validator_stops')
    journal = {key: copy.deepcopy(run[key]) for key in keys if key in run}
    # Per-stage health/no_progress are projections, not immutable invocation data.
    for state in journal['stages'].values():
        state.pop('health', None)
        state.pop('no_progress_seconds', None)
    return dict(version=VERSION, binding=dispatch_binding(run, current(run), task), run=journal,
                instruction='Preserve all original mandatory reading, independent discovery, full archive and analytical gates. '
                'Correct only verified existing evidence; never self-approve, repeat uncertain dispatch, increase budgets, '
                'repin, use in-app AI reruns, or save without existing explicit approval. Continue after applicable gates.')


def validate_preflight(store, run, artifacts):
    """Keep the ordinary complete proof and disclosed removal gaps at freeze."""
    from evidence_provenance import validate_evidence_provenance, evidence_verifier_input, evidence_research_input
    from review_runs import RunConflict
    c = current(run)
    if not c:
        return
    if c['status'] not in {'accepted', 'superseded'}:
        raise RunConflict('Independent correction acceptance required before preflight')
    candidate = final_candidate(store.archive, run)
    records = artifacts or []
    if run.get('supervisor_version'):
        from review_recovery import stage_json_records
        records = stage_json_records(run['stages']['evidence_preflight'], records)
    else:
        records = [p for p in records if isinstance(p, dict) and str(p.get('path', '')).endswith('.json')]
    for pin in records:
        record = _read(store, run, pin)
        if not isinstance(record, dict) or not {'payload', 'response'} <= set(record):
            continue
        if run.get('supervisor_version'):
            from review_recovery import check_preflight_request
            check_preflight_request(record)
        payload, response = record['payload'], record['response']
        if not isinstance(payload, dict) or not isinstance(response, dict):
            continue
        pack, proof = payload.get('core_evidence_pack'), payload.get('evidence_provenance')
        if pack != candidate['core_evidence_pack'] or not isinstance(proof, dict):
            continue
        result = validate_evidence_provenance(pack, proof)
        agents = {a['role']: a for a in proof['agents']}
        research = evidence_research_input(pack, [next(s for s in proof['source_manifest'] if s['source_id'] == id)
                                                 for id in proof['research_source_ids']])
        actual = evidence_verifier_input(research, pack, proof['claims'], agents['assembler']['output'],
                                        agents['omission_auditor']['output'], proof['source_manifest'])
        if actual != candidate or agents['claim_verifier']['input_hash'] != run['stages']['evidence_verifier']['input_hash']:
            raise ValueError('Preflight must retain the exact independently corrected candidate')
        gaps = proof['lead'].get('gaps', [])
        for gap in required_gaps(run, pack):
            if gap not in gaps:
                raise ValueError('Removed claim research gap and modeling impact must remain disclosed')
        if run.get('supervisor_version'):
            from review_proposal import _check_first_pass, original_document, verify_verdict
            for role in ('assembler', 'omission_auditor'):
                _check_first_pass(run, role, agents[role], agents[role]['output'])
            verifier = run['stages']['evidence_verifier']
            for role, stage in (('assembler', 'evidence_assembler'), ('omission_auditor', 'omission_auditor'),
                                ('claim_verifier', 'evidence_verifier')):
                if agents[role]['run_id'] != run['stages'][stage]['agent_id']:
                    raise RunConflict('Correction preflight must retain the original evidence authors')
            original = original_document(run, store.archive, verifier, 'output')
            verify_verdict(run, verifier, original, agents['claim_verifier'])
            if not same_binding(response.get('evidence_provenance_receipt'), result):
                continue
        if (response.get('ok') is True and response.get('symbol') == run['symbol']
                and response.get('core_evidence_pack') == pack
                and response.get('evidence_provenance_receipt') == result):
            return
    raise ValueError('Archive actual full evidence preflight payload and matching server response before freeze')


def final_candidate(archive, run):
    c = current(run)
    if c['status'] == 'accepted':
        return _json(check_file(archive, run, c['proposed_candidate']))
    state = run['stages']['evidence_verifier']
    for pin in state.get('output_contract', {}).get('dependencies', []):
        if (pin['path'].lower() if run.get('supervisor_version') else pin['path']).endswith('.json'):
            data = _json(check_file(archive, run, pin))
            if canonical_hash(data) == state.get('input_hash'):
                validate_evidence_candidate(data)
                return data
    raise ValueError('Full current independently verified candidate is unavailable')


def check_submission(run, payload, archive):
    """Apply correction and gap gates under the actual submission writer lock."""
    from review_runs import RunConflict
    from evidence_provenance import validate_evidence_provenance, evidence_verifier_input, evidence_research_input
    c = current(run)
    if not c:
        return
    if run['evidence_correction'].get('escalation'):
        raise RunConflict('Correction budget exhausted; Work submission remains held')
    check_host_certainty(run)
    if payload.get('dry_run') is not True and run.get('save_required') is False:
        raise RunConflict('Read-only review intent cannot authorize a valuation save')
    if c['status'] not in {'accepted', 'superseded'} or run['stages']['evidence_preflight']['status'] != 'completed':
        raise RunConflict('Independent evidence correction and complete preflight required before Work submission')
    if any(b['status'] in {'open', 'amendment_started'} for b in run.get('blockers', {}).values()):
        raise RunConflict('Unresolved review findings prevent Work submission')
    candidate = final_candidate(archive, run)
    pack, proof = payload.get('core_evidence_pack'), payload.get('evidence_provenance')
    if pack != candidate['core_evidence_pack'] or not isinstance(proof, dict):
        raise RunConflict('Work submission must retain the exact corrected independently verified evidence')
    validate_evidence_provenance(pack, proof)
    agents = {a['role']: a for a in proof['agents']}
    research = evidence_research_input(pack, [next(s for s in proof['source_manifest'] if s['source_id'] == id)
                                             for id in proof['research_source_ids']])
    actual = evidence_verifier_input(research, pack, proof['claims'], agents['assembler']['output'],
                                    agents['omission_auditor']['output'], proof['source_manifest'])
    if actual != candidate:
        raise RunConflict('Work evidence proof differs from corrected complete candidate')
    for gap in required_gaps(run, pack):
        if gap not in proof['lead'].get('gaps', []):
            raise RunConflict('Work submission must preserve removed-claim research gaps and modeling impact')


def required_gaps(run, pack):
    claims = list(pack_claims(pack).values())
    return [c['gap'] for c in run['evidence_correction']['cycles'] if c.get('gap') and
            (c.get('accepted_removal') or (c.get('supersession') and c['prior'] not in claims))]


def observe_bundle(store, run, stage, now, stages, event):
    """Explicit verifier requests initiate correction in the same archive transaction."""
    if stage != 'evidence_verifier' or not run.get('evidence_correction'):
        return
    c = current(run)
    if c and c['status'] in LIVE:
        return
    state = run['stages'][stage]
    verdict = _declared_verdict(state) if run.get('supervisor_version') else None
    for pin in state.get('output_bundle', {}).get('files', []):
        if verdict is not None:
            if pin['path'] != verdict:
                continue
        elif not pin['path'].endswith('.json'):
            continue
        report = _read(store, run, pin)
        if verdict is not None and 'source_captures' in state.get('package', {}):
            from verifier_dispatch import require_verdict_binding
            try:
                if not isinstance(report, dict):
                    raise ValueError('Verifier report must be an object')
                require_verdict_binding(state, verifier_output(report), binding(run, stage))
            except ValueError as exc:
                return _hold_intake(run, now, exc)
        if verdict is not None and isinstance(report, dict):
            nested = report.get('output')
            if report.get('correction_requests') or (isinstance(nested, dict) and nested.get('correction_requests')):
                report = verifier_output(report)
        if not isinstance(report, dict) or not report.get('correction_requests'):
            continue
        requests = report['correction_requests']
        if (not isinstance(requests, list) or len(requests) != 1 or not isinstance(requests[0], dict)
                or set(requests[0]) != {'path', 'finding_id'}):
            raise ValueError('One explicit independent correction request required per bounded cycle')
        candidate = None
        for dep in state['output_contract']['dependencies']:
            path = dep['path'].lower() if run.get('supervisor_version') else dep['path']
            if path.endswith('.json') and canonical_hash(_read(store, run, dep)) == state['input_hash']:
                candidate = dep
                break
        if candidate is None:
            raise ValueError('Complete original verifier candidate is unavailable')
        transition(store, run, dict(action='verification_finding', event_id='auto-' + canonical_hash(pin),
            trigger_event_id=event['event_id'],
            lease_id=state['lease_id'], candidate=candidate, report=pin, coordinator_id=run['evidence_correction']['coordinator_id'],
            **requests[0]), now, stages, automatic=True)
        return


def graph_nodes(run):
    nodes, edges = [], []
    for index, c in enumerate(run.get('evidence_correction', {}).get('cycles', []), 1):
        state = 'completed' if c['status'] == 'accepted' else 'blocked' if c['status'] == 'held' else 'pending'
        node_id = 'correction:' + c['id']
        detail = c['finding'].get('detail')
        if not isinstance(detail, str) or not detail.strip():
            detail = 'Finding detail unavailable in the original report'
        nodes.append(dict(id=node_id, kind='coordinator', origin='correction', label='Evidence correction',
            status=state, attempt=index, message=c['reason'], task=detail,
            correction=copy.deepcopy(c), input_hash=c.get('new_input_hash', c['original_binding']['input_hash']),
            artifacts=[c[k] for k in ('candidate', 'report', 'manifest', 'proposed_candidate', 'assessment') if k in c],
            inputs=[], depends_on=[], created_at=c['at'], finished_at=c.get('assessed_at')))
        edges.append(dict(source='stage:evidence_verifier:' + c['original_binding']['lease_id'], target=node_id,
                          kind='handoff', artifacts=[c['report']]))
        fresh = run['stages'].get('evidence_verifier', {})
        if fresh.get('lease_id') and fresh.get('input_hash') == c.get('new_input_hash'):
            edges.append(dict(source=node_id, target='stage:evidence_verifier:' + fresh['lease_id'],
                              kind='handoff', artifacts=[c['proposed_candidate'], c['manifest']]))
    return nodes, edges
