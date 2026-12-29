"""Preserve one finished invocation immediately; restore exact managed originals.

No retries, agent dispatch, stage completion, analytical repair or valuation writes.
The same bounded operations can be issued via MCP when local HTTP is unavailable.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from evaluation_archive import CHUNK_BYTES, token, ROLES
from review_preparation import _read, _pin, _json, write_bytes_once
from review_recovery import binding, pins, target, check_ownership, same_binding
from tools.review_run import HTTPStore


def matches_invocation(run, expected, actual):
    return same_binding(expected, actual) if run.get('supervisor_version') else expected == actual


def get_run(plan,request):
    b=plan['binding']; token(b['run_id'])
    run=request('/api/review-runs/'+b['run_id'])['run']
    if not matches_invocation(run, binding(run, b['stage'], b.get('activity_id')), b):
        raise ValueError('Run/attempt/input pins changed; do not dispatch or publish')
    return run


def get_file(prefix,pin,request):
    chunks=[]; offset=0
    while True:
        r=request(prefix+'/files/'+token(pin['path'])+'?offset='+str(offset)+'&limit='+str(CHUNK_BYTES))
        if any(r[k]!=pin[k] for k in ('path','sha256','bytes')) or r['offset']!=offset:
            raise ValueError('Archive readback receipt mismatch')
        raw=base64.b64decode(r['content_base64'],validate=True)
        if r['next_offset']!=offset+len(raw) or r['next_offset']>pin['bytes'] or len(raw)>CHUNK_BYTES:
            raise ValueError('Invalid archive readback range')
        chunks.append(raw);offset+=len(raw)
        if r['complete']: break
        if not raw: raise ValueError('Archive readback made no progress')
    raw=b''.join(chunks)
    if _pin(pin['path'],raw)!=pin: raise ValueError('Archive readback bytes/checksum mismatch')
    return raw


def put_file(prefix,pin,raw,request,role=None,output_binding=None):
    if _pin(pin['path'],raw)!=pin: raise ValueError('Original identity changed')
    token(pin['path'])
    if role is not None and role not in ROLES: raise ValueError('Unknown managed archive role')
    existing=request(prefix)['evaluation']['files'].get(pin['path'])
    if existing:
        if any(existing[k]!=pin[k] for k in pin) or (role is not None and existing['role']!=role):
            raise ValueError('Existing immutable artifact identity/role differs')
        if get_file(prefix,pin,request)!=raw: raise ValueError('Archive independent readback mismatch')
        return
    for offset in range(0,max(1,len(raw)),CHUNK_BYTES):
        body=dict(path=pin['path'],sha256=pin['sha256'],total_bytes=pin['bytes'],
            offset=offset,content_base64=base64.b64encode(raw[offset:offset+CHUNK_BYTES]).decode(),role=role or 'other')
        if output_binding is not None: body['output_binding']=output_binding
        r=request(prefix+'/files',body)
    if not r.get('complete'): raise ValueError('Archive upload incomplete')
    # Separate GET of original bytes, independent of upload acknowledgement.
    if get_file(prefix,pin,request)!=raw: raise ValueError('Archive independent readback mismatch')


def register(plan,root,request):
    if plan.get('version')!='review_archive_plan_v1': raise ValueError('Unknown archive plan')
    run=get_run(plan,request); stage=plan['binding']['stage']
    from review_recovery import contract
    aid=plan['binding'].get('activity_id')
    c=contract(run,stage,plan['dependencies'],plan['outputs'],aid)
    old=target(run,stage,aid).get('output_contract')
    if old and old!=c: raise ValueError('Existing contract differs; do not repin')
    prefix='/api/evaluations/'+run['symbol']+'/'+run['id']
    for pin in c['dependencies']: put_file(prefix,pin,_read(Path(root).resolve(),pin),request,plan.get('roles',{}).get(pin['path']))
    if old: return c
    request('/api/review-runs/'+run['id']+'/events',dict(action='output_contract',
        expected_revision=run['revision'],event_id='contract-'+hashlib.sha256(json.dumps(c,sort_keys=True).encode()).hexdigest(),
        stage=stage,activity_id=aid,lease_id=plan['binding']['lease_id'],input_hashes=plan['binding']['methodology_hashes'],dependencies=c['dependencies'],outputs=c['outputs']))
    return c


def preserve(plan,root,files,request):
    run=get_run(plan,request); stage=plan['binding']['stage']; aid=plan['binding'].get('activity_id'); s=target(run,stage,aid)
    c=s.get('output_contract')
    if not c: raise ValueError('Register complete dependencies and output contract before dispatch')
    if c['dependencies']!=plan['dependencies'] or c['outputs']!=plan['outputs']:
        raise ValueError('Original contract changed')
    files=pins(files); prefix='/api/evaluations/'+run['symbol']+'/'+run['id']
    protected={x['path'].casefold() for x in c['dependencies']}
    if any(x['path'].casefold() in protected for x in files): raise ValueError('Output collides with protected input')
    check_ownership(run,plan['binding'],files,new_destinations=False)
    # Do not pre-read the group: make each finished original durable before the next.
    for pin in files: put_file(prefix,pin,_read(Path(root).resolve(),pin),request,plan.get('roles',{}).get(pin['path']),output_binding=plan['binding'])
    if not {x['path'] for x in c['outputs']} <= {x['path'] for x in files}:
        return dict(status='files_preserved',files=files,scope='Incomplete bundle; analytical validation not passed')
    manifest=dict(version='review_output_bundle_v1',binding=plan['binding'],contract=c,files=files)
    raw=json.dumps(manifest,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()
    name='bundle-'+hashlib.sha256(raw).hexdigest()+'.json'; pin=_pin(name,raw)
    put_file(prefix,pin,raw,request,role='audit',output_binding=plan['binding'])
    run=get_run(plan,request); old=target(run,stage,aid).get('output_bundle')
    if old and old['manifest']!=pin: raise ValueError('Different immutable bundle already checkpointed')
    if not old:
        request('/api/review-runs/'+run['id']+'/events',dict(action='output_bundle',
            expected_revision=run['revision'],event_id='bundle-'+pin['sha256'],stage=stage,
            activity_id=aid,lease_id=plan['binding']['lease_id'],manifest=pin))
    return dict(status='bundle_verified',manifest=pin,scope='Archive integrity only; analytical validation remains required')


def legacy_manifest(plan,root,request):
    """Preserve explicitly inventoried old bytes, without retrospective contracts."""
    from legacy_review_recovery import VERSION
    keys={'version','binding','dispatch','dependencies','files','handoff','host_receipt'}
    if not isinstance(plan,dict) or set(plan)!=keys or plan['version']!='review_legacy_archive_plan_v1':
        raise ValueError('Complete explicit legacy preservation plan required')
    run=get_run(plan,request);s=target(run,plan['binding']['stage'])
    if s.get('reservation') or s.get('output_contract') or s.get('output_bundle') or s['status'] not in {'blocked','failed'}:
        raise ValueError('Only untracked blocked legacy originals can use this preservation path')
    deps=pins(plan['dependencies']);files=pins(plan['files'])
    if plan['dispatch'] not in deps or plan['handoff'] not in files:
        raise ValueError('Original dispatch and complete checked handoff required')
    all_files=pins(deps+files+[plan['host_receipt']])
    check_ownership(run,plan['binding'],files,new_destinations=False)
    prefix='/api/evaluations/'+run['symbol']+'/'+run['id']
    for pin in all_files:put_file(prefix,pin,_read(Path(root).resolve(),pin),request)
    manifest=dict(plan,version=VERSION)
    raw=json.dumps(manifest,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()
    name='legacy-validation-'+hashlib.sha256(raw).hexdigest()+'.json';pin=_pin(name,raw)
    put_file(prefix,pin,raw,request,role='audit')
    get_run(plan,request)
    return dict(status='legacy_originals_preserved',manifest=pin,
                scope='No output contract, local host approval, analytical stage or author dispatch created')


def restore(run_id,stage,root,request,activity_id=None):
    token(run_id)
    plan=request('/api/review-runs/'+run_id+'/recovery')['recovery']
    p=plan['activities'][activity_id] if activity_id else plan['stages'][stage]
    if p['output_state'] not in {'bundle_verified','legacy_originals_verified'}:
        raise ValueError('No complete verified originals; recover exact missing files first')
    prefix='/api/evaluations/'+plan['symbol']+'/'+run_id
    raw=get_file(prefix,p['manifest'],request); manifest=_json(raw)
    root=Path(root).resolve();root.mkdir(parents=True,exist_ok=True)
    extra=[manifest['host_receipt']] if p['output_state']=='legacy_originals_verified' else []
    # Contracts and bundles each have their own receipt limit. Check all
    # destination names together before writing any recovered originals.
    files = pins(p['dependencies']) + pins(manifest['files']) + pins(extra + [p['manifest']])
    if len({pin['path'].casefold() for pin in files}) != len(files):
        raise ValueError('Duplicate archive filename across restore groups')
    for pin in files:
        data=get_file(prefix,pin,request)
        path=root/token(pin['path'])
        if path.is_symlink() or not path.resolve().is_relative_to(root): raise ValueError('Unsafe restore destination')
        # Exclusive publication reconciles identical bytes and never overwrites originals.
        write_bytes_once(root,pin['path'],data)
    # Recheck the journal identity after retrieval; an input change cannot authorize resume.
    run=request('/api/review-runs/'+run_id)['run']
    if not matches_invocation(run, binding(run, stage, activity_id), p['binding']):
        raise ValueError('Inputs changed during retrieval; retain files as historical')
    result = dict(status='restored_for_validation', binding=p['binding'], files=files,
                  scope='No agent dispatched, analytical stage completed or valuation saved')
    if run.get('supervisor_version'):
        # A stop, cancellation or delivery receipt can change the safe next step
        # without changing the lease or the bundle. Only refresh a stale plan.
        if run['revision'] != plan.get('revision'):
            latest = request('/api/review-runs/'+run_id+'/recovery')['recovery']
            current = latest['activities'].get(activity_id) if activity_id else latest['stages'].get(stage)
            if (not current or current.get('output_state') != 'bundle_verified'
                    or not same_binding(current.get('binding'), p['binding'])
                    or current.get('manifest') != p['manifest']):
                raise ValueError('Recovery changed during retrieval; retain files as historical')
            p = current
        result['next_action'] = p.get('next_action', 'inspect_recovery')
        if result['next_action'] != 'resume_validation':
            result['status'] = 'restored_for_inspection'
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('command',choices=['register','preserve','restore','status','reserve','activate','cancel-reservation','reconcile-reservation','approve-stop','legacy-manifest','approve-legacy','recover-legacy'])
    p.add_argument('--api',default='http://127.0.0.1:8080')
    p.add_argument('--root',default='.')
    p.add_argument('--plan');p.add_argument('--files');p.add_argument('--run');p.add_argument('--stage');p.add_argument('--activity');p.add_argument('--event')
    p.add_argument('--database');p.add_argument('--archive-root');p.add_argument('--operator')
    a=p.parse_args(); request=HTTPStore(a.api).request
    if a.command in {'approve-stop','approve-legacy'}:
        if not all([a.database,a.archive_root,a.operator,a.run,a.stage,a.event]):p.error('Local approval requires --database --archive-root --operator --run --stage --event')
        from review_runs import ReviewRunStore
        from evaluation_archive import EvaluationArchive
        if a.command=='approve-stop':
            from review_reservations import approve_stop as approve
        else:
            from legacy_review_recovery import approve
        if not Path(a.database).is_file():raise ValueError('Existing deployed database required')
        result=approve(ReviewRunStore(a.database,archive=EvaluationArchive(a.archive_root)),a.run,a.stage,_json(Path(a.event).read_bytes()),a.operator)
    elif a.command in {'reserve','activate','cancel-reservation','reconcile-reservation','recover-legacy'}:
        if not a.run or not a.event:p.error('Lifecycle event requires --run and --event')
        event=_json(Path(a.event).read_bytes())
        action='recover_legacy_output' if a.command=='recover-legacy' else a.command.replace('-','_')
        if event.get('action')!=action or not event.get('event_id') or type(event.get('expected_revision')) is not int:
            raise ValueError('Exact action, stable event_id and original expected_revision required')
        result=request('/api/review-runs/'+token(a.run)+'/events',event)
    elif a.command=='status': result=request('/api/review-runs/'+token(a.run)+'/recovery')
    elif a.command=='restore': result=restore(a.run,a.stage,a.root,request,a.activity)
    else:
        plan=_json(Path(a.plan).read_bytes())
        if a.command=='legacy-manifest':result=legacy_manifest(plan,a.root,request)
        else:result=register(plan,a.root,request) if a.command=='register' else preserve(plan,a.root,_json(Path(a.files).read_bytes()),request)
    print(json.dumps(result,indent=2))


if __name__=='__main__': main()
