"""Read-only deployment discovery and explicit Work-review compatibility checks."""
import hashlib
from pathlib import Path
import re

from economic_review import VERSION, POLICY, METHOD_FILES
from agentic_review_provenance import canonical_hash

CAPABILITIES_VERSION = 'work_review_capabilities_v1'
CANDIDATE_VERSION = 'evidence_candidate_v1'


def capabilities(root=None):
    root = Path(root) if root is not None else Path(__file__).resolve().parent
    hashes = {}
    for name in sorted(METHOD_FILES):
        directory = root / 'docs' if name in ('agent-scenario-api.md', 'BakingMoney_MCP_Documentation.md') else root / 'docs' / 'methodology'
        try:
            hashes[name] = hashlib.sha256((directory / name).read_bytes()).hexdigest()
        except OSError as exc:
            raise ValueError('Deployed methodology file unavailable: ' + name) from exc
    return dict(capabilities_version=CAPABILITIES_VERSION, economic_review_version=VERSION,
        policy_version=POLICY, candidate_preflight_version=CANDIDATE_VERSION,
        economic_review_required_for='new_full_v2_work_submissions',
        methodology_hashes=hashes,
        endpoints=dict(candidate_preflight='/api/analysis/{symbol}/core-evidence/candidate-preflight',
                       evidence_preflight='/api/analysis/{symbol}/core-evidence/preflight',
                       economic_context='/api/analysis/{symbol}/economic-review/context',
                       submission='/api/analysis/{symbol}/agent-scenarios'),
        scope='Deployment compatibility only; no evidence verification or save authorization.')


def check_startup(deployed, requirements):
    """Compare independently declared requirements; never infer them from the reply."""
    if not isinstance(deployed, dict) or not isinstance(requirements, dict):
        raise ValueError('Capabilities and declared startup requirements must be objects')
    versions = ('capabilities_version', 'economic_review_version', 'policy_version', 'candidate_preflight_version')
    supported = (CAPABILITIES_VERSION, VERSION, POLICY, CANDIDATE_VERSION)
    for field, local in zip(versions, supported):
        if requirements.get(field) != local or deployed.get(field) != local:
            raise ValueError('Work review contract mismatch: ' + field)
    pins = requirements.get('methodology_hashes')
    if not isinstance(pins, dict) or set(pins) != METHOD_FILES or any(
            not isinstance(v, str) or re.fullmatch('[a-f0-9]{64}', v) is None for v in pins.values()):
        raise ValueError('Declare hashes for all ten adopted methodology files')
    actual = deployed.get('methodology_hashes')
    if not isinstance(actual, dict) or any(actual.get(name) != digest for name, digest in pins.items()):
        raise ValueError('Adopted methodology hashes differ from the deployed documents; reconcile before dispatch')
    return dict(status='compatible', **{field: deployed[field] for field in versions},
                methodology_hashes=dict(pins), capabilities_hash=canonical_hash(deployed),
                scope='Startup compatibility only; no analytical stage completed.')
