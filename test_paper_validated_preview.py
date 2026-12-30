"""Preview/Execute protocol with disposable stores and a synthetic broker only."""
import copy
from datetime import timedelta
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import paper_execution as pe
from test_paper_execution import FakeBroker, NOW, quote


class ValidatedPreviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.store = pe.PaperStore(Path(folder.name) / 'paper.db')
        self.broker = FakeBroker(); self.now = NOW
        self.engine = pe.PaperEngine(self.store, self.broker, clock=lambda:self.now)
        self.engine.startup(); self.store.configure({'schedule_mode':'manual'})
        self.broker.quote = Mock(side_effect=lambda *a,**kw:quote(observed_at=self.now.isoformat()))
        original = self.broker.plan
        self.broker.plan = Mock(side_effect=lambda *a,**kw:{**original(*a,**kw), 'observed_at':self.now.isoformat()})
        self.broker.preview_order = Mock(return_value={'commission':1})
        self.broker.refresh_quotes = Mock()
        original_snapshot = self.broker.snapshot
        self.broker.snapshot = Mock(side_effect=lambda:{**original_snapshot(), 'observed_at':self.now.isoformat()})
        clock = patch('paper_execution.now_utc', side_effect=lambda:self.now); clock.start(); self.addCleanup(clock.stop)

    def preview(self):
        self.identity = self.engine.command('preview')
        self.original = copy.deepcopy(self.store.cycle(self.identity)['plan'])
        return self.identity

    def execute(self, identity=None):
        return self.engine.command('run', account=self.broker.account,
            expected_revision=self.store.control()['revision'], preview_id=identity or self.identity)

    def test_exact_cycle_targets_and_preview_originals_are_reused_without_universe_or_allocation(self):
        self.preview(); self.now += timedelta(seconds=20)
        self.broker.plan.side_effect = AssertionError('Execute must never rebuild the universe/allocation')
        self.broker.refresh_quotes.reset_mock(); self.broker.quote.reset_mock(); self.broker.preview_order.reset_mock()
        self.assertEqual(self.execute(), self.identity)
        self.assertEqual(self.broker.sent, [])
        self.engine.step()
        current = self.store.cycle(self.identity)
        self.assertEqual(current['plan']['rows'], self.original['rows'])
        self.assertEqual(current['plan']['validation'], self.original['validation'])
        self.assertEqual(current['plan']['preview_results'], self.original['preview_results'])
        self.assertEqual(self.store.status()['total_cycles'], 1)
        self.assertEqual(len(self.broker.sent), 1)
        self.broker.preview_order.assert_called_once()
        self.assertEqual(self.broker.refresh_quotes.call_args.args[0], self.original['rows'])
        self.assertGreaterEqual(self.broker.snapshot.call_count, 4)
        self.assertIn('previous_preflights', current['plan']['checks']['0'])

    def test_no_preview_legacy_preview_and_incomplete_preview_cannot_execute(self):
        with self.assertRaises(pe.TradingBlocked): self.execute('a'*32)
        self.identity = self.store.new_cycle(self.broker.plan(self.broker.data), 'legacy', True)
        with self.assertRaisesRegex(pe.TradingBlocked, 'validated preview'): self.execute()
        self.preview()
        self.store.record_preview(self.identity, status='incomplete')
        with self.assertRaisesRegex(pe.TradingBlocked, 'validated preview'): self.execute()
        self.assertFalse(self.broker.sent)

    def test_preview_expiry_is_exclusive_and_never_implicitly_rebuilds(self):
        self.preview(); self.now += timedelta(seconds=300)
        with self.assertRaisesRegex(pe.TradingBlocked, 'expired'): self.execute()
        self.assertEqual(self.broker.plan.call_count, 1)
        self.assertTrue(self.store.status()['current_plan']['stale'])
        self.assertIn('expired', self.store.status()['current_plan']['stale_reason'])
        self.assertFalse(self.broker.sent)

    def test_last_instant_before_expiry_can_activate(self):
        self.preview(); self.now += timedelta(seconds=299.999)
        self.execute()
        self.assertEqual(self.store.cycle(self.identity)['state'], 'active')

    def test_session_close_shortens_expiry_and_auto_session_switch_blocks(self):
        end = self.now + timedelta(seconds=30)
        self.broker.quote.side_effect = lambda *a,**kw:quote(observed_at=self.now.isoformat(), session_end=end.isoformat())
        self.preview()
        self.assertEqual(self.original['validation']['expires_at'], end.isoformat())
        self.execute()
        self.broker.quote.side_effect = lambda *a,**kw:quote(observed_at=self.now.isoformat(),
            trading_session='extended', session_start=self.now.isoformat(), session_end=(end+timedelta(hours=1)).isoformat())
        self.engine.step()
        self.assertFalse(self.broker.sent)
        self.assertIn('session changed', self.store.cycle(self.identity)['blocked'][0]['reason'])

    def test_expiry_counts_from_plan_observation_even_after_slow_preview(self):
        def delayed(intent):
            self.now += timedelta(seconds=9)
            return {'commission':1}
        self.broker.preview_order.side_effect = delayed
        self.preview()
        self.assertEqual(pe.date(self.original['validation']['expires_at']), NOW+timedelta(seconds=300))

    def test_trade_date_rollover_blocks(self):
        self.preview()
        with patch('paper_execution.broker_trade_date', return_value='2026-12-17'):
            with self.assertRaisesRegex(pe.TradingBlocked, 'expired'): self.execute()

    def test_new_preview_invalidates_old_confirmation_without_changing_revision(self):
        old = self.preview(); revision = self.store.control()['revision']
        self.preview()
        self.assertEqual(self.store.control()['revision'], revision)
        with self.assertRaisesRegex(pe.TradingBlocked, 'no longer current'): self.execute(old)
        self.assertFalse(self.broker.sent)

    def test_changed_fingerprint_requires_preview_and_does_not_rebuild(self):
        self.preview(); self.broker.hash = 'changed'
        with self.assertRaisesRegex(pe.TradingBlocked, 'inputs changed'): self.execute()
        self.assertEqual(self.broker.plan.call_count, 1)
        self.assertEqual(self.store.control()['state'], 'paused')

    def test_changed_cash_or_material_nav_requires_new_preview(self):
        for field in ('cash', 'nav'):
            with self.subTest(field=field):
                self.preview(); prior = self.broker.data[field]
                self.broker.data[field] = prior*.95
                with self.assertRaisesRegex(pe.TradingBlocked, 'changed'): self.execute()
                self.broker.data[field] = prior
        self.assertFalse(self.broker.sent)

    def test_spendable_funds_changes_resize_from_fresh_limits_without_rebuilding_allocation(self):
        for field in ('settled_cash', 'available_funds'):
            with self.subTest(field=field):
                self.preview(); self.broker.data[field] = 2000
                self.execute(); self.engine.step()
                self.assertEqual(len(self.broker.sent), 1)
                self.assertLessEqual(self.broker.sent[0]['quantity'], 8)
                # Resolve this synthetic working order before the next case.
                self.broker.data['orders'][0].update(status='Cancelled')
                self.engine.command('pause'); self.engine.reconcile()
                self.broker.sent.clear(); self.broker.data['orders'].clear()
                self.broker.data[field] = 117000

    def test_changed_holdings_are_reconciled_and_never_implicitly_reallocated(self):
        self.preview(); self.broker.data['positions'] = {'1':dict(conid=1, symbol='AAA', quantity=1)}
        with self.assertRaisesRegex(pe.TradingBlocked, 'holdings changed'): self.execute()
        self.assertFalse(self.broker.sent)

    def test_small_nav_movement_is_sized_from_fresh_snapshot(self):
        self.preview(); self.broker.data['nav'] *= .995
        self.execute(); self.engine.step()
        self.assertEqual(len(self.broker.sent), 1)
        self.assertLessEqual(self.broker.sent[0]['quantity'], self.original['preview_results'][0]['quantity'])

    def test_pause_stop_settings_and_restart_revoke_preview(self):
        for action in ('pause', 'stop', 'settings', 'restart'):
            with self.subTest(action=action):
                self.preview()
                if action == 'settings': self.store.configure({'min_trade_usd':350})
                elif action == 'restart': self.engine.startup()
                else: self.engine.command(action)
                with self.assertRaises(pe.TradingBlocked): self.execute()
        self.assertFalse(self.broker.sent)

    def test_changed_plan_payload_is_not_validated(self):
        self.preview()
        plan = copy.deepcopy(self.original); plan['rows'][0]['target_weight_mid'] = 99
        with self.store.db() as c: c.execute('UPDATE paper_cycles SET plan=? WHERE id=?', (pe.encode(plan), self.identity))
        with self.assertRaisesRegex(pe.TradingBlocked, 'validated preview'): self.execute()

    def test_activation_rechecks_expiry_inside_transaction(self):
        self.preview(); original = self.store.activate_preview
        def late(*args, **kwargs):
            self.now += timedelta(seconds=300)
            return original(*args, **kwargs)
        with patch.object(self.store, 'activate_preview', side_effect=late):
            with self.assertRaisesRegex(pe.TradingBlocked, 'expired'): self.execute()
        self.assertEqual(self.store.control()['state'], 'paused')

    def test_pause_during_reconciliation_preserves_new_control(self):
        self.preview(); original = self.broker.snapshot.side_effect
        def paused():
            self.engine.command('pause')
            return original()
        self.broker.snapshot.side_effect = paused
        with self.assertRaises(pe.TradingBlocked): self.execute()
        self.assertIn('Paused locally', self.store.control()['reason'])
        self.assertFalse(self.broker.sent)

    def test_exact_preview_can_be_consumed_only_once_even_after_lost_reply(self):
        self.preview(); self.execute()
        with self.assertRaises(pe.TradingBlocked): self.execute()
        self.engine.step(); self.engine.step()
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(self.store.status()['total_cycles'], 1)

    def test_two_simultaneous_claims_can_activate_the_preview_only_once(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        self.preview(); revision = self.store.control()['revision']; ready = threading.Barrier(2)
        def claim():
            ready.wait(timeout=5)
            try:
                self.store.activate_preview(self.identity, revision, self.broker.account, True, clock=lambda:self.now)
                return True
            except pe.TradingBlocked: return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _:claim(), range(2)))
        self.assertEqual(sorted(results), [False, True])
        self.engine.step(); self.assertEqual(len(self.broker.sent), 1)

    def test_permission_and_exact_account_are_still_required(self):
        self.preview(); self.broker.allowed = False
        with self.assertRaisesRegex(pe.TradingBlocked, 'permission'): self.execute()
        self.broker.allowed = True
        with self.assertRaisesRegex(pe.TradingBlocked, 'account'):
            self.engine.command('run', account='U12345', preview_id=self.identity)

    def test_changed_fee_and_market_checks_still_block(self):
        for change in ('commission', 'spread', 'price', 'stale', 'delayed', 'halted'):
            with self.subTest(change=change):
                self.broker.preview_order.return_value = {'commission':1}
                self.broker.quote.side_effect = lambda *a,**kw:quote(observed_at=self.now.isoformat())
                self.preview(); self.execute()
                if change == 'commission': self.broker.preview_order.side_effect = pe.TradingBlocked('Fees unavailable')
                else:
                    fields = {'spread':dict(ask=103), 'price':dict(bid=104,ask=104.01), 'stale':dict(observed_at=(self.now-timedelta(seconds=11)).isoformat()),
                              'delayed':dict(live=False), 'halted':dict(halted=True)}[change]
                    self.broker.quote.side_effect = lambda *a,**kw:quote(**{'observed_at':self.now.isoformat(), **fields})
                self.engine.step()
                self.assertFalse(self.broker.sent)
                self.assertTrue(self.store.cycle(self.identity)['blocked'])
                self.broker.preview_order.side_effect = None

    def test_connection_recovery_after_preview_needs_new_preview(self):
        self.preview(); self.engine._reconnected_at = self.now+timedelta(seconds=1)
        self.now += timedelta(seconds=2)
        with self.assertRaisesRegex(pe.TradingBlocked, 'connection changed'): self.execute()
        self.assertFalse(self.broker.sent)

    def test_preview_block_is_preserved_as_history_and_execution_gets_a_fresh_verdict(self):
        self.broker.quote.side_effect = lambda *a,**kw:quote(bid=99, ask=101, observed_at=self.now.isoformat())
        self.preview()
        self.assertEqual(self.original['preview_results'][0]['state'], 'blocked')
        self.assertEqual(len(self.original['preview_blocked']), 1)
        self.broker.quote.side_effect = lambda *a,**kw:quote(observed_at=self.now.isoformat())
        self.execute()
        self.assertEqual(self.store.cycle(self.identity)['blocked'], [])
        self.engine.step()
        current = self.store.cycle(self.identity)
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(current['blocked'], [])
        self.assertEqual(current['plan']['preview_blocked'], self.original['preview_blocked'])

    def test_quote_retry_budget_is_not_reset_between_preview_and_execute(self):
        self.store.configure({'quote_retries':1})
        fields = dict(trading_session='regular', session_start=quote()['session_start'], session_end=quote()['session_end'])
        self.broker.quote.side_effect = lambda *a,**kw:(_ for _ in ()).throw(pe.MissingQuote('missing sides: bid,ask', 1, fields))
        self.broker.pump = lambda seconds:setattr(self, 'now', self.now+timedelta(seconds=seconds))
        self.preview()
        self.assertEqual(self.original['rows'][0]['quote_attempts'], 1)
        self.broker.quote.reset_mock(); self.execute(); self.engine.step()
        current = self.store.cycle(self.identity)
        self.assertEqual(self.broker.quote.call_count, 1)
        self.assertIn('after 1 retry', current['blocked'][0]['reason'])
        self.assertFalse(self.broker.sent)

    def test_verified_sync_without_portfolio_changes_preserves_the_allocation(self):
        self.preview(); self.now += timedelta(seconds=20)
        self.engine.command('reconcile'); self.execute()
        self.assertEqual(self.broker.plan.call_count, 1)

    def test_started_cycle_cannot_cross_the_original_trading_date(self):
        self.preview(); self.execute()
        with patch('paper_execution.broker_trade_date', return_value='2026-12-17'): self.engine.step()
        self.assertFalse(self.broker.sent)
        self.assertIn('date or session changed', self.store.cycle(self.identity)['blocked'][0]['reason'])

    def test_queue_binds_exact_preview_and_rechecks_at_execution(self):
        self.preview()
        service = pe.PaperService(self.store, lambda:None)
        service.thread = SimpleNamespace(is_alive=lambda:True); service.owns_process = True
        revision = self.store.control()['revision']
        service.request('run', account=self.broker.account, expected_revision=revision, preview_id=self.identity)
        command = self.store.control()['command']; self.assertEqual(command['preview_id'], self.identity)
        self.now += timedelta(seconds=300)
        with self.assertRaisesRegex(pe.TradingBlocked, 'expired'): self.execute(command['preview_id'])
        self.assertFalse(self.broker.sent)


if __name__ == '__main__': unittest.main()
