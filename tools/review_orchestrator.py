"""Opt-in bounded recovery through a configured trusted validation-host adapter.

Default CLI is planning only. Never dispatches new analytical authors, completes
stages, changes evidence, submits valuations or treats unknown host status as stop.
"""
import argparse
import copy
import hashlib
import importlib
import json
from pathlib import Path
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evaluation_archive import token
from review_continuation import VERSION, dispatch_identity, host_stop
from review_recovery import binding, RECOVERABLE_FAILURES, validation_hold
from tools.review_recovery import get_file, matches_invocation, put_file
from tools.review_run import HTTPStore


def confirm_isolation(host, run, role, digest):
    from fresh_inputs import isolation
    from review_recovery import same_binding
    confirm = getattr(host, 'confirm_isolation', None)
    if not callable(confirm):
        raise ValueError('Trusted host must confirm a new isolated subscription context before dispatch')
    declaration = confirm(run['fresh_id'], role, digest)
    agent = declaration.get('agent_id') if isinstance(declaration, dict) else None
    if not agent or not same_binding(declaration, isolation(run, role, agent, digest)):
        raise ValueError('Host did not confirm the exact isolated assignment')
    return declaration


def _preserve(prefix, record, label, request):
    raw = json.dumps(record, sort_keys=True, allow_nan=False).encode()
    sha = hashlib.sha256(raw).hexdigest()
    pin = dict(path=label + '-' + sha + '.json', sha256=sha, bytes=len(raw))
    put_file(prefix, pin, raw, request, role='audit')
    return pin


def orchestrate(run_id, request, host=None, max_dispatches=3):
    if type(max_dispatches) is not int or not 1 <= max_dispatches <= 3:
        raise ValueError('At most three recovery dispatches per call')
    token(run_id)
    route = '/api/review-runs/' + run_id
    run = request(route)['run']
    recovery = request(route + '/recovery')['recovery']
    if host is None:
        return dict(status='plan_only', recovery=recovery,
                    scope='No host configured; planning does not resume a stopped ChatGPT conversation')
    if run.get('continuation', {}).get('policy_version') != VERSION:
        return dict(status='held', reason='Explicit operational policy adoption required', dispatches=[])
    if run.get('restore_reconciliation_required') or run['status'] in {'completed','cancelled'}:
        return dict(status='held', reason='Closed or restored work requires explicit reconciliation', dispatches=[])
    # Even a crash before the actual host call leaves a commitment uncertain.
    # Do not infer non-delivery from a timeout, absence of acknowledgement or file.
    unresolved = [d for d in run.get('recovery_dispatches', {}).values() if d['state'] == 'committed']
    if unresolved:
        return dict(status='held', reason='Reconcile committed host dispatch; never resend',
                    dispatches=[d['id'] for d in unresolved])
    completed = []
    held = []
    for stage, inventory in recovery['stages'].items():
        state = run['stages'][stage]
        if state['status'] not in {'blocked','failed'}: continue
        if inventory['next_action'] != 'resume_validation' or inventory['output_state'] != 'bundle_verified':
            held.append(dict(stage=stage, reason=inventory['next_action'])); continue
        if len(completed) >= max_dispatches: break
        try:
            # Refresh full state before using a binding; no summary supplies inputs.
            run = request(route)['run']
            identity = binding(run, stage)
            if run.get('supervisor_version'):
                current = run['stages'][stage]
                hold = validation_hold(run, stage)
                if hold:
                    raise ValueError(hold)
                if (run.get('abandonment') or run['status'] in {'cancelled', 'completed', 'historical'}
                        or current['status'] not in {'blocked', 'failed'}
                        or current.get('failure', {}).get('kind') not in RECOVERABLE_FAILURES
                        or current.get('output_bundle', {}).get('manifest') != inventory.get('manifest')):
                    raise ValueError('Recovery eligibility changed; inspect the current journal')
            if not matches_invocation(run, inventory.get('binding'), identity):
                raise ValueError('Recovery inventory changed; inspect current full inputs')
            if not run.get('supervisor_version'):
                from review_continuation import check_recovery_gate
                from review_runs import STAGES
                check_recovery_gate(run, stage, STAGES)
            dispatch_id = dispatch_identity(identity)
            if dispatch_id in run.get('recovery_dispatches', {}):
                raise ValueError('This original lease already has a recovery dispatch; reconcile')
            stopped = host.status(copy.deepcopy(identity))
            host_stop(stopped, identity, run)
            prefix = '/api/evaluations/' + run['symbol'] + '/' + run_id
            contract = run['stages'][stage]['output_contract']
            bundle = run['stages'][stage]['output_bundle']
            # Reopen every original and dependency, independently verify all bytes,
            # and supply the full contract and reading obligations to the host.
            files = [*contract['dependencies'], *bundle['files'], bundle['manifest']]
            originals = {pin['path']: get_file(prefix, pin, request) for pin in files}
            policy = get_file(prefix, run['continuation']['document'], request)
            stop_pin = _preserve(prefix, stopped, 'host-stop', request)
            event = dict(action='recovery_dispatch', stage=stage, lease_id=identity['lease_id'],
                         dispatch_id=dispatch_id, host_receipt=stop_pin, claimant_id=str(uuid.uuid4()),
                         reason='Exact complete originals read back; trusted host confirms termination',
                         event_id=dispatch_id, expected_revision=run['revision'])
            if run.get('fresh'):
                declaration = confirm_isolation(host, run, 'recovery_validator', identity['input_hash'])
                event.update(isolation=declaration, claimant_id=declaration['agent_id'])
            # A timeout here may have committed; hold, never replay host dispatch.
            request(route + '/events', event)
            assignment = dict(binding=identity, contract=copy.deepcopy(contract), bundle=copy.deepcopy(bundle),
                              originals=originals, operational_policy=policy,
                              instruction='Resume analytical validation of these exact originals. Read all mandatory '
                              'inputs. Do not rerun authors, skip independent gates, complete a stage automatically, '
                              'change pins, submit or save. Record actual milestones and validation through the journal.')
            acknowledgement = host.resume_validation(dispatch_id, assignment)
            ack_pin = _preserve(prefix, acknowledgement, 'host-ack', request)
            current = request(route)['run']
            request(route + '/events', dict(action='recovery_dispatch_receipt', stage=stage,
                lease_id=identity['lease_id'], dispatch_id=dispatch_id, host_receipt=ack_pin,
                event_id='ack-' + dispatch_id, expected_revision=current['revision']))
            completed.append(dispatch_id)
            if acknowledgement.get('status') != 'accepted':
                held.append(dict(stage=stage, reason='Validation host rejected dispatch; inspect receipt'))
                break
        except (ValueError, KeyError, OSError, TimeoutError) as exc:
            # No automatic dispatch replay, author replacement or analytical fix.
            held.append(dict(stage=stage, reason=str(exc)))
            break
    return dict(status='held' if held else 'dispatched' if completed else 'idle',
                dispatches=completed, holds=held,
                scope='Host acknowledgement only; analytical validation and all save gates remain required')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--api', default='http://127.0.0.1:8080')
    parser.add_argument('--run', required=True)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--host-adapter', help='Trusted installed module:factory; never inferred from archive content')
    parser.add_argument('--max-dispatches', type=int, default=3)
    args = parser.parse_args()
    if args.execute and not args.host_adapter: parser.error('--execute requires a trusted configured --host-adapter')
    if args.host_adapter and not args.execute: parser.error('--host-adapter requires explicit --execute')
    host = None
    if args.execute:
        module, factory = args.host_adapter.split(':', 1)
        host = getattr(importlib.import_module(module), factory)()
    result = orchestrate(args.run, HTTPStore(args.api).request, host=host, max_dispatches=args.max_dispatches)
    print(json.dumps(result, ensure_ascii=False))
    return 2 if result['status'] == 'held' else 0


if __name__ == '__main__':
    sys.exit(main())
