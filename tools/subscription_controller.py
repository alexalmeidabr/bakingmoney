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
from review_recovery import binding, same_binding
from review_workflow import stage_node_id
from tools.review_control import HTTPStore, transfer
from tools.review_recovery import get_file, put_file
from work_supervisor import AUTHOR_STAGES, VERSION, global_hold


class Hold(ValueError):
    """Controller diagnostic safe for the console."""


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


def launch(client, host, root, spec):
    """Only this path can call turn/start. Never dispatch from a previous reservation."""
    run_id, stage = spec['run_id'], spec['stage']
    run, _ = snapshot(client, run_id, stage)
    require(spec['action'] == 'prepare_assignment' and 'agent_id' not in spec
            and spec['expected_revision'] == run['revision'] and not global_hold(run)
            and stage in run['supervision']['ready'], 'Require a fresh eligible preparation')
    require(all(o['format'] in {'text', 'json'} for o in spec['dispatch']['outputs']),
            'Only explicit UTF-8 text and JSON contracts are supported')
    if stage == 'evidence_verifier':
        require(run.get('verifier_dispatch'), 'Explicit verifier policy adoption required')
    thread, model = host.open_thread()
    prepared = transfer(root, dict(spec, agent_id=thread), client)
    run, state = snapshot(client, run_id, stage)
    require(state['status'] == 'reserved' and state['agent_id'] == thread
            and same_binding(prepared['contract'], state['output_contract'])
            and not global_hold(run), 'Waiting thread no longer eligible')
    body = package(client, root, run, stage)
    body['model'] = model
    body['assignment'] = state['package']
    prompt = json.dumps(body, ensure_ascii=False, sort_keys=True, allow_nan=False)
    intent = dict(binding=body['binding'], model=model, prompt_sha256=digest(prompt))
    activation = 'sub-' + intent['prompt_sha256']
    write_once(root, activation + '-intent.json', intent)
    event = dict(action='activate', expected_revision=run['revision'], stage=stage,
                 event_id=str(uuid.uuid4()), lease_id=state['lease_id'], activation_id=activation)
    client.update(run_id, event)
    # A missing response or a crash on either side of this boundary is never retried.
    run, state = snapshot(client, run_id, stage)
    current(run, stage, intent)
    require(state['status'] == 'running' and not global_hold(run)
            and not state.get('output_bundle'), 'Activation held')
    turn = host.start(thread, prompt)
    write_once(root, activation + '-turn.json', dict(thread=thread, turn=turn))
    outcome = host.wait(thread, turn)
    return reconcile(client, host, root, run_id, stage, expected=outcome, activation_id=activation)


def observe(root, host, run, stage, expected):
    state = run['stages'][stage]
    activation = state['reservation']['activation']['id']
    require(activation.startswith('sub-'), 'Not a subscription assignment')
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
    require(turn['status'] in {'completed', 'interrupted', 'failed'}
            and (expected is None or expected == turn['status']), 'Terminal state unconfirmed')
    return intent, turn


def archive(root, client, run, pin):
    put_file(prefix(run), pin, _read(root, pin), client.request, role='audit')
    return pin


def record(client, root, intent, turn):
    """A readback is authoritative only for this exact, previously committed prompt."""
    identity = intent['binding']
    run_id, stage = identity['run_id'], identity['stage']
    host_turn = {k: turn[k] for k in ('id', 'status', 'startedAt', 'completedAt', 'durationMs') if k in turn}
    for milestone, key in [('host_started', 'startedAt'), ('host_finished', 'completedAt')]:
        run, state = snapshot(client, run_id, stage)
        activation = current(run, stage, intent)
        event_id = activation + '-' + milestone
        receipt = dict(**intent, receipt_source='host_controller', host_agent_id=state['agent_id'],
                       activation_id=activation, turn_id=turn['id'], host_event_id=event_id,
                       thread_read=host_turn,
                       milestone=milestone, occurred_at=turn.get(key))
        if milestone == 'host_finished':
            receipt.update(state='stopped', outcome=turn['status'])
        elif turn.get(key) is None:
            continue
        pin = archive(root, client, run, write_once(root, event_id + '.json', receipt))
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
    return pin


def reconcile(client, host, root, run_id, stage, expected=None, activation_id=None):
    """Read only on the host. A checkpoint never completes an analytical stage."""
    run, state = snapshot(client, run_id, stage)
    if activation_id is not None:
        require(state['reservation']['activation']['id'] == activation_id, 'Activation changed')
    intent, turn = observe(root, host, run, stage, expected)
    activation = current(run, stage, intent)
    messages = [i['text'] for i in turn['items'] if i['type'] == 'agentMessage']
    original = write_once(root, activation + '-response.json',
                          dict(**intent, turn_id=turn['id'], outcome=turn['status'], messages=messages))
    archive(root, client, run, original)
    terminal = record(client, root, intent, turn)
    result = dict(status=turn['status'], terminal=terminal, response=original)
    run, state = snapshot(client, run_id, stage)
    current(run, stage, intent)
    if turn['status'] != 'completed' or state.get('output_bundle'):
        return result
    require(not global_hold(run) and state['status'] == 'running', 'Held. Preserve originals only')
    require(not turn.get('error') and messages and all(
        i['type'] in {'userMessage', 'reasoning', 'agentMessage', 'webSearch'} for i in turn['items']),
        'Unexpected host activity or missing response')
    files = _json(messages[-1].encode('utf-8'))
    names = [item['path'] for item in state['output_contract']['outputs']]
    require(isinstance(files, dict) and set(files) == set(names)
            and all(isinstance(s, str) and s.strip() for s in files.values()),
            'Require exactly the contracted text originals')
    outputs = [write_bytes_once(root, name, files[name].encode('utf-8')) for name in names]
    handoff = dict(version='review_handoff_v1', dispatch=state['package']['dispatch'], outputs=outputs)
    spec = dict(action='checkpoint_assignment', run_id=run_id, stage=stage, event_id=activation+'-bundle',
                expected_revision=run['revision'], binding=intent['binding'], handoff=handoff,
                report=activation+'-handoff.json')
    result.update(transfer(root, spec, client))
    return result


def main(argv=None):
    from tools.subscription_host import CodexHost
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['plan', 'launch', 'reconcile'])
    parser.add_argument('run_id')
    parser.add_argument('stage', choices=sorted(AUTHOR_STAGES))
    parser.add_argument('--api', default='http://127.0.0.1:8080')
    parser.add_argument('--root', type=Path)
    parser.add_argument('--file', type=Path)
    parser.add_argument('--activation')
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args(argv)
    client = HTTPStore(args.api)
    run, state = snapshot(client, args.run_id, args.stage)
    activation = state.get('reservation', {}).get('activation', {}).get('id')
    if args.command == 'plan':
        if args.execute:
            parser.error('Plan cannot execute')
        print(json.dumps(dict(revision=run['revision'], status=state['status'], activation=activation,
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
        with CodexHost() as host:
            result = launch(client, host, root, spec)
    else:
        if args.file or not activation or args.activation != activation:
            parser.error('Reconciliation requires the exact --activation and no dispatch file')
        with CodexHost() as host:
            result = reconcile(client, host, root, args.run_id, args.stage, activation_id=activation)
    print(json.dumps(result, indent=2))
    if result['status'] != 'completed':
        raise Hold('Host reported ' + result['status'] + '. No analytical checkpoint.')


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        print('HOLD:', str(exc) if isinstance(exc, Hold) else type(exc).__name__,
              'Check plan and host evidence. Never resend an uncertain assignment.',
              file=sys.stderr)
        sys.exit(1)
