"""Configured equivalents need no analysis; refresh prices only in their account."""
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch, Mock

import test_cash_management as cash_fixtures
from test_manual_quote_observation import PacketIB


class CashQuoteRefreshTests(unittest.TestCase):
    def setUp(self):
        cash_fixtures.CashPlanIntegrationTests.setUp(self)
        self.conn.execute("DELETE FROM action_plan_price_observations WHERE account_id='A' AND symbol='SGOV'")
        self.conn.commit()
        self.key = (str(self.web.DB_PATH), 'A')
        for cache in (self.web._session_manual_explicit_quotes, self.web._session_manual_verified_quotes):
            cache.pop(self.key, None)
            self.addCleanup(cache.pop, self.key, None)

    def refresh(self, *, offline=False):
        contract = SimpleNamespace(symbol='SGOV', conId=42, secType='STK', currency='USD')
        now = datetime.now(timezone.utc)
        ib = PacketIB(contract, [('bid',99.99,10,now), ('ask',100.01,10,now)])
        ib.qualifyContracts = lambda *_contracts:[contract]
        ib.managedAccounts = lambda:['A','B']
        ib.reqMarketDataType = Mock()
        handler = SimpleNamespace(_read_json_body=lambda:{'symbols':['SGOV']})
        handler._send_json = lambda payload,status=200:setattr(handler,'response',(status,payload))
        with patch.object(self.web, 'get_ib_connection', **(
                {'side_effect':RuntimeError('offline')} if offline else {'return_value':ib})), \
             patch.object(self.web, 'get_ib_price_wait_seconds', return_value=0.05):
            self.web.BakingMoneyHandler.handle_manual_execution_quotes_refresh(handler, account_id='A')
        return handler.response

    def cash_row(self, conn=None, account='A'):
        plan = self.web.build_action_plan(conn or self.conn, account, True)
        return next(r for r in plan['manual_execution']['linear_action_plan'] if r['symbol']=='SGOV')

    def test_explicit_refresh_sizes_unanalyzed_sgov_and_survives_reload_without_cross_account_reuse(self):
        before = self.cash_row()
        self.assertEqual((before['recommended_action'],before['action']), ('Add','Watch'))
        self.assertGreater(before['target_gap_amount'], 0)
        self.assertEqual(before['executable_action_amount'], 0)
        self.assertEqual(self.refresh()[1]['results'][0]['status'], 'verified')
        after = self.cash_row()
        self.assertEqual((after['current_price'],after['action']), (100,'Add'))
        self.assertGreater(after['suggested_share_count'], 0)
        self.assertLessEqual(after['executable_action_amount'],before['target_gap_amount'])
        self.assertEqual(after['executable_action_amount'],100 * after['suggested_share_count'])
        self.assertNotIn('SGOV',[a['symbol'] for a in self.web.list_analysis_symbols(self.conn)])
        self.web._session_manual_explicit_quotes.pop(self.key, None)
        self.web._session_manual_verified_quotes.pop(self.key, None)
        reopened = self.web.get_db_connection()
        self.addCleanup(reopened.close)
        self.assertEqual(self.cash_row(reopened)['executable_action_amount'],after['executable_action_amount'])
        self.assertIsNone(self.cash_row(reopened, 'B')['current_price'])

    def test_offline_refresh_cannot_invent_a_price_and_preserves_a_previous_good_price(self):
        before = self.cash_row()
        response = self.refresh(offline=True)
        self.assertEqual((response[0],response[1]['results'][0]['status']), (503,'tws_unavailable'))
        self.assertEqual(self.cash_row()['target_gap_amount'],before['target_gap_amount'])
        self.assertIsNone(self.cash_row()['current_price'])
        self.assertEqual(self.cash_row()['executable_action_amount'],0)
        self.refresh()
        after = self.cash_row()
        self.refresh(offline=True)
        self.assertEqual(self.cash_row()['executable_action_amount'],after['executable_action_amount'])
