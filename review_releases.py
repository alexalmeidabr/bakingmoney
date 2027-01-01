"""Exact Work document sets. No archive repair, dispatch or approval authority."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path

from economic_review import METHOD_FILES
from review_runs import RunConflict
from review_recovery import same_binding

CURRENT = 194
# Keep earlier advertised reader identities when adding a successor.
READER_CATALOGS = {194: 'fd564d6d54f852584439ec13276a92cd1b4ff171281404b367c355bd1eb146c8'}
CATALOG_SHA256 = READER_CATALOGS[CURRENT]
SUPPORT = ('work-review-preflight.md', 'agentic-review-provenance.md', 'economic-review.md')
# Discovery key, policy path and version. The last two routes use sha256 and bytes.
POLICIES = {
    'continuation': ('review-continuation.md', 'review_continuation_v1'),
    'evidence_correction': ('evidence-correction.md', 'review_evidence_correction_v1'),
    'economic_contract_coverage': ('economic-review-v2.md', 'economic_contract_coverage_v1'),
    'verifier_dispatch': ('verifier-dispatch.md', 'review_verifier_dispatch_v1'),
    'targeted_review': ('targeted-review.md', 'targeted_review_v1'),
    'fresh_review': ('fresh-review.md', 'fresh_review_v1'),
}


# Journal event -> run field, discovery key
ADOPTIONS = {
    'adopt_recovery_policy': ('continuation', 'continuation'),
    'adopt_evidence_correction': ('evidence_correction', 'evidence_correction'),
    'adopt_verifier_dispatch': ('verifier_dispatch', 'verifier_dispatch'),
    'adopt_economic_contract': ('economic_contract', 'economic_contract_coverage'),
    'adopt_targeted_review': ('targeted_policy', 'targeted_review'),
    'adopt_fresh_review': ('fresh_policy', 'fresh_review'),
}


@lru_cache(maxsize=1)
def _catalog():
    # Text mode applies only to the JSON index. Never decode a document to hash it.
    raw = Path(__file__).with_name('review_release_catalog.json').read_text('utf-8').encode()
    if hashlib.sha256(raw).hexdigest() != CATALOG_SHA256:
        raise RunConflict('Unrecognized Work release catalog')
    return json.loads(raw)


def length(digest):
    return _catalog()['lengths'][digest]


def matching_releases(pins, *, first=124, last=CURRENT):
    """Match as a set. No selection by date or inference of a unique commit."""
    matches = []
    for row in _catalog()['releases']:
        if not first <= row['pr'] <= last:
            continue
        for variant in ('git', 'windows'):
            files = {**row['git'], **row[variant]}
            if all(files.get(k) == v for k, v in pins.items()):
                matches.append((row['pr'], variant, files))
    if not matches:
        raise RunConflict('Require one supported, unmixed Work document release')
    return matches


def methods(run):
    pins = run['input_hashes']
    if not METHOD_FILES <= pins.keys():
        raise RunConflict('Require all ten original methodology pins')
    return {k: pins[k] for k in METHOD_FILES}


def supporting_pins(run):
    """Missing legacy map can be derived only when every compatible map agrees."""
    matches = matching_releases(methods(run), first=152)
    maps = {tuple(files[name] for name in SUPPORT) for _, variant, files in matches if variant == 'git'}
    if len(maps) != 1:
        raise RunConflict('Ambiguous historical supporting contracts')
    expected = dict(zip(SUPPORT, maps.pop()))
    if run.get('supporting_hashes', expected) != expected:
        raise RunConflict('Supporting contracts differ from the original methodology set')
    return expected


def check_contract(name, raw, deployed):
    if name in SUPPORT:
        from work_supervisor import supporting_digest
        expected = supporting_pins({'input_hashes': deployed['methodology_hashes']})
        if supporting_digest(raw) != expected[name]:
            raise RunConflict('Require the complete supporting contract for the original release')
    for key, (path, _) in POLICIES.items():
        if name == path:
            meta = deployed.get(key, {})
            if hashlib.sha256(raw).hexdigest() != meta.get('policy_sha256', meta.get('sha256')):
                raise RunConflict('Policy contract differs from its discovery receipt')


def reader_metadata(root):
    """Report the active reader and the installed role contracts without reading a journal."""
    from work_supervisor import supporting_digest
    try:
        _catalog()  # A constant alone cannot establish that the installed reader loaded its catalog.
        roles = {name: supporting_digest((root / 'docs' / name).read_bytes()) for name in SUPPORT}
    except OSError as exc:
        raise RunConflict('Deployed release catalog or supporting contract unavailable') from exc
    return dict(reader=CURRENT, catalog_sha256=CATALOG_SHA256, supporting_hashes=roles)


def check_discovery(deployed, *, current):
    """Validate a recorded set independently from the local installation."""
    if not isinstance(deployed, dict) or not isinstance(deployed.get('methodology_hashes'), dict):
        raise RunConflict('Require a complete Work capability observation')
    pins = dict(deployed['methodology_hashes'])
    if pins.keys() != METHOD_FILES:
        raise RunConflict('Require exactly ten methodology hashes')
    supervisor = deployed.get('work_supervisor')
    if (current or 'work_supervisor' in deployed) and (
            not isinstance(supervisor, dict) or supervisor.get('version') != 'work_supervisor_v1'
            or supervisor.get('automatic_dispatch') is not False
            or supervisor.get('automatic_publication') is not False):
        raise RunConflict('Unsupported Work supervisor')
    if not isinstance(deployed.get('features', []), list) or not all(
            isinstance(f, str) for f in deployed.get('features', [])):
        raise RunConflict('Invalid Work feature declaration')
    if current:
        from economic_review import SUPPORTED_VERSIONS
        # Use the same feature declaration as the dispatch helper.
        from review_preparation import FEATURES
        required = set(FEATURES) | {version for _, version in POLICIES.values()}
        if (deployed.get('supported_economic_review_versions') != list(SUPPORTED_VERSIONS)
                or not required <= set(deployed.get('features', []))):
            raise RunConflict('Reconcile deployed Work features and economic contracts')
    for key, (name, version) in POLICIES.items():
        if not current and key not in deployed and version not in deployed.get('features', []):
            continue
        meta = deployed.get(key)
        if not isinstance(meta, dict) or meta.get('version') != version:
            raise RunConflict('Missing or unsupported Work policy bytes: ' + key)
        if key in ('fresh_review', 'targeted_review'):
            digest = meta.get('sha256')
            # Validate the immutable v1 route declaration without opening today's files.
            expected = dict(version=version, path=name, sha256=digest)
            if key == 'fresh_review':
                expected['contracts'] = ['isolation', 'candidates', 'preflight', 'provenance',
                                         'scenarios', 'economic_context', 'seal', 'lineage', 'approval']
            if (not isinstance(digest, str) or digest not in _catalog()['lengths']
                    or not same_binding(meta, dict(expected, bytes=length(digest)))):
                raise RunConflict('Inconsistent Work policy bytes or contracts')
        else:
            digest = meta.get('policy_sha256')
            if meta.get('policy_document') != 'docs/' + name:
                raise RunConflict('Inconsistent Work policy path')
        if not isinstance(digest, str):
            raise RunConflict('Missing Work policy digest')
        pins[name] = digest
    matches = matching_releases(pins, first=CURRENT if current else 124)
    # Earlier receipts lacked reader metadata. They remain valid only for
    # their own historical documents. Check a declared reader even on replay.
    allowed = {pr for pr, _, _ in matches}
    if not current and 'work_release' not in deployed and min(allowed) < min(READER_CATALOGS):
        return
    roles = supporting_pins({'input_hashes': pins})
    if not any(same_binding(deployed.get('work_release'),
                            dict(reader=pr, catalog_sha256=READER_CATALOGS[pr], supporting_hashes=roles))
               for pr in allowed & READER_CATALOGS.keys()):
        raise RunConflict('Reconcile the running Work reader and all three supporting contracts')


def check_current(deployed):
    from work_review_preflight import capabilities
    local = capabilities()
    check_discovery(local, current=True)
    check_discovery(deployed, current=True)
    for key in ('capabilities_version', 'economic_review_version', 'policy_version', 'candidate_preflight_version',
                'work_supervisor', 'supported_economic_review_versions', *POLICIES):
        if not same_binding(deployed.get(key), local[key]):
            raise RunConflict('Reconcile current Work deployment metadata: ' + key)


def check_policy_pair(run):
    """Do not strand a journal by committing an incompatible second adoption."""
    # The previous Windows pair is valid only for its own methodology set.
    # Check the combined identity before the first immutable adoption as well.
    full = run.get('supervisor_version') or METHOD_FILES <= run['input_hashes'].keys()
    pins = methods(run) if full else {}
    for key, name in (('continuation', 'review-continuation.md'), ('economic_contract', 'economic-review-v2.md')):
        if key in run:
            pins[name] = run[key]['document']['sha256']
    matching_releases(pins, first=152 if run.get('supervisor_version') else 124)


def check_admission(run):
    """Check new canonical declarations only, after the exact replay path."""
    from work_review_preflight import capabilities
    if not run.get('supervisor_version') and not METHOD_FILES.intersection(run['input_hashes']):
        return  # Keep pre-methodology, opaque administrative journals separate.
    deployed = capabilities()
    check_discovery(deployed, current=True)
    if methods(run) != deployed['methodology_hashes']:
        raise RunConflict('Admission requires all ten deployed methodology pins')
    if run.get('supervisor_version'):
        supporting_pins(run)


def prior_release(run):
    return not any(pr == CURRENT for pr, _, _ in matching_releases(methods(run), first=152))


def continuation_startup(plan, recorded, requirements, run, archive, live):
    """Existing supervised transfers still require live checks and all new dispatch gates."""
    if plan['role'] not in run['supervision']['ready']:
        raise RunConflict('Require an eligible existing supervised assignment')
    return check_prior_transfer(plan, recorded, requirements, run, archive, live)


# Complete neutral discovery objects emitted by #189 through #193 (LF and Windows).
# Use the same typed JSON comparison as same_binding. Never accept extra fields
# or substitute a new capability document in an isolated historical assignment.
PRIOR_FRESH_DISCOVERY = frozenset({
    '8c967d2c02ddbf168406f2c4d73464632c56495a7e1d6bfcb1b547774116ca8f',
    'c385f2c016a8a5d0ce2d8bc3fffeee6d14e63df6c79da53701f05cd7c2815249',
})


def check_fresh_plan(run, plan, requirements):
    from fresh_review import VERSION
    fields = {'capabilities_version', 'economic_review_version', 'policy_version',
              'candidate_preflight_version', 'methodology_hashes', 'required_features'}
    if (not isinstance(requirements, dict) or set(requirements) != fields
            or not isinstance(requirements['required_features'], list)
            or VERSION not in requirements['required_features']
            or not isinstance(plan.get('contracts'), list) or not run.get('fresh_policy')
            or run['fresh_policy'] not in plan['contracts']):
        raise RunConflict('Require exact fresh startup fields and the adopted policy')


def check_prior_transfer(plan, recorded, requirements, run, archive, live):
    """The helper checks the queue. The server independently checks eligibility under lock."""
    from work_review_preflight import _recorded_startup
    from review_recovery import check_archive_identity
    from work_supervisor import VERSION
    if (run.get('supervisor_version') != VERSION or not prior_release(run)
            or plan['run_id'] != run['id']):
        raise RunConflict('Require an eligible existing supervised assignment')
    check_archive_identity(run, archive)
    if run.get('fresh'):
        check_fresh_plan(run, plan, requirements)
        raw = json.dumps(recorded, sort_keys=True, allow_nan=False).encode()
        if hashlib.sha256(raw).hexdigest() not in PRIOR_FRESH_DISCOVERY:
            raise RunConflict('Require the complete original neutral fresh capability receipt')
    result = _recorded_startup(recorded, requirements)
    pins = methods(run)
    if result['methodology_hashes'] != pins or not recorded.get('work_supervisor'):
        raise RunConflict('Dispatch requires the original supervised release and journal pins')
    for name, digest in pins.items():
        pin = archive['files'].get(name, {})
        if pin.get('sha256') != digest or pin.get('bytes') != length(digest) or pin.get('path') != name:
            raise RunConflict('Restore the original archived methodology before transfer')
    # The transfer independently reads back these originals before any upload.
    check_current(live)
    required = set(requirements.get('required_features', []))
    required.update(check_transfer_adoptions(run, recorded, result))
    if not required <= set(live['features']):
        raise RunConflict('Missing current features for the original assignment')
    return result


def check_transfer_adoptions(run, recorded, startup):
    """Check an upcoming transfer against its journal. Never reinterpret an old handoff."""
    from economic_review import ASSET_VERSION, VERSION
    expected = ASSET_VERSION if 'economic_contract' in run else VERSION
    if startup.get('economic_review_version') != expected:
        raise RunConflict('Select the economic version matching the recorded adoption before transfer')
    required = set()
    for state, key in ADOPTIONS.values():
        if state not in run:
            continue
        name, feature = POLICIES[key]
        policy = recorded.get(key, {})
        digest = policy.get('policy_sha256', policy.get('sha256'))
        adopted = run[state]
        if state not in ('targeted_policy', 'fresh_policy') and isinstance(adopted, dict):
            adopted = adopted.get('document')
        if (feature not in recorded.get('features', []) or not isinstance(adopted, dict)
                or not digest or adopted.get('sha256') != digest or type(adopted.get('bytes')) is not int
                or adopted['bytes'] != length(digest)):
            raise RunConflict('Original deployment receipt differs from the adopted policy: ' + name)
        required.add(feature)
    return required
