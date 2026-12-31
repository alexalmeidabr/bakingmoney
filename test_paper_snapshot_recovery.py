"""Snapshot recovery against a synthetic broker and a temporary journal."""
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from paper_execution import DEFAULTS, PaperEngine, PaperStore, PreparationSuperseded, TradingBlocked, settings_patch
from test_paper_execution import begin_execution_fixture
from test_paper_working_orders import WorkingBroker


class SnapshotRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = PaperStore(Path(temp.name) / "test.db")
        self.b = WorkingBroker()
        self.b.rows = self.b.rows[:2]
        self.engine = PaperEngine(self.store, self.b, clock=lambda:self.b.now)
        self.engine.startup()
        self.store.configure(dict(schedule_mode="manual", daily_turnover_pct=100, max_order_pct=1))
        self.waits, self.progress, self.previews = [], [], []
        self.b.reconnect_for_snapshot = Mock()
        self.b.before_preview = lambda intent:self.previews.append(intent["symbol"])
        self.engine._wait_for_snapshot = self.wait
        self.original = self.b.snapshot
        self.b.quote = Mock(wraps=self.b.quote)

    def wait(self, seconds, revision):
        self.progress.append(self.store.control()["snapshot_retry"])
        self.waits.append(seconds)
        self.b.now += timedelta(seconds=seconds)

    def execute(self):
        begin_execution_fixture(self.engine)
        self.engine.step()

    def plan(self):
        return self.store.status()["current_plan"]

    def fail_reads(self, predicate, error=TimeoutError):
        def read():
            if predicate():
                self.b.now += timedelta(seconds=15)
                raise error()
            return self.original()
        self.b.snapshot = read

    def test_bounds_and_disable(self):
        self.assertEqual(DEFAULTS["snapshot_retries"],3)
        for key,value in [("snapshot_retries", -1), ("snapshot_retries", 4), ("snapshot_retries", True),
                          ("snapshot_retry_seconds", .5), ("snapshot_retry_seconds", 31), ("snapshot_retries", 1.5)]:
            with self.subTest(key=key,value=value), self.assertRaises(TradingBlocked):
                settings_patch(DEFAULTS,{key:value})
        self.store.configure({"snapshot_retries":0})
        self.fail_reads(lambda:bool(self.previews))
        self.execute()
        self.assertFalse(self.waits)
        self.assertEqual(self.plan()["state"],"abandoned")

    def test_timeout_after_five_fills_refreshes_quote_and_fee_and_continues(self):
        self.b.rows = [dict(self.b.rows[0], symbol=f"STK{i}") for i in range(1,8)]
        self.b.after_submit = lambda order:self.b.fill_order(len(self.b.sent)-1)
        self.fail_reads(lambda:len(self.previews)==6 and not self.waits)
        self.execute()
        symbols = [r["symbol"] for r in self.b.rows]
        self.assertEqual(self.previews, symbols[:6]+symbols[5:])
        self.assertEqual(self.b.quote.call_count,8)
        prior = self.plan()["checks"]["5"]["previous_preflights"][0]
        self.assertLess(prior["checked_at"], self.plan()["checks"]["5"]["checked_at"])
        self.assertEqual([o["symbol"] for o in self.b.sent], symbols)
        self.assertEqual(len(self.store.status()["fills"]),7)
        self.assertEqual(self.plan()["state"],"completed")
        self.assertEqual(self.waits,[2])
        self.assertEqual(self.progress[0]["attempt"],1)
        self.assertIn("STK6",self.progress[0]["context"])
        self.assertFalse(self.store.control().get("snapshot_retry"))

    def test_same_row_cannot_keep_resetting_its_budget(self):
        self.store.configure({"snapshot_retry_seconds":4})
        self.fail_reads(lambda:len(self.previews)>len(self.waits))
        self.execute()
        self.assertEqual(self.waits,[4,4,4])
        self.assertEqual(self.previews,["STK1"]*4)
        self.assertFalse(self.b.sent)
        self.assertEqual(self.plan()["state"],"abandoned")
        self.assertIn("3 retries",self.plan()["interruption_reason"])
        self.assertFalse(self.store.control().get("snapshot_retry"))

    def test_after_submission_recovers_fills_without_resending(self):
        self.b.after_submit = lambda order:self.b.fill_order(len(self.b.sent)-1)
        self.fail_reads(lambda:len(self.b.sent)==1 and not self.waits)
        self.execute()
        self.assertEqual(self.waits,[2])
        self.assertEqual([o["symbol"] for o in self.b.sent],["STK1","STK2"])
        self.assertEqual(len(self.store.status()["fills"]),2)
        self.assertEqual(self.plan()["state"],"completed")

    def test_missing_order_after_reconnect_stays_reserved(self):
        self.fail_reads(lambda:bool(self.b.sent) and not self.waits)
        self.b.reconnect_for_snapshot.side_effect=lambda:self.b.data["orders"].clear()
        self.execute()
        self.assertEqual(len(self.b.sent),1)
        self.assertEqual(self.store.orders(active=True)[0]["state"],"UNCERTAIN")
        self.assertGreater(self.store.buy_commitments(self.b.account),0)
        self.assertEqual(self.plan()["state"],"abandoned")

    def test_no_retry_of_uncertain_submit(self):
        self.b.fail_submit=True
        self.execute()
        self.assertEqual(len(self.b.sent),1)
        self.assertFalse(self.waits)
        self.assertEqual(self.store.orders()[0]["state"],"UNCERTAIN")

    def test_stop_during_backoff_wins(self):
        self.fail_reads(lambda:bool(self.previews))
        self.engine._wait_for_snapshot=lambda *_:self.engine.command("stop")
        self.execute()
        self.b.reconnect_for_snapshot.assert_not_called()
        self.assertFalse(self.b.sent)
        self.assertTrue(self.store.control()["cancel_requested"])
        self.assertIn("Stopped locally",self.store.control()["reason"])
        self.assertFalse(self.store.control().get("snapshot_retry"))

    def test_invalid_broker_identity_cannot_resume(self):
        self.fail_reads(lambda:bool(self.previews) and not self.waits)
        self.b.reconnect_for_snapshot.side_effect=lambda:self.b.data.update(account="DU9999")
        self.execute()
        self.assertEqual(self.waits,[2])
        self.assertFalse(self.b.sent)
        self.assertEqual(self.plan()["state"],"abandoned")

    def test_reconnect_timeout_counts_against_same_budget(self):
        self.fail_reads(lambda:bool(self.previews) and not self.waits)
        self.b.reconnect_for_snapshot.side_effect=[TimeoutError(),ConnectionRefusedError(),None]
        self.execute()
        self.assertEqual(self.waits,[2,2,2])
        self.assertEqual(len(self.b.sent),2)

    def test_changed_fingerprint_requires_new_preview(self):
        self.fail_reads(lambda:bool(self.previews) and not self.waits)
        self.b.reconnect_for_snapshot.side_effect=lambda:setattr(self.b,"hash","new")
        self.execute()
        self.assertFalse(self.b.sent)
        self.assertEqual(self.plan()["state"],"abandoned")

    def test_sync_transient_read_never_submits(self):
        self.fail_reads(lambda:not self.waits,ConnectionResetError)
        self.engine.command("reconcile")
        self.assertEqual(self.waits,[2])
        self.assertFalse(self.b.sent)
        self.assertEqual(self.store.control()["state"],"paused")
        self.assertFalse(self.store.control().get("snapshot_retry"))

    def test_invalid_snapshot_is_not_a_transport_failure(self):
        self.fail_reads(lambda:bool(self.previews),ValueError)
        self.execute()
        self.assertFalse(self.waits)
        self.assertFalse(self.b.sent)
        self.assertEqual(self.plan()["state"],"abandoned")

    def test_disconnect_then_recovered_wide_spread_does_not_use_pre_timeout_quote(self):
        self.fail_reads(lambda:bool(self.previews) and not self.waits, ConnectionResetError)
        original = self.b.quote
        def reprice(item,data,**kwargs):
            q = original(item,data,**kwargs)
            if item["symbol"] == "STK1" and self.waits:
                q.update(bid=99.6, ask=100.4)
            return q
        self.b.quote = reprice
        self.execute()
        self.assertIn("spread", self.plan()["blocked"][0]["reason"])
        self.assertEqual([o["symbol"] for o in self.b.sent],["STK2"])

    def test_recovered_balance_reaches_next_row_even_when_repriced_row_blocks(self):
        self.fail_reads(lambda:bool(self.previews) and not self.waits)
        self.b.reconnect_for_snapshot.side_effect = lambda:self.b.data.update(
            cash=1600, settled_cash=1600, available_funds=1600)
        self.b.before_preview = lambda intent:self.previews.append((intent["symbol"],intent["quantity"]))
        original = self.b.quote
        def reprice(item,data,**kwargs):
            q = original(item,data,**kwargs)
            if item["symbol"] == "STK1" and self.waits:
                q.update(bid=99.6, ask=100.4)
            return q
        self.b.quote = reprice
        self.execute()
        self.assertEqual(self.previews, [("STK1",11),("STK2",5)])
        self.assertEqual([(o["symbol"],o["quantity"]) for o in self.b.sent], [("STK2",5)])

    def test_spread_delay_does_not_reset_snapshot_budget_for_the_same_row(self):
        self.b.rows = self.b.rows[:1]
        self.store.configure(dict(snapshot_retries=1, spread_retries=1, spread_retry_minutes=1))
        self.fail_reads(lambda:len(self.previews)>len(self.waits))
        original = self.b.quote
        def reprice(*args, **kwargs):
            q = original(*args, **kwargs)
            if original.call_count == 2:
                q.update(bid=99.6, ask=100.4)
            return q
        self.b.quote = reprice
        self.execute()
        self.assertEqual(len(self.plan()["spread_retries"]),1)
        self.b.now += timedelta(minutes=1)
        self.engine.step()
        self.assertEqual(self.waits,[2])
        self.b.reconnect_for_snapshot.assert_called_once()
        self.assertIn("exhausted",self.plan()["interruption_reason"])
        self.assertFalse(self.b.sent)

    def test_settings_change_during_reconnect_revokes_cycle(self):
        self.fail_reads(lambda:bool(self.previews) and not self.waits)
        self.b.reconnect_for_snapshot.side_effect=lambda:self.store.configure({"max_order_pct":.5})
        self.execute()
        self.assertEqual(self.waits,[2])
        self.assertFalse(self.b.sent)
        self.assertIn("settings changed",self.store.control()["reason"])
        self.assertFalse(self.store.control().get("snapshot_retry"))

    def test_snapshot_recovery_cannot_cross_the_original_session_end(self):
        original = self.b.quote
        end = self.b.now + timedelta(seconds=10)
        self.b.quote = lambda *a,**kw:dict(original(*a,**kw),session_end=end.isoformat())
        self.fail_reads(lambda:bool(self.previews) and not self.waits)
        self.execute()
        self.assertIn("session ended",self.plan()["interruption_reason"])
        self.assertFalse(self.b.sent)

    def test_after_submission_exhaustion_preserves_claim_and_does_not_try_next_row(self):
        self.store.configure({"snapshot_retries":1})
        self.fail_reads(lambda:bool(self.b.sent))
        self.execute()
        self.assertEqual(self.waits,[2])
        self.assertEqual(self.plan()["state"],"abandoned")
        self.assertEqual(self.plan()["next_index"],1)
        self.assertEqual(len(self.b.sent),1)
        self.assertEqual(self.store.orders(active=True)[0]["ref"],self.b.sent[0]["ref"])
        self.assertGreater(self.store.buy_commitments(self.b.account),0)
        self.b.snapshot=self.original
        self.engine.step()
        self.assertEqual(len(self.b.sent),1)

    def test_shutdown_interrupts_retry_wait_and_clears_progress(self):
        del self.engine._wait_for_snapshot
        self.fail_reads(lambda:bool(self.previews))
        self.engine.stop_event.wait=lambda delay:self.engine.stop_event.set()
        self.execute()
        self.assertFalse(self.store.control().get("snapshot_retry"))
        self.b.reconnect_for_snapshot.assert_not_called()
        self.assertFalse(self.b.sent)
        self.assertEqual(self.plan()["state"],"abandoned")

    def test_pause_between_attempts_prevents_reconnect(self):
        self.fail_reads(lambda:bool(self.previews))
        self.engine._wait_for_snapshot=lambda *_:self.engine.command("pause")
        self.execute()
        self.assertFalse(self.b.sent)
        self.b.reconnect_for_snapshot.assert_not_called()
        self.assertFalse(self.store.control().get("snapshot_retry"))
        self.assertIn("Paused locally",self.store.control()["reason"])

    def test_timeout_from_what_if_never_triggers_snapshot_retry(self):
        self.b.preview_order = Mock(side_effect=TimeoutError("what-if failed"))
        self.execute()
        self.assertFalse(self.b.sent)
        self.b.reconnect_for_snapshot.assert_not_called()
        self.assertEqual(self.plan()["state"],"abandoned")

    def test_paused_monitor_settings_change_clears_retry_even_when_reason_is_unchanged(self):
        # The monitor may already be paused because of a prior settings edit.
        self.fail_reads(lambda:True)
        self.engine._wait_for_snapshot = lambda *_:self.store.configure({"snapshot_retries":0})
        with self.assertRaises(PreparationSuperseded):
            self.engine.reconcile(strict=False)
        self.assertFalse(self.store.control().get("snapshot_retry"))
        self.assertFalse(self.store.status()["activity"]["working"])
        self.b.reconnect_for_snapshot.assert_not_called()

    def test_snapshot_from_before_reconnect_is_rejected_even_inside_age_limit(self):
        old = self.original()
        def read():
            if not self.previews:
                return self.original()
            if not self.waits:
                raise TimeoutError()
            return old
        self.b.snapshot = read
        self.execute()
        self.assertFalse(self.b.sent)
        self.assertEqual(self.plan()["state"],"abandoned")
        self.assertFalse(any(e["kind"] == "snapshot_recovered" for e in self.store.status()["events"]))

    def test_quote_from_before_reconnect_cannot_be_used_for_a_second_preflight(self):
        original = self.b.quote
        old = self.b.now.isoformat()
        def quote(*args, **kwargs):
            return dict(original(*args, **kwargs), observed_at=old)
        self.b.quote = quote
        def read():
            if self.previews and not self.waits:
                raise TimeoutError()
            return self.original()
        self.b.snapshot = read
        self.execute()
        self.assertFalse(self.b.sent)
        self.assertEqual(self.previews, ["STK1"])

    def test_monitor_shutdown_during_repeated_final_read_prevents_claim(self):
        def read():
            if len(self.previews) == 1 and not self.waits:
                raise TimeoutError()
            if len(self.previews) == 2:
                self.engine.stop_event.set()
            return self.original()
        self.b.snapshot = read
        self.execute()
        self.assertEqual(self.waits,[2])
        self.assertFalse(self.b.sent)
        self.assertFalse(self.store.orders())
