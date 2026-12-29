"""Shared validation of subscription author originals and exact host evidence."""
import hashlib
import re

from review_preparation import _json
from review_recovery import binding, check_file, same_binding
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


def check_outputs(archive, run, stage, files):
    """Apply the same byte comparison on manual admission, replay and consumption."""
    if not run.get('supervisor_version'):
        return
    state = run['stages'][stage]
    activation = activation_id(state)
    if not activation:
        return
    identity = binding(run, stage)
    try:
        raw, _ = archive.read(run['symbol'], run['id'], activation + '-host_finished.json')
        record = _json(raw)
        check_terminal(run, identity, record)
        pin = record['response']
        if (record['outcome'] != 'completed' or not isinstance(pin, dict)
                or pin.get('path') != activation + '-response.json'):
            raise ValueError('Missing completed original')
        response = _json(check_file(archive, run, pin))
        if (not isinstance(response, dict) or response.get('activity_verified') is not True
                or not isinstance(record.get('model'), str) or not record['model']
                or any(not same_binding(response.get(k), record[k])
                       for k in ('binding', 'model', 'prompt_sha256', 'turn_id', 'outcome'))):
            raise ValueError('Wrong host response')
        originals = output_texts(response['messages'], state['output_contract']['outputs'])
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


def output_texts(messages, outputs, *, formats=()):
    if not isinstance(messages, list) or not messages or not all(isinstance(s, str) for s in messages):
        raise MalformedOutput('Malformed author return. Missing final message.')
    final = messages[-1]
    if re.match(r'^\s*HOLD(?=$|[\s:\-\u2013\u2014])', final):
        raise AnalyticalHold('Author objection: ' + display_reason(final))
    try:
        files = _json(final.encode('utf-8'))
        if (not isinstance(files, dict) or set(files) != {item['path'] for item in outputs}
                or not all(isinstance(s, str) and s.strip() for s in files.values())):
            raise ValueError('Require exactly the contracted text originals')
        for item in formats:
            raw = files[item['path']].encode('utf-8')
            if item['format'] == 'json':
                _json(raw)
    except (ValueError, RecursionError) as exc:
        raise MalformedOutput('Malformed author return. Inspect the archived response and output contract.') from exc
    return files
