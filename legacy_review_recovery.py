"""Explicit validation of preserved legacy outputs; never author dispatch or refund.

Local approval verifies host provenance outside HTTP. The server verifies bytes
and bindings, not the truth of a controller receipt or analytical conclusions.
"""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from agentic_review_provenance import canonical_hash
from evaluation_archive import LOCK
from review_preparation import _json
from review_recovery import binding, check_file, check_ownership, pins, RECOVERABLE_FAILURES
from review_workflow import receipt

VERSION = 'review_legacy_output_v1'
APPROVAL_KIND = 'legacy_output_validation'


def verify(archive, run, stage, manifest, eligible=False):
    from economic_review import METHOD_FILES
    from review_reservations import AUTHOR_STAGES
    from review_runs import STAGES
    s=run['stages'].get(stage,{})
    if (not archive or stage not in AUTHOR_STAGES or not s.get('lease_id')
            or s.get('reservation') or s.get('output_contract') or s.get('output_bundle')):
        raise ValueError('Only an original untracked legacy author invocation is eligible')
    if eligible and s['status'] not in {'blocked','failed'}:
        raise ValueError('Legacy recovery requires a blocked/failed invocation')
    if s.get('legacy_output_recovery') and s['legacy_output_recovery']['manifest']!=manifest:
        raise ValueError('Existing legacy checkpoint is immutable; do not replace its originals')
    if any(run['stages'][d]['status']!='completed' for d in STAGES[stage]):
        raise ValueError('Legacy recovery cannot skip predecessor analytical gates')
    failure=s.get('failure',{}).get('kind')
    if failure is not None and failure not in RECOVERABLE_FAILURES:
        raise ValueError('Resolve analytical failure; legacy recovery cannot clear it')
    data=_json(check_file(archive,run,manifest))
    if (not isinstance(data,dict) or set(data)!={'version','binding','dispatch','dependencies','files','handoff','host_receipt'}
            or data['version']!=VERSION or data['binding']!=binding(run,stage)):
        raise ValueError('Legacy manifest must bind the exact original invocation and inputs')
    deps=pins(data['dependencies']);files=pins(data['files'])
    for p in [data['dispatch'],data['handoff'],data['host_receipt']]:receipt(p)
    names=[p['path'].casefold() for p in deps+files+[data['host_receipt'],manifest]]
    if len(set(names))!=len(names):raise ValueError('Legacy inputs, originals, host evidence and manifest must be distinct')
    check_ownership(run,data['binding'],files,new_destinations=False)
    m=archive.get(run['symbol'],run['id'])
    if (m['symbol'],m['run_id'],m['base_version_id'])!=(run['symbol'],run['id'],run['base_version_id']):
        raise ValueError('Legacy archive baseline/run differs')
    if any(k not in run['input_hashes'] or m['methodology_hashes'].get(k)!=run['input_hashes'][k] for k in METHOD_FILES):
        raise ValueError('Legacy canonical archive pins differ')
    if any(run['input_hashes'].get(k)!=v for k,v in m['methodology_hashes'].items()):
        raise ValueError('Legacy archive contextual pins differ')
    declared={p['path']:p for p in deps}
    if any(declared.get(k,{}).get('sha256')!=run['input_hashes'].get(k) for k in METHOD_FILES):
        raise ValueError('All ten original canonical dependencies are required')
    rawdeps={p['path']:check_file(archive,run,p) for p in deps}
    dispatch=_json(check_file(archive,run,data['dispatch']))
    if not isinstance(dispatch,dict) or not isinstance(dispatch.get('plan'),dict):
        raise ValueError('Complete original dispatch report required')
    plan=dispatch['plan']
    if (dispatch.get('version')!='review_dispatch_v1' or plan.get('run_id')!=run['id']
            or plan.get('role')!=stage or dispatch.get('input_hash')!=s['input_hash']
            or dispatch.get('methodology_hashes')!={k:run['input_hashes'][k] for k in METHOD_FILES}):
        raise ValueError('Original dispatch role, input or methodology identity differs')
    required=pins(dispatch.get('files'))+[data['dispatch']]
    if 'plan_file' in dispatch:required.append(dispatch['plan_file'])
    if not dispatch.get('files') or any(declared.get(p['path'])!=p for p in required):
        raise ValueError('Preserve every original dispatch dependency and original plan')
    input_pin=plan.get('input')
    if (input_pin not in deps or canonical_hash(_json(rawdeps[input_pin['path']]))!=s['input_hash']):
        raise ValueError('Original complete role input differs')
    capability_pin=plan.get('capabilities');requirements_pin=plan.get('requirements')
    if capability_pin not in deps or requirements_pin not in deps:
        raise ValueError('Original frozen capabilities and requirements are required')
    caps=_json(rawdeps[capability_pin['path']]);req=_json(rawdeps[requirements_pin['path']])
    if not isinstance(caps,dict) or not isinstance(req,dict):
        raise ValueError('Original deployment observations must be objects')
    modern={'review_recovery_v1','review_reservations_v1'}
    if modern.intersection(caps.get('features',[])) or modern.intersection(req.get('required_features',[])):
        raise ValueError('Modern dispatch cannot bypass its required durable output contract as legacy')
    if dispatch.get('plan_file') and _json(rawdeps[dispatch['plan_file']['path']])!=plan:
        raise ValueError('Original dispatch plan differs')
    rawfiles={p['path']:check_file(archive,run,p) for p in files}
    if (not isinstance(plan.get('outputs'),list) or not plan['outputs']
            or any(not isinstance(p,dict) or not isinstance(p.get('path'),str) for p in plan['outputs'])
            or not {p['path'] for p in plan['outputs']}<={p['path'] for p in files}):
        raise ValueError('Missing originally assigned output')
    handoff=_json(check_file(archive,run,data['handoff']))
    if (not isinstance(handoff,dict) or data['handoff'] not in files or handoff.get('version')!='review_handoff_v1'
            or handoff.get('dispatch')!=data['dispatch'] or handoff.get('input_hash')!=s['input_hash']
            or handoff.get('role')!=stage or handoff.get('run_id')!=run['id']
            or handoff.get('status')!='files_ready_for_role_validation'
            or pins(handoff.get('outputs'))!=[p for p in files if p!=data['handoff']]):
        raise ValueError('Complete checked original/companion handoff required')
    # Replay the ordinary complete structural checker from archived bytes. This
    # neither dispatches work nor accepts source truth or financial reasoning.
    from review_preparation import handoff_report
    handoff_plan=dict(version='review_handoff_v1',dispatch=data['dispatch'],
                      outputs=[p for p in files if p!=data['handoff']])
    with TemporaryDirectory() as folder:
        root=Path(folder)
        for name,raw in {**rawdeps,**rawfiles}.items():(root/name).write_bytes(raw)
        expected=handoff_report(root,handoff_plan)
    if canonical_hash({k:v for k,v in handoff.items() if k!='plan_file'})!=canonical_hash(expected):
        raise ValueError('Archived handoff differs from complete structural revalidation')
    if 'plan_file' in handoff:
        p=handoff['plan_file']
        if p not in deps or _json(rawdeps[p['path']])!=handoff_plan:
            raise ValueError('Original checked handoff plan differs')
    host=_json(check_file(archive,run,data['host_receipt']))
    if (not isinstance(host,dict) or host.get('receipt_source')!='host_controller'
            or host.get('binding')!=data['binding'] or host.get('host_agent_id')!=s['agent_id']
            or host.get('state') not in {'stopped','completed'}
            or host.get('activation_state')=='never_activated'
            or not isinstance(host.get('host_event_id'),str) or not host['host_event_id'].strip()):
        raise ValueError('Genuine bound terminal host evidence required; not-found/unknown is insufficient')
    return data


def _request(store,run,stage,event):
    if (event.get('action')!='recover_legacy_output' or not isinstance(event.get('event_id'),str)
            or not event['event_id'].strip() or event.get('worker_stopped') is not True
            or not isinstance(event.get('reason'),str) or not 1<=len(event['reason'])<=2000
            or not event['reason'].strip() or event.get('failure_kind') not in RECOVERABLE_FAILURES
            or event.get('lease_id')!=run['stages'].get(stage,{}).get('lease_id')
            or event.get('activity_id') is not None):
        raise ValueError('Confirmed exact old host stop, recoverable cause, lease and reason required')
    if 'input_hashes' in event and event['input_hashes']!=run['input_hashes']:
        raise ValueError('Legacy recovery cannot repin historical inputs')
    return verify(store.archive,run,stage,event.get('manifest'),eligible=True)


def approve(store,run_id,stage,event,operator):
    """Local-only trust boundary: the operator must independently verify provenance.

    An uploaded receipt or coordinator narrative cannot approve itself. This is
    not cryptographic attestation and cannot manufacture unavailable host proof.
    """
    from review_runs import RunConflict
    if not isinstance(operator,str) or not operator.strip() or len(operator)>240:raise ValueError('Identified local verifier required')
    with LOCK,store.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT data FROM work_review_runs WHERE id=?',(run_id,)).fetchone()
        if not row:raise KeyError('Review run not found')
        run=json.loads(row[0])
        if run.get('restore_reconciliation_required') or run['status'] in {'completed','cancelled'}:
            raise ValueError('Reconcile restored/closed review before legacy approval')
        data=_request(store,run,stage,event)
        record=dict(approval_kind=APPROVAL_KIND,binding=data['binding'],manifest=receipt(event['manifest']),
                    host_receipt=data['host_receipt'],operator=operator,reason=event['reason'])
        row=c.execute('SELECT data FROM work_review_stop_approvals WHERE run_id=? AND lease_id=?',
                      (run_id,data['binding']['lease_id'])).fetchone()
        if row:
            old=json.loads(row[0])
            if {k:v for k,v in old.items() if k!='at'}!=record:raise RunConflict('Local approval is immutable')
            return old
        record['at']=store.clock()
        c.execute('INSERT INTO work_review_stop_approvals VALUES(?,?,?)',
                  (run_id,data['binding']['lease_id'],json.dumps(record)))
        return record


def transition(store,run,event,now):
    stage=event.get('stage');data=_request(store,run,stage,event)
    with store.connect() as c:
        row=c.execute('SELECT data FROM work_review_stop_approvals WHERE run_id=? AND lease_id=?',
                      (run['id'],data['binding']['lease_id'])).fetchone()
    approval=json.loads(row[0]) if row else {}
    if (approval.get('approval_kind')!=APPROVAL_KIND or approval.get('binding')!=data['binding']
            or approval.get('manifest')!=event['manifest'] or approval.get('reason')!=event['reason']):
        raise ValueError('Independent local approval of original terminal host evidence required')
    s=run['stages'][stage]
    if s.get('legacy_output_recovery'):
        s['legacy_output_recovery'].setdefault('validation_resumptions',[]).append(
            dict(at=now,reason=event['reason'],prior_status=s['status'],prior_failure=copy.deepcopy(s.get('failure'))))
    else:
        s['legacy_output_recovery']=dict(version=VERSION,binding=data['binding'],manifest=receipt(event['manifest']),
            files=data['files'],dependencies=data['dependencies'],host_receipt=data['host_receipt'],
            approval=approval,prior_state=copy.deepcopy(s),reason=event['reason'],failure_kind=event['failure_kind'],at=now)
    s.update(status='running',progress_at=now,heartbeat_at=now,message='Legacy originals reconciled for validation only; no author dispatched')
    s.pop('failure',None);s.pop('finished_at',None)
