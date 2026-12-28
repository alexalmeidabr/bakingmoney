"""Opt-in v2 nonoperating holdings, actual cash flows and terminal SOTP bridge.

No prices, ownership, taxes or overlap judgments are inferred here. Every amount
is supplied by the author and remains subject to source/independent review.
"""
import math

from economic_review import obj, require, text, number, same, sources

VERSION = 'economic_review_v2'
FEATURE = 'economic_contract_coverage_v1'
SCOPE = 'nonoperating_assets'
FLOW_NUMBERS = ('units_acquired', 'acquisition_cash', 'units_disposed', 'gross_proceeds',
                'disposal_tax', 'disposal_costs', 'cash_distribution', 'distribution_tax',
                'ongoing_funding', 'units_transferred_in', 'units_transferred_out', 'ending_units')
VALUE_NUMBERS = ('remaining_units', 'value_per_unit_low', 'value_per_unit_high',
                 'gross_value_low', 'gross_value_high', 'tax_low', 'tax_high',
                 'realization_cost_low', 'realization_cost_high', 'related_claims_low',
                 'related_claims_high', 'operating_overlap_low', 'operating_overlap_high',
                 'net_value_low', 'net_value_high')


def fields(row, required, path):
    obj(row, path)
    require(set(row) == set(required), path, 'exact complete v2 fields required; unknown fields cannot carry value')


def ids(values, path):
    require(isinstance(values, list) and all(isinstance(x, str) and x.strip() for x in values)
            and len(set(values)) == len(values), path, 'distinct explicit IDs required')
    return set(values)


def inventory(rows, allowed):
    require(isinstance(rows, list) and len(rows) <= 100, 'asset_inventory', 'explicit bounded inventory required (may be empty)')
    result = {}
    for row in rows:
        path = 'asset_inventory'
        fields(row, ('asset_id', 'description', 'unit', 'source_ids', 'opening_basis',
                     'operating_overlap_policy', 'valuation_method'), path)
        key = text(row['asset_id'], path + '.asset_id')
        require(key not in result, path, 'duplicate asset ID')
        for field in ('description', 'unit', 'opening_basis', 'operating_overlap_policy', 'valuation_method'):
            text(row[field], path + '.' + field)
        sources(row['source_ids'], allowed, path + '.source_ids')
        result[key] = row
    return result


def opening(model, context, path):
    require(model['model_type'] == 'operating', path, 'v2 asset coverage currently supports operating models; financial v1 remains supported')
    units = obj(model['opening'].get('asset_units'), path + '.opening.asset_units')
    require(set(units) == set(context['inventory']), path, 'opening asset units must cover the whole inventory')
    for key, value in units.items():
        number(value, path + '.opening.asset_units.' + key, True)
    text(model.get('asset_funding_notes'), path + '.asset_funding_notes')
    return dict(units)


def _consume_units(available, amount, path, detail):
    # Relative roundoff only: an absolute allowance could bootstrap a transfer
    # from zero ownership when an exchange uses differently sized asset units.
    require(amount <= available or math.isclose(amount, available, rel_tol=1e-8, abs_tol=0),
            path, detail)
    return max(0, available - amount)


def annual(row, prior, context, path):
    flows, transfers = row.get('asset_flows'), row.get('asset_transfers')
    require(isinstance(flows, list) and len(flows) == len(prior), path, 'one complete annual flow per inventoried asset required')
    require(isinstance(transfers, list) and len(transfers) <= 100, path, 'explicit bounded noncash transfer list required')
    inward, outward, seen = dict.fromkeys(prior, 0), dict.fromkeys(prior, 0), set()
    for transfer in transfers:
        fields(transfer, ('id', 'from_asset_id', 'to_asset_id', 'units_out', 'units_in',
                          'transfer_value', 'source_ids', 'explanation'), path + '.asset_transfers')
        key = text(transfer['id'], path + '.asset_transfers.id')
        require(key not in seen, path, 'duplicate noncash transfer ID')
        seen.add(key)
        source, target = transfer['from_asset_id'], transfer['to_asset_id']
        require(isinstance(source, str) and isinstance(target, str) and source in prior and target in prior
                and source != target, path, 'distinct known transfer holdings required')
        for field in ('units_out', 'units_in', 'transfer_value'):
            number(transfer[field], path + '.asset_transfers.' + field, True)
            require(transfer[field] > 0, path, 'positive noncash transfer units and value required')
        sources(transfer['source_ids'], context['allowed'], path + '.asset_transfers.source_ids')
        text(transfer['explanation'], path + '.asset_transfers.explanation')
        outward[source] += transfer['units_out']
        inward[target] += transfer['units_in']
    cash, seen = 0, set()
    for flow in flows:
        fields(flow, ('asset_id', *FLOW_NUMBERS, 'source_ids', 'accounting_scope', 'explanation'), path + '.asset_flows')
        key = flow['asset_id']
        require(isinstance(key, str) and key in prior and key not in seen, path, 'each known asset exactly once')
        seen.add(key)
        for field in FLOW_NUMBERS:
            number(flow[field], path + '.asset_flows.' + field, True)
        same(flow['units_transferred_in'], inward[key], path + '.units_transferred_in', 1e-8)
        same(flow['units_transferred_out'], outward[key], path + '.units_transferred_out', 1e-8)
        available = prior[key] + flow['units_acquired'] + inward[key]
        require((flow['units_acquired'] > 0) == (flow['acquisition_cash'] > 0), path, 'cash acquisitions need paired ownership and cash; use matched transfers for noncash contributions')
        require(not flow['gross_proceeds'] or flow['units_disposed'] > 0, path, 'sale proceeds require actual disposed units')
        require(not flow['cash_distribution'] or available > 0, path, 'distributions require ownership')
        require(flow['accounting_scope'] == 'outside_operating_profit_and_owner_cash', path,
                'asset receipts/uses cannot also be capitalized as operating profit or owner cash')
        sources(flow['source_ids'], context['allowed'], path + '.asset_flows.source_ids')
        text(flow['explanation'], path + '.asset_flows.explanation')
        cash += (flow['gross_proceeds'] + flow['cash_distribution'] - flow['acquisition_cash']
                 - flow['disposal_tax'] - flow['disposal_costs'] - flow['distribution_tax'] - flow['ongoing_funding'])
    # Purchases establish ownership first. Execute the declared noncash exchanges
    # in order; a later receipt cannot retroactively fund an earlier transfer.
    closing = {f['asset_id']: prior[f['asset_id']] + f['units_acquired'] for f in flows}
    for transfer in transfers:
        source, target = transfer['from_asset_id'], transfer['to_asset_id']
        closing[source] = _consume_units(closing[source], transfer['units_out'], path + '.asset_transfers',
            'noncash transfer requires ownership available before the exchange')
        closing[target] += transfer['units_in']
    for flow in flows:
        key = flow['asset_id']
        closing[key] = _consume_units(closing[key], flow['units_disposed'], path + '.asset_flows',
            'cannot dispose more than owned after noncash transfers')
        same(flow['ending_units'], closing[key], path + '.asset_flows.ending_units', 1e-8)
    reported = obj(row.get('asset_units_close'), path + '.asset_units_close')
    require(set(reported) == set(closing), path, 'closing ownership must cover the whole inventory')
    for key, value in closing.items():
        same(reported[key], value, path + '.asset_units_close.' + key, 1e-8)
    same(row.get('asset_cash_net'), cash, path + '.asset_cash_net')
    return closing, cash


def terminal(valuation, units, cash, context, path):
    rows = valuation.get('nonoperating_assets')
    require(isinstance(rows, list) and len(rows) == len(units), path, 'terminal value must cover every asset, including disposals')
    other_ids = ids(valuation.get('other_claim_ids'), path + '.other_claim_ids')
    require(not valuation['other_claims'] or bool(other_ids), path, 'other claims require explicit nonoverlapping IDs')
    totals, seen, claims = dict(low=0, high=0), set(), set(other_ids)
    for row in rows:
        fields(row, ('asset_id', *VALUE_NUMBERS, 'claim_ids', 'source_ids', 'rationale', 'funding_reconciliation'), path + '.nonoperating_assets')
        key = row['asset_id']
        require(isinstance(key, str) and key in units and key not in seen, path, 'each terminal asset exactly once')
        seen.add(key)
        for field in VALUE_NUMBERS:
            number(row[field], path + '.nonoperating_assets.' + field, not field.startswith('net_value'))
        same(row['remaining_units'], units[key], path + '.remaining_units', 1e-8)
        claim_ids = ids(row['claim_ids'], path + '.claim_ids')
        require(not claims & claim_ids, path, 'asset claims overlap another asset or other_claims')
        claims |= claim_ids
        require(not (row['related_claims_low'] or row['related_claims_high']) or bool(claim_ids), path, 'related claims require explicit IDs')
        sources(row['source_ids'], context['allowed'], path + '.source_ids')
        text(row['rationale'], path + '.rationale')
        text(row['funding_reconciliation'], path + '.funding_reconciliation')
        require(row['value_per_unit_low'] <= row['value_per_unit_high'], path, 'ordered asset unit values required')
        for endpoint in ('low', 'high'):
            gross = row['remaining_units'] * row['value_per_unit_' + endpoint]
            same(row['gross_value_' + endpoint], gross, path + '.gross_value_' + endpoint)
            require(row['operating_overlap_' + endpoint] <= gross + .01, path, 'operating overlap cannot exceed gross asset value')
            net = gross - sum(row[field + endpoint] for field in ('tax_', 'realization_cost_', 'related_claims_', 'operating_overlap_'))
            same(row['net_value_' + endpoint], net, path + '.net_value_' + endpoint)
            totals[endpoint] += net
        require(row['net_value_low'] <= row['net_value_high'], path, 'ordered net asset values required')
    number(valuation.get('cash_value'), path + '.cash_value', True)
    require(valuation['cash_value'] <= cash + .01, path, 'cash value cannot exceed actual funded closing cash')
    text(valuation.get('cash_value_notes'), path + '.cash_value_notes')
    return totals
