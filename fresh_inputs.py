"""Fresh analytical input allowlist. The administrative snapshot never travels to authors."""
import math
import re
import unicodedata

from agentic_review_provenance import canonical_hash
from fresh_review import VERSION, explanation, marker, record, require
from review_preparation import DISPATCH_ROLES
from review_recovery import receipt, same_binding
from review_runs import RunConflict

CLAIM = {'driver_id', 'variable_text', 'variable_type', 'driver_category'}
FINAL = CLAIM | {'confidence', 'importance', 'score_methodology'}
FORBIDDEN = re.compile(
    r'(?:sourcevariable|variableid|predecessor|prior(?:analysis|driver|variable|rating|target|review|forecast|price|scenario|'
    r'conclusion|chat|answer)|saved(?:case|analysis|variable|driver|rating|target|price|scenario|version)|'
    r'previous(?:variable|analysis|driver|target|price|rating)|historychat|chat(?:history|context)|attachment|'
    r'tool(?:output|result|call)|inherited|old(?:driver|chat|target|variable|answer)|reviewhistory|'
    r'price(?:target|objective)|targetprice|recommendation|^rating|^allocation|portfolio|archivedresearch|'
    r'parentthread|externalset|removedvariable|freshlineage|priorid|scenariohistory|^memory$|chatmemory|base64|expectedprice|savedscore|priorconfidence|oldrating|oldprice|priorimportance|savedtext|inheritedcontext)')
BANNED_TEXT = re.compile(
    r'\b(?:saved|prior|previous|old|archived|inherited)\s+(?:company\s+)?(?:rating|variable|driver|forecast|'
    r'target|analysis|chat|answer|price|scenario|research|valuation|recommendation)s?\b|'
    r'\b(?:strong buy|strong sell|speculative buy|predecessor id|source variable id|price target)\b')


def normalized(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def screen(value, snapshot, *, candidate_text=False):
    """Reject explicit history channels, including nested JSON and saved wording in extra fields.

    An independently discovered, sourced candidate can coincide with a saved claim.
    No similarity test, saved score or predecessor count participates in candidate selection.
    """
    prior = {normalized(row['variable_text']) for row in snapshot['variables']}
    prior.update(normalized(text) for text in snapshot.get('private_text', []) if text)

    claim_paths = {('variables',)}
    for prefix in ((), ('fresh_material',), ('economic_review', 'fresh_material')):
        claim_paths.update((prefix + ('key_variables',), prefix + ('key_variable_review_packet', 'key_variables')))

    def visit(item, path=(), allow_claim=False):
        if isinstance(item, dict):
            for name, child in item.items():
                key = re.sub('[^a-z0-9]', '', normalized(name))
                require(not FORBIDDEN.search(key), 'Forbidden historical or external context channel')
                claim = candidate_text and path in claim_paths and name == 'variable_text' and (
                    set(item) == CLAIM | {'source_ids'} or set(item) == FINAL or set(item) == FINAL | {'review'})
                visit(child, path + (name,), claim)
        elif isinstance(item, list):
            for child in item:
                visit(child, path)
        elif isinstance(item, str):
            text = normalized(item)
            require(not BANNED_TEXT.search(re.sub(r'[_-]', ' ', text))
                    and not re.search(r'(?:file://|data:.*;base64,|[a-z]:\\|\\\\[^\\])', text)
                    and not re.search(r'"(?:source_variable_ids?|rating|target_price|tool_output|attachment)"\s*:', text),
                    'Historical context is forbidden in isolated assignments')
            if not allow_claim:
                require(not any(t and (t == text or len(t) >= 12 and t in text) for t in prior),
                        'Saved wording outside the independently discovered claims')
    visit(value)


def isolation(run, role, agent_id, digest):
    """The host must attest these controls before supplying any analytical material."""
    return dict(fresh_id=run['fresh_id'], role=role, agent_id=agent_id, input_hash=digest,
                new_thread=True, inherited_context=False, memory=False, prior_files=False,
                attachments=False, private_tools=False, primary_sources_only=True)


def register(store, run, event, role, agent, pin, snapshot, *, digest=None):
    require(isinstance(agent, str) and agent and agent.strip() == agent
            and agent not in run['fresh_contexts'] and agent != run['fresh']['administrator_id']
            and not any(claim['thread'] == agent for claim in run.get('research_claims', {}).values())
            and not any(value.get('claimant_id') == agent for value in run.get('recovery_dispatches', {}).values())
            and agent != run.get('evidence_correction', {}).get('coordinator_id'),
            'Require a distinct isolated author with no inherited review context')
    pin = receipt(pin)
    obj = record(store.archive, run, pin)
    screen([pin['path'], agent, run['id'], *run['input_hashes']], snapshot)
    actual = canonical_hash(obj)
    require((digest is None or digest == actual)
            and same_binding(event.get('isolation'), isolation(run, role, agent, actual)),
            'Require the host isolation declaration for this exact input, role and new thread')
    run['fresh_contexts'][agent] = dict(input=pin, declaration=event['isolation'])
    check_input(run, dict(agent_id=agent, input_hash=actual), obj, snapshot)
    return obj


def check_input(run, state, obj, snapshot):
    from work_supervisor import SEARCH, VARIABLES, SCENARIOS
    entry = run['fresh_contexts'].get(state['agent_id'])
    require(entry and entry['declaration']['input_hash'] == canonical_hash(obj) == state['input_hash'],
            'Restore the exact isolated assignment')
    role = entry['declaration']['role']
    screen(obj, snapshot, candidate_text=role in (*VARIABLES, *SCENARIOS, 'lead', 'economic_challenger'))
    if role in SEARCH:
        require(obj.get('as_of') == run['fresh']['cutoff'][:10], 'Research cutoff changed')
    if role in VARIABLES:
        require(run.get('fresh_candidates', {}).get('input_hash') == state['input_hash'],
                'Use the full common run-local candidate packet')
    if role in SCENARIOS:
        keys = {'fresh_review', 'core_evidence_pack', 'base_case', 'key_variables'}
        if run.get('economic_contract'):
            keys.update({'economic_contract_adoption', 'asset_inventory'})
        require(set(obj) == keys and obj['fresh_review'] == marker(run), 'Fresh scenario contract required')


def candidates(run, obj, snapshot, manifest):
    screen(obj, snapshot, candidate_text=True)
    require(set(obj) == {'fresh_review', 'symbol', 'base_version_id', 'core_evidence_pack', 'base_case', 'variables'}
            and obj['fresh_review'] == marker(run) and obj['symbol'] == run['symbol']
            and type(obj['base_version_id']) is int and obj['base_version_id'] == run['base_version_id'],
            'Require a fresh candidate packet for this run')
    base = obj['base_case']
    pack = obj['core_evidence_pack']
    require(isinstance(base, dict) and isinstance(pack, dict)
            and pack.get('as_of') == base.get('as_of') == run['fresh']['cutoff'][:10]
            and all(explanation(base.get(k)) for k in ('business_model', 'business_summary', 'capital_requirements'))
            and all(isinstance(base.get(k), dict) and base[k] for k in ('growth_trajectory', 'cash_reconciliation')),
            'Rebuild the business description, operating and cash history and capital requirements')
    annual = base.get('annual_base')
    require(isinstance(annual, list) and len(annual) == 5 and all(
        isinstance(row, dict) and type(row.get('year')) is int and row['year'] == i
        and all(type(row.get(k)) in (int, float) and math.isfinite(row[k])
                for k in ('revenue', 'owner_cash', 'diluted_shares'))
        and row['diluted_shares'] > 0 and explanation(row.get('funding'))
        for i, row in enumerate(annual, 1)), 'Require a provisional funded annual Base for years one through five')
    rows = obj['variables']
    require(isinstance(rows, list) and len(rows) >= 6, 'Discover at least six material candidates')
    ids, claims = set(), set()
    sources = {s['source_id'] for s in manifest if s['status'] == 'accessible'}
    for row in rows:
        require(isinstance(row, dict) and set(row) == CLAIM | {'source_ids'}
                and isinstance(row['driver_id'], str) and re.fullmatch(r'D[1-9][0-9]*', row['driver_id'])
                and row['driver_id'] not in ids and isinstance(row['variable_text'], str)
                and row['variable_text'].strip() and normalized(row['variable_text']) not in claims
                and row['variable_type'] in ('Bullish', 'Bearish')
                and row['driver_category'] in ('Core Driver', 'Potential Driver')
                and isinstance(row['source_ids'], list) and row['source_ids']
                and all(isinstance(s, str) and s in sources for s in row['source_ids']),
                'Require distinct unscored source-bound fresh driver IDs and claims')
        ids.add(row['driver_id'])
        claims.add(normalized(row['variable_text']))


def candidate_ids(blind):
    return {row['driver_id'] for row in blind['variables']}


def final_set(blind, rows):
    from key_variable_scoring_preview import FIVE_YEAR_OUTCOME_V2
    expected = {row['driver_id']: row for row in blind['variables']}
    require(isinstance(rows, list) and len(rows) >= 6, 'At least six fresh variables required')
    seen = set()
    for row in rows:
        require(isinstance(row, dict) and set(row) == FINAL and isinstance(row['driver_id'], str)
                and row['driver_id'] in expected and row['driver_id'] not in seen
                and all(row[k] == expected[row['driver_id']][k] for k in CLAIM)
                and row['score_methodology'] == FIVE_YEAR_OUTCOME_V2
                and row['variable_text'] == row['variable_text'].strip(),
                'Every frozen outcome needs prior independent candidate coverage without substitutions')
        seen.add(row['driver_id'])


def check_lead(store, run, event):
    from review_proposal import _blind_packet, _verify_variable_originals, original_document
    from work_supervisor import VARIABLES
    blind = _blind_packet(run, store.archive)
    _verify_variable_originals(run, store.archive, candidate_ids(blind))
    reviewers = [original_document(run, store.archive, run['stages'][s], 'output') for s in VARIABLES]
    require(same_binding(record(store.archive, run, receipt(event.get('role_input'))),
                         dict(blind, reviewers=reviewers)), 'Lead needs the complete fresh packet and all first passes')


def check_contract(archive, run, stage, state, contract):
    """No untyped side files. Input and trusted methodology/policy bytes are checked separately."""
    from work_supervisor import adopted_dependencies, check_author_contract
    from economic_review import METHOD_FILES
    deps = contract['dependencies']
    require(run.get('fresh_policy') in deps, 'Include the adopted fresh review policy')
    entry = run['fresh_contexts'].get(state['agent_id'])
    if not entry:
        require(stage not in DISPATCH_ROLES and state.get('kind') != 'agent', 'Unregistered analytical contract')
        return
    role = entry['declaration']['role']
    require(role == ('economic_challenger' if stage == 'scenario_validation' else stage)
            and state['input_hash'] == entry['declaration']['input_hash'] and entry['input'] in deps,
            'Use the registered isolated package')
    if role == 'lead':
        check_author_contract(archive, run, role, contract)
    trusted = [entry['input'], *adopted_dependencies(run), *entry.get('captures', []), *entry.get('startup', [])]
    for pin in deps:
        if pin in trusted or pin['path'] in METHOD_FILES or pin['path'] == DISPATCH_ROLES[role]:
            continue
        raise RunConflict('Unexpected attachment or tool output in isolated contract')


def frozen(blind, variables):
    return dict(fresh_review=blind['fresh_review'], key_variables=variables)


def reviewed_set(packet, blind):
    from key_variable_review_preflight import review_key_variable_packet
    require(isinstance(packet, dict) and set(packet) == {'symbol', 'base_version_id', 'methodology_version',
            'base_case', 'key_variables', 'fresh_review', 'work_review_run_id'}
            and all(same_binding(packet.get(k), blind[k]) for k in ('symbol', 'base_version_id', 'base_case', 'fresh_review'))
            and isinstance(packet.get('key_variables'), list), 'Fresh preflight requires the exact common Base')
    rows = packet['key_variables']
    require(all(isinstance(row, dict) and set(row) == FINAL | {'review'} for row in rows),
            'Fresh preflight accepts only reviewed run-local variables')
    final = [{k: row[k] for k in FINAL} for row in rows]
    final_set(blind, final)
    result = review_key_variable_packet(packet, fresh_marker=blind['fresh_review'])
    if result['support_preview']:
        result['support_preview'] = local_support(result['support_preview'], final)
    return final, dict(result, fresh_review=blind['fresh_review'], candidate_hash=canonical_hash(blind),
                       final_set_hash=canonical_hash(frozen(blind, final)), packet_hash=canonical_hash(packet))


def preflight(run, archive, packet):
    from review_proposal import _blind_packet, _verify_variable_originals, original_document
    from agentic_review_provenance import validate_lead_adjudication
    require(run.get('fresh_policy') and run['stages']['lead']['status'] == 'completed'
            and packet.get('work_review_run_id') == run['id'], 'Complete the isolated lead review before preflight')
    blind = _blind_packet(run, archive)
    require(blind.get('fresh_review') == marker(run)
            and run['fresh_candidates']['input_hash'] == canonical_hash(blind), 'Candidate binding changed')
    final, result = reviewed_set(packet, blind)
    expected = candidate_ids(blind)
    _verify_variable_originals(run, archive, expected)
    original = original_document(run, archive, run['stages']['lead'], 'output')
    require(isinstance(original, dict) and set(original) == {'key_variables', 'lead'}
            and same_binding(original['key_variables'], final), 'Require the complete isolated lead freeze')
    lead = original['lead']
    validate_lead_adjudication(lead, result['final_set_hash'], expected)
    require(type(lead['unresolved_issue_count']) is int and lead.get('input_hash') == run['stages']['lead']['input_hash']
            and lead.get('lead_id') == run['stages']['lead']['agent_id']
            and explanation(lead.get('omissions_and_overlap'))
            and all(d.get('disposition') == ('freeze' if d['driver_id'] in {v['driver_id'] for v in final}
                                            else 'exclude') for d in lead['decisions']),
            'Require complete lead dispositions and resolution of omissions and overlap')
    return result


def verify_freeze(run, archive, common):
    from review_proposal import _stage_documents, _blind_packet, verify_variable_evidence
    from economic_contract_compatibility import marker as adoption
    blind = _blind_packet(run, archive)
    verify_variable_evidence(run, archive, blind)
    required = {k: blind[k] for k in ('base_case', 'core_evidence_pack', 'fresh_review')}
    if run.get('economic_contract'):
        required.update(economic_contract_adoption=adoption(run), asset_inventory=blind['base_case'].get('asset_inventory'))
    require(isinstance(common, dict) and set(common) == set(required) | {'key_variables'}
            and all(same_binding(common[k], v) for k, v in required.items()), 'Scenario evidence or Base changed')
    records = list(_stage_documents(run, archive, 'variables_preflight'))
    require(len(records) == 1 and set(records[0]) == {'request', 'response'}
            and isinstance(records[0]['request'], dict), 'Archive one complete fresh variable preflight')
    packet = records[0]['request']
    result = preflight(run, archive, packet)
    require(result['status'] == 'ready_for_analyst_review'
            and same_binding(records[0]['response'], dict(result, ok=True, symbol=run['symbol'],
                                                         base_version_id=run['base_version_id']))
            and canonical_hash(frozen(blind, common['key_variables'])) == result['final_set_hash'],
            'Require the exact successful fresh preflight and frozen scenario set')
    return packet


def local_support(calculated, variables):
    """Keep all computed scores and totals, identifying each by its run-local key."""
    projected = []
    for result, row in zip(calculated['variables'], variables, strict=True):
        values = {k: v for k, v in result.items() if k not in ('source_variable_id', 'source_variable_ids')}
        projected.append(dict(values, driver_id=row['driver_id']))
    return dict(calculated, variables=projected)


def supporting_inputs(store, run, event, refs, capture_map, dispatch):
    """Admit only pinned verifier text and the mechanical, reproducible dispatch receipt."""
    from work_review_preflight import check_startup, capabilities
    from fresh_review import current
    from review_preparation import _InputFiles, dispatch_receipt
    from pathlib import Path
    entry = run['fresh_contexts'][event['agent_id']]
    snapshot = current(store, run)
    require(isinstance(event.get('outputs'), list), 'Declare complete isolated output destinations')
    screen([pin['path'] for pin in refs] + [o.get('path') for o in event['outputs'] if isinstance(o, dict)],
           snapshot)
    captures = list((capture_map or {}).values())
    if 'primary_sources' in event:
        from review_recovery import pins
        from work_supervisor import SEARCH
        role = event['stage']
        inventory = (entry['input'] if role in SEARCH or role == 'evidence_verifier' else
                     run['stages']['evidence_verifier']['package']['input'])
        manifest = record(store.archive, run, inventory)['source_manifest']
        for pin in pins(event['primary_sources']):
            source = record(store.archive, run, pin)
            require(pin in refs and set(source) == {'source_id', 'document_id', 'url', 'text'}
                    and explanation(source['text']) and any(s['status'] == 'accessible' and s['primary'] is True
                    and all(s[k] == source[k] for k in ('source_id', 'document_id', 'url')) for s in manifest),
                    'Allow only identified primary-source text in the current inventory')
            captures.append(pin)
    for pin in captures:
        screen(record(store.archive, run, pin), snapshot)
    entry['captures'] = captures
    if not dispatch:
        return
    report = record(store.archive, run, dispatch)
    plan = report.get('plan')
    require(isinstance(plan, dict) and set(plan) == {'version', 'run_id', 'role', 'requirements', 'capabilities',
            'methodology', 'input', 'contracts', 'outputs'} and plan['role'] == event['stage']
            and plan['version'] == 'review_dispatch_v1' and plan['run_id'] == run['id']
            and plan['input'] == entry['input'] and isinstance(plan['contracts'], list)
            and run['fresh_policy'] in plan['contracts'] and isinstance(plan['methodology'], list)
            and isinstance(plan['outputs'], list)
            and all(isinstance(item, dict) and set(item) == {'path','format'} and item['format'] in ('text','json')
                    for item in plan['outputs'])
            and [o['path'] for o in plan['outputs']] == [o['path'] for o in event['outputs']],
            'Dispatch receipt must identify the exact fresh input, policy, role and original destinations')
    startup_pins = [receipt(plan['requirements']), receipt(plan['capabilities'])]
    requirements, deployed = [record(store.archive, run, p) for p in startup_pins]
    require(set(requirements) == {'capabilities_version', 'economic_review_version', 'policy_version',
            'candidate_preflight_version', 'methodology_hashes', 'required_features'}
            and VERSION in requirements.get('required_features', []) and same_binding(deployed, capabilities()),
            'Supply only neutral current capabilities and explicit startup requirements')
    startup = check_startup(deployed, requirements)
    files = _InputFiles(Path('.'))
    for pin in startup_pins + plan['methodology'] + plan['contracts'] + [plan['input']]:
        require(pin in refs, 'Dispatch metadata cannot introduce unpinned files')
        files.items[pin['path']] = (pin, None)
    expected = dispatch_receipt(files.report(), plan, startup, startup['methodology_hashes'],
                                entry['declaration']['input_hash'])
    require(same_binding(expected, report), 'Dispatch report differs from the checked startup or adds instructions')
    entry['startup'] = startup_pins + [dispatch]
