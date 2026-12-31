"""Synthetic paper accounts and temporary order journals only."""
from datetime import timedelta
import unittest

from paper_execution import DEFAULTS, TradingBlocked, evaluate_order
from test_paper_execution import NOW, execute_preview, quote, row, snapshot
import test_cash_management as fixtures


class NoBorrowingTests(unittest.TestCase):
    setUp = fixtures.CashOrderSequencingTests.setUp

    def sale(self, *, buy=True, quantity=None, opening=350):
        b = self.broker
        b.rows = [dict(self.park, action='Trim', cash_management_action='release',
                       cash_management_max_sell_shares=8)] + b.rows[1:]*int(buy)
        b.data.update(cash=opening, settled_cash=opening, available_funds=90000,
                      positions={'2':dict(symbol='STK2', conid=2, quantity=8)})
        b.preview_order = lambda intent: dict(commission=1, broker_preview=dict(
            status='PreSubmitted', commissionCurrency='USD', initMarginAfter='500', maintMarginAfter='400'))
        execute_preview(self.engine,b.account)
        self.engine.step()
        self.assertEqual([o['side'] for o in b.sent], ['SELL'])
        b.fill_order(0, quantity)
        b.data['settled_cash'] = opening - 1
        b.data['fills'][0].update(confirmed_sale=True)
        return b

    def test_confirmed_sale_counts_once_and_funds_a_buy_without_settlement(self):
        b = self.sale()
        self.engine.step()
        self.engine.step()
        self.assertEqual([o['side'] for o in b.sent], ['SELL','BUY'])
        self.assertEqual(b.sent[1]['quantity'], 10)
        self.assertLessEqual(self.store.buy_commitments(b.account)+100, b.data['cash'])
        check = self.store.status()['current_plan']['checks']['1']
        self.assertEqual(check['cash_policy']['verified_proceeds'], 800)
        self.assertEqual(check['cash_policy']['protected_cash'], 100)

    def test_two_sgov_cycles_fund_eleven_orcl_shares_in_a_later_preview(self):
        b = self.broker
        b.data.update(cash=442.07, settled_cash=442.07, available_funds=85916.61,
                      positions={'2':dict(symbol='SGOV', conid=2, quantity=27)})
        def prices(item, data, **options):
            if item['symbol'] == 'SGOV':
                return quote(symbol='SGOV', conid=2, bid=100.44, ask=100.45)
            return quote(symbol='ORCL', conid=1, bid=110.41, ask=110.50)
        b.quote = prices
        b.preview_order = lambda intent: dict(commission=1.01, broker_preview=dict(
            status='PreSubmitted', commissionCurrency='USD', initMarginAfter='28000', maintMarginAfter='28000'))
        plan = b.plan
        def allocation(data, **options):
            result = plan(data, **options)
            result['summary']['linear_summary'].update(cash_management={'symbols':['SGOV']},
                protected_cash_after_release=1911.76)
            return result
        b.plan = allocation
        for i, qty in enumerate([4,6]):
            b.rows = [dict(self.park, symbol='SGOV', action='Trim', cash_management_action='release',
                           cash_management_max_sell_shares=qty)]
            execute_preview(self.engine,b.account)
            self.engine.step()
            b.fill_order(i)
            b.data['fills'][i].update(confirmed_sale=True, price=100.44, commission=1.01)
            b.data.update(cash=[842.82,1444.45][i], settled_cash=[441.06,440.05][i])
            self.engine.step()
        b.rows = [dict(row(), symbol='ORCL', current_price=110.45, suggested_share_count=11)]
        execute_preview(self.engine,b.account)
        self.engine.step()
        self.assertEqual([(o['symbol'],o['quantity']) for o in b.sent], [('SGOV',4),('SGOV',6),('ORCL',11)])
        self.assertEqual(b.sent[-1]['limit_price'],110.62)
        policy = self.store.status()['current_plan']['checks']['0']['cash_policy']
        self.assertAlmostEqual(policy['verified_proceeds'],1004.40)
        self.assertAlmostEqual(policy['protected_cash'],204.28)
        self.assertAlmostEqual(policy['budget'],1239.16)

    def test_partial_sale_counts_only_terminal_verified_shares(self):
        b = self.sale(quantity=4)
        self.assertEqual(self.engine.reconcile()['verified_proceeds'], 0)
        b.data['orders'][0]['status'] = 'Cancelled'
        self.assertEqual(self.engine.reconcile()['verified_proceeds'], 400)
        self.engine.step()
        self.assertEqual(b.sent[1]['quantity'], 6)

    def test_confirmed_funds_survive_new_preview_but_missing_final_evidence_blocks(self):
        b = self.sale(buy=False)
        self.engine.step()
        self.engine.startup()
        b.rows = [row() | dict(symbol='STK1')]
        execute_preview(self.engine,b.account)
        self.assertEqual(self.store.status()['current_plan']['preview_results'][0]['quantity'], 10)
        preview = b.preview_order
        def lose_proof(intent):
            b.data['fills'][0]['confirmed_sale'] = False
            return preview(intent)
        b.preview_order = lose_proof
        self.engine.step()
        self.assertEqual(len(b.sent),1)

    def test_unmatched_cash_unknown_fee_or_stale_sale_never_grants_credit(self):
        b = self.sale()
        fill = b.data['fills'][0]
        for change in (dict(commission=None),dict(confirmed_sale=False),
                       dict(time=(NOW-timedelta(days=1)).isoformat()),dict(perm_id=None)):
            original = fill.copy()
            fill.update(change)
            self.assertEqual(self.engine.reconcile()['verified_proceeds'],0)
            fill.update(original)
        b.data['cash'] += 40
        self.assertEqual(self.engine.reconcile()['verified_proceeds'],0)
        b.data['cash'] -= 40
        self.assertEqual(self.engine.reconcile()['verified_proceeds'],800)
        b.now += timedelta(days=1)
        self.assertEqual(self.engine.reconcile()['verified_proceeds'],0)

    def test_stale_balances_after_buy_fill_cannot_spend_the_sale_again(self):
        b = self.sale(opening=650)
        self.engine.step()
        b.fill_order(1)
        b.data.update(cash=1449, settled_cash=649)
        self.engine.step()
        self.assertEqual(self.engine.reconcile()['ledger_cap'],148)
        b.rows = [row() | dict(symbol='STK3')]
        execute_preview(self.engine,b.account)
        self.engine.step()
        self.assertEqual(len(b.sent),2)

    def test_unapproved_credit_preview_does_not_submit(self):
        b = self.sale()
        b.preview_order = lambda intent: dict(commission=1, broker_preview=dict(status='Inactive'))
        self.engine.step()
        self.assertEqual(len(b.sent),1)
        self.assertIn('WhatIf',self.store.status()['current_plan']['blocked'][0]['reason'])

    def test_fee_alone_can_require_sale_approval(self):
        b = self.sale(buy=False, opening=501.50)
        self.engine.step()
        # Four shares at $100.10 fit the $400.50 settled budget until fees.
        b.rows = [dict(row(), symbol='STK1', target_weight_mid=.35)]
        b.preview_order = lambda intent: dict(commission=1, broker_preview=dict(status='Inactive'))
        self.engine.command('preview')
        result, = self.store.status()['current_plan']['preview_results']
        self.assertIn('WhatIf', result['reason'])
        self.assertEqual(len(b.sent),1)

    def test_buffer_is_a_floor_and_open_buys_are_separate(self):
        data=snapshot()
        data.update(cash=1450,settled_cash=1450,available_funds=50000)
        def size(reserve, commitments):
            return evaluate_order(row(),quote(),data,DEFAULTS,reserve=reserve,commitments=commitments,
                                  daily_used=0,fee=1,now=NOW)['quantity']
        self.assertEqual(size(220,0),12)
        self.assertEqual(size(220,100),11)
        self.assertEqual(size(30,100),12)
        data['available_funds']=100
        with self.assertRaises(TradingBlocked):size(30,100)

    def test_buy_only_day_does_not_reuse_cash_while_balances_lag(self):
        b = self.broker
        b.rows = b.rows[1:]
        b.data.update(cash=1100, settled_cash=1100, available_funds=90000)
        execute_preview(self.engine,b.account)
        self.engine.step()
        self.assertEqual(b.sent[0]['quantity'], 9)
        b.fill_order(0)
        b.data.update(cash=1100, settled_cash=1100)
        self.engine.step()
        b.rows = [dict(row(), symbol='STK3')]
        self.engine.command('preview')
        result, = self.store.status()['current_plan']['preview_results']
        self.assertEqual(result['state'], 'blocked')
        self.assertEqual(self.engine.reconcile()['ledger_cap'], 199)

    def test_sale_execution_id_alone_cannot_confirm_a_different_reference(self):
        b = self.sale()
        self.assertEqual(self.engine.reconcile()['verified_proceeds'], 800)
        b.data['fills'][0]['ref'] = 'another-order'
        self.assertEqual(self.engine.reconcile()['verified_proceeds'], 0)

    def test_broker_message_on_whatif_prevents_use_of_proceeds(self):
        b = self.sale()
        original = b.preview_order
        def warning(intent):
            estimate = original(intent)
            estimate['broker_preview']['messages'] = [dict(code=399, message='Order warning')]
            return estimate
        b.preview_order = warning
        self.engine.step()
        self.assertEqual(len(b.sent), 1)
        self.assertIn('WhatIf', self.store.status()['current_plan']['blocked'][0]['reason'])

    def test_sale_cash_is_shared_between_funded_action_plan_rows(self):
        b = self.sale(buy=False)
        self.engine.step()
        b.rows = [dict(row(), symbol='STK1', suggested_share_count=4),
                  dict(row(), symbol='STK3', suggested_share_count=6)]
        execute_preview(self.engine,b.account)
        plan = self.store.status()['current_plan']
        self.assertEqual([r.get('quantity') for r in plan['preview_results']], [4,6])
        self.engine.step()
        self.assertEqual([o['quantity'] for o in b.sent[1:]], [4,6])
        self.assertLessEqual(self.store.buy_commitments(b.account)+100, b.data['cash'])

    def test_purchase_debited_against_unsettled_proceeds_leaves_only_the_remainder(self):
        b = self.sale(buy=False)
        self.engine.step()
        b.rows = [dict(row(), symbol='STK1', suggested_share_count=4)]
        execute_preview(self.engine,b.account)
        self.engine.step()
        b.fill_order(1)
        # A broker can debit the purchase and its fee against the $800 sale.
        b.data['settled_cash'] = 349
        self.engine.step()
        self.assertEqual(self.engine.reconcile()['verified_proceeds'],399)
        b.data['settled_cash'] = 350.50
        self.assertEqual(self.engine.reconcile()['verified_proceeds'],0)
        b.data['settled_cash'] = 349
        b.rows = [dict(row(), symbol='STK3', suggested_share_count=8)]
        execute_preview(self.engine,b.account)
        self.engine.step()
        self.assertEqual(b.sent[2]['quantity'],6)
        self.assertLessEqual(self.store.buy_commitments(b.account)+100,748)

    def test_unsettled_sales_stay_visible_for_a_settled_only_order(self):
        b = self.sale(buy=False, opening=650)
        self.engine.step()
        b.rows = [dict(row(), symbol='STK1', suggested_share_count=4)]
        execute_preview(self.engine,b.account)
        self.engine.step()
        policy = self.store.status()['current_plan']['checks']['0']['cash_policy']
        self.assertEqual(policy['verified_proceeds'],800)
        self.assertFalse(policy['uses_proceeds'])
        self.assertEqual(policy['budget'],548)

    def test_final_reduced_purchase_displays_reconciled_budget(self):
        b = self.sale(opening=650)
        original = b.preview_order
        def reduced(intent):
            b.data['available_funds'] = 550
            return original(intent)
        b.preview_order = reduced
        self.engine.step()
        self.assertEqual(b.sent[1]['quantity'], 4)
        check = self.store.status()['current_plan']['checks']['1']
        self.assertEqual(check['cash_policy']['budget'],449)
        self.assertFalse(check['cash_policy']['uses_proceeds'])
        self.assertEqual(check['preflight_cash_policy']['budget'],1348)

    def test_exact_decimal_budget_funds_the_last_whole_share(self):
        data = snapshot()
        data.update(cash=430.03, settled_cash=430.03)
        result = evaluate_order(dict(row(), current_price=109.89),quote(bid=109.88, ask=109.90),
                                data, DEFAULTS,reserve=100,daily_used=0,fee=0,now=NOW)
        self.assertEqual(result['limit_price'],110.01)
        self.assertEqual(result['quantity'],3)
        data.update(cash=430.02, settled_cash=430.02)
        with self.assertRaises(TradingBlocked):
            evaluate_order(dict(row(), current_price=109.89),quote(bid=109.88, ask=109.90),
                           data, DEFAULTS,reserve=100,daily_used=0,fee=0,now=NOW)
