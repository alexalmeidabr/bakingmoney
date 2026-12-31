"""Bounded automatic coordinator handoff through an explicitly configured real host."""
import argparse
import copy
import importlib
from pathlib import Path
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agentic_review_provenance import canonical_hash
from evaluation_archive import token
from review_correction import current, assignment_record, dispatch_binding, continuation_already_started
from tools.review_orchestrator import _preserve
from tools.review_recovery import get_file
from tools.review_run import HTTPStore


def orchestrate(run_id, request, host=None):
    token(run_id)
    route = '/api/review-runs/' + run_id
    run = request(route)['run']
    c = current(run)
    if run.get('supervisor_version'):
        from review_recovery import operational_hold
        hold = operational_hold(run)
        if run.get('abandonment') or run['status'] in {'completed', 'cancelled', 'historical'}:
            hold = 'Review closed. Inspect the journal only.'
        if hold:
            return dict(status='plan_only' if host is None else 'held', task=None,
                        correction=copy.deepcopy(c), reason=hold)
    if (host is not None and c and c['status'] == 'held'
            and c.get('hold', {}).get('kind') in {'host_uncertainty', 'readiness'}):
        try:
            resumed = request(route + '/events', dict(action='resume_evidence_correction',
                event_id='resume-' + str(uuid.uuid4()), expected_revision=run['revision'], correction_id=c['id'],
                reason='Recheck recorded transient hold after host/archive/database reconciliation'))
            run = resumed['run']; c = current(run)
        except (ValueError, KeyError, OSError, TimeoutError) as exc:
            return dict(status='held', reason=str(exc))
    task = 'correct' if c and c['status'] == 'queued' else 'continue' if c and c['status'] == 'accepted' else None
    if run.get('supervisor_version') and task and task not in c['dispatches']:
        from review_correction import check_dispatch_ready
        try:
            check_dispatch_ready(run, c, task)
        except ValueError as exc:
            return dict(status='plan_only' if host is None else 'held', task=None,
                        correction=copy.deepcopy(c), reason=str(exc))
    elif task == 'continue' and continuation_already_started(run):
        return dict(status='plan_only' if host is None else 'held', task=None, correction=copy.deepcopy(c),
                    reason='Evidence preflight already started. Resume from the current journal.')
    if host is None:
        if run.get('supervisor_version') and task and task in c['dispatches']:
            return dict(status='plan_only', task=None, correction=copy.deepcopy(c),
                        reason='Phase already assigned. Inspect the recorded delivery before continuing.')
        return dict(status='plan_only', task=task, correction=copy.deepcopy(c),
                    reason='A configured trusted execution host is required; no worker was dispatched')
    if not c:
        return dict(status='waiting' if run.get('evidence_correction') else 'held',
                    reason='Waiting for an independent finding' if run.get('evidence_correction') else 'Explicit policy adoption required')
    if run.get('restore_reconciliation_required') or run.get('abandonment') or run['status'] in {'completed', 'cancelled'}:
        return dict(status='held', reason='No safe automatic correction phase is ready')
    if any(d['state'] == 'committed' for cycle in run['evidence_correction']['cycles'] for d in cycle['dispatches'].values()):
        return dict(status='held', reason='Reconcile uncertain committed assignment; never resend')
    if c and task in c['dispatches']:
        return dict(status='waiting' if c['dispatches'][task]['state'] == 'accepted' else 'held',
                    reason='Phase already assigned; inspect host progress instead of repeating it')
    if not task:
        return dict(status='waiting' if c and c['status'] == 'verifying' else 'held',
                    reason='Independent verification is pending' if c and c['status'] == 'verifying' else 'No safe phase is ready')
    try:
        from review_continuation import check_host_certainty, check_budget
        check_host_certainty(run)
        if task == 'correct':
            check_budget(run, 'evidence_verifier')
        identity = dispatch_binding(run, c, task)
        assignment = assignment_record(run, task)
        prefix = '/api/evaluations/' + run['symbol'] + '/' + run_id
        # Full contracts, every mandatory dependency and every preserved original.
        if run.get('supervisor_version'):
            from review_proposal import journal_originals
            refs = journal_originals(assignment['run'])
        else:
            from economic_contract_compatibility import required_dependencies as economic_dependencies
            from review_continuation import required_dependencies
            refs = economic_dependencies(run) + required_dependencies(run) + [run['continuation']['document'], *run.get('recovery_validator_stops', {}).values()]
            states = [*run['stages'].values(), *run.get('activities', {}).values(),
                      *[entry['state'] for entry in run.get('stage_history', [])]]
            for state in states:
                refs += state.get('output_contract', {}).get('dependencies', [])
                bundle = state.get('output_bundle')
                if bundle:
                    refs += [bundle['manifest'], *bundle['files']]
                refs += state.get('artifacts', [])
        refs = {pin['path']: pin for pin in refs}
        originals = {path: get_file(prefix, pin, request) for path, pin in refs.items()}
        stopped = host.status(copy.deepcopy(identity))
        stop_pin = _preserve(prefix, stopped, 'correction-host-stop', request)
        assignment_pin = _preserve(prefix, assignment, 'correction-assignment', request)
        dispatch_id = 'correction-' + canonical_hash(identity)
        event = dict(action='correction_dispatch', event_id=dispatch_id, expected_revision=run['revision'],
            correction_id=c['id'], task=task, dispatch_id=dispatch_id, assignment=assignment_pin,
            claimant_id=str(uuid.uuid4()), host_receipt=stop_pin)
        if run.get('fresh'):
            from tools.review_orchestrator import confirm_isolation
            event['isolation'] = confirm_isolation(host, run, 'correction_coordinator', canonical_hash(assignment))
        # A lost response may have committed; never deliver/replay on uncertainty.
        request(route + '/events', event)
        ack = host.dispatch_evidence_correction(dispatch_id, dict(assignment, originals=originals))
        ack_pin = _preserve(prefix, ack, 'correction-host-ack', request)
        refreshed = request(route)['run']
        request(route + '/events', dict(action='correction_dispatch_receipt', event_id='ack-' + dispatch_id,
            expected_revision=refreshed['revision'], correction_id=c['id'], task=task,
            dispatch_id=dispatch_id, host_receipt=ack_pin))
        return dict(status='dispatched' if ack.get('status') == 'accepted' else 'held', task=task, dispatch_id=dispatch_id)
    except (ValueError, KeyError, OSError, TimeoutError) as exc:
        return dict(status='held', reason=str(exc))


def drive(run_id, request, host, max_steps=120, interval=2, wait=time.sleep):
    """Bounded polling lets independent acceptance trigger continuation unaided."""
    if type(max_steps) is not int or not 1 <= max_steps <= 120 or not 0 <= interval <= 5:
        raise ValueError('Bounded watch requires 1–120 observations and interval at most five seconds')
    for step in range(max_steps):
        result = orchestrate(run_id, request, host)
        if result['status'] in {'held', 'plan_only'} or result.get('task') == 'continue':
            return dict(result, observations=step + 1)
        if step + 1 < max_steps:
            wait(interval)
    return dict(status='waiting', reason='Observation budget exhausted; no assignment repeated or analysis failed',
                observations=max_steps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api', default='http://127.0.0.1:8080')
    parser.add_argument('--run', required=True)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--host-adapter', help='Trusted installed module:factory')
    parser.add_argument('--watch', action='store_true', help='Observe at most 120 times and continue after independent acceptance')
    args = parser.parse_args()
    if bool(args.execute) != bool(args.host_adapter):
        parser.error('--execute and --host-adapter must be supplied together')
    host = None
    if args.execute:
        module, factory = args.host_adapter.split(':', 1)
        host = getattr(importlib.import_module(module), factory)()
    import json
    result = (drive(args.run, HTTPStore(args.api).request, host) if args.watch else
              orchestrate(args.run, HTTPStore(args.api).request, host))
    print(json.dumps(result, ensure_ascii=False))
    return 2 if result['status'] == 'held' else 0


if __name__ == '__main__':
    sys.exit(main())
