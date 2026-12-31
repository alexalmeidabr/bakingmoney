"""Local opt-in controller for one read-only supervised Work author."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evaluation_archive import token
from review_preparation import _json, _read, write_bytes_once, write_once
from review_recovery import RECOVERABLE_FAILURES, binding, check_archive_identity, pins, same_binding
from review_workflow import stage_node_id
from subscription_evidence import (AnalyticalHold, Hold, MalformedOutput, check_terminal, objection,
                                   output_texts, terminal_event)
from tools.review_control import HTTPStore, transfer
from tools.review_observations import observe_transfer
from tools.review_recovery import get_file, put_file
from tools.review_run import HTTPStatusError
from work_supervisor import AUTHOR_STAGES, VERSION, global_hold


def require(ok, message):
    if not ok:
        raise Hold(message)


def snapshot(client, run_id, stage):
    run = client.get(run_id)
    require(run['id'] == run_id and run.get('supervisor_version') == VERSION
            and run.get('save_required') is False and stage in AUTHOR_STAGES,
            'Require a supervised read-only author assignment')
    return run, run['stages'][stage]


def prefix(run):
    return '/api/evaluations/' + token(run['symbol']) + '/' + token(run['id'])


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def package(client, root, run, stage):
    state = run['stages'][stage]
    contract = state['output_contract']
    identity = binding(run, stage)
    require(same_binding(identity, contract['binding']), 'Assignment changed')
    documents = {}
    for pin in contract['dependencies']:
        raw = get_file(prefix(run), pin, client.request)
        write_bytes_once(root, pin['path'], raw)
        documents[pin['path']] = raw.decode('utf-8')
    return dict(binding=identity, role_input=state['package']['input'],
                outputs=contract['outputs'], dependencies=contract['dependencies'],
                documents=documents)


def current(run, stage, intent):
    state = run['stages'][stage]
    activation = state.get('reservation', {}).get('activation', {})
    require(activation.get('id') == 'sub-' + intent['prompt_sha256']
            and same_binding(binding(run, stage), intent['binding'])
            and same_binding(state['output_contract']['binding'], intent['binding']),
            'Stale or foreign activation')
    return activation['id']


def launch(client, host, root, spec, *, measure=False):
    """Prepare a fresh author. No activation is attempted on a lost preparation reply."""
    run_id, stage = spec['run_id'], spec['stage']
    run, _ = snapshot(client, run_id, stage)
    require(spec['action'] == 'prepare_assignment' and 'agent_id' not in spec
            and spec['expected_revision'] == run['revision'] and not global_hold(run)
            and stage in run['supervision']['ready'], 'Require a fresh eligible preparation')
    require(all(o['format'] in {'text', 'json'} for o in spec['dispatch']['outputs']),
            'Only explicit UTF-8 text and JSON contracts are supported')
    if stage == 'evidence_verifier':
        require(run.get('verifier_dispatch'), 'Explicit verifier policy adoption required')
    if getattr(host, 'resolve_drafts', False):
        from tools.subscription_drafts import require_version
        require_version(run)
    thread, model = host.open_thread()
    if run.get('fresh'):
        from fresh_inputs import isolation
        from agentic_review_provenance import canonical_hash
        digest = canonical_hash(_json(_read(root, spec['dispatch']['input'])))
        spec = dict(spec, isolation=isolation(run, stage, thread, digest))
    # Persist ownership before reservation, including when its reply is lost.
    write_once(root, waiting_name(thread), dict(run_id=run_id, stage=stage, thread=thread,
                                               model=model, report=spec['report'],
                                               resolve_drafts=getattr(host, 'resolve_drafts', False)))
    prepared = transfer(root, dict(spec, agent_id=thread), client, require_utf8=True, measure=measure)
    run, state = snapshot(client, run_id, stage)
    require(state['status'] == 'reserved' and state['agent_id'] == thread
            and same_binding(prepared['contract'], state['output_contract'])
            and not global_hold(run), 'Waiting thread no longer eligible')
    return activate(client, host, root, run, stage, model, measure=measure)


def waiting_name(thread):
    return 'waiting-' + digest(thread) + '.json'


def continue_waiting(client, host, root, run_id, stage, lease):
    """Continue only a positively identified, unactivated, empty waiting thread."""
    run, state = snapshot(client, run_id, stage)
    reservation = state.get('reservation', {})
    require(lease and state.get('lease_id') == lease and state['status'] == 'reserved'
            and reservation.get('phase') == 'reserved' and not reservation.get('activation')
            and not global_hold(run) and not state.get('output_bundle')
            and (stage != 'evidence_verifier' or run.get('verifier_dispatch')),
            'Only the current unactivated lease can continue')
    thread = state['agent_id']
    waiting = _json((root / waiting_name(thread)).read_bytes())
    dispatch = state['package']['dispatch']
    require(waiting['thread'] == thread and waiting['run_id'] == run_id and waiting['stage'] == stage
            and waiting['report'] == dispatch['path'], 'Waiting author differs')
    _read(root, dispatch)
    require(waiting.get('resolve_drafts', False) == getattr(host, 'resolve_drafts', False),
            'Waiting thread draft capability changed. Reconcile before activation.')
    if waiting.get('resolve_drafts'):
        from tools.subscription_drafts import require_version
        require_version(run)
    host.resume_empty(thread, waiting['model'])
    return activate(client, host, root, run, stage, waiting['model'])


def draft_progress(client, intent, index, status):
    """Fixed lease-bound observations only. Never send proposed answers to the journal."""
    identity = intent['binding']
    run_id, stage = identity['run_id'], identity['stage']
    label = dict(revise='Resolving identified draft issues', checked='Draft structure checked',
                 exhausted='Draft check budget exhausted', preserve_objection='Preserving original objection')
    try:
        run, state = snapshot(client, run_id, stage)
        activation = current(run, stage, intent)
        if state['status'] != 'running' or state.get('output_bundle') or global_hold(run):
            return
        client.update(run_id, dict(action='progress', expected_revision=run['revision'],
                       event_id=f'{activation}-draft-{index}', stage=stage, lease_id=identity['lease_id'],
                       attempt=identity['attempt'], message=f"{label[status]} (check {index})."))
    except (ValueError, OSError, KeyError):
        print('Draft progress unconfirmed. Preserving this turn without retry.', file=sys.stderr)


def activate(client, host, root, run, stage, model, *, measure=False):
    # The server rechecks readiness, attempt budget and package under the
    # exact revision. Concurrent contenders cannot both commit an activation.
    run_id = run['id']
    state = run['stages'][stage]
    thread = state['agent_id']
    body = package(client, root, run, stage)
    body['model'] = model
    body['assignment'] = state['package']
    if stage == 'evidence_assembler' and run.get('review_kind') == 'full':
        from subscription_research_checks import CASH, GROWTH, HISTORY_CONTRACT
        if {CASH, GROWTH} <= {p['path'] for p in body['outputs'] if p['kind'] == 'companion'}:
            body['history_contract'] = HISTORY_CONTRACT
    prompt = json.dumps(body, ensure_ascii=False, sort_keys=True, allow_nan=False)
    intent = dict(binding=body['binding'], model=model, prompt_sha256=digest(prompt))
    activation = 'sub-' + intent['prompt_sha256']
    if getattr(host, 'resolve_drafts', False):
        from review_drafts import author_check
        from tools.subscription_drafts import DraftSession
        dispatch = _json(get_file(prefix(run), state['package']['dispatch'], client.request))
        from functools import partial
        host.drafts = DraftSession(root, activation, author_check(body, dispatch['plan']['outputs']),
                                   partial(draft_progress, client, intent))
    write_once(root, activation + '-intent.json', intent)
    event = dict(action='activate', expected_revision=run['revision'], stage=stage,
                 event_id=str(uuid.uuid4()), lease_id=state['lease_id'], activation_id=activation)
    client.update(run_id, event)
    # A missing response or a crash on either side of this boundary is never retried.
    run, state = snapshot(client, run_id, stage)
    current(run, stage, intent)
    require(state['status'] == 'running' and not global_hold(run)
            and not state.get('output_bundle'), 'Activation held')
    if measure:
        # Only the actual write to the host transport witnesses this boundary.
        turn = host.start(thread, prompt, on_sent=lambda: observe_transfer(client, run, stage, 'dispatch_requested'))
    else:
        turn = host.start(thread, prompt)
    write_once(root, activation + '-turn.json', dict(thread=thread, turn=turn))
    started = host.started(thread, turn)
    require(started['id'] == turn and started['status'] == 'inProgress', 'Start identity differs')
    try:
        record(client, root, intent, started)
    except (HTTPStatusError, OSError):
        # A concurrent journal update or lost response must not close a live
        # author's process. Reconcile the immutable marker on terminal readback.
        print('Start receipt needs reconciliation. Continuing to monitor this turn.', file=sys.stderr)
    outcome = host.wait(thread, turn)
    return reconcile(client, host, root, run_id, stage, expected=outcome,
                     activation_id=activation, measure=measure)


def observe(root, host, run, stage, expected):
    state = run['stages'][stage]
    activation = state.get('reservation', {}).get('activation', {}).get('id', '')
    require(activation.startswith('sub-'), 'Require a committed subscription activation')
    intent = _json((root / (token(activation) + '-intent.json')).read_bytes())
    current(run, stage, intent)
    thread = state['agent_id']
    turn = host.read(thread)
    users = [i['content'] for i in turn['items'] if i['type'] == 'userMessage']
    require(len(users) == 1 and len(users[0]) == 1 and users[0][0]['type'] == 'text'
            and digest(users[0][0]['text']) == intent['prompt_sha256'],
            'Unconfirmed host input. Do not resend')
    actual = _json(users[0][0]['text'].encode('utf-8'))
    require(same_binding(actual['binding'], intent['binding']) and actual['model'] == intent['model']
            and same_binding(actual['dependencies'], state['output_contract']['dependencies'])
            and same_binding(actual['outputs'], state['output_contract']['outputs'])
            and same_binding(actual['assignment'], state['package']), 'Host package differs')
    require(isinstance(turn['id'], str) and turn['id'].strip(), 'Missing host turn')
    write_once(root, activation + '-turn.json', dict(thread=thread, turn=turn['id']))
    require(turn['status'] in {'inProgress', 'completed', 'interrupted', 'failed'}
            and (expected is None or expected == turn['status']), 'Terminal state unconfirmed')
    if turn['status'] != 'inProgress':
        require(same_binding(turn.get('terminal_event'), terminal_event(thread, turn)),
                'Missing exact terminal event. Do not resend')
    return intent, turn


def archive(root, client, run, pin):
    put_file(prefix(run), pin, _read(root, pin), client.request, role='audit')
    return pin


def record(client, root, intent, turn, response=None):
    """A readback is authoritative only for this exact, previously committed prompt."""
    identity = intent['binding']
    run_id, stage = identity['run_id'], identity['stage']
    host_turn = {k: turn[k] for k in ('id', 'status', 'startedAt', 'completedAt', 'durationMs') if k in turn}
    terminal = None
    for milestone, key in [('host_started', 'startedAt'), ('host_finished', 'completedAt')]:
        if milestone == 'host_finished' and turn['status'] == 'inProgress':
            break
        run, state = snapshot(client, run_id, stage)
        activation = current(run, stage, intent)
        event_id = activation + '-' + milestone
        receipt = dict(**intent, receipt_source='host_controller', host_agent_id=state['agent_id'],
                       activation_id=activation, turn_id=turn['id'], host_event_id=event_id,
                       thread_read=host_turn,
                       milestone=milestone, occurred_at=turn.get(key))
        if milestone == 'host_finished':
            receipt.update(state='stopped', outcome=turn['status'],
                           terminal_event=turn['terminal_event'], response=response)
        elif turn.get(key) is None:
            continue
        else:
            # Only immutable start fields are common to the notification and
            # later terminal readback. Never rewrite a start with finish data.
            receipt['thread_read'] = dict(id=turn['id'], startedAt=turn[key])
        pin = archive(root, client, run, write_once(root, event_id + '.json', receipt))
        if milestone == 'host_finished':
            terminal = pin
        if turn.get(key) is None or turn[key] < run['created_at']:
            continue  # never round host seconds up to the journal creation time
        node = stage_node_id(stage, state)
        prior = run.get('execution_measurements', {}).get(node, {}).get(milestone)
        if prior:
            require(prior.get('host_event_id') == event_id and prior['artifacts'] == [pin],
                    'Different host observation already recorded')
        else:
            client.update(run_id, dict(action='measurement', expected_revision=run['revision'],
                          event_id=event_id, node_id=node, milestone=milestone, source='host_receipt',
                          occurred_at=turn[key], artifacts=[pin]))
    return terminal


def verify_bundle(client, run, state, files):
    """Read the actual sealed manifest and originals, independent of local files."""
    path = prefix(run)
    check_archive_identity(run, client.request(path)['evaluation'])
    bundle = state['output_bundle']
    manifest = _json(get_file(path, bundle['manifest'], client.request))
    require(manifest.get('version') == 'review_output_bundle_v1'
            and same_binding(manifest.get('contract'), state['output_contract'])
            and same_binding(manifest.get('binding'), state['output_contract']['binding'])
            and same_binding(manifest.get('files'), bundle['files']),
            'Existing bundle identity differs')
    archived = {item['path']: item for item in pins(manifest['files'])}
    for name, text in files.items():
        require(name in archived and get_file(path, archived[name], client.request) == text.encode('utf-8'),
                'Existing bundle differs from original host output')
    return bundle['manifest']


def block_return(client, run, stage, activation, result, kind, message):
    """Record a terminal return once, without acknowledging a stop or releasing a lease."""
    state = run['stages'][stage]
    require(not state.get('output_bundle'), 'Existing bundle conflicts with host outcome')
    analytical = kind == AnalyticalHold.kind
    if analytical:
        if (objection(run, state) or state['status'] not in ('running', 'blocked', 'failed')
                or run.get('abandonment') or run['status'] in ('completed', 'cancelled', 'historical')):
            return
    elif state['status'] != 'running' or global_hold(run):
        return
    client.update(run['id'], dict(action='block', stage=stage, expected_revision=run['revision'],
                  event_id=activation+'-return-block', lease_id=state['lease_id'], attempt=state['attempt'],
                  subscription_objection=analytical, failure_kind=kind, message=message,
                  artifacts=[result['terminal'], result['response']]))


def reconcile(client, host, root, run_id, stage, expected=None, activation_id=None, *, measure=False):
    """Read only on the host. A checkpoint never completes an analytical stage."""
    run, state = snapshot(client, run_id, stage)
    if activation_id is not None:
        require(state['reservation']['activation']['id'] == activation_id, 'Activation changed')
    intent, turn = observe(root, host, run, stage, expected)
    activation = current(run, stage, intent)
    if turn['status'] == 'inProgress':
        record(client, root, intent, turn)
        raise Hold('Host turn still running. No terminal proof or checkpoint.')
    messages = [i.get('text') for i in turn['items'] if i['type'] == 'agentMessage']
    from tools.subscription_drafts import read_activity
    clean, audit = read_activity(root, activation, state['agent_id'], turn)
    original = write_once(root, activation + '-response.json',
                          dict(**intent, turn_id=turn['id'], outcome=turn['status'], messages=messages,
                               activity_verified=clean, **audit))
    archive(root, client, run, original)
    terminal = record(client, root, intent, turn, original)
    result = dict(status=turn['status'], terminal=terminal, response=original)
    run, state = snapshot(client, run_id, stage)
    current(run, stage, intent)
    check_terminal(run, intent['binding'], _json(get_file(prefix(run), terminal, client.request)))
    if turn['status'] != 'completed':
        block_return(client, run, stage, activation, result, 'infrastructure_interruption',
                     'Host reported ' + turn['status'] + '. No analytical checkpoint.')
        return result
    dispatch = _json(get_file(prefix(run), state['package']['dispatch'], client.request))
    try:
        if not clean:
            raise MalformedOutput('Unexpected host activity. Inspect the archived response.')
        files = output_texts(messages, state['output_contract']['outputs'],
                             formats=dispatch['plan']['outputs'], audit=dict(**intent, turn_id=turn['id'], **audit))
    except (AnalyticalHold, MalformedOutput) as exc:
        block_return(client, run, stage, activation, result, exc.kind, str(exc))
        raise
    names = [item['path'] for item in state['output_contract']['outputs']]
    if state.get('output_bundle'):
        result['manifest'] = verify_bundle(client, run, state, files)
        return result
    recoverable = (state['status'] in {'blocked', 'failed'}
                   and state.get('failure', {}).get('kind') in RECOVERABLE_FAILURES)
    require(not global_hold(run) and (state['status'] == 'running' or recoverable),
            'Held. Preserve originals only')
    fresh = measure and expected is not None and all(not (root / name).exists() for name in names)
    outputs = [write_bytes_once(root, name, files[name].encode('utf-8')) for name in names]
    if fresh:
        run = observe_transfer(client, run, stage, 'output_written')
    handoff = dict(version='review_handoff_v1', dispatch=state['package']['dispatch'], outputs=outputs)
    spec = dict(action='checkpoint_assignment', run_id=run_id, stage=stage, event_id=activation+'-bundle',
                expected_revision=run['revision'], binding=intent['binding'], handoff=handoff,
                report=activation+'-handoff.json')
    result.update(transfer(root, spec, client, measure=measure))
    return result


def main(argv=None):
    from tools.subscription_host import CodexHost
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['plan', 'launch', 'continue-waiting', 'reconcile'])
    parser.add_argument('run_id')
    parser.add_argument('stage', choices=sorted(AUTHOR_STAGES))
    parser.add_argument('--api', default='http://127.0.0.1:8080')
    parser.add_argument('--root', type=Path)
    parser.add_argument('--file', type=Path)
    parser.add_argument('--activation')
    parser.add_argument('--lease')
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--coordinate-research', type=Path, metavar='PRIVATE_FOLDER',
                        help='On the second research launch, watch both and run one coordinator turn')
    parser.add_argument('--resolve-drafts', action='store_true',
                        help='Enable private bounded feedback inside fresh turns only')
    parser.add_argument('--measure', action='store_true', help='Record observed fresh author boundaries')
    args = parser.parse_args(argv)
    if args.measure and args.command != 'launch':
        parser.error('--measure requires a fresh launch')
    if args.resolve_drafts and args.command != 'launch':
        parser.error('--resolve-drafts requires a fresh launch')
    client = HTTPStore(args.api)
    run, state = snapshot(client, args.run_id, args.stage)
    activation = state.get('reservation', {}).get('activation', {}).get('id')
    if args.coordinate_research:
        from tools.subscription_research import STAGES, VERSION as research_version, check_author_holds
        from subscription_evidence import activation_id
        require(args.command == 'launch' and args.stage in STAGES and args.root and args.execute
                and run.get('review_kind') == 'full'
                and run['supervision'].get('research_coordination') == research_version,
                'Only the second supervised read-only research launch can request coordination')
        check_author_holds(run)
        peer = next(s for s in STAGES if s != args.stage)
        first = activation_id(run['stages'][peer])
        private = args.coordinate_research.resolve()
        own = args.root.resolve()
        require(first and run['stages'][peer]['status']=='running' and private.is_dir()
                and not private.is_relative_to(own) and not own.is_relative_to(private)
                and not any(private.iterdir()), 'Require committed peer and separate empty coordinator directory')
    if args.lease and args.command != 'continue-waiting':
        parser.error('--lease is only for continue-waiting')
    if args.command == 'plan':
        if args.execute:
            parser.error('Plan cannot execute')
        node_id = stage_node_id(args.stage, state)
        node = next((n for n in run.get('workflow', {}).get('nodes', []) if n['id'] == node_id), {})
        print(json.dumps(dict(revision=run['revision'], status=state['status'], activation=activation,
                              presentation_status=node.get('presentation_status', state['status']),
                              lease=state.get('lease_id'), failure=state.get('failure'),
                              author_objection=objection(run, state),
                              supervision=run['supervision']), indent=2))
        return
    if not args.execute or not args.root or not args.root.is_dir():
        parser.error('Require --execute and the existing private assignment folder --root')
    root = args.root.resolve()
    if args.command == 'launch':
        if not args.file or args.activation:
            parser.error('Provide a fresh --file and no activation for launch')
        spec = _json(args.file.read_bytes())
        require(spec['run_id'] == args.run_id and spec['stage'] == args.stage, 'Wrong run or stage')
        with CodexHost(resolve_drafts=args.resolve_drafts) as host:
            result = launch(client, host, root, spec, measure=args.measure)
    elif args.command == 'continue-waiting':
        if args.file or args.activation or not args.lease or args.lease != state.get('lease_id'):
            parser.error('Require only the exact waiting --lease')
        waiting = _json((root / waiting_name(state['agent_id'])).read_bytes())
        with CodexHost(resolve_drafts=waiting.get('resolve_drafts') is True) as host:
            result = continue_waiting(client, host, root, args.run_id, args.stage, args.lease)
    else:
        if args.file or not activation or args.activation != activation:
            parser.error('Reconciliation requires the exact --activation and no dispatch file')
        with CodexHost() as host:
            result = reconcile(client, host, root, args.run_id, args.stage, activation_id=activation)
    print(json.dumps(result, indent=2))
    if result['status'] != 'completed':
        raise Hold('Host reported ' + result['status'] + '. No analytical checkpoint.')

    if args.coordinate_research:
        from tools.subscription_research import status, run_coordinator
        latest, key = status(client, args.run_id)
        require(activation_id(latest['stages'][peer]) == first and
                latest['stages'][args.stage]['output_bundle']['manifest'] == result['manifest'],
                'Research assignments changed. Inspect plan instead of resending.')
        print('Watching research pair', key, flush=True)
        run_coordinator(client, args.run_id, key, private, resolve_drafts=args.resolve_drafts)


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        print('HOLD:', str(exc) if isinstance(exc, Hold) else type(exc).__name__,
              'Check plan and host evidence. Never resend an uncertain assignment.',
              file=sys.stderr)
        sys.exit(1)
