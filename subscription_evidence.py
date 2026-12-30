"""Shared validation of subscription author originals and exact host evidence."""
import hashlib
import re

from agentic_review_provenance import canonical_hash
from review_preparation import _json
from review_recovery import binding, check_archive_identity, check_file, pins, same_binding
from review_runs import RunConflict


def activation_id(state):
    value = (state.get('reservation', {}).get('activation') or {}).get('id')
    if isinstance(value, str) and re.fullmatch(r'sub-[0-9a-f]{64}', value):
        return value


def terminal_event(thread, turn):
    # Stable projection shared by the owner notification and persisted host
    # event. A thread/read status by itself must never produce this proof.
    return dict(thread_id=thread, turn_id=turn['id'], status=turn['status'],
                started_at=turn.get('startedAt'), completed_at=turn.get('completedAt'))


def check_terminal(run, identity, record):
    if not run.get('supervisor_version') or 'activity_id' in identity:
        return
    activation = activation_id(run['stages'][identity['stage']])
    if not activation:
        return
    turn = record.get('thread_read') if isinstance(record, dict) else None
    if (not isinstance(turn, dict) or not isinstance(turn.get('id'), str) or not turn['id'].strip()
            or turn.get('status') not in ('completed', 'failed', 'interrupted')
            or not same_binding(record.get('binding'), identity)
            or record.get('host_agent_id') != identity['agent_id']
            or record.get('activation_id') != activation or record.get('prompt_sha256') != activation[4:]
            or record.get('receipt_source') != 'host_controller' or record.get('state') != 'stopped'
            or record.get('host_event_id') != activation + '-host_finished'
            or record.get('milestone') != 'host_finished' or record.get('turn_id') != turn['id']
            or record.get('outcome') != turn['status']
            or not same_binding(record.get('occurred_at'), turn.get('completedAt'))
            or not same_binding(record.get('terminal_event'), terminal_event(identity['agent_id'], turn))):
        raise RunConflict('Require a bound subscription terminal event, not an inferred stop')


def completed_response(archive, run, stage, record):
    """Read the exact response referenced by this activation's terminal evidence."""
    state = run['stages'][stage]
    check_terminal(run, binding(run, stage), record)
    pin = record.get('response')
    if (record.get('outcome') != 'completed' or not isinstance(pin, dict)
            or pin.get('path') != activation_id(state) + '-response.json'):
        raise RunConflict('Missing completed original')
    response = _json(check_file(archive, run, pin))
    if (not isinstance(response, dict) or not isinstance(record.get('model'), str) or not record['model']
            or any(not same_binding(response.get(k), record[k])
                   for k in ('binding', 'model', 'prompt_sha256', 'turn_id', 'outcome'))):
        raise RunConflict('Wrong host response')
    if response.get('activity_verified') is True and 'draft_checks' in response:
        draft_outcomes(response['draft_checks'], activation_id(state), state['agent_id'], record['turn_id'])
    return response


def objection(run, state):
    activation = activation_id(state)
    if activation:
        blocker = run.get('blockers', {}).get(activation + '-objection')
        if blocker and blocker.get('subscription_activation') == activation:
            return blocker


def record_objection(archive, run, event, now):
    """Keep the original objection separate from any prior operational failure."""
    stage = event['stage']
    state = run['stages'][stage]
    activation = activation_id(state)
    evidence = pins(event.get('artifacts'))
    if (not run.get('supervisor_version') or not activation or state.get('output_bundle')
            or event.get('failure_kind') != 'analytical_validation'
            or len(evidence) != 2 or evidence[0]['path'] != activation + '-host_finished.json'):
        raise RunConflict('Require an unsealed subscription author and both original receipts')
    check_archive_identity(run, archive.get(run['symbol'], run['id']))
    record = _json(check_file(archive, run, evidence[0]))
    response = completed_response(archive, run, stage, record)
    reason = author_objection(response.get('messages'), response)
    if (not reason or reason != event.get('message') or response.get('activity_verified') is not True
            or not same_binding(record['response'], evidence[1])):
        raise RunConflict('Require the exact archived author objection')
    key = activation + '-objection'
    if key in run.get('blockers', {}):
        raise RunConflict('Objection already recorded')
    run.setdefault('blockers', {})[key] = dict(
        id=key, subscription_activation=activation, category='analytical_validation',
        stage=stage, lease_id=state['lease_id'], status='open', created_at=now,
        owner='coordinator', reason=reason, evidence=evidence,
        remediation='Review the archived objection and reconcile the disputed evidence.',
        completion_criteria='Record an explicit resolution with archived evidence before retry or invalidation.')
    return key


def check_retirement(archive, run, stage, proof, record):
    """A local stop observation is never a disposition, even after a lost block POST."""
    state = run['stages'][stage]
    activation = activation_id(state)
    if not activation:
        return
    blocker = objection(run, state)
    if not blocker and record['outcome'] != 'completed':
        return
    response = completed_response(archive, run, stage, record)
    reason = author_objection(response.get('messages'), response) if response.get('activity_verified') is True else None
    if not blocker and not reason:
        return
    if (not blocker or blocker['status'] != 'resolved' or blocker['lease_id'] != state['lease_id']
            or blocker['reason'] != reason or not same_binding(blocker['evidence'], [proof, record['response']])):
        raise RunConflict('Reconcile and explicitly resolve the original subscription objection first')
    for pin in blocker['resolution']['evidence']:
        check_file(archive, run, pin)


def check_outputs(archive, run, stage, files):
    """Apply the same byte comparison on manual admission, replay and consumption."""
    if not run.get('supervisor_version'):
        return
    state = run['stages'][stage]
    activation = activation_id(state)
    if not activation:
        return
    try:
        raw, _ = archive.read(run['symbol'], run['id'], activation + '-host_finished.json')
        response = completed_response(archive, run, stage, _json(raw))
        if response.get('activity_verified') is not True:
            raise ValueError('Unexpected host activity')
        dispatch = _json(check_file(archive, run, state['package']['dispatch']))
        originals = output_texts(response['messages'], state['output_contract']['outputs'],
                                 formats=dispatch['plan']['outputs'], audit=response)
        authored = [p for p in files if p['path'] in originals]
        if (set(originals) != {p['path'] for p in authored} or
                any(hashlib.sha256(originals[p['path']].encode('utf-8')).hexdigest() != p['sha256']
                    for p in authored)):
            raise ValueError('Different originals')
        # review_control appends its own administrative report after the
        # author's files. It cannot replace a contracted handoff or add answers.
        for extra in files:
            if extra['path'] in originals:
                continue
            if extra['path'] != activation + '-handoff.json':
                raise ValueError('Unknown attachment')
            report = _json(check_file(archive, run, extra))
            if (not isinstance(report, dict) or report.get('version') != 'review_handoff_v1'
                    or report.get('run_id') != run['id'] or report.get('role') != stage
                    or report.get('input_hash') != state['input_hash']
                    or not same_binding(report.get('dispatch'), state['package']['dispatch'])
                    or not same_binding(report.get('outputs'), authored)):
                raise ValueError('Different administrative handoff')
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise RunConflict('Require an exact subscription bundle matching the archived host response') from exc


class Hold(ValueError):
    """Controller diagnostic safe for the console."""


class AnalyticalHold(Hold):
    kind = 'analytical_validation'


class MalformedOutput(Hold):
    kind = 'malformed_output'


def display_reason(text):
    """Bound untrusted console/journal text. The archive retains the exact answer."""
    clean = ' '.join(''.join(c if c.isprintable() else ' ' for c in text).split())
    return clean if len(clean) <= 1800 else clean[:1800] + '... (see archived original)'


def draft_outcomes(rows, key, thread, turn):
    """Check receipt sequence and invocation on both controller and archive readback."""
    from review_drafts import VERSION, MAX_CHECKS, MAX_BYTES
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_CHECKS:
        raise MalformedOutput('Invalid draft receipt count.')
    seen, outcomes = set(), []
    for index, row in enumerate(rows, 1):
        try:
            if (not isinstance(row, dict) or set(row) != {
                    'version', 'key', 'thread', 'turn', 'call', 'arguments', 'content'}
                    or row['version'] != VERSION or row['key'] != key
                    or row['thread'] != thread or row['turn'] != turn
                    or not isinstance(row['call'], str) or not row['call'] or row['call'] in seen
                    or not isinstance(row['arguments'], dict) or set(row['arguments']) != {'draft'}
                    or not isinstance(row['arguments']['draft'], str)
                    or len(row['arguments']['draft'].encode()) > MAX_BYTES
                    or not isinstance(row['content'], list) or len(row['content']) != 1
                    or not isinstance(row['content'][0], dict) or set(row['content'][0]) != {'type', 'text'}
                    or row['content'][0]['type'] != 'inputText'):
                raise ValueError
            result = checked_json(row['content'][0]['text'].encode())
            status = result['status']
            remaining = 0 if status == 'preserve_objection' else MAX_CHECKS - index
            if (status not in ('revise', 'checked', 'exhausted', 'preserve_objection')
                    or type(result['remaining']) is not int or result['remaining'] != remaining
                    or status == 'revise' and not remaining
                    or status == 'exhausted' and remaining
                    or not remaining and index != len(rows)):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            raise MalformedOutput(f'Invalid or mismatched draft receipt {index}.') from exc
        seen.add(row['call'])
        outcomes.append(status)
    return outcomes


def draft_blocker(audit, final):
    """The final answer cannot silently discard a recorded objection or exhaust the checker."""
    if not audit or 'draft_checks' not in audit:
        return
    rows = audit['draft_checks']
    try:
        if ('pair_id' in audit) == ('binding' in audit):
            raise ValueError
        if 'binding' in audit:
            key, thread, turn = 'sub-' + audit['prompt_sha256'], audit['binding']['agent_id'], audit['turn_id']
        else:
            key, thread, turn = audit['pair_id'], audit['thread'], audit['turn']['id']
        if not all(isinstance(v, str) and v.strip() for v in (key, thread, turn)):
            raise ValueError
    except (ValueError, KeyError, TypeError) as exc:
        raise MalformedOutput('Missing or ambiguous draft invocation.') from exc
    status = draft_outcomes(rows, key, thread, turn)[-1]
    if status == 'exhausted':
        return 'Draft correction budget exhausted. Inspect the archived checks before adjudication.'
    if status == 'preserve_objection':
        # The original negative verifier files must reach ordinary correction intake.
        try:
            draft = checked_json(rows[-1]['arguments']['draft'].encode())
            if isinstance(draft, dict) and same_binding(checked_json(final.encode()), draft):
                return
        except (ValueError, RecursionError, AttributeError):
            pass
        return 'Unresolved objection in the archived draft. Reconcile before continuation.'


def author_objection(messages, audit=None):
    if (isinstance(messages, list) and messages and isinstance(messages[-1], str)
            and re.match(r'^\s*HOLD(?=$|[\s:\-\u2013\u2014])', messages[-1])):
        return 'Author objection: ' + display_reason(messages[-1])
    if audit and isinstance(messages, list):
        return draft_blocker(audit, messages[-1] if messages else None)


def checked_json(raw):
    """Apply the same JSON and UTF-8 constraints as the handoff before any write."""
    value = _json(raw)
    canonical_hash(value)
    return value


def output_texts(messages, outputs, *, formats, audit=None):
    reason = author_objection(messages, audit)
    if reason:
        raise AnalyticalHold(reason)
    if not isinstance(messages, list) or not messages or not all(isinstance(s, str) for s in messages):
        raise MalformedOutput('Malformed author return. Missing final message.')
    try:
        files = _json(messages[-1].encode('utf-8'))
        expected = {item['path'] for item in outputs}
        if (not isinstance(files, dict) or set(files) != expected
                or len(formats) != len(expected) or {item['path'] for item in formats} != expected
                or not all(isinstance(s, str) and s.strip() for s in files.values())):
            raise ValueError('Require exactly the contracted text originals')
        for item in formats:
            raw = files[item['path']].encode('utf-8')
            if item['format'] == 'json':
                checked_json(raw)
            elif item['format'] != 'text' or item['path'].lower().endswith('.json'):
                raise ValueError('Unsupported subscription output format')
    except (ValueError, RecursionError) as exc:
        raise MalformedOutput('Malformed author return. Inspect the archived response and output contract.') from exc
    return files
