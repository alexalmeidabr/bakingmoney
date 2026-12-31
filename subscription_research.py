"""Bounded subscription coordination for two independently sealed research passes."""
from agentic_review_provenance import canonical_hash
from evidence_provenance import evidence_verifier_input, validate_evidence_candidate, validate_supervised_pack
from subscription_research_checks import CASH, GROWTH, first_passes, require, review_outcomes
from review_preparation import _json
from review_recovery import binding, check_file, read_bundle, same_binding
from review_workflow import stage_node_id
from subscription_evidence import (AnalyticalHold, MalformedOutput, activation_id, checked_json,
                                   display_reason, draft_blocker, terminal_event)

VERSION = 'subscription_research_v3'
STAGES = ('evidence_assembler', 'omission_auditor')


def pair(run, *, collect_only=False):
    """Stable across arrival order, heartbeats and unrelated journal revisions."""
    from work_supervisor import VERSION as supervisor, global_hold
    require(run.get('supervisor_version') == supervisor and run.get('save_required') is False
            and run.get('review_kind') == 'full' and not run.get('abandonment')
            and (collect_only or not global_hold(run, allow_research=True)),
            'Open supervised read-only full review required')
    first, second = [run['stages'][s] for s in STAGES]
    allowed = ('running', 'completed', 'blocked', 'failed') if collect_only else ('running', 'completed')
    require(all(activation_id(s) and s.get('lease_id') and s.get('agent_id')
                and s['status'] in allowed for s in (first, second))
            and first['agent_id'] != second['agent_id']
            and activation_id(first) != activation_id(second)
            and first['input_hash'] == second['input_hash']
            and same_binding(first['package']['input'], second['package']['input']),
            'Require distinct committed subscription authors with identical research input')
    key = 'research-' + canonical_hash([
        [binding(run, stage), activation_id(run['stages'][stage])] for stage in STAGES])
    require(all(other == key or other in run.get('research_terminals', {})
                for other in run.get('research_claims', {})), 'Reconcile the previous coordinator first')
    return key


def inputs(run, read, *, collect_only=False):
    """Rebuild the exact common package on both sides of the loopback connection."""
    from review_proposal import _check_first_pass
    from work_supervisor import check_research_input
    documents, passes, originals, histories = {}, {}, {}, {}
    for stage, role in zip(STAGES, ('assembler', 'omission_auditor')):
        state = run['stages'][stage]
        bundle = state['output_bundle']
        manifest = _json(read(bundle['manifest']))
        contract = state['output_contract']
        if role == 'assembler' and not collect_only:
            companions = {p['path'] for p in contract['outputs'] if p['kind'] == 'companion'}
            require({CASH, GROWTH} <= companions, 'Require both historical companions')
            for pin in bundle['files']:
                if pin['path'] in (CASH, GROWTH):
                    histories[pin['path']] = _json(read(pin))
        require(same_binding(manifest, dict(version='review_output_bundle_v1',
                binding=binding(run, stage), contract=contract, files=bundle['files'])),
                'Different original bundle')
        for pin in contract['dependencies'] + bundle['files']:
            text = read(pin).decode('utf-8')
            require(documents.setdefault(pin['path'], text) == text, 'Conflicting file')
        passes[stage] = manifest
        names = {p['path'] for p in contract['outputs'] if p['kind'] == 'output'
                 and p['path'].lower().endswith('.json')}
        require(len(names) == 1, 'One original JSON answer required')
        record = _json(documents[names.pop()].encode())
        require(isinstance(record, dict), 'Invalid original')
        output = record.get('output', record)
        _check_first_pass(run, role, record, output)
        if 'output' in record:
            require(record.get('independent_first_pass') is True
                    and record.get('run_id') == state['agent_id']
                    and record.get('input_hash') == state['input_hash'] and record.get('role') == role,
                    'Incomplete author identity')
        originals[role] = output
    seed = _json(read(state['package']['input']))
    check_research_input(run, seed, read)
    require(canonical_hash(seed) == state['input_hash'], 'Changed research inventory')
    sources = set() if collect_only else first_passes(seed, originals, histories)
    package = dict(pair_id=pair(run, collect_only=collect_only), passes=passes, documents=documents)
    return package, seed, originals, sources


def coordinator_answer(result):
    """Separate an unusable envelope from substantive reconciliation findings."""
    messages = result.get('messages')
    try:
        if (result.get('clean') is not True or not isinstance(messages, list) or not messages
                or not all(isinstance(item, str) for item in messages)):
            raise ValueError('Missing clean coordinator return')
        answer = checked_json(messages[-1].encode('utf-8'))
        if not isinstance(answer, dict) or answer.get('decision') not in ('ready', 'hold'):
            raise ValueError('Missing coordinator decision')
        if answer['decision'] == 'ready':
            fields = dict(pair_id=str, reading_complete=bool, outstanding=list, core_evidence_pack=dict,
                          claims=list, source_manifest=list, findings=dict, companion_review=dict, source_checks=dict)
            if any(not isinstance(answer.get(name), kind) for name, kind in fields.items()):
                raise ValueError('Incomplete coordinator envelope')
    except (ValueError, RecursionError) as exc:
        # A truncated final message cannot erase a verified earlier objection.
        if result.get('clean') is True:
            issue = draft_blocker(result, None)
            if issue:
                raise AnalyticalHold(issue) from exc
        raise MalformedOutput('Malformed coordinator return. Inspect the archived response.') from exc
    if answer['decision'] == 'hold':
        reason = answer.get('reason')
        detail = display_reason(reason) if isinstance(reason, str) else ''
        raise AnalyticalHold('Coordinator objection: ' + (detail or 'Inspect the original findings.'))
    issue = draft_blocker(result, messages[-1])
    if issue:
        raise AnalyticalHold(issue)
    return answer


def candidate_structure(key, symbol, answer, seed, originals):
    """Shared structural checks. Only candidate_for can check actual host search evidence."""
    require(isinstance(answer, dict) and answer.get('pair_id') == key
            and answer.get('decision') == 'ready' and answer.get('reading_complete') is True
            and answer.get('outstanding') == [], 'Coordinator held or review incomplete')
    require(isinstance(answer.get('core_evidence_pack'), dict)
            and isinstance(answer.get('claims'), list) and isinstance(answer.get('source_manifest'), list),
            'Missing reconciled pack, claims or manifest')
    value = evidence_verifier_input(seed, answer['core_evidence_pack'], answer['claims'],
        originals['assembler'], originals['omission_auditor'], answer['source_manifest'])
    validate_supervised_pack(value['core_evidence_pack'], symbol)
    return value, validate_evidence_candidate(value)


def candidate_for(run, answer, seed, originals, sources, searches):
    value, receipt = candidate_structure(pair(run), run['symbol'], answer, seed, originals)
    review_outcomes(answer, value, originals, sources, searches)
    return value, receipt


def validate_observations(turn, observations, terminal):
    require(isinstance(observations, dict) and set(observations) <= {'start', 'finish'}
            and all(isinstance(item, dict) for item in observations.values()),
            'Missing host observations')
    start = observations.get('start')
    finish = observations.get('finish')
    if start is not None:
        require(same_binding(start, dict(id=turn['id'], status='inProgress',
                                        startedAt=turn.get('startedAt'))), 'Conflicting host observations')
    if finish is not None:
        require(start is not None and finish.get('status') == turn.get('status')
                and finish.get('id') == turn['id'] and (finish.get('terminal') is None or
                same_binding(finish['terminal'], terminal)), 'Conflicting host observations')


def check_turn(run, key, pin, read):
    """Read the immutable controller observation separately from the answer."""
    intent = run.get('research_claims', {}).get(key)
    require(intent and isinstance(pin, dict) and pin.get('path') == key+'-host-turn.json',
            'Missing coordinator turn receipt')
    record = _json(read(pin))
    require(isinstance(record, dict) and record.get('receipt_source') == 'host_controller'
            and record.get('pair_id') == key and same_binding(record.get('intent'), intent)
            and isinstance(record.get('turn'), str) and record['turn'].strip(),
            'Wrong coordinator turn binding')
    turn_id = record['turn']
    if record.get('origin') == 'turn/started':
        start = record.get('start')
        require(isinstance(start, dict) and start.get('id') == turn_id
                and start.get('status') == 'inProgress', 'Missing coordinator start notification')
    else:
        # A lost start reply can be recovered only from the single original
        # prompt and its persisted lifecycle, never a thread status alone.
        proof = record.get('terminal_event')
        require(record.get('origin') == 'thread/read' and isinstance(proof, dict)
                and proof.get('thread_id') == intent['thread'] and proof.get('turn_id') == turn_id
                and proof.get('status') in ('completed', 'failed', 'interrupted')
                and record.get('prompt_hash') == intent['input_hash'],
                'Missing original coordinator lifecycle')
    return record


def terminal_response(run, key, pin, read):
    intent = run.get('research_claims', {}).get(key)
    claim = run.get('activities', {}).get(key)
    require(intent and claim and claim['agent_id'] == intent['thread']
            and claim['input_hash'] == intent['input_hash'] and claim['kind'] == 'coordinator'
            and not claim.get('historical') and isinstance(pin, dict)
            and pin.get('path') == key+'-response.json', 'Require the original coordinator receipt')
    result = _json(read(pin))
    require(isinstance(result, dict) and result.get('thread') == intent['thread']
            and result.get('model') == intent['model'] and result.get('input_hash') == intent['input_hash']
            and result.get('pair_id') == key and isinstance(result.get('turn'), dict),
            'Wrong coordinator response')
    turn = result['turn']
    require(isinstance(turn.get('id'), str) and turn['id'].strip()
            and turn.get('status') in ('completed', 'failed', 'interrupted')
            and same_binding(result.get('terminal_event'), terminal_event(intent['thread'], turn)),
            'Missing coordinator terminal evidence')
    bound = run.get('research_turns', {}).get(key)
    require(bound and bound['thread'] == intent['thread'] and bound['turn'] == turn['id'],
            'Unbound or different coordinator turn')
    record = check_turn(run, key, bound['receipt'], read)
    require(record['turn'] == turn['id'], 'Different archived coordinator turn')
    validate_observations(turn, result.get('observations'), result['terminal_event'])
    if record['origin'] == 'turn/started':
        require(same_binding(record['start'], result['observations'].get('start')),
                'Missing or conflicting coordinator start')
    else:
        require(same_binding(record['terminal_event'], result['terminal_event']),
                'Different recovered coordinator stop')
    previous = run.setdefault('research_terminals', {}).setdefault(key, pin)
    require(same_binding(previous, pin), 'Different coordinator stop evidence')
    return result


def check_event(store, run, event):
    """Recheck opt-in coordination under the existing archive lock and journal CAS."""
    from work_supervisor import check_peer_dependencies, require_current
    from review_proposal import verify_research_inputs
    action = event['action']
    body = event.get('activity', {})
    require(isinstance(body, dict), 'Invalid coordinator activity')
    collecting = action == 'activity' and body.get('status') == 'blocked'
    recording = 'research_turn' in event
    key = pair(run, collect_only=collecting or recording)
    claim = run.get('activities', {}).get(key)
    require(event['research_coordination'] == VERSION and action in ('activity','complete')
            and (action != 'activity' or body.get('id') == key), 'Invalid coordinator event')
    def read(pin):
        return check_file(store.archive, run, pin)

    if recording:
        require(action == 'activity' and body == dict(id=key, status='running')
                and claim and claim['status'] == 'running' and not claim.get('historical')
                and key not in run.get('research_turns', {}), 'Expected one outstanding coordinator')
        pin = event['research_turn']
        record = check_turn(run, key, pin, read)
        run.setdefault('research_turns', {})[key] = dict(thread=record['intent']['thread'],
                                                         turn=record['turn'], receipt=pin)
        return
    if collecting:
        # Receipt-only closure is safe even if the Base moved or an older
        # journal was cancelled. Never approve a candidate on this path.
        artifacts = body.get('artifacts')
        require(claim and claim['status'] == 'running' and isinstance(artifacts, list)
                and len(artifacts) == 1 and (event.get('collect_only') is True or
                event.get('failure_kind') in ('analytical_validation', 'malformed_output', 'infrastructure_interruption')),
                'Require a coordinator stop with the original response')
        result = terminal_response(run, key, artifacts[0], read)
        if not event.get('collect_only'):
            kind = 'infrastructure_interruption'
            if result['turn']['status'] == 'completed':
                # A well-formed answer can still fail analytical checks in candidate_for.
                kind = 'analytical_validation'
                try:
                    coordinator_answer(result)
                except (AnalyticalHold, MalformedOutput) as exc:
                    kind = exc.kind
            require(event['failure_kind'] == kind, 'Coordinator failure differs from the original return')
        return
    require_current(store, run)
    require(run['stages']['evidence_verifier']['status'] == 'pending'
            and not any(k != key and not n.get('historical') and n['status'] == 'running'
                        and n.get('stage') in (*STAGES, 'evidence_verifier')
                        for k, n in run.get('activities', {}).items())
            and not any(b['status'] != 'resolved' for b in run.get('blockers', {}).values())
            and not any(not n.get('historical') and (n.get('status') in ('failed','blocked')
                        or n.get('failure', {}).get('kind') == 'analytical_validation')
                        for n in run.get('activities', {}).values()),
            'Resolve outstanding holds before research continuation')
    files = store.archive.get(run['symbol'], run['id'])['files']
    for stage in STAGES:
        state = run['stages'][stage]
        require(state.get('output_bundle') and state.get('checkpoint')
                and state['status'] in (('running', 'completed') if action == 'complete' else ('running',)),
                'Require both current sealed checkpoints')
        read_bundle(store.archive, run, stage, state['output_bundle']['manifest'])
        check_peer_dependencies(store.archive, run, stage, state['output_contract']['dependencies'], files)
    package, seed, originals, sources = inputs(run, read)
    if action == 'activity' and body.get('status') == 'running':
        from review_correction import check_coordinator
        agent = body.get('agent_id')
        require(isinstance(agent, str) and agent and agent == agent.strip()
                and all(a.get('agent_id') != agent for a in run.get('activities', {}).values()),
                'Coordinator must be a fresh isolated thread')
        check_coordinator(run, agent)
        if run.get('fresh'):
            from fresh_inputs import isolation, screen
            from fresh_review import current
            snapshot = current(store, run)
            require(agent not in run['fresh_contexts'] and agent != run['fresh']['administrator_id']
                    and same_binding(event.get('isolation'), isolation(run, 'research_coordinator', agent,
                                                                       canonical_hash(package))),
                    'Require a fresh isolated research coordinator')
            for stage in STAGES:
                for file in run['stages'][stage]['output_bundle']['files']:
                    content = package['documents'][file['path']]
                    screen(_json(content.encode()) if file['path'].lower().endswith('.json') else content, snapshot)
        require(not claim and body.get('kind') == 'coordinator' and body.get('stage') == 'evidence_verifier'
                and body.get('depends_on') == [stage_node_id(s, run['stages'][s]) for s in STAGES]
                and body.get('agent_id') not in [run['stages'][s]['agent_id'] for s in STAGES]
                and body.get('input_hash') == canonical_hash(package), 'Conflicting coordinator claim')
        model = event.get('research_model')
        require(isinstance(model, str) and model.strip() and key not in run.get('research_claims', {}),
                'Missing model or duplicate research commitment')
        run.setdefault('research_claims', {})[key] = dict(thread=agent, model=model,
                                                           input_hash=body['input_hash'])
        return
    intent = run.get('research_claims', {}).get(key)
    require(intent and claim and claim['agent_id'] == intent['thread']
            and claim['input_hash'] == intent['input_hash'] and not claim.get('historical') and claim['input_hash'] == canonical_hash(package)
            and claim['kind'] == 'coordinator', 'Research claim changed')
    if action == 'complete':
        require(event.get('stage') in STAGES and claim['status'] == 'completed', 'Missing review')
        artifacts = claim['artifacts']
    else:
        require(claim['status'] == 'running' and body.get('status') == 'completed', 'Invalid review state')
        artifacts = body.get('artifacts', [])
    require(isinstance(artifacts, list) and len(artifacts) == 3, 'Expected review, candidate and preflight receipt')
    result = terminal_response(run, key, artifacts[0], read)
    candidate, receipt = [_json(read(pin)) for pin in artifacts[1:]]
    require(result['turn']['status'] == 'completed' and result.get('clean') is True
            and isinstance(result.get('messages'), list) and result['messages']
            and all(isinstance(m, str) for m in result['messages']), 'Incomplete coordinator execution')
    expected, proof = candidate_for(run, coordinator_answer(result), seed, originals,
                                    sources, result.get('searches'))
    require(same_binding(expected, candidate) and same_binding(proof, receipt), 'Different reconciled candidate')
    verify_research_inputs(run, store.archive, candidate)
