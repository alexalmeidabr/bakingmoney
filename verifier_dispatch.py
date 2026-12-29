"""Opt-in source captures for supervised verification. Never rewrites original assignments."""
from pathlib import Path
import hashlib

from agentic_review_provenance import canonical_hash
from evidence_provenance import pack_claims
from review_preparation import _json
from review_recovery import binding, check_file, pins, read_bundle, same_binding
from review_workflow import receipt

VERSION = 'review_verifier_dispatch_v1'
STAGE = 'evidence_verifier'


def adopt(store, run, event, now):
    from review_runs import RunConflict
    from work_supervisor import global_hold, require_current
    from review_proposal import verify_archive_originals
    if not run.get('supervisor_version') or global_hold(run) or run.get('verifier_dispatch'):
        raise RunConflict('Require an eligible supervised journal without prior dispatch adoption')
    require_current(store, run)
    verify_archive_originals(run, store.archive, store=store)
    document = receipt(event.get('document'))
    reason = event.get('reason')
    if (event.get('policy_version') != VERSION or not isinstance(reason, str) or not reason.strip()
            or check_file(store.archive, run, document) !=
            (Path(__file__).parent / 'docs' / 'verifier-dispatch.md').read_bytes()):
        raise ValueError('Require exact verifier dispatch policy and reason')
    state = run['stages'][STAGE]
    record = dict(version=VERSION, document=document, reason=reason, adopted_at=now)
    if state['status'] != 'pending':
        manifest = state.get('checkpoint', {}).get('manifest')
        if (run['save_required'] is not False or state['status'] != 'blocked' or not manifest
                or state.get('output_bundle', {}).get('manifest') != manifest
                or run['evidence_correction']['cycles']):
            raise RunConflict('Compatibility requires a blocked, sealed read-only original before intake')
        read_bundle(store.archive, run, STAGE, manifest)
        record.update(original_binding=binding(run, STAGE), original_bundle=manifest)
    run['verifier_dispatch'] = record


def candidate_hashes(candidate):
    """Exclude the candidate and its separable administrative inputs, even reserialized."""
    excluded = {canonical_hash(candidate)}
    for value in candidate.values():
        if isinstance(value, (dict, list)):
            excluded.add(canonical_hash(value))
    return excluded


def administrative_record(raw):
    """Recognize even subsets and other revisions of review inventories and claim ledgers."""
    try:
        data = _json(raw)
    except ValueError:
        return False
    rows = data if isinstance(data, list) else [data]
    return any(isinstance(row, dict) and (
        {'path', 'text', 'anchors'} <= row.keys()
        or {'source_id', 'document_id', 'url', 'checked_on'} <= row.keys()
        or {'source_id', 'locator'} <= row.keys()
        or {'symbol', 'as_of', 'source_manifest'} <= row.keys()
        or {'checks', 'findings'} <= row.keys()
        or {'draft_pack', 'draft_claims'} <= row.keys()
        or {'coverage', 'findings'} <= row.keys()) for row in rows)


def has_original_source(store, run, candidate):
    """Legacy assignments need at least one usable dependency before committing a cycle."""
    from work_supervisor import check_source_bytes, prior_evidence_inputs
    excluded = prior_evidence_inputs(store.archive, run) | candidate_hashes(candidate)
    state = run['stages'][STAGE]
    dispatch = state.get('package', {}).get('dispatch')
    if dispatch:
        excluded.add(dispatch['sha256'])
    for pin in state['output_contract']['dependencies']:
        raw = check_file(store.archive, run, pin)
        try:
            check_source_bytes(run, pin, raw, excluded)
        except ValueError:
            continue
        if not administrative_record(raw):
            return True
    return False


def require_verdict_binding(state, report, expected):
    # The package records dispatch-time adoption. A later policy adoption cannot
    # retroactively change the sealed historical verifier's output contract.
    from review_runs import RunConflict
    if 'source_captures' in state.get('package', {}) and not same_binding(report.get('binding'), expected):
        raise RunConflict('New verifier verdict requires the exact assignment binding')


def captures(run, candidate, files, read_pin, excluded, *, path=None):
    """Match immutable document identities. Only the independent verifier can confirm content."""
    from work_supervisor import check_source_bytes
    manifest = {s['source_id']: s for s in candidate['source_manifest']}
    expected = {a['source_id'] for row in candidate['claims'] if path is None or row['path'] == path
                for a in row['anchors']}
    excluded = excluded | candidate_hashes(candidate)
    result = {}
    for pin in pins(files):
        raw = read_pin(pin)
        check_source_bytes(run, pin, raw, excluded)
        doc = _json(raw)
        if (not pin['path'].lower().endswith('.json') or not isinstance(doc, dict)
                or set(doc) != {'source_id', 'document_id', 'url', 'text'}
                or not isinstance(doc['source_id'], str) or not isinstance(doc['text'], str)):
            raise ValueError('Expected an archived source capture with document identity and text')
        key = doc['source_id']
        source = manifest.get(key)
        if (key not in expected or key in result or not source or source['status'] != 'accessible'
                or (path is not None and source['primary'] is not True)
                or doc['url'] != source['url'] or doc['document_id'] != source['document_id']):
            raise ValueError('Source capture must match an accessible original claim anchor')
        body = doc['text'].encode()
        check_source_bytes(run, dict(path='extract.txt', sha256=hashlib.sha256(body).hexdigest(),
                                     bytes=len(body)), body, excluded)
        if administrative_record(body):
            raise ValueError('Inventory, review answers and claim records cannot serve as source evidence')
        if doc['text'].strip() in (doc['url'], doc['source_id'], doc['document_id']):
            raise ValueError('Source metadata alone cannot establish source evidence')
        result[key] = pin
    if path is None and set(result) != expected:
        raise ValueError('Supply source captures covering every cited source before dispatch')
    return result


def prepare(store, run, candidate, files, dependencies):
    from work_supervisor import prior_evidence_inputs
    checked = captures(run, candidate, files, lambda p: check_file(store.archive, run, p),
                       prior_evidence_inputs(store.archive, run))
    if any(p not in dependencies for p in checked.values()):
        raise ValueError('Include every source capture in the verifier dependencies')
    return checked


def supplement(store, run, event, candidate, checks, findings):
    """Link one classified objection without granting a lead any power to dismiss it."""
    from work_supervisor import prior_evidence_inputs
    adoption = run.get('verifier_dispatch', {})
    state = run['stages'][STAGE]
    key = event.get('linked_blocker_id')
    blocker = run.get('blockers', {}).get(key) if isinstance(key, str) else None
    if (not blocker or blocker['status'] != 'open' or blocker['category'] != 'analytical_validation'
            or blocker['stage'] != STAGE or blocker['lease_id'] != state['lease_id']
            or blocker['owner'] != event['coordinator_id'] or event['report'] not in blocker['evidence']
            or state['status'] != 'blocked' or run['save_required'] is not False
            or not same_binding(adoption.get('original_binding'), binding(run, STAGE))
            or adoption.get('original_bundle') != state['output_bundle']['manifest']
            or event['candidate'] != state['package']['input']):
        raise ValueError('Require the adopted read-only assignment and its exact open verifier blocker')
    for pin in blocker['evidence']:
        check_file(store.archive, run, pin)
    if (len(findings) != 1 or set(checks) != set(pack_claims(candidate['core_evidence_pack']))
            or any(not isinstance(row.get('detail'), str) or not row['detail'].strip()
                   or (path != event['path'] and row.get('status') != 'supported') for path, row in checks.items())):
        raise ValueError('Only one unresolved check and finding can use a supplemental capture')
    source = receipt(event['source_capture'])
    if source in state['output_contract']['dependencies']:
        raise ValueError('Use the original source dependency directly')
    captures(run, candidate, [source], lambda p: check_file(store.archive, run, p),
             prior_evidence_inputs(store.archive, run), path=event['path'])
    return dict(linked_blocker_id=key, source_capture=source)
