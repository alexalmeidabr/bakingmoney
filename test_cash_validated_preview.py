"""Combined PR169/171 protocol: synthetic broker, disposable journal only."""
import copy
from datetime import timedelta
import unittest
from unittest.mock import Mock

from paper_execution import TradingBlocked
import test_cash_management as cash_fixtures


class CashValidatedPreviewTests(unittest.TestCase):
    setUp = cash_fixtures.CashOrderSequencingTests.setUp

    def preview_then_forbid_replanning(self):
        self.broker.plan = Mock(wraps=self.broker.plan)
        identity = self.engine.command('preview')
        self.assertEqual(self.broker.plan.call_count,1)
        self.original = copy.deepcopy(self.store.cycle(identity)['plan'])
        self.broker.plan.side_effect = AssertionError('Execute must consume the SGOV preview, never rebuild allocation')
        return identity

    def execute(self, identity):
        return self.engine.command('run',account=self.broker.account,preview_id=identity,
                                   expected_revision=self.store.control()['revision'])

    def test_exact_sgov_parking_plan_is_consumed_once_after_stock_fill(self):
        identity = self.preview_then_forbid_replanning()
        self.assertEqual(self.execute(identity),identity)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent],['STK1'])
        self.broker.fill_order(0)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent],['STK1','STK2'])
        self.assertEqual(self.store.cycle(identity)['plan']['rows'],self.original['rows'])
        self.assertEqual(self.store.status()['total_cycles'],1)
        self.assertEqual(self.broker.plan.call_count,1)
        with self.assertRaises(TradingBlocked):self.execute(identity)

    def test_preview_blocked_stock_buy_can_use_reconciled_sgov_sale_funds(self):
        self.broker.rows[0] = dict(self.park,action='Trim',cash_management_action='release',cash_management_max_sell_shares=50)
        self.broker.data['positions'] = {'2':dict(conid=2,symbol='STK2',quantity=100)}
        for key in ('cash','settled_cash','available_funds'):self.broker.data[key]=100
        identity = self.preview_then_forbid_replanning()
        self.assertTrue(any(r['state']=='blocked' for r in self.original['preview_results']))
        self.execute(identity)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent],['STK2'])
        self.broker.fill_order(0)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent],['STK2','STK1'])
        self.assertEqual(self.store.cycle(identity)['plan']['preview_results'],self.original['preview_results'])
        self.assertEqual(self.broker.plan.call_count,1)

    def test_cash_management_cannot_bypass_preview_expiry(self):
        identity = self.preview_then_forbid_replanning()
        self.broker.now += timedelta(seconds=300)
        with self.assertRaisesRegex(TradingBlocked,'expired'):self.execute(identity)
        self.assertFalse(self.broker.sent)
        self.assertEqual(self.broker.plan.call_count,1)

    def test_sgov_hold_is_display_only_and_never_enters_the_trade_cycle(self):
        self.broker.rows[0] = dict(self.park,action='Hold',cash_management_action='hold',
            cash_management_max_buy_amount=0,executable_action_amount=0,suggested_share_count=0)
        identity = self.preview_then_forbid_replanning()
        self.assertEqual([r['symbol'] for r in self.original['rows']],['STK1'])
        self.execute(identity)
        self.engine.step()
        self.assertEqual([o['symbol'] for o in self.broker.sent],['STK1'])
