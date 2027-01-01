"""Local supervisor for external Work. Never starts agents or publishes valuations."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evaluation_archive import token, upload_name
from review_preparation import DISPATCH_ROLES, _json, _read, dispatch_report, handoff_report, write_bytes_once, write_once
from review_recovery import (MAX_FILES, binding, check_archive_identity, check_output_names, check_ownership, pins,
                             same_binding, validate_destinations, validate_upload)
from economic_review import METHOD_FILES
from tools.evaluation_transfer import preserve_files
from tools.review_recovery import get_file
from tools.review_observations import observe, observe_transfer
from tools.review_run import HTTPStore
from work_supervisor import (AUTHOR_STAGES, SCENARIOS, SEARCH, VERSION, assignment_dependencies, author_dependencies,
                             check_assignment, check_author_outputs, check_research_input,
                             check_peer_files, check_supporting_document, check_verifier_candidate, peer_states,
                             reserved_document_check)


def transfer(root, spec, client, *, require_utf8=False, measure=False):
    root = Path(root).resolve()
    run = client.get(spec['run_id'])
    stage = spec['stage']
    if (run.get('supervisor_version') != VERSION or type(spec['expected_revision']) is not int
            or run['revision'] != spec['expected_revision']
            or run['status'] in {'cancelled', 'completed'} or run.get('restore_reconciliation_required')
            or not isinstance(spec['event_id'], str) or not spec['event_id'].strip() or len(spec['event_id']) > 100):
        raise ValueError('Refresh supervised run and reconcile any previous transfer before continuing')
    prefix = '/api/evaluations/' + token(run['symbol']) + '/' + token(run['id'])
    existing = client.request(prefix)['evaluation']
    check_archive_identity(run, existing)
    event = {k: spec[k] for k in ('action', 'stage', 'expected_revision', 'event_id')}
    archived = {path.casefold(): path for path in existing['files']}

    def check_spelling(path):
        if archived.get(path.casefold(), path) != path:
            raise ValueError('Use the exact case of the existing archive filename: ' + path)

    name = upload_name(spec['report'])
    check_spelling(name)
    check_output_names(run, [name])
    identity = None
    if spec['action'] == 'prepare_assignment':
        plan = spec['dispatch']
        agent = spec.get('agent_id')
        if (stage not in AUTHOR_STAGES or stage not in run['supervision']['ready'] or plan['role'] != stage
                or plan['run_id'] != run['id'] or not isinstance(agent, str) or not agent or agent != agent.strip()):
            raise ValueError('Require eligible stage, exact dispatch plan and waiting author')
        from review_releases import prior_release
        prior = prior_release(run)
        if prior:
            from review_preparation import continuation_report
            live = client.request('/api/work-review/capabilities')
            report = continuation_report(root, plan, run, existing, live)
        else:
            report = dispatch_report(root, plan)
        if not plan['input']['path'].lower().endswith('.json'):
            raise ValueError('Complete JSON role input required')
        if run.get('fresh'):
            from fresh_inputs import isolation
            if not same_binding(spec.get('isolation'), isolation(run, stage, agent, report['input_hash'])):
                raise ValueError('Require new isolated subscription context for this dispatch')
            event['isolation'] = spec['isolation']
            if 'primary_sources' in spec:
                event['primary_sources'] = pins(spec['primary_sources'])
        check_assignment(run, stage, agent, report['input_hash'])
        if stage in SCENARIOS:
            from review_proposal import check_scenario_identity
            check_scenario_identity(run, _json(_read(root, plan['input'])))
        elif stage in SEARCH or stage == 'evidence_verifier':
            check_input = check_research_input if stage in SEARCH else check_verifier_candidate
            check_input(run, _json(_read(root, plan['input'])), lambda pin: get_file(prefix, pin, client.request))
        # Reject invalid instructions before uploading an immutable archive entry.
        support = next((p for p in plan['contracts'] if p['path'] == DISPATCH_ROLES[stage]), None)
        if not support:
            raise ValueError('Use the required supporting contract filename')
        check_supporting_document(run, stage, _read(root, support))
        if report['methodology_hashes'] != {k: run['input_hashes'][k] for k in METHOD_FILES}:
            raise ValueError('Plan, journal and archive methodology pins must match')
        if not isinstance(spec.get('kinds'), dict) or set(spec['kinds']) != {o['path'] for o in plan['outputs']}:
            raise ValueError('Declare one kind per planned output')
        outputs = [dict(path=o['path'], kind=spec['kinds'][o['path']]) for o in plan['outputs']]
        if not isinstance(spec.get('additional'), list):
            raise ValueError('List every additional role dependency')
        inputs = pins(report['files'] + spec['additional'])
        cycle = run['supervision'].get('correction')
        if (stage == 'evidence_verifier' and run.get('verifier_dispatch')
                and not (cycle and cycle['status'] == 'verifying')):
            from verifier_dispatch import captures
            refs = pins(spec.get('source_captures'))
            if any(pin not in inputs for pin in refs):
                raise ValueError('Include all source captures in the dispatch files')
            captures(run, _json(_read(root, plan['input'])), refs, lambda pin: _read(root, pin), set())
            event['source_captures'] = refs
        elif 'source_captures' in spec:
            raise ValueError('Unexpected source captures outside adopted verifier dispatch')
        if len(outputs) >= MAX_FILES:
            raise ValueError('Leave one file slot for the handoff report')
        expanded = assignment_dependencies(run, inputs, [])
        if len(expanded) >= MAX_FILES:
            raise ValueError(f'Leave one file slot for the dispatch report within the {MAX_FILES}-file limit')
        validate_destinations(expanded + [dict(path=name)], outputs)
        check_author_outputs(stage, outputs)
        # A new reservation has no binding yet. Include every protected
        # destination, even when its owner has not uploaded any bytes.
        check_ownership(run, None, outputs)
        if any(o['path'].casefold() in archived for o in outputs):
            raise ValueError('Use fresh output names for this assignment')
        for pin in expanded:
            check_spelling(pin['path'])
        additional = {p['path'] for p in spec['additional']}
        for pin in inputs:
            if pin['path'].lower().endswith('.json'):
                _json(_read(root, pin))
            elif pin['path'] in additional:
                _read(root, pin)

        # Compare against the coordinator's archive snapshot. Do not put
        # peer originals into the assignment folder or the dispatch report.
        local = {pin['path']: pin for pin in inputs}
        # A local copy cannot silently repair an incomplete managed archive.
        from review_proposal import journal_originals
        missing = {path.casefold() for path in (*local, name) if path not in existing['files']}
        if missing and any(pin['path'].casefold() in missing for pin in journal_originals(run)):
            raise ValueError('Restore the missing recorded original before preparing an assignment')

        def read_pin(pin):
            if local.get(pin['path']) == pin:
                return _read(root, pin)
            return get_file(prefix, pin, client.request)

        refs = author_dependencies(run, stage, agent, expanded, report['input_hash'])
        check_peer_files(read_pin, refs, existing['files'], peer_states(run, stage))
        if not prior:
            live = client.request('/api/work-review/capabilities')
            if not same_binding(live, _json(_read(root, plan['capabilities']))):
                raise ValueError('Refresh the live capability receipt before transfer')
            from review_releases import check_fresh_plan, check_transfer_adoptions
            if run.get('fresh'):
                check_fresh_plan(run, plan, _json(_read(root, plan['requirements'])))
            check_transfer_adoptions(run, live, report['startup_receipt'])
        for pin in expanded:
            if require_utf8:
                # The subscription transport embeds every dependency as text.
                # Fail while the assignment is still pending, before any upload.
                read_pin(pin).decode('utf-8')
            check = reserved_document_check(run, pin['path'], pin['sha256'])
            if check:
                check(read_pin(pin))
            if pin['path'] not in local:
                # Adopted originals are already archived. Supply them locally
                # only after the peer check, without overwriting a different file.
                write_bytes_once(root, pin['path'], read_pin(pin))
        files = pins(inputs + [write_once(root, name, report)])
        event.update(role_input=plan['input'], dependencies=files, dispatch=files[-1],
                     agent_id=spec['agent_id'], outputs=outputs)
    elif spec['action'] == 'checkpoint_assignment':
        state = run['stages'][stage]
        identity = binding(run, stage)
        if not same_binding(identity, spec['binding']) or state.get('output_bundle'):
            raise ValueError('Require exact current unsealed invocation')
        # Reject waiting reservations before publishing even a local handoff report.
        validate_upload(run, name, identity)
        handoff = spec['handoff']
        dependencies = state['output_contract']['dependencies']
        package = state.get('package', {})
        if (handoff['dispatch'] not in dependencies
                or handoff['dispatch'] != package.get('dispatch', handoff['dispatch'])):
            raise ValueError('Require the dispatch receipt from this assignment')
        for pin in dependencies:
            _read(root, pin)
        report = handoff_report(root, handoff)
        # A prior dispatch can legitimately be a supporting dependency. Its
        # filenames cannot redefine what this invocation must deliver.
        declared = {item['path'] for item in state['output_contract']['outputs']}
        saved = _json(_read(root, handoff['dispatch']))
        dispatch = saved['plan']
        if (dispatch['input'] != package.get('input', dispatch['input'])
                or any(pin not in dependencies for pin in saved['files'])
                or {item['path'] for item in dispatch['outputs']} != declared
                or not declared <= {item['path'] for item in report['outputs']}):
            raise ValueError('Require the current dispatch and every contracted producer output')
        if (report['run_id'] != run['id'] or report['role'] != stage
                or report['input_hash'] != state['input_hash']):
            raise ValueError('Handoff identity changed')
        if len(report['outputs']) >= MAX_FILES:
            raise ValueError('Leave one file slot for the handoff report')
        files = pins(report['outputs'] + [write_once(root, name, report)])
        event.update(lease_id=identity['lease_id'], files=files)
    else:
        raise ValueError('Expected prepare_assignment or checkpoint_assignment')
    uploads = []
    for pin in files:
        check_spelling(pin['path'])
        old = existing['files'].get(pin['path'])
        if identity is not None:
            validate_upload(run, pin['path'], identity)
        if old is not None:
            if any(old[k] != pin[k] for k in ('path', 'sha256', 'bytes')):
                raise ValueError('Existing dependency receipt differs')
            if get_file(prefix, pin, client.request) != _read(root, pin):
                raise ValueError('Existing dependency bytes differ')
        else:
            validate_upload(run, pin['path'], identity)
            uploads.append(pin)
    # local_validated is evidence of execution for reservation safety. Check
    # every destination and the active lease before recording it.
    if identity and measure:
        run = observe_transfer(client, run, stage, 'local_validated')
        event['expected_revision'] = run['revision']
    roles = {name: 'audit'}
    if uploads:
        preserve_files(prefix, root, uploads, client.request, roles=roles, output_binding=identity)
    result = client.update(run['id'], event)
    # A full status reply may already include a different lease. Never attach a
    # measurement to work that superseded the transfer we just witnessed.
    measure = measure and result['revision'] == event['expected_revision'] + 1
    state = result['stages'][stage]
    if identity:
        manifest = state['checkpoint']['manifest']
        get_file(prefix, manifest, client.request)
        if measure:
            result = observe_transfer(client, result, stage, 'archive_verified')
        return dict(manifest=manifest, supervision=result['supervision'])
    if measure:
        result = observe_transfer(client, result, stage, 'dependencies_ready')
    return dict(contract=state['output_contract'], dispatch=files[-1], supervision=result['supervision'])


def local_operator(run_id, event):
    import web_server as web
    from review_runs import ReviewRunStore
    store = ReviewRunStore(web.operational_db_path(), archive=web.evaluation_archive(),
                           unsaved_validator=web.validate_review_unsaved,
                           base_validator=web.validate_review_base,
                           preview_validator=web.validate_supervised_preview, targeted_baseline=web.targeted_baseline)
    run = store.get(run_id)
    state = run['stages'][event['stage']]
    if event['action'] == 'decide_proposal':
        info = state['proposal']
        confirmation = info['id']
    elif event['action'] == 'observe_terminal':
        info = state['reservation']['activation']
        confirmation = info['id']
    else:
        raise ValueError('Unknown local decision')
    print(json.dumps(dict(symbol=run['symbol'], run=run_id, current=info, requested=event), indent=2))
    if not sys.stdin.isatty() or input('After independent review, type the full current ID to confirm: ') != confirmation:
        raise ValueError('No decision recorded')
    return store.operator_decision(run_id, event)['supervision']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['plan','transfer','operator','baseline','observe'])
    parser.add_argument('run_id')
    parser.add_argument('--api', default='http://127.0.0.1:8080')
    parser.add_argument('--root', default='.')
    parser.add_argument('--file')
    parser.add_argument('--measure', action='store_true', help='Record observed transfer boundaries')
    args = parser.parse_args()
    if args.measure and args.command != 'transfer':
        parser.error('--measure applies only to transfer')
    client = HTTPStore(args.api)
    if args.command == 'baseline':
        run = client.get(args.run_id)
        if run.get('workflow', {}).get('execution_baseline', {}).get('version') != 'review_baseline_v1':
            raise ValueError('Execution baseline unavailable. Check the deployed server version.')
        result = dict(run_id=run['id'], revision=run['revision'], save_required=run['save_required'],
                      review_kind=run.get('review_kind'), supervisor_version=run.get('supervisor_version'),
                      execution_seconds=run.get('execution_elapsed_seconds'),
                      excluded_seconds=run.get('execution_excluded_seconds'),
                      baseline=run['workflow']['execution_baseline'])
    elif args.command == 'plan':
        result = client.get(args.run_id)['supervision']
    else:
        if not args.file:
            parser.error('--file is required')
        spec = _json(Path(args.file).read_bytes())
        if spec['run_id'] != args.run_id:
            raise ValueError('Run ID differs')
        if args.command == 'operator':
            result = local_operator(args.run_id, spec)
        elif args.command == 'observe':
            result = observe(client, spec)
        else:
            result = transfer(args.root, spec, client, measure=args.measure)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
