"""Regular-session spread checks. Synthetic broker and disposable journal only."""
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest

from paper_execution import DEFAULTS, PaperEngine, PaperStore, TradingBlocked, evaluate_order, settings_patch
from test_paper_execution import NOW, quote, row, snapshot, begin_execution_fixture
from test_paper_working_orders import WorkingBroker


class SpreadChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = PaperStore(Path(temp.name) / "journal.db")
        self.b = WorkingBroker()
        self.b.rows = self.b.rows[:2]
        self.engine = PaperEngine(self.store, self.b, clock=lambda: self.b.now)
        self.engine.startup()
        self.store.configure(dict(schedule_mode="manual", spread_retries=2, spread_retry_minutes=2))
        self.wide = {"STK1"}
        self.changes = {}
        self.reads = []
        original = self.b.quote

        def prices(item, data, **kw):
            self.reads.append(item["symbol"])
            q = original(item, data, **kw)
            if item["symbol"] in self.wide:
                q.update(bid=99.62, ask=100.38)
            q.update(self.changes)
            return q
        self.b.quote = prices

    def execute(self):
        begin_execution_fixture(self.engine)
        self.engine.step()

    def advance(self, seconds):
        self.b.now += timedelta(seconds=seconds)
        self.engine.step()

    def plan(self):
        return self.store.status()["current_plan"]

    def test_bounds_and_session_limit(self):
        for key, value in [("spread_retries", -1), ("spread_retries", 1.5), ("spread_retries", 6),
                           ("spread_retry_minutes", 0), ("spread_retry_minutes", 1.5),
                           ("spread_retry_minutes", 31), ("regular_max_spread_pct", 1.1),
                           ("regular_max_spread_pct", 0), ("spread_retries", True)]:
            with self.subTest(key=key, value=value), self.assertRaises(TradingBlocked):
                settings_patch(DEFAULTS, {key:value})
        settings = settings_patch(DEFAULTS, dict(schedule_mode="manual", regular_max_spread_pct=.8))
        market = quote(bid=99.62, ask=100.38)
        args = dict(reserve=0, daily_used=0, fee=1, now=NOW)
        self.assertTrue(evaluate_order(row(), market, snapshot(), settings, **args))
        with self.assertRaisesRegex(TradingBlocked, "0.5%"):
            evaluate_order(row(), dict(market, trading_session="extended", regular_hours=False), snapshot(), settings, **args)
        self.assertEqual(DEFAULTS["spread_retries"], 0)
        self.assertIsNone(settings_patch(settings, {"regular_max_spread_pct":None})["regular_max_spread_pct"])

    def test_preview_never_queues_and_disabled_keeps_current_behavior(self):
        self.engine.command("preview")
        self.assertEqual(self.plan()["spread_retries"], [])
        self.assertEqual(len(self.plan()["blocked"]), 1)
        self.store.configure({"spread_retries":0})
        self.execute()
        self.assertFalse(self.plan()["spread_retries"])
        self.assertEqual(len(self.plan()["blocked"]), 1)

    def test_wait_does_not_hold_other_rows_then_claims_original_row_once(self):
        self.execute()
        self.assertEqual([o["symbol"] for o in self.b.sent], ["STK2"])
        self.assertEqual(self.plan()["spread_retries"][0]["attempt"], 1)
        self.assertEqual(self.plan()["blocked"], [])
        self.b.fill_order(0)
        self.wide.clear()
        self.advance(119)
        self.assertEqual(self.reads, ["STK1", "STK2"])
        self.advance(1)
        self.assertEqual([o["row_index"] for o in self.b.sent], [1,0])
        self.assertNotIn("spread_expires_at", self.b.sent[0])
        self.assertEqual(self.b.sent[1]["spread_expires_at"], (NOW + timedelta(seconds=240)).isoformat())
        self.assertEqual(self.plan()["spread_retries"], [])
        self.assertEqual(len(self.plan()["checks"]["0"]["previous_spreads"]), 1)
        self.b.fill_order(1)
        self.advance(1)
        self.assertEqual(self.plan()["state"], "completed")
        self.advance(300)
        self.assertEqual(len(self.b.sent), 2)

    def test_exhaustion_and_multiple_symbols(self):
        self.wide.add("STK2")
        self.execute()
        self.advance(120)
        self.assertEqual([r["attempt"] for r in self.plan()["spread_retries"]], [2,2])
        self.advance(120)
        self.assertEqual(self.plan()["state"], "completed")
        self.assertFalse(self.plan()["spread_retries"])
        self.assertEqual(len(self.plan()["blocked"]), 2)
        self.assertIn("2 spread rechecks", self.plan()["blocked"][0]["reason"])
        self.advance(120)
        self.assertEqual(len(self.reads), 6)
        self.assertFalse(self.b.sent)

    def test_other_blocks_cannot_queue_or_resubmit(self):
        self.changes.update(halted=True)
        self.execute()
        self.assertFalse(self.plan()["spread_retries"])
        self.assertEqual(len(self.plan()["blocked"]), 2)
        self.assertFalse(self.b.sent)

    def test_retry_revalidates_current_limits_and_session(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.wide.clear()
        self.changes.update(trading_session="extended", regular_hours=False)
        self.advance(120)
        self.assertFalse(self.b.sent)
        self.assertFalse(self.plan()["spread_retries"])

    def test_no_retry_after_session_closes(self):
        self.b.rows = self.b.rows[:1]
        self.changes["session_end"] = (NOW + timedelta(seconds=90)).isoformat()
        self.execute()
        self.assertFalse(self.plan()["spread_retries"])
        self.assertEqual(self.plan()["state"], "completed")

    def test_pause_discards_wait(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.engine.command("pause")
        self.wide.clear()
        self.advance(120)
        self.assertFalse(self.b.sent)
        self.assertEqual(self.plan()["state"], "abandoned")
        self.assertFalse(self.plan()["spread_retries"])

    def test_no_replay_after_uncertain_submission(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.wide.clear()
        self.b.fail_submit = True
        self.advance(120)
        self.assertEqual(self.store.orders()[0]["state"], "UNCERTAIN")
        self.assertFalse(self.plan()["spread_retries"])
        self.advance(120)
        self.assertEqual(len(self.b.sent), 1)

    def test_blank_snapshot_timeout_after_what_if_is_a_named_pause(self):
        self.store.configure({"snapshot_retries":0})
        self.wide.clear()
        def fail():
            raise TimeoutError()
        self.b.before_preview = lambda intent: setattr(self.b, "snapshot", fail)
        self.execute()
        self.assertEqual(self.plan()["state"], "abandoned")
        self.assertIn("timed out", self.plan()["interruption_reason"])
        self.assertIn("STK1", self.plan()["interruption_reason"])
        self.assertFalse(self.b.sent)

    def test_recheck_obeys_new_cash_and_runs_commission_again_before_submission(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.wide.clear()
        previews = []
        def check(intent):
            previews.append(intent)
            self.b.data.update(cash=0, settled_cash=0, available_funds=0)
        self.b.before_preview = check
        self.advance(120)
        self.assertEqual(len(previews), 1)
        self.assertFalse(self.b.sent)
        self.assertFalse(self.plan()["spread_retries"])
        self.assertIn("minimum", self.plan()["blocked"][0]["reason"])

    def test_recheck_does_not_replace_an_expired_or_changed_contract(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.wide.clear()
        self.changes["conid"] = 99
        self.advance(120)
        self.assertFalse(self.b.sent)
        self.assertFalse(self.plan()["spread_retries"])
        self.assertIn("same contract", self.plan()["blocked"][0]["reason"])

    def test_restart_never_rearms_a_waiting_trade(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.wide.clear()
        self.engine.startup()
        self.advance(120)
        self.assertFalse(self.b.sent)
        self.assertEqual(self.plan()["state"], "abandoned")
        self.assertFalse(self.plan()["spread_retries"])

    def test_changed_fingerprint_while_waiting_requires_rearm(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.wide.clear()
        self.b.hash = "changed"
        self.advance(120)
        self.assertFalse(self.b.sent)
        self.assertEqual(self.plan()["state"], "abandoned")

    def test_recheck_misses_window_after_long_sleep(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.wide.clear()
        self.advance(600)
        self.assertEqual(len(self.reads), 1)
        self.assertFalse(self.b.sent)
        self.assertEqual(self.plan()["state"], "completed")
        self.assertIn("expired", self.plan()["blocked"][0]["reason"])

    def test_wide_quote_returned_at_deadline_cannot_schedule_another_check(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        original = self.b.quote
        def slow_quote(*args, **kwargs):
            self.b.now += timedelta(seconds=1)
            return original(*args, **kwargs)
        self.b.quote = slow_quote
        self.advance(239)
        self.assertFalse(self.plan()["spread_retries"])
        self.assertIn("expired", self.plan()["blocked"][0]["reason"])
        self.wide.clear()
        self.advance(120)
        self.assertFalse(self.b.sent)

    def test_final_fingerprint_wait_cannot_claim_an_expired_recheck(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.wide.clear()
        original = self.b.fingerprint
        def delayed():
            if len(self.reads) == 2:
                self.b.now += timedelta(seconds=1)
            return original()
        self.b.fingerprint = delayed
        self.advance(239)
        self.assertFalse(self.store.orders())
        self.assertFalse(self.b.sent)
        self.assertEqual(self.plan()["state"], "completed")
        self.assertIn("expired", self.plan()["blocked"][0]["reason"])

    def test_reconnect_after_deadline_does_not_repeat_preflight(self):
        self.b.rows = self.b.rows[:1]
        self.execute()
        self.wide.clear()
        self.b.reconnect_for_snapshot = lambda:None
        self.engine._wait_for_snapshot = lambda seconds, revision:setattr(
            self.b, "now", self.b.now + timedelta(seconds=seconds))
        original = self.b.snapshot
        def timeout():
            self.b.snapshot = original
            raise TimeoutError()
        self.b.before_preview = lambda intent:setattr(self.b, "snapshot", timeout)
        self.advance(239)
        self.assertEqual(self.reads, ["STK1", "STK1"])
        self.assertFalse(self.store.orders())
        self.assertIn("expired", self.plan()["blocked"][0]["reason"])

    def test_waiting_row_obeys_slots_and_pause_during_recheck(self):
        self.store.configure({"max_working_orders":1, "order_timeout_seconds":600})
        self.execute()
        self.wide.clear()
        self.advance(120)
        self.assertEqual(self.reads, ["STK1","STK2"])
        self.b.fill_order(0)
        self.b.before_preview = lambda intent: self.engine.command("stop")
        self.advance(1)
        self.assertEqual(len(self.b.sent), 1)
        self.assertEqual(self.plan()["state"], "abandoned")
        self.assertTrue(self.store.control()["cancel_requested"])

    def test_cycle_timeout_after_five_fills_leaves_two_unsent_and_preserves_spread_block(self):
        self.b.rows = [dict(self.b.rows[0], symbol=f"STK{i}") for i in range(1,9)]
        self.wide = {"STK5"}
        self.store.configure({"spread_retries":0, "max_order_pct":1, "daily_turnover_pct":100, "snapshot_retries":0})
        self.b.after_submit = lambda order: self.b.fill_order(len(self.b.sent)-1)
        def fail():
            raise TimeoutError("TWS timed out while reading open orders.")
        def after_preview(intent):
            if intent["symbol"] == "STK7":
                self.b.snapshot = fail
        self.b.before_preview = after_preview
        self.execute()
        self.assertEqual(self.plan()["next_index"], 6)
        self.assertEqual(self.reads[-1], "STK7")
        self.assertEqual(self.plan()["checks"]["6"]["stage"], "complete")
        self.assertIn("STK7 was not submitted. TWS timed out while reading open orders.", self.plan()["interruption_reason"])
        self.assertEqual(self.plan()["blocked"][0]["symbol"], "STK5")
        self.assertEqual([o["state"] for o in self.store.orders()], ["FILLED"]*5)

    def test_bad_snapshot_while_rechecking_blocks_entire_cycle(self):
        self.wide.add("STK2")
        self.execute()
        self.wide.clear()
        self.b.before_preview = lambda intent: self.b.data.update(account="DU9999")
        self.advance(120)
        self.assertEqual(self.plan()["state"], "abandoned")
        self.assertFalse(self.b.sent)
        self.assertEqual(self.reads, ["STK1", "STK2", "STK1"])

    def test_regular_override_is_recorded_and_cannot_enable_extended_rechecks(self):
        self.b.rows = self.b.rows[:1]
        self.store.configure({"regular_max_spread_pct":.8})
        self.engine.command("preview")
        self.assertEqual(self.plan()["checks"]["0"]["max_spread_pct"], .8)
        self.assertEqual(self.plan()["preview_results"][0]["state"], "planned")
        self.changes.update(trading_session="extended", regular_hours=False)
        self.execute()
        self.assertFalse(self.plan()["spread_retries"])
        self.assertEqual(self.plan()["checks"]["0"]["max_spread_pct"], .5)
        self.assertFalse(self.b.sent)
