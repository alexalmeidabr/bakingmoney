import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from paper_execution import PaperStore, PaperEngine, PaperService, ExecutionLock, DEFAULTS, evaluate_order, schedule_slot, TradingBlocked, OrderNotSubmitted

NOW = datetime(2026, 12, 16, 15, 5, tzinfo=timezone.utc)


def execute_preview(engine, account):
    identity = engine.command('preview')
    return engine.command('run', account=account, expected_revision=engine.store.control()['revision'], preview_id=identity)


def begin_execution_fixture(engine):
    """Enter the low-level execution stage without spending preview quote budgets.

    Used by snapshot/retry/working-order unit fixtures. Public manual admission
    and reuse of validated previews are tested in test_paper_validated_preview.
    """
    import uuid
    return engine._begin(engine.reconcile(), 'fixture:'+uuid.uuid4().hex,
                         manual=engine.store.control()['state']=='paused')


def snapshot(**changes):
    return dict(account='DU12345', nav=117000, cash=117000, settled_cash=117000,
                available_funds=117000, positions={}, orders=[], fills=[], observed_at=NOW.isoformat(), **changes)


def row(**changes):
    return dict(symbol='AAA', action='Add', allocation_status='ready', target_weight_mid=8,
                linear_effective_cap=10, current_price=100, **changes)


def quote(**changes):
    result = dict(conid=1, symbol='AAA', sec_type='STK', currency='USD', bid=99.99, ask=100,
                  observed_at=NOW.isoformat(), live=True, halted=False, regular_hours=True, min_tick=.01,
                  trading_session='regular', session_allowed=True,
                  session_start='2026-12-16T14:30:00+00:00', session_end='2026-12-16T21:00:00+00:00')
    result.update(changes)
    return result


class PolicyTests(unittest.TestCase):
    def test_manual_schedule_never_produces_an_automatic_slot(self):
        from paper_execution import settings_patch
        settings = settings_patch(DEFAULTS, {'schedule_mode': 'manual'})
        self.assertIsNone(schedule_slot(NOW, settings))

    def test_schedule_is_configurable_and_dst_aware(self):
        self.assertIsNotNone(schedule_slot(NOW, DEFAULTS))
        self.assertIsNone(schedule_slot(NOW, {**DEFAULTS, 'minutes_after_open': 60}))
        summer = datetime(2026, 6, 16, 14, 5, tzinfo=timezone.utc)
        self.assertIsNotNone(schedule_slot(summer, DEFAULTS))
        self.assertNotEqual(schedule_slot(NOW, {**DEFAULTS, 'schedule_mode': 'interval', 'interval_minutes': 15}),
                            schedule_slot(NOW.replace(minute=20), {**DEFAULTS, 'schedule_mode': 'interval', 'interval_minutes': 15}))

    def test_whole_share_cash_and_position_caps(self):
        intent = evaluate_order(row(), quote(), snapshot(), DEFAULTS, reserve=1000, daily_used=0, fee=1, now=NOW)
        self.assertEqual(intent['side'], 'BUY')
        self.assertLessEqual(intent['quantity'] * intent['limit_price'] + 1 + 100 + 1000, 117000)
        self.assertLessEqual(intent['quantity'] * intent['limit_price'], 9360)
        self.assertEqual(intent['quantity'], int(intent['quantity']))

    def test_cash_must_be_settled_not_projected_sale_proceeds(self):
        data = snapshot(); data.update(cash=200, settled_cash=200, available_funds=200)
        with self.assertRaises(TradingBlocked):
            evaluate_order(row(), quote(), data, DEFAULTS, reserve=100, daily_used=0, fee=1, now=NOW)

    def test_rejects_bad_price_account_instrument_and_market(self):
        for changes in ({'live': False}, {'regular_hours': False}, {'halted': True}, {'ask': 120},
                        {'observed_at': '2020-01-01T00:00:00+00:00'}, {'currency': 'EUR'}, {'sec_type': 'OPT'}):
            with self.subTest(changes=changes), self.assertRaises(TradingBlocked):
                evaluate_order(row(), quote(**changes), snapshot(), DEFAULTS, reserve=0, daily_used=0, fee=1, now=NOW)
        data = snapshot(); data['account'] = 'U12345'
        with self.assertRaises(TradingBlocked):
            evaluate_order(row(), quote(), data, DEFAULTS, reserve=0, daily_used=0, fee=1, now=NOW)


class FakeBroker:
    account, client_id, allowed = 'DU12345', 21, True
    def __init__(self):
        self.data = snapshot()
        self.sent, self.cancelled = [], []
        self.fail_submit = False
        self.hash = 'frozen'
    def snapshot(self): return json.loads(json.dumps(self.data))
    def fingerprint(self): return self.hash
    def plan(self, data, *, trading_session='regular'):
        return dict(account=self.account, fingerprint=self.hash, observed_at=NOW.isoformat(), rows=[row()],
                    summary={'linear_summary': {'protected_cash_after_release': 1000}})
    def quote(self, item, data, *, trading_session='regular'): return quote()
    def preview_order(self, intent): return {'commission': 1}
    def submit(self, intent):
        self.sent.append(dict(intent))
        if self.fail_submit: raise TimeoutError('unknown broker outcome')
        order = dict(intent, status='Submitted', filled=0, perm_id=123, order_id=7)
        self.data['orders'] = [order]
        return order
    def cancel(self, order): self.cancelled.append(order['ref']); return True
    def pump(self, seconds): pass
    def close(self): pass


class EngineTests(unittest.TestCase):
    def test_reconnect_recovers_a_fill_persisted_before_snapshot_update(self):
        from datetime import timedelta
        self.arm_and_run()
        baseline = self.store.control()['last_snapshot']
        order = self.broker.sent[0]
        filled = order['quantity']
        self.broker.data['orders'][0].update(status='Filled', filled=filled)
        self.broker.data['positions'] = {'1': dict(conid=1, quantity=filled)}
        self.broker.data['fills'] = [dict(exec_id='persisted', ref=order['ref'], account=order['account'],
            client_id=21, perm_id=123, conid=1, quantity=filled, cum_qty=filled, price=100,
            commission=1, time=(NOW + timedelta(seconds=1)).isoformat())]
        self.store.fill(self.broker.data['fills'][0])
        # A new engine and another connection both receive the same execution.
        for _ in range(2):
            self.engine = PaperEngine(self.store, self.broker, clock=lambda: NOW)
            self.engine.reconcile()
        self.assertEqual(self.store.orders()[0]['state'], 'FILLED')
        self.assertEqual(self.store.status()['total_fills'], 1)
        self.assertEqual(self.store.control()['last_snapshot']['positions']['1']['quantity'], filled)
        self.assertEqual(len(self.broker.sent), 1)
        self.assertNotEqual(baseline, self.store.control()['last_snapshot'])

    def test_pause_reason_is_retained_on_the_interrupted_cycle(self):
        self.arm_and_run()
        identity = self.store.control()['last_cycle_id']
        self.store.pause('Broker evidence differs; reconcile before continuing.')
        self.engine.startup()
        self.assertEqual(self.store.cycle(identity)['plan']['interruption_reason'],
                         'Broker evidence differs; reconcile before continuing.')
        self.assertEqual(self.store.status()['current_plan']['interruption_reason'],
                         'Broker evidence differs; reconcile before continuing.')

    def test_legacy_snapshot_accounts_for_old_fills_only_once(self):
        from datetime import timedelta
        self.arm_and_run()
        order = self.broker.sent[0]
        filled = order['quantity']
        fill = dict(exec_id='historical', ref=order['ref'], account=order['account'], client_id=21,
            perm_id=123, conid=1, quantity=filled, cum_qty=filled, price=100, commission=1,
            time=(NOW - timedelta(seconds=1)).isoformat())
        self.store.fill(fill)
        previous = self.store.control()['last_snapshot']
        previous.pop('execution_totals', None)
        previous['positions'] = {'1': dict(conid=1, quantity=filled)}
        self.store.change(lambda v: v.update(last_snapshot=previous))
        self.broker.data.update(positions=previous['positions'], fills=[fill])
        self.broker.data['orders'][0].update(status='Filled', filled=filled)
        with self.assertRaisesRegex(TradingBlocked, 'Review broker holdings'):
            self.engine.reconcile()
        control = self.store.control()
        self.engine.command('recover', account=self.broker.account, expected_revision=control['revision'],
                            recovery_id=control['baseline_recovery']['id'])
        for _ in range(2): self.engine.reconcile()
        self.assertEqual(self.store.status()['total_fills'], 1)
        self.assertEqual(self.store.control()['last_snapshot']['execution_totals'], {'1': filled})

    def test_position_mismatch_does_not_advance_the_execution_checkpoint(self):
        self.engine.reconcile()
        previous = self.store.control()['last_snapshot']
        self.broker.data['positions'] = {'1': dict(conid=1, quantity=7)}
        for _ in range(2):
            with self.assertRaisesRegex(TradingBlocked, 'holdings changed outside verified executions'):
                self.engine.reconcile()
            self.assertEqual(self.store.control()['last_snapshot'], previous)
        self.assertEqual(self.broker.sent, [])

    def assert_registration_superseded(self, action):
        revision = self.store.control()['revision']
        original_change = self.store.change
        interrupted = []
        def change_after_control_update(function, *args, **kwargs):
            if not interrupted:
                interrupted.append(True)
                if action == 'settings':
                    self.store.configure({'min_trade_usd': 400})
                else:
                    self.engine.command(action)
                interrupted.append(self.store.control())
            return original_change(function, *args, **kwargs)
        with mock.patch.object(self.store, 'change', side_effect=change_after_control_update):
            with self.assertRaisesRegex(TradingBlocked, 'newer control change'):
                self.engine._begin(snapshot(), 'preview:registration-race', preview=True,
                                   expected_revision=revision)
        result = self.store.status()
        self.assertEqual(result['control'], interrupted[1])
        self.assertFalse(result['activity']['working'])
        self.assertEqual(result['cycles'], [])
        self.assertEqual(self.broker.sent, [])
        self.engine.command('preview')
        self.assertEqual(self.store.control()['preparation']['status'], 'complete')
        self.assertFalse(self.store.status()['activity']['working'])

    def test_pause_before_preparation_registration_does_not_leave_ui_busy(self):
        self.assert_registration_superseded('pause')

    def test_stop_before_preparation_registration_does_not_leave_ui_busy(self):
        self.assert_registration_superseded('stop')

    def test_settings_before_preparation_registration_do_not_leave_ui_busy(self):
        self.assert_registration_superseded('settings')

    def test_preparation_reports_stages_and_saves_finished_timings(self):
        self.engine.command('preview')
        result = self.store.status()
        progress = result['control']['preparation']
        self.assertEqual(progress['status'], 'complete')
        self.assertEqual((progress['stage'], progress['completed'], progress['total']), ('order_checks', 1, 1))
        self.assertIn('order_checks', progress['timings_ms'])
        self.assertEqual(result['current_plan']['preparation_metrics']['status'], 'complete')
        self.assertEqual(self.broker.sent, [])

    def test_settings_change_aborts_preparation_before_creating_a_new_cycle(self):
        original=self.broker.plan
        def changed(data):
            self.store.configure({'min_trade_usd':400})
            return original(data)
        self.broker.plan=changed
        with self.assertRaisesRegex(TradingBlocked,'newer control change'):
            self.engine.command('preview')
        self.assertEqual(self.store.status()['cycles'],[])
        self.assertNotEqual(self.store.control().get('preparation',{}).get('status'),'running')

    def test_what_if_wait_cannot_make_an_expired_quote_a_planned_trade(self):
        from datetime import timedelta
        current=[NOW]
        self.engine.clock=lambda:current[0]
        def delayed(intent):
            current[0]+=timedelta(seconds=30)
            return {'commission':1}
        self.broker.preview_order=delayed
        self.engine.command('preview')
        result=self.store.status()['current_plan']['preview_results'][0]
        self.assertEqual(result['state'],'blocked')
        self.assertIn('quote is stale',result['reason'])
        self.assertEqual(self.broker.sent,[])

    def test_analysis_change_during_checks_marks_preview_incomplete(self):
        def changed(intent):
            self.broker.hash='new-analysis'
            return {'commission':1}
        self.broker.preview_order=changed
        with self.assertRaisesRegex(TradingBlocked,'Analysis changed'):
            self.engine.command('preview')
        self.assertEqual(self.store.status()['current_plan']['preview_status'],'incomplete')
        self.assertEqual(self.broker.sent,[])

    def test_worker_cancellation_preserves_the_newer_pause_reason(self):
        closed=threading.Event()
        self.broker.data['observed_at']=datetime.now(timezone.utc).isoformat()
        original=self.broker.plan
        def interrupted(data):
            self.store.pause('Newer user Pause', force=True)
            return original(data)
        self.broker.plan=interrupted
        self.broker.close=closed.set
        service=PaperService(self.store,lambda:self.broker)
        service.start();self.assertTrue(service.ready.wait(2))
        try:
            service.request('preview')
            self.assertTrue(closed.wait(7))
            self.assertEqual(self.store.control()['reason'],'Newer user Pause')
        finally: service.close()

    def test_scheduled_preparation_cancellation_keeps_newer_pause_reason(self):
        self.engine.command('arm',account=self.broker.account)
        original=self.broker.plan
        def interrupted(data):
            self.store.pause('Newer scheduled Pause',force=True)
            return original(data)
        self.broker.plan=interrupted
        self.assertFalse(self.engine.step())
        self.assertEqual(self.store.control()['reason'],'Newer scheduled Pause')
        self.assertEqual(self.broker.sent,[])

    def test_preview_persists_estimates_without_creating_broker_orders(self):
        self.engine.command('preview')
        current = self.store.status()['current_plan']
        self.assertEqual(current['preview_status'], 'complete')
        result = current['preview_results'][0]
        self.assertEqual((result['row_index'], result['state'], result['side']), (0, 'planned', 'BUY'))
        self.assertEqual((result['quantity'], result['limit_price']), (93, 100.1))
        self.assertAlmostEqual(result['estimated_value'], 9309.3)
        self.assertEqual(result['estimated_fee'], 1)
        self.assertEqual(current['orders'], [])
        self.assertEqual(self.broker.sent, [])
        self.assertEqual(self.store.orders(), [])

    def test_preview_records_later_check_failures_and_unfinished_rows(self):
        original = self.broker.plan
        def plan(data):
            value = original(data)
            value['rows'] = [row(), dict(row(), symbol='BBB')]
            return value
        self.broker.plan = plan
        def check(cycle, item, data, row_index=None):
            if item['symbol'] == 'AAA': raise TradingBlocked('Spread too wide')
            raise RuntimeError('Connection lost')
        self.engine._intent = check
        with self.assertRaisesRegex(RuntimeError, 'Connection lost'): self.engine.command('preview')
        current = self.store.status()['current_plan']
        self.assertEqual(current['preview_status'], 'incomplete')
        self.assertEqual(current['preview_results'], [dict(row_index=0, state='blocked', reason='Spread too wide')])
        self.assertEqual(self.store.orders(), [])

    def test_current_plan_and_its_orders_ignore_history_pagination(self):
        execute_preview(self.engine, self.broker.account)
        self.engine.step()
        cycle_id = self.store.control()['last_cycle_id']
        page = self.store.status(offset=100, limit=1)
        self.assertEqual(page['cycles'], [])
        self.assertEqual(page['orders'], [])
        self.assertEqual(page['current_plan']['id'], cycle_id)
        self.assertEqual(page['current_plan']['orders'][0]['row_index'], 0)
        self.assertEqual(page['current_plan']['orders'][0]['cycle_id'], cycle_id)

    def test_legacy_and_changed_preview_cannot_claim_current_readiness(self):
        plan = self.broker.plan(self.broker.data)
        self.store.new_cycle(plan, 'legacy', True)
        self.assertIsNone(self.store.status()['current_plan']['preview_status'])
        self.engine.command('preview')
        self.assertFalse(self.store.status()['current_plan']['stale'])
        self.store.configure({'min_trade_usd': 400})
        self.assertTrue(self.store.status()['current_plan']['stale'])

    def test_successful_read_commands_replace_old_pause_error_without_enabling_execution(self):
        for command in ('reconcile', 'preview'):
            with self.subTest(command=command):
                self.store.pause('Old missing balance error')
                revision = self.store.control()['revision']
                self.engine.command(command)
                control = self.store.control()
                self.assertEqual(control['state'], 'paused')
                self.assertEqual(control['revision'], revision)
                self.assertNotIn('Old missing balance error', control['reason'])
                self.assertEqual(control['last_snapshot']['nav'], 117000)
                self.assertEqual(self.broker.sent, [])

    def test_superseded_sync_does_not_replace_a_newer_pause_reason(self):
        original = self.broker.snapshot
        def snapshot_and_pause():
            self.store.pause('Newer Pause')
            return original()
        self.broker.snapshot = snapshot_and_pause
        # A newer control cancels the old sync before its snapshot is applied.
        with self.assertRaises(TradingBlocked): self.engine.command('reconcile')
        self.assertEqual(self.store.control()['reason'], 'Newer Pause')

    def test_manual_schedule_disables_arming_but_keeps_one_off_execution(self):
        self.store.configure({'schedule_mode': 'manual'})
        with self.assertRaises(TradingBlocked): self.engine.command('arm', account=self.broker.account)
        self.assertEqual(self.store.control()['state'], 'paused')
        execute_preview(self.engine, self.broker.account)
        self.engine.step()
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(self.store.control()['state'], 'manual')

    def test_activity_summary_includes_orders_outside_the_visible_history_page(self):
        self.arm_and_run()
        with self.store.db() as c:
            c.execute("UPDATE paper_orders SET created_at='2000-01-01T00:00:00+00:00'")
            c.execute("INSERT INTO paper_orders(id,ref,state,created_at) VALUES ('old','old','FILLED','2026-12-17T00:00:00+00:00')")
        status = self.store.status(limit=1)
        self.assertEqual(status['orders'][0]['state'], 'FILLED')
        self.assertEqual(status['activity']['pending_orders'], 1)
        self.assertTrue(status['activity']['working'])

    def test_manual_cycle_runs_from_paused_and_returns_to_paused_after_fill(self):
        execute_preview(self.engine, self.broker.account)
        self.assertEqual(self.store.control()['state'], 'manual')
        self.engine.step()
        self.assertEqual(len(self.broker.sent), 1)
        order = self.broker.data['orders'][0]
        qty = order['quantity']; order.update(status='Filled', filled=qty)
        self.broker.data['fills'] = [dict(exec_id='manual-fill', ref=order['ref'], account=order['account'],
            client_id=21, conid=1, quantity=qty, cum_qty=qty, price=100, commission=1, time=NOW.isoformat())]
        self.broker.data['positions'] = {'1': dict(conid=1, symbol='AAA', quantity=qty)}
        self.engine.step()
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertEqual(self.store.cycle(self.store.control()['last_cycle_id'])['state'], 'completed')
        self.engine.step()
        self.assertEqual(len(self.store.status()['cycles']), 1)
        self.assertEqual(len(self.broker.sent), 1)

    def test_manual_run_requires_permission_and_exact_account_confirmation(self):
        for account, allowed in [(None, True), ('U12345', True), (self.broker.account, False)]:
            with self.subTest(account=account, allowed=allowed):
                self.broker.allowed = allowed
                with self.assertRaises(TradingBlocked): self.engine.command('run', account=account)
                self.assertEqual(self.store.control()['state'], 'paused')
                self.assertEqual(self.store.status()['cycles'], [])
                self.assertEqual(self.broker.sent, [])

    def test_stop_during_manual_plan_preparation_cannot_enable_execution(self):
        original = self.broker.plan
        def delayed(data):
            self.engine.command('stop')
            return original(data)
        self.broker.plan = delayed
        with self.assertRaises(TradingBlocked): execute_preview(self.engine, self.broker.account)
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertTrue(self.store.control()['cancel_requested'])
        self.engine.step()
        self.assertEqual(self.broker.sent, [])

    def test_manual_run_outside_regular_hours_completes_without_orders(self):
        self.broker.quote = lambda *a: quote(regular_hours=False)
        execute_preview(self.engine, self.broker.account)
        self.engine.step()
        self.assertEqual(self.store.control()['state'], 'paused')
        cycle = self.store.cycle(self.store.control()['last_cycle_id'])
        self.assertEqual(cycle['state'], 'completed')
        self.assertTrue(cycle['blocked'])
        self.assertEqual(self.broker.sent, [])

    def test_restart_abandons_manual_authorization_without_submitting(self):
        execute_preview(self.engine, self.broker.account)
        self.engine.startup()
        self.engine.step()
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertEqual(self.store.cycle(self.store.control()['last_cycle_id'])['state'], 'abandoned')
        self.assertEqual(self.broker.sent, [])

    def test_run_now_preserves_already_enabled_automatic_mode(self):
        self.broker.plan = lambda d: dict(account=self.broker.account, fingerprint='frozen',
            observed_at=NOW.isoformat(), rows=[], summary={})
        self.engine.command('arm', account=self.broker.account)
        execute_preview(self.engine, self.broker.account)
        self.engine.step()
        self.assertEqual(self.store.control()['state'], 'running')
        self.assertEqual(self.store.cycle(self.store.control()['last_cycle_id'])['state'], 'completed')

    def test_verified_dur_account_can_execute_the_paper_plan(self):
        self.broker.account = 'DUR12345'
        self.broker.data['account'] = self.broker.account
        self.arm_and_run()
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(self.broker.sent[0]['account'], 'DUR12345')

    def test_maintenance_error_inside_admitted_engine_work_still_pauses(self):
        from request_concurrency import ActivityGate, MaintenanceBusy
        gate = ActivityGate()
        closed = threading.Event()
        self.broker.close = closed.set
        service = PaperService(self.store, lambda: self.broker, gate)
        def broken_step(engine, monitor=False): raise MaintenanceBusy('Failure inside admitted engine work')
        with mock.patch.object(PaperEngine, 'step', broken_step):
            try:
                service.start(); self.assertTrue(service.ready.wait(2))
                self.store.change(lambda v: v.update(state='running'))
                self.assertTrue(closed.wait(7))
                control = self.store.control()
                self.assertEqual(control['state'], 'paused')
                self.assertEqual(control['reason'], 'Failure inside admitted engine work')
                self.assertEqual(gate.active, 0)
            finally: service.close()

    def test_backup_export_defers_worker_without_pausing_or_abandoning_cycle(self):
        from request_concurrency import ActivityGate, MaintenanceBusy
        gate = ActivityGate()
        original_enter = gate.enter
        denied, stepped = threading.Event(), threading.Event()
        denials = []
        @contextmanager
        def observed_enter(*args, **kwargs):
            try:
                with original_enter(*args, **kwargs): yield
            except MaintenanceBusy:
                # Cross the idle-pump attempts and a full outer worker iteration.
                denials.append(True)
                if len(denials) >= 12: denied.set()
                raise
        gate.enter = observed_enter
        closed, created = [], []
        self.broker.close = lambda: closed.append(True)
        def factory():
            created.append(True)
            return self.broker
        def step(engine, monitor=False): stepped.set()
        service = PaperService(self.store, factory, gate)
        with mock.patch.object(PaperEngine, 'step', step):
            try:
                service.start(); self.assertTrue(service.ready.wait(2))
                self.store.change(lambda v: v.update(state='running'))
                self.assertTrue(stepped.wait(7))
                with original_enter(exclusive=True):
                    cycle_id = self.store.new_cycle({'rows': []}, 'export-overlap', False)
                    before = self.store.control()
                    events = self.store.status()['events']
                    stepped.clear()
                    self.assertTrue(denied.wait(7))
                    self.assertEqual(self.store.control(), before)
                    self.assertEqual(self.store.cycle(cycle_id)['state'], 'active')
                    self.assertEqual(self.store.status()['events'], events)
                    self.assertEqual(closed, [])
                self.assertTrue(stepped.wait(7))
                self.assertEqual(created, [True])
                self.assertEqual(self.store.control()['state'], 'running')
                self.assertEqual(self.store.cycle(cycle_id)['state'], 'active')
            finally: service.close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.store = PaperStore(Path(self.tmp.name) / 'test.db')
        self.broker = FakeBroker()
        self.engine = PaperEngine(self.store, self.broker, clock=lambda: NOW)
        self.engine.startup()
        clock = mock.patch('paper_execution.now_utc', return_value=NOW); clock.start(); self.addCleanup(clock.stop)
    def arm_and_run(self):
        self.engine.command('arm', account=self.broker.account)
        execute_preview(self.engine, self.broker.account)
        self.engine.step()

    def test_disabled_default_preview_never_submits(self):
        self.engine.command('preview')
        self.assertEqual(self.broker.sent, [])
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertEqual(len(self.store.status()['cycles']), 1)

    def test_write_ahead_and_uncertain_submission_never_replay(self):
        self.broker.fail_submit = True
        self.arm_and_run()
        self.assertEqual(len(self.broker.sent), 1)
        self.assertEqual(self.store.status()['orders'][0]['state'], 'UNCERTAIN')
        self.assertEqual(self.store.control()['state'], 'paused')
        self.engine.step()
        self.engine.startup()
        self.engine.step()
        self.assertEqual(len(self.broker.sent), 1)

    def test_duplicate_fills_are_idempotent_and_partial_cancel_is_retained(self):
        self.arm_and_run()
        order = self.broker.data['orders'][0]
        order.update(status='Submitted', filled=10)
        fill = dict(exec_id='exec1', ref=order['ref'], account=self.broker.account, client_id=21,
                    conid=1, quantity=10, cum_qty=10, price=100, commission=1, time=NOW.isoformat())
        self.broker.data.update(fills=[fill, fill], positions={'1': {'conid': 1, 'symbol': 'AAA', 'quantity': 10}})
        self.engine.step()
        self.engine.command('stop')
        self.engine.step()
        self.assertEqual(len(self.store.status()['fills']), 1)
        self.assertEqual(len(self.broker.cancelled), 1)
        self.assertNotIn(self.store.status()['orders'][0]['state'], ('FILLED', 'CANCELLED'))
        order['status'] = 'Cancelled'
        self.engine.step()
        saved = self.store.status()['orders'][0]
        self.assertEqual((saved['state'], saved['filled']), ('CANCELLED', 10))

    def test_restart_and_settings_changes_pause(self):
        self.engine.command('arm', account=self.broker.account)
        self.assertEqual(self.store.control()['state'], 'running')
        self.engine.startup()
        self.assertEqual(self.store.control()['state'], 'paused')
        self.engine.command('arm', account=self.broker.account)
        self.store.configure({'minutes_after_open': 90})
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertEqual(self.store.control()['settings']['minutes_after_open'], 90)

    def test_external_order_and_wrong_account_block(self):
        self.broker.data['orders'] = [dict(ref='manual', account=self.broker.account, status='Submitted')]
        with self.assertRaises(TradingBlocked): self.engine.command('arm', account=self.broker.account)
        self.assertEqual(self.broker.sent, [])
        self.broker.data = snapshot(); self.broker.data['account'] = 'U12345'
        with self.assertRaises(TradingBlocked): self.engine.command('arm', account=self.broker.account)

    def test_fingerprint_change_blocks_pending_plan(self):
        self.engine.command('arm', account=self.broker.account)
        execute_preview(self.engine, self.broker.account)
        self.broker.hash = 'changed'
        self.engine.step()
        self.assertEqual(self.broker.sent, [])
        self.assertEqual(self.store.control()['state'], 'paused')

    def test_single_process_lock(self):
        first = ExecutionLock(Path(self.tmp.name) / 'lock')
        second = ExecutionLock(Path(self.tmp.name) / 'lock')
        self.assertTrue(first.acquire()); self.addCleanup(first.close)
        self.assertFalse(second.acquire()); self.addCleanup(second.close)

    def test_idle_service_does_not_construct_a_broker_or_contact_tws(self):
        calls = []
        def factory():
            calls.append('connected')
            return self.broker
        service = PaperService(self.store, factory)
        try:
            service.start()
            self.assertTrue(service.ready.wait(2))
            self.assertEqual(calls, [])
        finally: service.close()

    def test_cash_is_rechecked_after_what_if_before_socket_submission(self):
        def what_if(intent):
            self.broker.data.update(cash=100, settled_cash=100, available_funds=100)
            return {'commission': 1}
        self.engine.command('arm', account=self.broker.account)
        identity = self.engine.command('preview')
        self.engine.command('run', account=self.broker.account, preview_id=identity)
        self.broker.preview_order = what_if
        self.engine.step()
        self.assertEqual(self.broker.sent, [])

    def test_stop_cancels_owned_order_even_when_external_order_is_open(self):
        self.arm_and_run()
        self.broker.data['orders'].append(dict(ref='manual', account=self.broker.account, status='Submitted'))
        self.engine.command('stop')
        self.engine.step()
        self.assertEqual(self.broker.cancelled, [self.broker.sent[0]['ref']])

    def test_terminal_status_and_filled_quantity_never_regress_on_stale_callbacks(self):
        self.arm_and_run()
        submitted = dict(self.broker.data['orders'][0])
        complete = dict(submitted, status='Filled', filled=submitted['quantity'])
        self.broker.data['orders'] = [complete, submitted]
        self.engine.step()
        order = self.store.status()['orders'][0]
        self.assertEqual(order['state'], 'FILLED')
        self.assertEqual(order['filled'], order['quantity'])

    def test_preview_cannot_orphan_an_active_execution_cycle(self):
        self.engine.command('arm', account=self.broker.account)
        execute_preview(self.engine, self.broker.account)
        identity = self.store.control()['last_cycle_id']
        with self.assertRaises(TradingBlocked): self.engine.command('preview')
        self.assertEqual(self.store.control()['last_cycle_id'], identity)

    def test_corrected_execution_is_not_silently_counted_twice(self):
        self.arm_and_run()
        order = self.broker.sent[0]
        fill = dict(exec_id='same', ref=order['ref'], account=order['account'], client_id=21,
                    conid=1, quantity=1, cum_qty=1, price=100, commission=1, time=NOW.isoformat())
        self.store.fill(fill)
        with self.assertRaises(TradingBlocked): self.store.fill(dict(fill, quantity=2, cum_qty=2))
        self.assertEqual(self.store.status()['fills'][0]['quantity'], 1)

    def test_captured_enable_cannot_override_a_later_stop(self):
        revision = self.store.control()['revision']
        self.engine.command('stop')
        with self.assertRaises(TradingBlocked):
            self.engine.command('arm', account=self.broker.account, expected_revision=revision)
        self.assertEqual(self.store.control()['state'], 'paused')
        self.assertTrue(self.store.control()['cancel_requested'])

    def test_definite_no_submission_is_rejected_not_permanently_uncertain(self):
        def not_sent(intent): raise OrderNotSubmitted('Quote expired before the socket boundary.')
        self.broker.submit = not_sent
        self.arm_and_run()
        self.assertEqual(self.store.status()['orders'][0]['state'], 'REJECTED')
        self.assertEqual(self.store.orders(active=True), [])
        self.engine.command('arm', account=self.broker.account)
        self.assertEqual(self.store.control()['state'], 'running')

    def test_broker_order_price_or_persistent_identity_change_pauses(self):
        self.arm_and_run()
        self.broker.data['orders'][0]['limit_price'] = 200
        with self.assertRaises(TradingBlocked): self.engine.reconcile()
        self.assertEqual(self.store.control()['state'], 'paused')

    def test_actual_improved_sell_fills_count_toward_gross_turnover(self):
        self.broker.data['positions'] = {'1': {'conid': 1, 'symbol': 'AAA', 'quantity': 300}}
        original_plan = self.broker.plan
        def sell_plan(data):
            plan = original_plan(data); plan['rows'][0]['action'] = 'Trim'; return plan
        self.broker.plan = sell_plan
        self.arm_and_run()
        order = self.store.status()['orders'][0]
        self.assertEqual(order['side'], 'SELL')
        self.store.update_order(order['ref'], state='FILLED', filled=order['quantity'])
        self.store.fill(dict(exec_id='real-price', ref=order['ref'], account=order['account'], client_id=21,
                            conid=1, quantity=order['quantity'], cum_qty=order['quantity'], price=105, commission=1, time=NOW.isoformat()))
        self.assertEqual(self.store.daily_used(NOW), order['quantity'] * 105)

    def test_worker_cannot_execute_an_enable_captured_before_stop(self):
        entered, release, completed = threading.Event(), threading.Event(), threading.Event()
        original = PaperEngine.command
        def delayed(engine, name, *args, **kwargs):
            if name == 'arm':
                entered.set()
                release.wait(3)
            try: return original(engine, name, *args, **kwargs)
            finally: completed.set()
        original_snapshot = self.broker.snapshot
        def fresh_snapshot():
            data = original_snapshot(); data['observed_at'] = datetime.now(timezone.utc).isoformat(); return data
        self.broker.snapshot = fresh_snapshot
        service = PaperService(self.store, lambda: self.broker)
        with mock.patch.object(PaperEngine, 'command', delayed):
            try:
                service.start(); self.assertTrue(service.ready.wait(2))
                service.request('arm', account=self.broker.account, expected_revision=self.store.control()['revision'])
                self.assertTrue(entered.wait(7))
                service.request('stop'); release.set()
                self.assertTrue(completed.wait(2))
                self.assertFalse(any(e['kind'] == 'enabled' for e in self.store.status()['events']))
                self.assertEqual(self.broker.sent, [])
            finally: release.set(); service.close()

    def test_completed_schedule_slot_does_not_rebuild_the_same_plan(self):
        calls = []
        original = self.broker.plan
        def empty_plan(data):
            calls.append('plan')
            plan = original(data); plan['rows'] = []; return plan
        self.broker.plan = empty_plan
        self.engine.command('arm', account=self.broker.account)
        self.engine.step(); self.engine.step()
        self.assertEqual(calls, ['plan'])

    def test_completed_missing_ids_require_verified_permanent_identity(self):
        self.arm_and_run()
        original = dict(self.broker.data['orders'][0])
        for changes in ({'perm_id': 999}, {'perm_id': None}, {'identity_source': 'api'},
                        {'client_id': 22}, {'client_id': 0}, {'order_id': 0}):
            with self.subTest(changes=changes):
                self.broker.data['orders'] = [dict(original, status='Cancelled', client_id=None,
                    order_id=None, identity_source='completed') | changes]
                with self.assertRaises(TradingBlocked): self.engine.reconcile()
                self.assertEqual(self.store.orders()[0]['state'], 'SUBMITTED')
                self.assertEqual(self.store.orders()[0]['order_id'], 7)

    def test_execution_permanent_id_proves_completed_uncertain_submission(self):
        self.broker.fail_submit = True
        self.arm_and_run()
        intent = self.broker.sent[0]
        quantity = intent['quantity']
        self.broker.data['orders'] = [dict(intent, status='Filled', filled=quantity,
            client_id=None, order_id=None, perm_id=123, identity_source='completed')]
        self.broker.data['fills'] = [dict(exec_id='after-reconnect', ref=intent['ref'],
            account=intent['account'], client_id=21, perm_id=123, conid=1, quantity=quantity,
            cum_qty=quantity, price=100, commission=1, time=NOW.isoformat())]
        self.broker.data['positions'] = {'1': dict(conid=1, symbol='AAA', quantity=quantity)}
        self.engine.reconcile()
        saved = self.store.orders()[0]
        self.assertEqual((saved['state'], saved['filled'], saved['perm_id']), ('FILLED', quantity, 123))
        self.assertIsNone(saved['order_id'])
        self.assertEqual(len(self.broker.sent), 1)


if __name__ == '__main__': unittest.main()
