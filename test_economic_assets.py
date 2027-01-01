from copy import deepcopy
import unittest
from economic_review import validate_economic_review, challenge_input_hash
from economic_assets_test_support import upgrade, refresh
from economic_assets import annual
import test_agent_scenario_submission as submissions


class AssetCoverageTests(unittest.TestCase):
    def setUp(self):
        self.fixture=submissions.AgentScenarioSubmissionTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.payload=upgrade(self.fixture.v2_payload(),self.fixture.conn)

    def validate(self):
        review=self.payload['economic_review'];review['challenge']['input_hash']=challenge_input_hash(review)
        context=review['context']
        return validate_economic_review(self.payload,context['aggregate'],[i for i,b in enumerate(context['runs'],1) if b['retained']])

    def test_unsold_nonoperating_value_is_separate_from_cash_and_operating_profit(self):
        result=self.validate();base=result['terminals']['scenario-1']['Base']
        self.assertEqual(result['version'],'economic_review_v2')
        self.assertEqual(base['nonoperating_asset_value_low'],63)
        self.assertEqual(base['nonoperating_asset_value_high'],80)
        self.assertEqual(base['cash_value'],40)
        self.assertEqual(base['net_debt'],-70)
        self.assertEqual(base['profit'],100)
        self.assertEqual(base['owner_cash'],30)

    def test_part_sale_funds_actual_net_cash_once_and_removes_disposed_units(self):
        model=self.payload['economic_review']['scenario_models'][0];scenario=model['scenarios'][1]
        for i,row in enumerate(scenario['years']):
            row['asset_flows'][0]['ending_units']=.5;row['asset_units_close']['investment']=.5
            row['cash_close']+=51
            if i==0:row['asset_flows'][0].update(units_disposed=.5,gross_proceeds=60,disposal_tax=6,disposal_costs=1,ongoing_funding=2);row['asset_cash_net']=51
        asset=scenario['valuation']['nonoperating_assets'][0]
        asset.update(remaining_units=.5,gross_value_low=50,gross_value_high=60,net_value_low=13,net_value_high=20)
        scenario['valuation']['cash_value']=91
        refresh(self.payload,self.fixture.conn)
        base=self.validate()['terminals']['scenario-1']['Base']
        self.assertEqual(base['net_debt'],-121)
        self.assertEqual(base['nonoperating_asset_value_low'],13)
        self.assertEqual(base['asset_units']['investment'],.5)

    def test_sale_cannot_leave_full_terminal_ownership_or_skip_tax_cash(self):
        for mutation in ('ending_units','cash_close','asset_cash_net'):
            with self.subTest(mutation=mutation):
                original=deepcopy(self.payload)
                row=self.payload['economic_review']['scenario_models'][0]['scenarios'][0]['years'][0]
                if mutation=='ending_units':row['asset_flows'][0][mutation]=99
                else:row[mutation]=99
                with self.assertRaises(ValueError):self.validate()
                self.payload=original

    def test_non_cash_contribution_transfers_ownership_without_receipts(self):
        scenario=self.payload['economic_review']['scenario_models'][0]['scenarios'][1]
        source=self.payload['evidence_provenance']['source_manifest'][0]['source_id']
        for i,row in enumerate(scenario['years']):
            row['asset_flows'][0]['ending_units']=.75;row['asset_flows'][1]['ending_units']=1
            row['asset_units_close']=dict(investment=.75,replacement=1)
            if i==0:
                row['asset_flows'][0]['units_transferred_out']=.25;row['asset_flows'][1]['units_transferred_in']=1
                row['asset_transfers']=[dict(id='contribution',from_asset_id='investment',to_asset_id='replacement',units_out=.25,units_in=1,transfer_value=25,source_ids=[source],explanation='Synthetic noncash contribution')]
        asset=scenario['valuation']['nonoperating_assets'][0];asset.update(remaining_units=.75,gross_value_low=75,gross_value_high=90,net_value_low=38,net_value_high=50)
        scenario['valuation']['nonoperating_assets'][1]['remaining_units']=1
        refresh(self.payload,self.fixture.conn)
        base=self.validate()['terminals']['scenario-1']['Base']
        self.assertEqual(base['net_debt'],-70)
        self.assertEqual(base['asset_units'],dict(investment=.75,replacement=1))

    def test_rejects_missing_or_double_counted_asset_data(self):
        changes={
            'cash_ownership':lambda r:r['scenario_models'][0]['opening']['asset_units'].pop('investment'),
            'oversold':lambda r:r['scenario_models'][0]['scenarios'][0]['years'][0]['asset_flows'][0].update(units_disposed=2),
            'free_purchase':lambda r:r['scenario_models'][0]['scenarios'][0]['years'][0]['asset_flows'][0].update(units_acquired=1),
            'sale_without_disposal':lambda r:r['scenario_models'][0]['scenarios'][0]['years'][0]['asset_flows'][0].update(gross_proceeds=10),
            'profit_overlap':lambda r:r['scenario_models'][0]['scenarios'][0]['years'][0]['asset_flows'][0].update(accounting_scope='in_profit'),
            'unknown_flow_value':lambda r:r['scenario_models'][0]['scenarios'][0]['years'][0]['asset_flows'][0].update(valuation=999),
            'unmatched_transfer':lambda r:r['scenario_models'][0]['scenarios'][0]['years'][0]['asset_flows'][0].update(units_transferred_out=1),
            'asset_source':lambda r:r['asset_inventory'][0].update(source_ids=['absent']),
            'duplicate_asset':lambda r:r['asset_inventory'].append(deepcopy(r['asset_inventory'][0])),
            'bool_value':lambda r:r['scenario_models'][0]['scenarios'][0]['valuation']['nonoperating_assets'][0].update(tax_low=True),
            'negative_claim':lambda r:r['scenario_models'][0]['scenarios'][0]['valuation'].update(other_claims=-1),
            'cash_invention':lambda r:r['scenario_models'][0]['scenarios'][0]['valuation'].update(cash_value=9999),
            'wrong_gross':lambda r:r['scenario_models'][0]['scenarios'][0]['valuation']['nonoperating_assets'][0].update(gross_value_low=999),
            'wrong_net':lambda r:r['scenario_models'][0]['scenarios'][0]['valuation']['nonoperating_assets'][0].update(net_value_low=999),
            'overlap_exceeds_value':lambda r:r['scenario_models'][0]['scenarios'][0]['valuation']['nonoperating_assets'][0].update(operating_overlap_low=101),
            'shared_claim_id':lambda r:r['scenario_models'][0]['scenarios'][0]['valuation'].update(other_claim_ids=['investment-claim']),
            'omitted_asset':lambda r:r['scenario_models'][0]['scenarios'][0]['valuation']['nonoperating_assets'].pop(),
            'missing_eighth_scope':lambda r:r['challenge']['coverage'].pop(),
        }
        for label,change in changes.items():
            with self.subTest(label=label):
                original=deepcopy(self.payload);change(self.payload['economic_review'])
                with self.assertRaises(ValueError):self.validate()
                self.payload=original

    def test_no_silent_v1_asset_downgrade(self):
        self.payload['economic_review']['version']='economic_review_v1'
        with self.assertRaises(ValueError):self.validate()

    def test_asset_inventory_and_coherent_base_are_scored_inputs(self):
        for field in ('asset_inventory','nonoperating_asset_value_low','cash_value'):
            original=deepcopy(self.payload)
            if field=='asset_inventory':self.payload['key_variable_review_packet']['base_case'][field]=[]
            else:self.payload['key_variable_review_packet']['base_case']['metrics'][field]['value']+=1
            with self.subTest(field=field),self.assertRaises(ValueError):self.validate()
            self.payload=original

    def test_owner_cash_equity_includes_explicit_cash_and_assets_without_debt_twice(self):
        for model in self.payload['economic_review']['scenario_models']:
            # Keep Base at 20–25x and distinguish the other owner-cash outcomes.
            for s, low in zip(model['scenarios'], (15, 20, 25)):
                s['valuation'].update(level='equity',basis='owner_cash',multiple_low=low,multiple_high=low+5)
        refresh(self.payload,self.fixture.conn)
        self.validate()
        scenario=self.payload['scenario_runs'][0]['scenarios'][1]
        self.assertEqual(scenario['price_low'],(30*20+40+63)/10)

    def test_negative_net_asset_component_is_retained_not_clamped(self):
        asset=self.payload['economic_review']['scenario_models'][0]['scenarios'][1]['valuation']['nonoperating_assets'][0]
        asset.update(related_claims_low=90,related_claims_high=90,net_value_low=-22,net_value_high=-5)
        refresh(self.payload,self.fixture.conn)
        value=self.validate()['terminals']['scenario-1']['Base']
        self.assertEqual(value['nonoperating_asset_value_low'],-22)

    def test_asset_change_invalidates_independent_challenge_hash(self):
        self.payload['economic_review']['asset_inventory'][0]['valuation_method']='changed after challenge'
        review=self.payload['economic_review'];context=review['context']
        with self.assertRaises(ValueError):validate_economic_review(self.payload,context['aggregate'],[1,2,3,4,5])


class TransferOwnershipTests(unittest.TestCase):
    def transfer(self, source, target, units_out, units_in):
        return dict(id=source+'-'+target, from_asset_id=source, to_asset_id=target,
                    units_out=units_out, units_in=units_in, transfer_value=100,
                    source_ids=['synthetic'], explanation='Synthetic noncash exchange')

    def row(self, prior, transfers, closing, *, purchases=None, sales=None):
        purchases, sales = purchases or {}, sales or {}
        flows = []
        for key in prior:
            acquired, cost = purchases.get(key, (0, 0))
            disposed, proceeds = sales.get(key, (0, 0))
            flows.append(dict(asset_id=key, units_acquired=acquired, acquisition_cash=cost,
                units_disposed=disposed, gross_proceeds=proceeds, disposal_tax=0,
                disposal_costs=0, cash_distribution=0, distribution_tax=0, ongoing_funding=0,
                units_transferred_in=sum(t['units_in'] for t in transfers if t['to_asset_id']==key),
                units_transferred_out=sum(t['units_out'] for t in transfers if t['from_asset_id']==key),
                ending_units=closing[key], source_ids=['synthetic'],
                accounting_scope='outside_operating_profit_and_owner_cash',
                explanation='Synthetic explicit annual flow'))
        return dict(asset_flows=flows, asset_transfers=transfers, asset_units_close=closing,
                    asset_cash_net=sum(f['gross_proceeds']-f['acquisition_cash'] for f in flows))

    def validate(self, prior, row):
        return annual(row, prior, dict(allowed={'synthetic'}), 'synthetic')

    def test_zero_owned_reciprocal_transfers_cannot_create_units_or_sale_cash(self):
        prior = dict(a=0, b=0)
        transfers = [self.transfer('a','b',1,2), self.transfer('b','a',1,2)]
        for ordered in (transfers, list(reversed(transfers))):
            for sells in (False, True):
                with self.subTest(order=[t['id'] for t in ordered], sells=sells):
                    closing = dict.fromkeys(prior, 0 if sells else 1)
                    sales = {key:(1,100) for key in prior} if sells else None
                    with self.assertRaisesRegex(ValueError, 'ownership available before'):
                        self.validate(prior, self.row(prior, ordered, closing, sales=sales))

    def test_unrelated_owned_asset_cannot_fund_an_unowned_cycle(self):
        prior = dict(a=0, b=0, c=1)
        transfers = [self.transfer('a','b',1,2), self.transfer('b','a',1,2)]
        with self.assertRaisesRegex(ValueError, 'ownership available before'):
            self.validate(prior, self.row(prior, transfers, dict(a=1,b=1,c=1)))

    def test_funded_transfer_chain_and_sale_consume_each_holding_once(self):
        prior = dict(a=1,b=0,c=0)
        transfers = [self.transfer('a','b',1,2), self.transfer('b','c',2,3)]
        closing = dict(a=0,b=0,c=2)
        row = self.row(prior, transfers, closing, sales={'c':(1,100)})
        self.assertEqual(self.validate(prior,row), (closing,100))
        row['asset_transfers'].reverse()
        with self.assertRaisesRegex(ValueError, 'ownership available before'):
            self.validate(prior,row)

    def test_cash_purchase_can_fund_a_subsequent_transfer_chain(self):
        prior = dict(a=0,b=0,c=0)
        transfers = [self.transfer('a','b',1,2), self.transfer('b','c',2,3)]
        closing = dict(a=0,b=0,c=2)
        row = self.row(prior, transfers, closing, purchases={'a':(1,50)}, sales={'c':(1,100)})
        self.assertEqual(self.validate(prior,row), (closing,50))

    def test_later_receipt_cannot_fund_earlier_reuse_of_contributed_units(self):
        prior = dict(a=1,b=0,c=0)
        transfers = [self.transfer('a','b',1,1), self.transfer('a','c',1,1), self.transfer('b','a',1,1)]
        closing = dict(a=0,b=0,c=1)
        with self.assertRaisesRegex(ValueError, 'ownership available before'):
            self.validate(prior,self.row(prior,transfers,closing))
        transfers[1], transfers[2] = transfers[2], transfers[1]
        self.assertEqual(self.validate(prior,self.row(prior,transfers,closing)), (closing,0))

    def test_zero_owned_tiny_transfer_cannot_bootstrap_ownership_through_tolerance(self):
        prior = dict(a=0,b=0)
        transfers = [self.transfer('a','b',1e-12,1)]
        with self.assertRaisesRegex(ValueError, 'ownership available before'):
            self.validate(prior,self.row(prior,transfers,dict(a=0,b=1)))

    def test_decimal_roundoff_does_not_reject_a_funded_split(self):
        prior = dict(a=.3,b=0,c=0)
        transfers = [self.transfer('a','b',.1,1), self.transfer('a','c',.2,1)]
        closing = dict(a=0,b=1,c=1)
        self.assertEqual(self.validate(prior,self.row(prior,transfers,closing)), (closing,0))


if __name__=='__main__':unittest.main()
