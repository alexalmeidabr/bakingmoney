"""Read-only deployment discovery and explicit Work-review compatibility checks."""
import hashlib
from pathlib import Path
import re

from economic_review import VERSION, ASSET_VERSION, SUPPORTED_VERSIONS, POLICY, METHOD_FILES
from agentic_review_provenance import canonical_hash

CAPABILITIES_VERSION = 'work_review_capabilities_v1'
CANDIDATE_VERSION = 'evidence_candidate_v1'
FEATURES = ('challenge_reviews_v1', 'company_review_history_v1', 'review_preparation_v1', 'review_measurements_v1', 'review_recovery_v1', 'review_reservations_v1', 'review_continuation_v1', 'review_evidence_correction_v1')


def _capabilities(root):
    import fresh_review, targeted_review
    from review_releases import reader_metadata
    from economic_contract_compatibility import metadata
    root = Path(root) if root is not None else Path(__file__).resolve().parent
    hashes = {}
    for name in sorted(METHOD_FILES):
        directory = root / 'docs' if name in ('agent-scenario-api.md', 'BakingMoney_MCP_Documentation.md') else root / 'docs' / 'methodology'
        try:
            hashes[name] = hashlib.sha256((directory / name).read_bytes()).hexdigest()
        except OSError as exc:
            raise ValueError('Deployed methodology file unavailable: ' + name) from exc
    return dict(capabilities_version=CAPABILITIES_VERSION, economic_review_version=VERSION,
        supported_economic_review_versions=list(SUPPORTED_VERSIONS), economic_contract_coverage=metadata(root=root),
        work_supervisor=dict(version='work_supervisor_v1', opt_in='supervised', host='external_work',
                             automatic_dispatch=False, automatic_publication=False, read_only_replacement=True),
        work_release=reader_metadata(root), legacy_output_recovery_version='review_legacy_output_v1',
        review_replacement_version='review_replacement_v1',
        validation_reconciliation_version='review_validation_reconciliation_v1',
        targeted_review=targeted_review.metadata(root=root), fresh_review=fresh_review.metadata(root=root),
        infrastructure_recovery=dict(version='review_infrastructure_recovery_v1',
            scheduler='external_local_supervisor', initial_delay_seconds=300,
            retry_intervals_seconds=[300,600,1200,2400,3600], max_checks=5,
            host_adapter_available=False, automatic_continuation=False,
            policy_document='docs/infrastructure-recovery.md'),
        policy_version=POLICY, candidate_preflight_version=CANDIDATE_VERSION,
        economic_review_required_for='new_full_v2_work_submissions',
        methodology_hashes=hashes, features=[*FEATURES, 'economic_contract_coverage_v1', 'review_verifier_dispatch_v1',
                                              targeted_review.VERSION, fresh_review.VERSION],
        endpoints=dict(candidate_preflight='/api/analysis/{symbol}/core-evidence/candidate-preflight',
                       evidence_preflight='/api/analysis/{symbol}/core-evidence/preflight',
                       economic_context='/api/analysis/{symbol}/economic-review/context',
                       submission='/api/analysis/{symbol}/agent-scenarios'),
        archive_transfer=dict(version='evaluation_transfer_v1', max_entries=32,
                              max_chunk_bytes=1048576, max_batch_bytes=1048576,
                              max_envelope_bytes=1500000,
                              upload='/api/evaluations/{symbol}/{run_id}/files-batch',
                              readback='/api/evaluations/{symbol}/{run_id}/read-batch'),
        continuation=dict(version='review_continuation_v1', opt_in=True, max_amendments=2,
                          max_author_executions=44, policy_document='docs/review-continuation.md',
                          policy_sha256=hashlib.sha256((root / 'docs' / 'review-continuation.md').read_bytes()).hexdigest()),
        evidence_correction=dict(version='review_evidence_correction_v1', opt_in=True, max_corrections=2,
            additional_author_executions=0, policy_document='docs/evidence-correction.md',
            policy_sha256=hashlib.sha256((root / 'docs' / 'evidence-correction.md').read_bytes()).hexdigest(),
            host_integration='explicit_trusted_adapter_required'),
        verifier_dispatch=dict(version='review_verifier_dispatch_v1', opt_in=True,
            policy_document='docs/verifier-dispatch.md',
            policy_sha256=hashlib.sha256((root / 'docs/verifier-dispatch.md').read_bytes()).hexdigest()),
        compact_status=dict(version='review_status_v1', get_query='summary=1',
                            event_query='compact_receipt=1', opt_in=True),
        scope='Deployment compatibility only; no evidence verification or save authorization.')


def check_startup(deployed, requirements):
    """Require the current release for every new startup."""
    from review_releases import check_current
    result = _recorded_startup(deployed, requirements)
    check_current(deployed)
    return result


def _recorded_startup(deployed, requirements):
    """Reconstruct a receipt only. Never use historical compatibility for new work."""
    from review_releases import check_discovery
    if not isinstance(deployed, dict) or not isinstance(requirements, dict):
        raise ValueError('Capabilities and declared startup requirements must be objects')
    versions = ('capabilities_version', 'economic_review_version', 'policy_version', 'candidate_preflight_version')
    supported = (CAPABILITIES_VERSION, VERSION, POLICY, CANDIDATE_VERSION)
    for field, local in zip(versions, supported):
        if field == 'economic_review_version' and requirements.get(field) == ASSET_VERSION:
            if (deployed.get(field) != VERSION
                    or not isinstance(deployed.get('supported_economic_review_versions'), list)
                    or ASSET_VERSION not in deployed['supported_economic_review_versions']
                    or not isinstance(requirements.get('required_features'), list)
                    or 'economic_contract_coverage_v1' not in requirements['required_features']):
                raise ValueError('Explicit supported v2 economic-contract feature required')
            continue
        if requirements.get(field) != local or deployed.get(field) != local:
            raise ValueError('Work review contract mismatch: ' + field)
    pins = requirements.get('methodology_hashes')
    if not isinstance(pins, dict) or set(pins) != METHOD_FILES or any(
            not isinstance(v, str) or re.fullmatch('[a-f0-9]{64}', v) is None for v in pins.values()):
        raise ValueError('Declare hashes for all ten adopted methodology files')
    actual = deployed.get('methodology_hashes')
    if not isinstance(actual, dict) or any(actual.get(name) != digest for name, digest in pins.items()):
        raise ValueError('Adopted methodology hashes differ from the deployed documents; reconcile before dispatch')
    required_features = requirements.get('required_features', [])
    available = deployed.get('features', [])
    if (not isinstance(required_features,list) or not all(isinstance(x,str) for x in required_features)
            or not isinstance(available,list) or not all(isinstance(x,str) for x in available)
            or not set(required_features) <= set(FEATURES) | {'economic_contract_coverage_v1', 'review_verifier_dispatch_v1',
                                                             'targeted_review_v1', 'fresh_review_v1'}
            or not set(required_features) <= set(available)):
        raise ValueError('Required Work review features are not deployed')
    if 'fresh_review_v1' in required_features and (
            not set(FEATURES) <= set(available) or not isinstance(deployed.get('work_supervisor'), dict)
            or deployed['work_supervisor'].get('version') != 'work_supervisor_v1'):
        raise ValueError('Require matching isolated fresh review contracts, supervisor and policy bytes')
    check_discovery(deployed, current=False)
    return dict(status='compatible', **{field: requirements[field] for field in versions},
                methodology_hashes=dict(pins), capabilities_hash=canonical_hash(deployed),
                scope='Startup compatibility only; no analytical stage completed.')


def capabilities(root=None):
    """Read every document from one checkout. Missing inputs hold startup (HTTP 503)."""
    try:
        return _capabilities(root)
    except OSError as exc:
        raise ValueError('Work release document unavailable. Check the installed policies and catalog.') from exc
