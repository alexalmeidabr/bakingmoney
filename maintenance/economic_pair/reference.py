"""Fictional 2C.1 reference packages. No candidate code, service or database."""
from copy import deepcopy
import json
from pathlib import Path

from agentic_review_provenance import canonical_hash
from economic_assets import FLOW_NUMBERS, VALUE_NUMBERS
from economic_contract_compatibility import FEATURE, REVALIDATE, metadata, policy_bytes
from economic_review import (ASSET_VERSION, VERSION, challenge_input_hash,
                             review_context, validate_model_inputs)
from economic_review_test_support import build_review
from fresh_validation import audit_input
from key_variable_scoring_preview import FIVE_YEAR_OUTCOME_V2
from review_preparation import _pin
from subscription_evidence import checked_json
from work_review_preflight import capabilities


CASES = tuple(f'{route}-{contract}' for route in ('wrapper', 'fresh')
              for contract in ('operating-v1', 'financial-v1', 'operating-v2'))
BASELINE = Path(__file__).with_name('baseline.json')
CUTOFF = '2026-11-30T12:00:00Z'
RETAINED = [1, 2, 3, 4]
OUTCOMES = [('Bear', 10, 20, .25), ('Base', 30, 40, .5), ('Bull', 60, 80, .25)]


def pins():
    records = checked_json(BASELINE.read_bytes())
    if not isinstance(records, dict) or set(records) != set(CASES):
        raise ValueError('Expected the six frozen case inventories')
    return records


def _bytes(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode()


def _adoption(run, methods):
    policy = _pin('economic-review-v2.md', policy_bytes())
    manifest = dict(version=FEATURE, run_id=run, base_version_id=1,
                    input_hashes=dict(methods, research_cutoff=canonical_hash(CUTOFF)),
                    from_version=VERSION, to_version=ASSET_VERSION, document=policy,
                    reason='Synthetic opt-in before discovery', revalidation_stages=list(REVALIDATE))
    marker = dict(event_id='synthetic-opt-in', manifest=_pin('adoption.json', _bytes(manifest)),
                  contract_version=ASSET_VERSION)
    return dict(capability=metadata(), manifest=manifest, marker=marker)


def _assets(review, base):
    # Of 170 closing cash, 160 is valued. One separate holding is worth 10.
    holding = dict(asset_id='stake', description='Fictional interest', unit='whole',
                   source_ids=['notes'], opening_basis='One opening unit',
                   operating_overlap_policy='No operating income', valuation_method='Fixed test value')
    base['asset_inventory'] = review['asset_inventory'] = [holding]
    for key, amount in [('cash_value', 160), ('nonoperating_asset_value_low', 10),
                        ('nonoperating_asset_value_high', 10)]:
        base['metrics'][key] = dict(value=amount, unit='USD million')
    flow = dict.fromkeys(FLOW_NUMBERS, 0)
    flow.update(asset_id='stake', source_ids=['notes'], ending_units=1.0,
                accounting_scope='outside_operating_profit_and_owner_cash', explanation='No change')
    value = dict.fromkeys(VALUE_NUMBERS, 0)
    value.update(asset_id='stake', source_ids=['notes'], remaining_units=1.0, claim_ids=[],
                 rationale='Unchanged unit', funding_reconciliation='No cash transfers')
    for key in ('value_per_unit', 'gross_value', 'net_value'):
        for end in ('low', 'high'):
            value[key + '_' + end] = 10
    for model in review['scenario_models']:
        model['opening']['asset_units'] = {'stake': 1.0}
        model['asset_funding_notes'] = 'No cash flows'
        for path in model['scenarios']:
            for year in path['years']:
                year.update(asset_flows=[flow], asset_transfers=[], asset_cash_net=0,
                            asset_units_close={'stake': 1.0})
            path['valuation'].update(nonoperating_assets=[value], cash_value=160,
                                     cash_value_notes='Reserve ten', other_claim_ids=[])


def _request(name):
    fresh = name.startswith('fresh-')
    financial = 'financial' in name
    release = capabilities()  # Reads the local checkout only.
    methods = release['methodology_hashes']
    scope = dict(run_id=name, role='economic_challenger', cutoff=CUTOFF, selected=1, latest=1,
                 settings=dict(outlier_filter=True), retained=RETAINED, read_only=True)
    pack = dict(symbol='TEST', as_of=CUTOFF[:10], reporting_context=dict(
        material_facts=['Synthetic café receipts — Q3', 'Contrary evidence retained']))
    sources = [dict(source_id=key, document_id='test-' + key, url='https://example.invalid/' + key,
                    source_type='Company release', published_on='2026-11-25', checked_on=pack['as_of'],
                    primary=True, status='accessible') for key in ('results', 'notes')]
    amounts = dict(revenue=1000, profit=100, owner_cash=30)
    amounts['common_equity' if financial else 'net_debt'] = 1500 if financial else -70
    metrics = {k: dict(value=v, unit='USD million') for k, v in amounts.items()}
    metrics['shares'] = dict(value=10, unit='million shares')
    base = dict(as_of=pack['as_of'], metrics=metrics)
    variables = [dict(variable_text=f'Synthetic driver {i}', variable_type='Bullish',
                      driver_category='Core Driver', confidence=5, importance=6,
                      score_methodology=FIVE_YEAR_OUTCOME_V2,
                      **(dict(driver_id=f'D{i}') if fresh else dict(source_variable_ids=[i])))
                 for i in range(1, 7)]
    frozen = dict(key_variables=variables)
    if fresh:
        scope['fresh_policy'] = release['fresh_review']
        frozen['fresh_review'] = dict(version='fresh_review_v1', fresh_id=canonical_hash(name))
    else:
        frozen['removed_variables'] = []
    runs = [dict(symbol='TEST', assumptions=f'Fictional pass {i}', scenarios=[
        dict(name=label, price_low=low + shift, price_high=high + shift, probability=prob)
        for label, low, high, prob in OUTCOMES]) for i, shift in enumerate((0, 0, 0, 0, 500))]
    proof = dict(pack_hash=canonical_hash(pack), final_set_hash=canonical_hash(frozen),
                 scenario_agents=[dict(run_id='scenario-' + key) for key in 'abcde'])
    request = dict(work_review_run_id=name, base_version_id=1, dry_run=True, core_evidence_pack=pack,
                   evidence_provenance=dict(source_manifest=sources), review_provenance=proof,
                   scenario_runs=runs, key_variable_review_packet=dict(base_case=base, key_variables=variables),
                   final_base_reconciliation=dict(consistent=True, explanation='Funded test Base'), **frozen)
    if name.endswith('-v2'):
        scope['adoption'] = _adoption(name, methods)
        request['economic_contract_adoption'] = scope['adoption']['marker']
    # Supplying explicit context keeps build_review on its pure, offline path.
    context = review_context(request, runs[0]['scenarios'], RETAINED)
    review = build_review(request, context, 'financial' if financial else 'operating')
    review['methodology_hashes'] = methods
    draft = review.pop('challenge')
    del review['context']
    if 'adoption' in scope:
        review['version'] = ASSET_VERSION
        _assets(review, base)
        coverage = draft['coverage']
        coverage.append(dict(coverage[0], scope='nonoperating_assets'))
    elif not financial:
        # A nonempty funded stress on the excluded run must survive reconstruction.
        stress = deepcopy(review['scenario_models'][-1])
        stress['scenarios'] = stress['scenarios'][:1]
        for year, row in enumerate(stress['scenarios'][0]['years'], 1):
            row['other_owner_costs'] += 1
            row['owner_cash'] -= 1
            row['cash_close'] -= year
        review['downside_tests'].append(dict(
            run_id=stress['run_id'], kind='persistent_weakness', financial_model=stress,
            price_low=509.5, price_high=519.5, interpretation='Five less cash over ten shares.'))
    request['economic_review'] = review
    return scope, request, draft


def example(name):
    """Build A from existing fixtures and the deployed contracts, before any reconstruction."""
    if name not in CASES:
        raise ValueError('Unknown synthetic example')
    scope, request, draft = _request(name)
    aggregate = request['scenario_runs'][0]['scenarios']  # All four retained paths agree.
    context = review_context(request, aggregate, RETAINED)
    response = dict(dry_run=True, save_permitted=False, status='economic_context_only',
                    economic_review_context=context)
    before = deepcopy(request['economic_review'])
    before['context'] = context
    validate_model_inputs(dict(request, economic_review=before), aggregate, RETAINED)
    if 'fresh_review' in request:
        work = audit_input(request, context)
        review = work
    else:
        work = {'economic_review': before, 'source_manifest': request['evidence_provenance']['source_manifest']}
        review = before
    draft['input_hash'] = challenge_input_hash(review)
    scope.update(challenge_hash=draft['input_hash'], input_hash=canonical_hash(work))
    parents = {'assignment.json': _bytes(scope), 'request.json': _bytes(request),
               'response.json': _bytes(response)}
    return parents, {'economic-before.json': _bytes(before), 'challenge-work.json': _bytes(work)}, draft
