"""Administrative durability only. Never dispatches, validates analysis or saves."""
import copy
import json
from evaluation_archive import token, upload_name, ArchiveConflict
from review_workflow import receipt

MAX_FILES = 500
ACTIONS = {'output_contract', 'output_bundle', 'recover_output'}
FAILURES = {'infrastructure_interruption', 'missing_artifacts', 'analytical_validation', 'malformed_output', 'stall'}
RECOVERABLE_FAILURES = {'infrastructure_interruption', 'missing_artifacts', 'stall'}


def target(run, stage, activity_id=None):
    s = run.get('activities',{}).get(activity_id,{}) if activity_id else run['stages'].get(stage,{})
    if not s or s.get('historical') or (activity_id and s.get('stage')!=stage):
        raise ValueError('Current invocation in exact stage required')
    return s


def binding(run, stage, activity_id=None):
    s = target(run,stage,activity_id)
    result = dict(run_id=run['id'], symbol=run['symbol'], base_version_id=run['base_version_id'],
        stage=stage, attempt=s.get('attempt',1), lease_id=s.get('lease_id',s.get('id')), agent_id=s['agent_id'],
        input_hash=s['input_hash'], methodology_hashes=copy.deepcopy(run['input_hashes']))
    if activity_id: result['activity_id']=activity_id
    if run.get('fresh'):
        from fresh_review import marker
        result['fresh_review'] = marker(run)
        entry = run['fresh_contexts'].get(s['agent_id'])
        if entry:
            from agentic_review_provenance import canonical_hash
            result['isolation_hash'] = canonical_hash(entry)
    if run.get('targeted'):
        result['target_id'] = run['target_id']
        if stage in ('scenario_a', 'scenario_b', 'scenario_c', 'scenario_d', 'scenario_e', 'scenario_validation'):
            result['targeted_decision_id'] = run['scenario_decision']['id']
    return result


def same_binding(actual, expected):
    """Compare all invocation fields without treating booleans as integer IDs."""
    return json.dumps(actual, sort_keys=True, allow_nan=False) == json.dumps(
        expected, sort_keys=True, allow_nan=False)


def check_evidence_identity(record, role, expected):
    """A flat report may omit author metadata but cannot contradict the assignment."""
    from review_runs import RunConflict
    fields = dict(role=role, run_id=expected['agent_id'], input_hash=expected['input_hash'],
                  binding=expected)
    if role in ('assembler', 'omission_auditor'):
        fields['independent_first_pass'] = True
    for name, value in fields.items():
        if name in record and not same_binding(record[name], value):
            raise RunConflict(f'{role} {name} conflicts with the current invocation')


def pins(values):
    if not isinstance(values, list) or not values or len(values)>MAX_FILES:
        raise ValueError(f'Nonempty complete file receipt list required (maximum {MAX_FILES})')
    result = [receipt(p) for p in values]
    for p in result: token(p['path'])
    if len({p['path'].casefold() for p in result}) != len(result):
        raise ValueError('Duplicate archive filename')
    return result


def check_file(archive, run, pin):
    pin = receipt(pin)
    raw, actual = archive.read(run['symbol'],run['id'],pin['path'])
    if any(actual[k]!=pin[k] for k in pin):
        raise ValueError('Archive receipt mismatch: '+pin['path'])
    return raw


def validate_destinations(deps, outputs):
    if not isinstance(outputs,list) or not 1<=len(outputs)<=MAX_FILES:
        raise ValueError('Declare every required original and companion before dispatch')
    for out in outputs:
        if not isinstance(out,dict) or set(out)!={'path','kind'} or out['kind'] not in {
                'output','companion','source_receipt','handoff','manifest'}:
            raise ValueError('Output requires portable path and declared kind')
        upload_name(out['path'])
    names = [p['path'].casefold() for p in deps+outputs]
    if len(set(names))!=len(names) or not {'output','handoff'}<={p['kind'] for p in outputs}:
        raise ValueError('Distinct complete output and handoff names required')


def contract(run, stage, dependencies, outputs, activity_id=None):
    deps = pins(dependencies)
    validate_destinations(deps, outputs)
    identity=binding(run,stage,activity_id)
    check_ownership(run,identity,outputs,new_destinations=not bool(target(run,stage,activity_id).get('output_contract')))
    return dict(version='review_output_contract_v1',binding=identity,
                dependencies=deps,outputs=copy.deepcopy(outputs))


def check_output_names(run, paths):
    # Some role contracts are first uploaded much later in the review.
    if run.get('supervisor_version'):
        from review_preparation import DISPATCH_ROLES
        from economic_review import METHOD_FILES
        reserved = {name.casefold() for name in (*METHOD_FILES, *DISPATCH_ROLES.values())}
        if any(path.casefold() in reserved for path in paths):
            raise ValueError('Output filename is reserved for a mandatory review document')


def check_ownership(run, identity, outputs, new_destinations=True):
    states=[*run['stages'].values(),*run.get('activities',{}).values(),
            *[h['state'] for h in run.get('stage_history',[])]]
    names={p['path'].casefold() for p in outputs}
    if new_destinations:
        check_output_names(run, names)
    for state in states:
        legacy=state.get('legacy_output_recovery')
        if legacy and legacy['binding']!=identity:
            reserved=legacy['files']+(legacy['dependencies'] if new_destinations else [])
            if names & {p['path'].casefold() for p in reserved}:
                raise ValueError('Output belongs to a preserved legacy invocation')
        prior=state.get('output_contract')
        if prior and prior['binding']!=identity:
            reserved=prior['outputs']+state.get('output_bundle',{}).get('files',[])
            if new_destinations: reserved=reserved+prior['dependencies']
            if names & {p['path'].casefold() for p in reserved}:
                raise ValueError('Output filenames are reserved by another current or historical invocation')


def validate_upload(run, path, identity):
    """Called under the archive lock shared with contract transactions."""
    upload_name(path)
    if identity is not None:
        if not isinstance(identity,dict): raise ValueError('Exact output invocation binding required')
        stage=identity.get('stage');aid=identity.get('activity_id')
        state=target(run,stage,aid)
        expected = binding(run, stage, aid)
        matches = same_binding(expected, identity) if run.get('supervisor_version') else expected == identity
        if not matches or not state.get('output_contract'):
            raise ValueError('Output upload invocation binding differs from the current contract')
        if state.get('reservation',{}).get('phase')=='reserved':
            raise ValueError('Waiting reservations cannot publish analytical output before activation')
        if state['status'] not in {'reserved','running','blocked'} and not (
                state['status']=='failed' and state.get('failure',{}).get('kind') in RECOVERABLE_FAILURES):
            raise ValueError('Output upload requires an active or recoverable invocation')
        if path.casefold() in {p['path'].casefold() for p in state['output_contract']['dependencies']}:
            raise ValueError('Output collides with protected input')
        # The archive reserves names ignoring case, but bundle receipts are exact.
        if any(p['path'] != path and p['path'].casefold() == path.casefold()
               for p in state['output_contract']['outputs']):
            raise ValueError('Use the exact spelling of the reserved output filename')
        check_output_names(run, [path])
        check_ownership(run,identity,[{'path':path}],new_destinations=False)
    else:
        states=[*run['stages'].values(),*run.get('activities',{}).values(),
                *[h['state'] for h in run.get('stage_history',[])]]
        if any(path.casefold() in {p['path'].casefold() for p in
                s.get('output_contract',{}).get('outputs',[])+s.get('output_bundle',{}).get('files',[])} for s in states):
            raise ValueError('Reserved output upload requires its exact invocation binding')


def read_bundle(archive, run, stage, manifest, activity_id=None):
    if run.get('supervisor_version'):
        check_archive_identity(run, archive.get(run['symbol'], run['id']))
    s=target(run,stage,activity_id); c=s['output_contract']
    if c['binding']!=binding(run,stage,activity_id):
        raise ValueError('Output belongs to changed inputs or another attempt')
    for p in c['dependencies']: check_file(archive,run,p)
    raw=check_file(archive,run,manifest)
    # Strict JSON parser already used by the local preparation/handoff helper.
    from review_preparation import _json
    b=_json(raw)
    if not isinstance(b,dict) or set(b)!={'version','binding','contract','files'} or b['version']!='review_output_bundle_v1':
        raise ValueError('Invalid output bundle manifest')
    expected = binding(run, stage, activity_id)
    if run.get('supervisor_version'):
        matches = same_binding(b['binding'], expected) and same_binding(b['contract'], c)
    else:
        matches = b['binding'] == expected and b['contract'] == c
    if not matches:
        raise ValueError('Bundle does not match exact registered contract')
    files=pins(b['files'])
    # Direct bundle registration must enforce the same reserved names
    # as checkpoint_assignment, including supplementary attachments.
    check_output_names(run, [manifest['path'], *(p['path'] for p in files)])
    check_ownership(run,b['binding'],files,new_destinations=False)
    if not {x['path'] for x in c['outputs']} <= {x['path'] for x in files}:
        raise ValueError('Missing mandatory output companions')
    protected={p['path'].casefold() for p in c['dependencies']}|{manifest['path'].casefold()}
    if any(p['path'].casefold() in protected for p in files):
        raise ValueError('Outputs conflict with dependencies or bundle manifest')
    for p in files: check_file(archive,run,p)
    if run.get('supervisor_version') and not activity_id:
        from subscription_evidence import check_outputs
        check_outputs(archive, run, stage, files)
    return b


def check_archive_identity(run, manifest):
    from economic_review import METHOD_FILES
    if (manifest['symbol'] != run['symbol'] or manifest['run_id'] != run['id']
            or manifest['base_version_id'] != run['base_version_id']
            or run.get('supervisor_version') and (manifest.get('historical')
                                                   or type(manifest['base_version_id']) is not int)):
        raise ValueError('Managed archive run/baseline identity differs')
    archived, pinned = manifest['methodology_hashes'], run['input_hashes']
    if any(name not in archived or name not in pinned or archived[name] != pinned[name] for name in METHOD_FILES):
        raise ValueError('Managed archive canonical methodology pins differ or are missing')
    # Contextual pins remain in the wire binding, outside the canonical ten.
    if any(pinned.get(name) != value for name, value in archived.items() if name not in METHOD_FILES):
        raise ValueError('Managed archive additional dependency pins differ')
    if run.get('fresh') and manifest.get('research_cutoff') != run['fresh']['cutoff']:
        raise ValueError('Fresh review cutoff differs from the original archive')
    if run.get('targeted') and manifest.get('research_cutoff') != run['targeted']['cutoff']:
        raise ValueError('Targeted archive cutoff differs from the original issue')


def validate_archive_event(archive, run, event):
    stage=event.get('stage'); aid=event.get('activity_id'); s=target(run,stage,aid)
    if event['action']=='output_contract':
        c=contract(run,stage,event.get('dependencies'),event.get('outputs'),aid)
        if run.get('fresh'):
            from fresh_inputs import check_contract
            check_contract(archive, run, stage, s, c)
        if run.get('targeted') and run.get('targeted_policy') not in c['dependencies']:
            raise ValueError('Include the exact adopted targeted policy in every assignment')
        m=archive.get(run['symbol'],run['id'])
        from economic_review import METHOD_FILES
        if run.get('supervisor_version'):
            from work_supervisor import AUTHOR_STAGES, SCENARIOS, check_author_contract, check_peer_dependencies
            if not aid and stage in AUTHOR_STAGES:
                check_author_contract(archive, run, stage, c)
                check_peer_dependencies(archive, run, stage, c['dependencies'], m['files'])
            elif aid and stage in AUTHOR_STAGES and s.get('kind') == 'agent':
                check_peer_dependencies(archive, run, stage, c['dependencies'], m['files'], agent=s['agent_id'])
            elif not aid and stage == 'scenario_validation' and (run.get('economic_contract') or run.get('targeted') or run.get('fresh')):
                records = [p for p in c['outputs'] if p['kind'] in {'output', 'companion'}
                           and p['path'].lower().endswith('.json')]
                if len(records) < 2:
                    raise ValueError('Declare both JSON request and preview for compatible validation')
            elif not aid and stage in {'lead', 'evidence_preflight', 'variables_preflight'}:
                if not any(p['kind'] == 'output' and p['path'].lower().endswith('.json') for p in c['outputs']):
                    raise ValueError('Declare a JSON output for the supervised ' + stage + ' record')
            elif aid and s.get('kind') == 'agent' and s.get('phase') == 'economic_challenge':
                from work_supervisor import check_economic_reviewer
                check_economic_reviewer(run, s)
                check_author_contract(archive, run, 'economic_challenger', c)
        check_archive_identity(run, m)
        invocation_pins = run['input_hashes']
        if 'input_hashes' in event and event['input_hashes']!=invocation_pins:
            raise ValueError('Complete invocation dependency pins differ')
        if not s.get('output_contract') and any(p['path'].casefold() in {
                name.casefold() for name in m['files']} for p in c['outputs']):
            raise ValueError('Register fresh output destinations before dispatch; do not relabel existing files')
        from review_preparation import _json
        from agentic_review_provenance import canonical_hash
        from review_continuation import required_dependencies
        if any(pin not in c['dependencies'] for pin in required_dependencies(run)):
            raise ValueError('Include the full current amendment manifest in every new author contract')
        from economic_contract_compatibility import check_dependencies
        check_dependencies(run, c['dependencies'])
        declared={p['path']:p['sha256'] for p in c['dependencies']}
        if any(declared.get(name)!=digest for name,digest in run['input_hashes'].items() if name in METHOD_FILES):
            raise ValueError('Archive all complete pinned canonical methodology files before dispatch')
        input_found=False
        for p in c['dependencies']:
            raw=check_file(archive,run,p)
            if p['path'].lower().endswith('.json'):
                document = _json(raw)
                if not input_found and canonical_hash(document) == s['input_hash']:
                    input_found = True
                    if run.get('supervisor_version') and not aid and stage in SCENARIOS:
                        from review_proposal import verify_scenario_inputs
                        verify_scenario_inputs(run, archive, document)
        if not input_found: raise ValueError('Archive the complete JSON role input matching the invocation input hash')
    else:
        pin=event.get('manifest') if event['action']=='output_bundle' else s['output_bundle']['manifest']
        return read_bundle(archive,run,stage,pin,aid)


def record_output(archive, run, event, now):
    stage=event.get('stage'); aid=event.get('activity_id'); s=target(run,stage,aid)
    if not archive: raise ValueError('Managed archive required for durable output events')
    lease=s.get('lease_id',s.get('id'))
    if not lease or event.get('lease_id')!=lease:
        raise ValueError('Exact current worker lease required')
    action=event['action']
    if s.get('reservation',{}).get('phase')=='reserved' and action!='output_contract':
        raise ValueError('A waiting reservation cannot publish analytical outputs or recover execution')
    if action=='recover_output':
        if s['status'] not in {'blocked','failed'} or event.get('worker_stopped') is not True or not str(event.get('reason','')).strip():
            from review_runs import RunConflict
            raise RunConflict('Recover only blocked work after confirmed host stop and exact archive retrieval')
        if s.get('failure',{}).get('kind') not in RECOVERABLE_FAILURES:
            raise ValueError('Explicit recoverable failure required; infrastructure recovery cannot override analytical failure')
        if not s.get('output_bundle'): raise ValueError('No verified complete bundle to recover')
        validate_archive_event(archive,run,event)
        s.setdefault('recovery_history',[]).append(dict(at=now,failure=copy.deepcopy(s.get('failure')),
            reason=event['reason'],manifest=s['output_bundle']['manifest']))
        s.update(status='running',heartbeat_at=now,progress_at=now,message='Exact bundle recovered; analytical validation remains required')
        s.pop('finished_at',None); s.pop('failure',None)
        return
    reconciling_failed_bundle=(action=='output_bundle' and s['status']=='failed'
        and s.get('failure',{}).get('kind') in RECOVERABLE_FAILURES)
    if s['status'] not in {'reserved','running','blocked'} and not reconciling_failed_bundle:
        raise ValueError('Current running/blocked or recoverable failed output invocation required')
    if action=='output_contract':
        c=contract(run,stage,event.get('dependencies'),event.get('outputs'),aid)
        if s.get('output_contract') and s['output_contract']!=c:
            from review_runs import RunConflict
            raise RunConflict('Output contract is immutable; retain original attempt')
        validate_archive_event(archive,run,event)
        s.setdefault('output_contract',c)
        from economic_contract_compatibility import mark_contract
        mark_contract(run, s)
    else:
        if not s.get('output_contract'): raise ValueError('Register complete output contract before dispatch')
        b=validate_archive_event(archive,run,event)
        pin=receipt(event['manifest'])
        old=s.get('output_bundle')
        if old and old['manifest']!=pin: raise ValueError('Bundle checkpoint is immutable')
        s.setdefault('output_bundle',dict(manifest=pin,files=b['files'],verified_at=now))


def check_preflight_request(record):
    """An explicit request must be an object, even when a standalone receipt is allowed."""
    from review_runs import RunConflict
    if any(k in record and not isinstance(record[k], dict) for k in ('request', 'payload')):
        raise RunConflict('Invalid archived preflight request')
    if 'request' in record and 'payload' in record and not same_binding(record['request'], record['payload']):
        raise RunConflict('Conflicting preflight request and payload')
    request = record.get('request', record.get('payload', {}))
    for key in ('symbol', 'base_version_id', 'methodology_version', 'core_evidence_pack',
                'evidence_provenance', 'base_case', 'key_variables', 'removed_variables'):
        if key in record and key in request and not same_binding(record[key], request[key]):
            raise RunConflict('Conflicting preflight request field: ' + key)
    response = record.get('response')
    if isinstance(response, dict):
        for key in ('ok', 'status', 'symbol', 'base_version_id', 'core_evidence_pack',
                    'evidence_provenance_receipt', 'methodology_version', 'issues', 'support_preview'):
            if key in record and key in response and not same_binding(record[key], response[key]):
                raise RunConflict('Conflicting preflight response field: ' + key)


def stage_json_records(state, files):
    """Contracted gate decisions must come from declared outputs, never handoffs."""
    contract = state.get('output_contract')
    declared = {p['path'] for p in contract['outputs'] if p['kind'] == 'output'} if contract else None
    for pin in files:
        if (isinstance(pin, dict) and str(pin.get('path', '')).lower().endswith('.json')
                and (declared is None or pin['path'] in declared)):
            yield pin


def operational_hold(run):
    """Shared holds before activating a reservation or resuming validation."""
    if run.get('supervisor_version'):
        if run.get('restore_reconciliation_required'):
            return 'reconcile_restore'
        from review_infrastructure import ACTIVE
        task = run.get('infrastructure_recovery')
        if task and task.get('state') in ACTIVE:
            return 'reconcile_infrastructure'
        from review_continuation import check_host_certainty
        from review_runs import RunConflict
        try:
            check_host_certainty(run)
        except RunConflict:
            return 'reconcile_delivery'
        if run.get('fresh'):
            from fresh_review import hold
            if hold(run):
                return 'reconcile_fresh_review'
        if run.get('targeted'):
            from targeted_review import active_finding
            if active_finding(run):
                return 'reconcile_targeted_review'
    return None


def validation_hold(run, stage, *, activity_id=None):
    """A verified bundle survives a pause, but cannot authorize a restart."""
    hold = operational_hold(run)
    if hold:
        return hold
    if run.get('supervisor_version') and run.get('continuation'):
        from review_continuation import check_recovery_gate
        from review_runs import RunConflict, STAGES
        try:
            check_recovery_gate(run, stage, STAGES, activity_id=activity_id)
        except RunConflict:
            return 'resolve_blocker'
    return None


def validation_guidance(run, stage, default):
    """Keep instructions tied to this exact lease and its host acknowledgement."""
    dispatches = run.get('recovery_dispatches')
    status = run['stages'][stage]['status']
    interrupted = run.get('supervisor_version') and status in {'failed', 'blocked'}
    if run.get('supervisor_version') and stage == 'readback' and any(
            b['status'] == 'recovery_started' for b in run.get('blockers', {}).values()):
        # Delivery must be known before resolution. Once acknowledged, the
        # blocker still prevents closure even while a validator is running.
        return validation_hold(run, stage) or 'resolve_blocker'
    if interrupted and not run['stages'][stage].get('failure', {}).get('kind'):
        default = 'classify_failure'
        if stage == 'scenario_validation':
            from review_validation_reconciliation import candidate
            if candidate(run):
                default = 'inspect_validation_reconciliation'
    else:
        default = validation_hold(run, stage) or default
    if not dispatches or (status != 'running' and not interrupted):
        return default
    from review_continuation import dispatch_identity
    key = dispatch_identity(binding(run, stage))
    record = dispatches.get(key, {})
    if run.get('supervisor_version') and key in run.get('recovery_validator_stops', {}):
        return default
    if interrupted and record.get('state') == 'accepted':
        return 'verify_validator_stop'
    if interrupted and record.get('state') == 'rejected':
        return default
    return {'committed': 'reconcile_delivery', 'accepted': 'await_validation',
            'rejected': 'inspect_recovery'}.get(record.get('state'), default)


def recovery_plan(archive, run):
    result=dict(version='review_recovery_v1',run_id=run['id'],symbol=run['symbol'],
        revision=run['revision'],base_version_id=run['base_version_id'],input_hashes=run['input_hashes'],
        saved_version_id=run['stages'].get('save',{}).get('saved_version_id'),stages={},activities={},
        scope='Archive integrity only; no analytical approval, dispatch, repinning or valuation save')
    result.update(status=run['status'], abandonment=copy.deepcopy(run.get('abandonment')),
                  parent_run_id=run.get('parent_run_id'), replaces_run_id=run.get('replaces_run_id'))
    if 'supervision' in run:
        result['supervision'] = copy.deepcopy(run['supervision'])
    if 'routing' in run:
        result['routing'] = copy.deepcopy(run['routing'])
    archive_error = None
    if run.get('supervisor_version'):
        try:
            check_archive_identity(run, archive.get(run['symbol'], run['id']))
        except (KeyError, OSError, ValueError) as exc:
            archive_error = str(exc)
    invocations=[(stage,None,s) for stage,s in run['stages'].items()]
    invocations += [(s.get('stage'),aid,s) for aid,s in run.get('activities',{}).items()
                    if s.get('output_contract') and not s.get('historical')]
    for stage,aid,s in invocations:
        from review_reservations import used
        p=dict(analytical_gate=s['status'],output_state='untracked',next_action='existing_protocol',
            failure=s.get('failure'),last_progress_at=s.get('progress_at'),
            missing_files=[],invalid_files=[],preserved_files=[],execution_budget_used=used(s),
            reservation=copy.deepcopy(s.get('reservation')))
        c=s.get('output_contract')
        if s.get('legacy_output_recovery'):
            legacy=s['legacy_output_recovery']
            p.update(binding=legacy['binding'],manifest=legacy['manifest'],
                     dependencies=legacy['dependencies'],preserved_files=legacy['files'])
            try:
                from legacy_review_recovery import verify
                verify(archive,run,stage,legacy['manifest'])
                p.update(output_state='legacy_originals_verified',
                         next_action='retain_completed' if s['status']=='completed' else 'resume_validation_only')
            except (KeyError,OSError,ValueError) as exc:
                p.update(output_state='unverifiable',next_action='reconcile_artifacts',error=str(exc))
        if c:
            p.update(binding=c['binding'],dependencies=c['dependencies'],outputs=c['outputs'])
            try: m=archive.get(run['symbol'],run['id'])
            except (KeyError,OSError,ValueError): m={'files':{}}
            expected={x['path']:x for x in c['outputs']}
            refs={x['path']:x for x in s.get('output_bundle',{}).get('files',[])}
            if run.get('supervisor_version') and s.get('reservation', {}).get('phase') == 'reserved':
                reserved = {name.casefold() for name in expected}
                p['invalid_files'].extend(name for name in m['files']
                                          if name.casefold() in reserved and name not in expected)
            for name in expected.keys()|refs.keys():
                pin=refs.get(name) or m['files'].get(name)
                if pin is None: p['missing_files'].append(name);continue
                pin={k:pin[k] for k in ('path','sha256','bytes')}
                try: check_file(archive,run,pin); p['preserved_files'].append(pin)
                except (KeyError,OSError,ValueError): p['invalid_files'].append(name)
            for pin in c['dependencies']:
                try: check_file(archive,run,pin)
                except (KeyError,OSError,ValueError): p['invalid_files'].append(pin['path'])
            p['output_state']='files_preserved' if p['preserved_files'] else 'no_output'
            p['next_action']='recover_missing_originals' if p['missing_files'] else 'finish_handoff'
            if s.get('output_bundle'):
                p['manifest']=s['output_bundle']['manifest']
                try:
                    read_bundle(archive,run,stage,p['manifest'],aid)
                    p.update(output_state='bundle_verified',next_action='retain_completed' if s['status']=='completed' else 'resume_validation')
                except (KeyError,OSError,ValueError) as exc:
                    p.update(output_state='unverifiable',next_action='reconcile_artifacts',error=str(exc))
            if p['next_action'] == 'resume_validation':
                if not aid:
                    p['next_action'] = validation_guidance(run, stage, p['next_action'])
                elif (run.get('supervisor_version') and s['status'] in {'blocked', 'failed'}
                      and not s.get('failure', {}).get('kind')):
                    p['next_action'] = 'classify_failure' if s['status'] == 'blocked' else 'inspect_recovery'
                elif aid:
                    p['next_action'] = validation_hold(run, stage, activity_id=aid) or p['next_action']
            if p['invalid_files']: p.update(output_state='unverifiable',next_action='reconcile_artifacts')
            from subscription_evidence import objection
            finding = objection(run, s)
            if finding and finding['status'] != 'resolved':
                p['next_action'] = 'resolve_analytical_failure'
            elif finding and s.get('failure', {}).get('blocker_id') == finding['id']:
                p['next_action'] = 'inspect_recovery' if s.get('terminal_observation') else 'reconcile_delivery'
            elif s.get('failure',{}).get('kind') == 'analytical_validation':
                p['next_action'] = 'resolve_analytical_failure'
            elif s.get('failure',{}).get('kind') == 'malformed_output':
                p['next_action'] = 'inspect_malformed_output'
        if run.get('supervisor_version') and s.get('reservation', {}).get('phase') == 'reserved':
            from work_supervisor import waiting_package_issue
            # Outputs are expected only after activation. Keep any contradictory
            # originals or broken dependencies visible for reconciliation.
            p['missing_files'] = []
            if p['preserved_files'] or p['invalid_files']:
                p['next_action'] = 'reconcile_artifacts'
            elif s.get('failure', {}).get('kind') != 'analytical_validation':
                from review_reservations import activation_evidence
                if activation_evidence(run, stage, s):
                    p['next_action'] = 'reconcile_delivery'
                elif s['reservation'].get('release_approved'):
                    p['next_action'] = 'cancel_reservation'
                elif waiting_package_issue(run, stage, s):
                    p['next_action'] = 'verify_never_activated'
                else:
                    p['next_action'] = ((operational_hold(run) or 'check_activation')
                                        if s['status'] == 'reserved' else 'verify_never_activated')
        if archive_error is not None and (c or s.get('legacy_output_recovery')):
            p.update(output_state='unverifiable', next_action='reconcile_artifacts', error=archive_error)
        if run.get('abandonment') or (run.get('supervisor_version') and (
                run.get('status') == 'cancelled' or s['status'] == 'cancelled'
                or (run.get('status') in {'completed', 'historical'} and s['status'] != 'completed'))):
            # Keep integrity findings and budgets visible without suggesting a restart.
            p['next_action'] = 'historical_only'
        for key in ('missing_files','invalid_files'): p[key].sort()
        p['preserved_files'].sort(key=lambda x:x['path'])
        result['activities' if aid else 'stages'][aid or stage]=p
    from review_continuation import summary
    result['continuation'] = summary(run)
    return result


def execution_summary(run):
    """Stored checkpoints only; cheap enough for status views, never rehashes files."""
    failures=[]; bundles=[]
    for name,s in [*run['stages'].items(),*run.get('activities',{}).items()]:
        if s.get('historical'): continue
        if s.get('failure'): failures.append(dict(invocation=name,**s['failure']))
        if s.get('output_bundle'): bundles.append(dict(invocation=name,**s['output_bundle']['manifest'],
            verified_at=s['output_bundle']['verified_at']))
    return dict(run_id=run['id'],failures=failures,checkpoints=bundles,
        scope='Last recorded verification; request recovery inventory to check current archive integrity')


def record_failure(state, event, now, run):
    if 'failure_kind' not in event: return
    kind=event['failure_kind']
    if kind not in FAILURES: raise ValueError('Unknown failure classification')
    if state.get('failure',{}).get('kind')=='analytical_validation' and kind!='analytical_validation':
        raise ValueError('Preserve unresolved analytical blocker; record infrastructure observations separately')
    progress=state.get('progress_at',state.get('created_at',now))
    if kind=='stall' and now-progress<run['blocked_seconds']:
        raise ValueError('Stall requires confirmed absence of substantive progress beyond threshold')
    reason=event.get('message','')
    if not isinstance(reason,str) or not reason.strip(): raise ValueError('Failure reason required')
    state['failure']=dict(kind=kind,reason=reason,observed_at=now,last_progress_at=progress,
        elapsed_seconds=max(0,now-state['started_at']) if 'started_at' in state else None)


def linked_execution(connection, symbol, run_id):
    if not run_id: return None
    if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='work_review_runs'").fetchone(): return None
    row=connection.execute('SELECT data FROM work_review_runs WHERE id=? AND symbol=?',(run_id,symbol)).fetchone()
    if not row: return None
    run = json.loads(row[0])
    result = execution_summary(run)
    if run.get('targeted'):
        from targeted_review import status
        run['routing'] = status(run)
    if run.get('fresh'):
        from fresh_review import status
        run['routing'] = status(run)
    from review_execution import execution_state, lifecycle_events, runtime_accounting
    from review_presentation import presentation
    from review_runs import STAGES, TERMINAL
    import time
    now = time.time()
    end = run.get('finished_at')
    if run['status'] == 'completed' and end is None:
        end = run['stages'].get('readback' if run['save_required'] else 'scenario_validation', {}).get('finished_at')
    run['elapsed_seconds'] = (None if run['status'] in TERMINAL and end is None else
        max(0, (end if end is not None else now) - run['created_at']))
    # This is presentation only, on the same connection/snapshot as the story.
    from review_execution import closed_activity_updates
    run.update(execution_state(run, now, end, STAGES, closed_activity_updates(connection, run)))
    events = lifecycle_events(connection, run)
    run.update(presentation(run, end if end is not None else now, STAGES, events))
    run.update(runtime_accounting(run, now, end, run, events))
    from review_infrastructure import projection
    run.update(projection(run, end if end is not None else now))
    from review_coordinator import coordinator_summary
    result['coordinator'] = coordinator_summary(run, events, end if end is not None else now)
    from review_status import RUN_FIELDS
    result.update({k: run[k] for k in RUN_FIELDS if k in run and k not in {
        'id', 'input_hashes', 'base_version_id', 'parent_run_id', 'symbol', 'full_intent'}})
    return result
