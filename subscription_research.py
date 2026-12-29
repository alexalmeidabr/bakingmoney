"""Bounded subscription coordination for two independently sealed research passes."""
from agentic_review_provenance import canonical_hash
from evidence_provenance import (evidence_verifier_input, validate_evidence_candidate,
                                 validate_supervised_draft, validate_supervised_pack)
from review_preparation import _json
from review_recovery import binding, check_file, read_bundle, same_binding
from review_runs import RunConflict
from subscription_evidence import activation_id, terminal_event

VERSION = 'subscription_research_v1'
STAGES = ('evidence_assembler', 'omission_auditor')


def require(condition, reason):
    if not condition:
        raise RunConflict(reason)


def pair(run):
    """Stable across arrival order, heartbeats and unrelated journal revisions."""
    from work_supervisor import VERSION as supervisor, global_hold
    require(run.get('supervisor_version') == supervisor and run.get('save_required') is False
            and run.get('review_kind') == 'full' and not global_hold(run),
            'Open supervised read-only full review required')
    first, second = [run['stages'][s] for s in STAGES]
    require(all(activation_id(s) and s.get('lease_id') and s.get('agent_id')
                and s['status'] in ('running', 'completed') for s in (first, second))
            and first['agent_id'] != second['agent_id']
            and activation_id(first) != activation_id(second)
            and first['input_hash'] == second['input_hash']
            and same_binding(first['package']['input'], second['package']['input']),
            'Require distinct committed subscription authors with identical research input')
    return 'research-' + canonical_hash([
        [binding(run, stage), activation_id(run['stages'][stage])] for stage in STAGES])


def inputs(run, read):
    """Rebuild the exact common package on both sides of the loopback connection."""
    from review_proposal import _check_first_pass
    from work_supervisor import check_research_input
    documents, passes, originals = {}, {}, {}
    for stage, role in zip(STAGES, ('assembler', 'omission_auditor')):
        state = run['stages'][stage]
        bundle = state['output_bundle']
        manifest = _json(read(bundle['manifest']))
        contract = state['output_contract']
        if role == 'assembler':
            companions = {p['path'] for p in contract['outputs'] if p['kind'] == 'companion'}
            require({'cash_reconciliation.json','growth_trajectory.json'} <= companions,
                    'Automatic research review requires both named historical companions')
            for pin in bundle['files']:
                if pin['path'] in ('cash_reconciliation.json','growth_trajectory.json'):
                    doc = _json(read(pin))
                    require(isinstance(doc, dict) and doc and doc.get('symbol', run['symbol']) == run['symbol'],
                            'Invalid historical companion')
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
    draft = originals['assembler']
    require(isinstance(draft.get('draft_pack'), dict) and isinstance(draft.get('draft_claims'), list),
            'Incomplete original draft')
    validate_supervised_pack(draft['draft_pack'], run['symbol'])
    validate_supervised_draft(draft)
    return dict(pair_id=pair(run), passes=passes, documents=documents), seed, originals


def candidate_for(run, answer, seed, originals):
    """The coordinator cannot rewrite either author's first pass or close a finding."""
    require(isinstance(answer, dict) and answer.get('pair_id') == pair(run)
            and answer.get('decision') == 'ready' and answer.get('reading_complete') is True
            and answer.get('outstanding') == [] and isinstance(answer.get('companion_review'), str)
            and answer['companion_review'].strip(), 'Coordinator held or review incomplete')
    require(isinstance(answer.get('core_evidence_pack'), dict)
            and isinstance(answer.get('claims'), list) and isinstance(answer.get('source_manifest'), list),
            'Missing reconciled pack, claims or manifest')
    value = evidence_verifier_input(seed, answer['core_evidence_pack'], answer['claims'],
        originals['assembler'], originals['omission_auditor'], answer['source_manifest'])
    validate_supervised_pack(value['core_evidence_pack'], run['symbol'])
    receipt = validate_evidence_candidate(value)
    citations = {a['source_id'] for c in value['claims'] for a in c['anchors']}
    citations.update(source for row in originals['omission_auditor']['coverage']
                     if row['status'] == 'reviewed' for source in row['source_ids'])
    for name, keys in (
            ('findings', {role+'/'+f['id'] for role, doc in originals.items() for f in doc['findings']}),
            ('source_checks', citations)):
        rows = answer.get(name)
        require(isinstance(rows, dict) and set(rows) == keys
                and all(isinstance(s, str) and s.strip() for s in rows.values()),
                'Incomplete coordinator review of ' + name)
    return value, receipt


def check_event(store, run, event):
    """Recheck opt-in coordination under the existing archive lock and journal CAS."""
    from work_supervisor import check_peer_dependencies, require_current
    from review_proposal import verify_research_inputs
    key = pair(run)
    action = event['action']
    body = event.get('activity', {})
    claim = run.get('activities', {}).get(key)
    require(event['research_coordination'] == VERSION and action in ('activity','complete')
            and (action != 'activity' or body.get('id') == key), 'Invalid coordinator event')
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
    def read(pin):
        return check_file(store.archive, run, pin)
    package, seed, originals = inputs(run, read)
    if action == 'activity' and body.get('status') == 'running':
        from review_correction import check_coordinator
        agent = body.get('agent_id')
        require(isinstance(agent, str) and agent and agent == agent.strip()
                and all(a.get('agent_id') != agent for a in run.get('activities', {}).values()),
                'Coordinator must be a fresh isolated thread')
        check_coordinator(run, agent)
        require(not claim and body.get('kind') == 'coordinator' and body.get('stage') == 'evidence_verifier'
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
    require(len(artifacts) == 3, 'Expected review, candidate and preflight receipt')
    result, candidate, receipt = [_json(read(pin)) for pin in artifacts]
    require(isinstance(result, dict) and result.get('thread') == claim['agent_id']
            and result.get('model') == intent['model']
            and result.get('clean') is True and result.get('researched') is True
            and isinstance(result.get('messages'), list) and result['messages']
            and all(isinstance(m, str) for m in result['messages'])
            and result.get('input_hash') == claim['input_hash'] and result.get('pair_id') == key
            and isinstance(result.get('turn'), dict) and result['turn'].get('status') == 'completed'
            and isinstance(result['turn'].get('id'), str) and result['turn']['id'].strip()
            and result.get('terminal_event') ==
            terminal_event(claim['agent_id'], result['turn']), 'Missing coordinator terminal evidence')
    expected, proof = candidate_for(run, _json(result['messages'][-1].encode()), seed, originals)
    require(same_binding(expected, candidate) and same_binding(proof, receipt), 'Different reconciled candidate')
    verify_research_inputs(run, store.archive, candidate)
