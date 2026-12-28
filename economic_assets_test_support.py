"""Synthetic v2 test fixtures only; never used to generate company forecasts."""
import copy
import json
from agentic_review_provenance import canonical_hash, blind_reviewer_input
from economic_review import review_context, challenge_input_hash
import web_server as web


def upgrade(payload, conn):
    review = payload['economic_review']
    source = payload['evidence_provenance']['source_manifest'][0]['source_id']
    payload['economic_contract_adoption'] = dict(event_id='synthetic-adoption',
        manifest=dict(path='adoption.json', sha256='a'*64, bytes=1), contract_version='economic_review_v2')
    review['version'] = 'economic_review_v2'
    review['asset_inventory'] = [dict(asset_id=k, description='Synthetic separately held interest',
        unit='fraction of the described synthetic opening interest', source_ids=[source],
        opening_basis='Synthetic dated ownership; no actual company facts',
        operating_overlap_policy='Deduct the stated already-capitalized operating benefit once',
        valuation_method='Explicit synthetic unit-value range net of tax/claims') for k in ('investment', 'replacement')]
    payload['key_variable_review_packet']['base_case']['asset_inventory'] = copy.deepcopy(review['asset_inventory'])
    for model in review['scenario_models']:
        model['opening']['asset_units'] = dict(investment=1, replacement=0)
        model['asset_funding_notes'] = 'Synthetic flows are outside operating cash; no sale assumed by default.'
        for scenario in model['scenarios']:
            for row in scenario['years']:
                row['asset_flows'] = [dict(asset_id=k, units_acquired=0, acquisition_cash=0,
                    units_disposed=0, gross_proceeds=0, disposal_tax=0, disposal_costs=0,
                    cash_distribution=0, distribution_tax=0, ongoing_funding=0,
                    units_transferred_in=0, units_transferred_out=0, ending_units=u,
                    source_ids=[source], accounting_scope='outside_operating_profit_and_owner_cash',
                    explanation='Synthetic explicit zero flow, retained ownership') for k,u in model['opening']['asset_units'].items()]
                row.update(asset_units_close=dict(model['opening']['asset_units']), asset_cash_net=0, asset_transfers=[])
            valuation = scenario['valuation']
            valuation.update(cash_value=40, cash_value_notes='Synthetic explicit excess cash, remaining cash excluded to avoid overlap',
                other_claim_ids=[], nonoperating_assets=[])
            for k,u in model['opening']['asset_units'].items():
                row = dict(asset_id=k, remaining_units=u, claim_ids=[k+'-claim'] if u else [], source_ids=[source],
                    rationale='Synthetic valuation independently reviewed', funding_reconciliation='Finite annual flows and remaining claims are distinct')
                row.update(value_per_unit_low=100 if u else 0, value_per_unit_high=120 if u else 0,
                    gross_value_low=100 if u else 0, gross_value_high=120 if u else 0,
                    tax_low=10 if u else 0, tax_high=12 if u else 0,
                    realization_cost_low=2 if u else 0, realization_cost_high=3 if u else 0,
                    related_claims_low=5 if u else 0, related_claims_high=5 if u else 0,
                    operating_overlap_low=20 if u else 0, operating_overlap_high=20 if u else 0,
                    net_value_low=63 if u else 0, net_value_high=80 if u else 0)
                valuation['nonoperating_assets'].append(row)
    review['challenge']['coverage'].append(dict(review['challenge']['coverage'][0], scope='nonoperating_assets'))
    return refresh(payload, conn)


def unfunded_transfer_cycle(payload, conn):
    """The review's exact synthetic zero-ownership cash-creation regression."""
    source = payload['evidence_provenance']['source_manifest'][0]['source_id']
    for model in payload['economic_review']['scenario_models']:
        model['opening']['asset_units'] = dict(investment=0, replacement=0)
        for scenario in model['scenarios']:
            for i, row in enumerate(scenario['years']):
                row['asset_units_close'] = dict(investment=0, replacement=0)
                row['cash_close'] += 200
                for flow in row['asset_flows']:
                    flow['ending_units'] = 0
                    if i == 0:
                        flow.update(units_disposed=1, gross_proceeds=100,
                                    units_transferred_in=2, units_transferred_out=1)
                if i == 0:
                    row['asset_cash_net'] = 200
                    row['asset_transfers'] = [dict(id=a+'to'+b, from_asset_id=a,
                        to_asset_id=b, units_out=1, units_in=2, transfer_value=100,
                        source_ids=[source], explanation='Synthetic zero-opening round trip')
                        for a,b in [('investment','replacement'),('replacement','investment')]]
            scenario['valuation']['cash_value'] = 240
            for asset in scenario['valuation']['nonoperating_assets']:
                for key in ('remaining_units', 'gross_value_low', 'gross_value_high',
                            'tax_low', 'tax_high', 'realization_cost_low', 'realization_cost_high',
                            'related_claims_low', 'related_claims_high', 'operating_overlap_low',
                            'operating_overlap_high', 'net_value_low', 'net_value_high'):
                    asset[key] = 0
    return refresh(payload, conn)


def refresh(payload, conn):
    """Rebind synthetic originals and exact arithmetic after an explicit test edit."""
    review = payload['economic_review']
    for model,raw in zip(review['scenario_models'],payload['scenario_runs']):
        for scenario, output in zip(model['scenarios'],raw['scenarios']):
            row, val = scenario['years'][-1], scenario['valuation']
            for endpoint in ('low', 'high'):
                assets = sum(a['net_value_'+endpoint] for a in val['nonoperating_assets'])
                driver = row['profit'] if val['basis']=='profit' else row['owner_cash']
                equity = driver*val['multiple_'+endpoint]+val['cash_value']-row['preferred_close']-val['other_claims']+assets
                if val['level']=='enterprise':equity-=row['debt_close']
                output['price_'+endpoint]=equity/row['shares_close']
        model['run_hash']=canonical_hash(raw)
    anchor=review['scenario_models'][0]['scenarios'][1]
    metrics=payload['key_variable_review_packet']['base_case']['metrics']
    metrics['net_debt']=dict(value=anchor['years'][-1]['debt_close']-anchor['years'][-1]['cash_close'],unit='USD million')
    for endpoint in ('low','high'):
        metrics['nonoperating_asset_value_'+endpoint]=dict(value=sum(x['net_value_'+endpoint] for x in anchor['valuation']['nonoperating_assets']),unit='USD million')
    metrics['cash_value']=dict(value=anchor['valuation']['cash_value'],unit='USD million')
    saved=conn.execute('SELECT id,variable_text,variable_type,driver_category FROM analysis_version_key_variables WHERE analysis_version_id=? ORDER BY id',(payload['base_version_id'],)).fetchall()
    proof=payload['review_provenance'];proof['input_hash']=canonical_hash(blind_reviewer_input('TEST',payload['base_version_id'],payload['core_evidence_pack'],payload['key_variable_review_packet']['base_case'],saved))
    for reviewer in proof['reviewers']:reviewer['input_hash']=proof['input_hash']
    for agent,raw in zip(proof['scenario_agents'],payload['scenario_runs']):agent['raw_response']=json.dumps(raw)
    runs=[]
    for i,raw in enumerate(payload['scenario_runs'],1):
        parsed=web.validate_scenario_output(raw,'TEST')['parsed']
        runs.append(dict(pass_index=i,parsed=parsed,midpoints=web.compute_scenario_midpoints(parsed['scenarios']),validation_status='valid',is_outlier=False))
    retained=web.filter_outlier_runs(runs,enabled=True)
    aggregate=web.aggregate_scenario_runs(retained,'TEST')['scenarios']
    review['context']=review_context(payload,aggregate,[r['pass_index'] for r in retained])
    for row,binding in zip(review['challenge']['outlier_dispositions'],review['context']['runs']):row['retained']=binding['retained']
    review['challenge']['input_hash']=challenge_input_hash(review)
    return payload
