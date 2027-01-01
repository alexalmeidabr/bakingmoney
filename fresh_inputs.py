"""Fresh analytical input allowlist. The administrative snapshot never travels to authors."""
import math
import re
import unicodedata

from agentic_review_provenance import canonical_hash
from fresh_review import explanation, marker, record, require
from review_preparation import DISPATCH_ROLES, _json
from review_recovery import check_file, receipt, same_binding
from review_runs import RunConflict

CLAIM = {'driver_id', 'variable_text', 'variable_type', 'driver_category'}
FINAL = CLAIM | {'confidence', 'importance', 'score_methodology'}
FORBIDDEN = re.compile(
    r'(?:sourcevariable|variableid|predecessor|(?:prior|saved|previous|old|earlier|archived)(?:company)?'
    r'(?:analysis|driver|variable|rating|target|review|forecast|price|scenario|valuation|recommendation|'
    r'conclusion|chat|answer|case|version|score|confidence|importance|allocation|research|text)|'
    r'historychat|chat(?:history|context)|attachment|tool(?:output|result|call)|inherited|reviewhistory|'
    r'price(?:target|objective)|targetprice|recommendation|^rating|^allocation|portfolio|archivedresearch|'
    r'parentthread|externalset|removedvariable|freshlineage|priorid|scenariohistory|^memory$|chatmemory|base64|expectedprice)')
BANNED_TEXT = re.compile(
    r'\b(?:saved|prior|previous|old|archived|inherited)\s+(?:company\s+)?(?:rating|variable|driver|forecast|'
    r'target|analysis|chat|answer|price|scenario|research|valuation|recommendation)s?\b|'
    r'\b(?:strong buy|strong sell|speculative buy|predecessor id|source variable id|price target)\b')


def normalized(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def check_field(name):
    key = re.sub('[^a-z0-9]', '', normalized(name))
    require(not FORBIDDEN.search(key), 'Forbidden historical or external context channel')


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

    def visit(item, path=(), allow_claim=False, encoded=0):
        if isinstance(item, dict):
            for name, child in item.items():
                check_field(name)
                claim = candidate_text and path in claim_paths and name == 'variable_text' and (
                    set(item) == CLAIM | {'source_ids'} or set(item) == FINAL or set(item) == FINAL | {'review'})
                visit(child, path + (name,), claim, encoded)
        elif isinstance(item, list):
            for child in item:
                visit(child, path, encoded=encoded)
        elif isinstance(item, str):
            # A serialized object embedded in a text field is still a transfer.
            # Do not extend the sourced candidate exception to encoded lookalikes.
            value = item.strip()
            if value.startswith(('{', '[', '"')) and value.endswith(('}', ']', '"')):
                require(encoded < 8, 'Excessive nested encoding in an analytical assignment')
                try:
                    nested = _json(value.encode('utf-8'))
                except RecursionError as exc:
                    raise RunConflict('Excessive JSON nesting in an analytical assignment') from exc
                except ValueError:
                    pass  # Public-source prose can start with a bracket or quote.
                else:
                    visit(nested, ('encoded',), encoded=encoded + 1)
            # Notes may also quote an object inside ordinary filing prose.
            if '"' in item and ':' in item:
                for key in re.findall(r'(?:^|[,{])\s*("(?:[^"\\]|\\.)*")\s*:', item):
                    try:
                        name = _json(key.encode('utf-8'))
                    except ValueError:
                        continue
                    check_field(name)
            text = normalized(item)
            require(not BANNED_TEXT.search(re.sub(r'[_-]', ' ', text))
                    and not re.search(r'(?:file://|data:.*;base64,|[a-z]:\\|\\\\[^\\])', text)
                    and not re.search(r'"(?:source_variable_ids?|rating|target_price|tool_output|attachment)"\s*:', text),
                    'Historical context is forbidden in isolated assignments')
            if not allow_claim:
                require(not any(t and (t == text or len(t) >= 12 and t in text) for t in prior),
                        'Saved wording outside the independently discovered claims')
    try:
        visit(value)
    except RecursionError as exc:
        raise RunConflict('Excessive nesting in an isolated input') from exc


def check_shared_inputs(archive, run, snapshot):
    """Policy documents have verified bytes. Their companion records still need isolation checks."""
    from work_supervisor import adopted_dependencies
    policies = [run.get('fresh_policy')] + [run.get(key, {}).get('document') for key in
            ('continuation', 'evidence_correction', 'verifier_dispatch', 'economic_contract')]
    for pin in adopted_dependencies(run):
        screen(pin['path'], snapshot)
        if pin not in policies:
            raw = check_file(archive, run, pin)
            screen(_json(raw) if pin['path'].lower().endswith('.json') else raw.decode('utf-8-sig'), snapshot)


def isolation(run, role, agent_id, digest):
    """The host must attest these controls before supplying any analytical material."""
    return dict(fresh_id=run['fresh_id'], role=role, agent_id=agent_id, input_hash=digest,
                new_thread=True, inherited_context=False, memory=False, prior_files=False,
                attachments=False, private_tools=False, primary_sources_only=True)


def unused_context(run, agent):
    """Check all recorded owners, including retired leases and non-author tasks."""
    if not isinstance(agent, str) or not agent or agent != agent.strip():
        return False
    owners = {run['fresh']['administrator_id'], *run['fresh_contexts'],
              run.get('evidence_correction', {}).get('coordinator_id')}
    owners.update(claim['thread'] for claim in run.get('research_claims', {}).values())
    for dispatch in run.get('recovery_dispatches', {}).values():
        owners.update((dispatch.get('claimant_id'), dispatch.get('validator_host_id')))
    for records in (run['stages'].values(), run.get('activities', {}).values(),
                    (item['state'] for item in run.get('stage_history', []))):
        owners.update(record.get('agent_id') for record in records)
    return all(not isinstance(owner, str) or owner.strip() != agent for owner in owners)


def register(store, run, event, role, agent, pin, snapshot, *, digest=None):
    require(unused_context(run, agent), 'Require a distinct isolated author with no inherited review context')
    pin = receipt(pin)
    obj = record(store.archive, run, pin)
    screen([pin['path'], agent, run['id'], *run['input_hashes']], snapshot)
    check_shared_inputs(store.archive, run, snapshot)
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
            and all(explanation(base.get(k)) and base[k] == base[k].strip()
                    for k in ('business_model', 'business_summary', 'capital_requirements'))
            and all(isinstance(base.get(k), dict) and base[k] for k in ('growth_trajectory', 'cash_reconciliation')),
            'Rebuild the business description, operating and cash history and capital requirements')
    annual = base.get('annual_base')
    require(isinstance(annual, list) and len(annual) == 5 and all(
        isinstance(row, dict) and type(row.get('year')) is int and row['year'] == i
        and all(type(row.get(k)) in (int, float) and math.isfinite(row[k])
                for k in ('revenue', 'owner_cash', 'diluted_shares'))
        and row['diluted_shares'] > 0 and explanation(row.get('funding'))
        for i, row in enumerate(annual, 1)), 'Require a provisional funded annual Base for years one through five')
    from economic_review import same, validate_base_units, validate_economic_history
    from key_variable_review_preflight import validate_base_metrics
    sources = {s['source_id'] for s in manifest if s['status'] == 'accessible'}
    validate_economic_history(base, sources, pack['as_of'])
    validate_base_metrics(base)
    validate_base_units(base['metrics'], base['cash_reconciliation']['model_type'], bool(run.get('economic_contract')))
    if run.get('economic_contract'):
        from economic_assets import inventory
        inventory(base.get('asset_inventory'), sources)
    else:
        require('asset_inventory' not in base, 'Adopt economic v2 before discovery with an asset inventory')
    for key in ('revenue', 'owner_cash', 'shares'):
        field = 'diluted_shares' if key == 'shares' else key
        same(base['metrics'][key]['value'], annual[-1][field], 'annual_base.' + field, 1e-6 if key == 'shares' else .01)
    rows = obj['variables']
    require(isinstance(rows, list) and len(rows) >= 6, 'Discover at least six material candidates')
    ids, claims = set(), set()
    for row in rows:
        require(isinstance(row, dict) and set(row) == CLAIM | {'source_ids'}
                and isinstance(row['driver_id'], str) and re.fullmatch(r'D[1-9][0-9]*', row['driver_id'])
                and row['driver_id'] not in ids and isinstance(row['variable_text'], str)
                and row['variable_text'].strip() == row['variable_text'] and row['variable_text']
                and normalized(row['variable_text']) not in claims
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


def preflight(run, archive, packet, *, snapshot=None):
    from review_proposal import _blind_packet, _verify_variable_originals, original_document
    from agentic_review_provenance import validate_lead_adjudication
    screen(packet, snapshot if snapshot is not None else {'variables': []}, candidate_text=True)
    require(run.get('fresh_policy') and run['stages']['lead']['status'] == 'completed'
            and isinstance(packet, dict) and packet.get('work_review_run_id') == run['id'], 'Complete the isolated lead review before preflight')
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


def preflight_record(run, archive, artifacts, *, snapshot=None):
    from review_recovery import stage_json_records
    require(isinstance(artifacts, list), 'Archive the exact successful fresh preflight')
    pins = list(stage_json_records(run['stages']['variables_preflight'], artifacts))
    require(len(pins) == 1, 'Archive one complete fresh variable preflight')
    doc = record(archive, run, pins[0])
    require(set(doc) == {'request', 'response'}, 'Require the archived fresh request and response')
    result = preflight(run, archive, doc['request'], snapshot=snapshot)
    require(result['status'] == 'ready_for_analyst_review'
            and same_binding(doc['response'], dict(result, ok=True, symbol=run['symbol'],
                                                   base_version_id=run['base_version_id'])),
            'Require the exact successful fresh preflight')
    return doc['request'], result['final_set_hash']


def verify_freeze(run, archive, common):
    from review_proposal import _blind_packet, verify_variable_evidence
    from economic_contract_compatibility import marker as adoption
    blind = _blind_packet(run, archive)
    verify_variable_evidence(run, archive, blind)
    required = {k: blind[k] for k in ('base_case', 'core_evidence_pack', 'fresh_review')}
    if run.get('economic_contract'):
        required.update(economic_contract_adoption=adoption(run), asset_inventory=blind['base_case'].get('asset_inventory'))
    require(isinstance(common, dict) and set(common) == set(required) | {'key_variables'}
            and all(same_binding(common[k], v) for k, v in required.items()), 'Scenario evidence or Base changed')
    packet, digest = preflight_record(run, archive, run['stages']['variables_preflight']['artifacts'])
    require(canonical_hash(frozen(blind, common['key_variables'])) == digest,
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
    from economic_review import METHOD_FILES
    from work_review_preflight import FEATURES, check_startup, capabilities
    from fresh_review import current
    from review_preparation import _InputFiles, dispatch_receipt
    from pathlib import Path
    entry = run['fresh_contexts'][event['agent_id']]
    snapshot = current(store, run)
    from review_recovery import validate_destinations
    validate_destinations(refs, event.get('outputs'))
    screen([pin['path'] for pin in refs] + [o['path'] for o in event['outputs']], snapshot)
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
    from review_releases import check_fresh_plan, check_prior_transfer, check_transfer_adoptions, prior_release
    live = capabilities()
    if prior_release(run):
        # The original neutral discovery stays pinned. The current reader and
        # its installed contracts are verified separately before reservation.
        archive = store.archive.get(run['symbol'], run['id'])
        startup = check_prior_transfer(plan, deployed, requirements, run, archive, live)
    else:
        check_fresh_plan(run, plan, requirements)
        require(same_binding(deployed, live), 'Supply only neutral current capabilities')
        startup = check_startup(deployed, requirements)
        check_transfer_adoptions(run, deployed, startup)
    require(set(FEATURES) <= set(requirements['required_features'])
            and len(plan['methodology']) == len(METHOD_FILES)
            and {receipt(p)['path'] for p in plan['methodology']} == METHOD_FILES
            and any(receipt(p)['path'] == DISPATCH_ROLES[plan['role']] for p in plan['contracts'])
            and all(not row['path'].lower().endswith('.json') or row['format'] == 'json' for row in plan['outputs']),
            'Dispatch receipt must retain all methods, required features and original output contracts')
    files = _InputFiles(Path('.'))
    for pin in startup_pins + plan['methodology'] + plan['contracts'] + [plan['input']]:
        require(pin in refs, 'Dispatch metadata cannot introduce unpinned files')
        files.items[pin['path']] = (pin, None)
    expected = dispatch_receipt(files.report(), plan, startup, startup['methodology_hashes'],
                                entry['declaration']['input_hash'])
    require(same_binding(expected, report), 'Dispatch report differs from the checked startup or adds instructions')
    entry['startup'] = startup_pins + [dispatch]
