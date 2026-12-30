"""Normal TWS provides instrument references; account state remains isolated."""
import copy
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import test_cash_quote_refresh as fixtures
from test_manual_quote_observation import PacketIB


class CashNormalPriceRefreshTests(unittest.TestCase):
    setUp = fixtures.CashQuoteRefreshTests.setUp
    cash_row = fixtures.CashQuoteRefreshTests.cash_row

    def normal_refresh(self, *, kind=1, side='last', price=100, currency='USD', ticker_contract=None):
        now = datetime.now(timezone.utc)
        contract = SimpleNamespace(symbol='SGOV',conId=42,secType='STK',currency=currency)
        ib = PacketIB(contract, [(side,price,10,now)],market_data_type=kind)
        ib.positions = lambda:[]
        ib.portfolio = lambda:[]
        ib.qualifyContracts = lambda *_contracts:[contract]
        if ticker_contract is not None:
            original = ib.reqMktData
            def request(*args):
                ticker = original(*args)
                ticker.contract = ticker_contract
                return ticker
            ib.reqMktData = request
        def connection():
            self.assertEqual(self.web.active_profile.get(), 'live')
            return ib
        with patch.object(self.web,'get_ib_connection',side_effect=connection), \
             patch.object(self.web,'get_ib_price_wait_seconds',return_value=0.01), \
             patch.object(self.web,'get_ib_delayed_price_extra_wait_seconds',return_value=0), \
             patch.object(self.web,'fetch_latest_historical_close',return_value=(None,None)):
            return self.web.refresh_latest_analysis_market_prices(self.conn)

    def test_normal_refresh_includes_unanalyzed_sgov_and_sizes_paper_plan_without_connecting_paper_tws(self):
        web = self.web
        before = {account:copy.deepcopy(web.build_action_plan(self.conn,account,True)['summary']) for account in ('A','B')}
        result = self.normal_refresh()
        self.assertEqual(result['cash_equivalent_prices']['updated'], ['SGOV'])
        self.assertEqual(self.cash_row()['current_price'], 100)
        self.assertEqual(self.cash_row()['action'], 'Add')
        self.assertGreater(self.cash_row()['suggested_share_count'], 0)
        self.assertIn('live TWS',self.cash_row()['price_warning'])
        self.assertIsNone(self.cash_row()['manual_quote_proof'])
        for account in ('A','B'):
            after = web.build_action_plan(self.conn,account,True)['summary']
            for key in ('actual_cash','total_portfolio_value','cash_equivalent_positions'):
                self.assertEqual(after[key],before[account][key])
            self.assertFalse(web.action_plan_prices.load_observations(self.conn,account).get('SGOV'))
        self.assertEqual(self.cash_row(account='B')['current_price'],100)
        self.assertNotIn('SGOV',[a['symbol'] for a in web.list_analysis_symbols(self.conn)])
        reopened = web.get_db_connection()
        self.addCleanup(reopened.close)
        self.assertEqual(self.cash_row(reopened)['current_price'],100)

    def test_closing_reference_is_labelled_and_not_treated_as_a_fresh_tick(self):
        self.normal_refresh(kind=4, side='close')
        row = self.cash_row()
        self.assertEqual(row['current_price'],100)
        self.assertIn('delayed',row['price_warning'].lower())
        self.assertIn('frozen',row['price_warning'].lower())
        self.assertIsNone(row['market_observed_at'])
        self.assertEqual(row['price_timestamp_kind'],'retrieval')
        self.assertIsNone(row['manual_quote_proof'])

    def test_normal_refresh_also_works_without_any_analysed_companies(self):
        self.conn.execute('DELETE FROM analysis_roots')
        self.conn.commit()
        result = self.normal_refresh()
        self.assertEqual(result['updated'],0)
        self.assertEqual(result['cash_equivalent_prices']['updated'],['SGOV'])
        self.assertEqual(self.cash_row()['current_price'],100)

    def test_disabled_equivalent_treatment_does_not_expand_refresh_symbols(self):
        self.web.save_action_plan_settings(self.conn,{'action_treat_cash_equivalents_as_cash':False})
        with patch.object(self.web,'fetch_ib_prices',return_value={'prices':{'TEST':100},'diagnostics':{}}) as fetch:
            result = self.web.refresh_latest_analysis_market_prices(self.conn)
        fetch.assert_called_once_with(['TEST'],return_details=True,require_fresh_symbols=set())
        self.assertEqual(result['cash_equivalent_prices'],{'updated':[],'unavailable':[]})

    def test_wrong_currency_or_ticker_identity_cannot_supply_a_shared_price(self):
        for currency, foreign in [('EUR',None),('USD',SimpleNamespace(symbol='SGOV',conId=999,secType='STK',currency='USD'))]:
            with self.subTest(currency=currency, foreign=foreign):
                self.normal_refresh(currency=currency,ticker_contract=foreign)
                self.assertIsNone(self.cash_row()['current_price'])
                self.assertEqual(self.cash_row()['executable_action_amount'],0)

    def test_paper_selected_contract_cannot_be_overridden_by_normal_feed(self):
        self.normal_refresh()
        self.web.action_plan_prices.save_contract_selection(self.conn,'A','SGOV','conid:999','STK','USD',self.web.utc_now_iso())
        self.conn.commit()
        self.assertIsNone(self.cash_row()['current_price'])
        self.assertIn('qualified contract',self.cash_row()['price_warning'])
        self.assertEqual(self.cash_row(account='B')['current_price'],100)

    def test_shared_contract_transition_does_not_relabel_an_old_price(self):
        api = self.web.action_plan_prices
        now = datetime.now(timezone.utc)
        selection = dict(symbol='SGOV',contract_key='conid:42',security_type='STK',currency='USD',qualified_at=now.isoformat(),provider_profile='live')
        observation = dict(selection,price=100,price_source='last',retrieved_at=now.isoformat())
        self.assertTrue(api.save_cash_market_reference(self.conn,'SGOV',selection,observation))
        new = dict(selection,contract_key='conid:43',qualified_at=(now+timedelta(seconds=1)).isoformat())
        self.assertFalse(api.save_cash_market_reference(self.conn,'SGOV',new))
        self.assertFalse(api.load_cash_market_references(self.conn))
        self.assertFalse(api.save_cash_market_reference(self.conn,'SGOV',selection,observation))
        self.assertFalse(api.load_cash_market_references(self.conn))
        good = dict(new,price=101,price_source='last',retrieved_at=new['qualified_at'])
        self.assertTrue(api.save_cash_market_reference(self.conn,'SGOV',new,good))
        self.assertEqual(api.load_cash_market_references(self.conn)['SGOV']['price'],101)

    def test_failed_normal_refresh_keeps_a_previous_reference(self):
        self.normal_refresh()
        before = self.cash_row()['executable_action_amount']
        with patch.object(self.web,'fetch_ib_prices',return_value={'prices':{},'diagnostics':{}}), \
             patch.object(self.web,'fetch_latest_historical_close',return_value=(None,None)):
            result = self.web.refresh_latest_analysis_market_prices(self.conn)
        self.assertEqual(result['cash_equivalent_prices']['unavailable'],['SGOV'])
        self.assertEqual(self.cash_row()['executable_action_amount'],before)
