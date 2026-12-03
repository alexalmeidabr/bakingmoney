import sqlite3
import sys
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

import web_server
import action_plan_prices
from test_manual_execution_engine import linear_candidate, linear_settings, verified_row


class FakeEvent:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def __isub__(self, handler):
        self.handlers.remove(handler)
        return self

    def emit(self, tickers):
        for handler in list(self.handlers):
            handler(tickers)


class PacketTicker:
    def __init__(self, contract, market_data_type=1):
        self.contract = contract
        self.marketDataType = market_data_type
        self.bid = self.ask = self.last = self.close = self.prevClose = None
        self.bidSize = self.askSize = 0
        self.ticks = []

    def marketPrice(self):
        if (self.bid is not None and self.ask is not None
                and self.bidSize > 0 and self.askSize > 0 and self.ask >= self.bid):
            if self.last is not None and self.bid <= self.last <= self.ask:
                return self.last
            return (self.bid + self.ask) / 2
        return self.last


class PacketIB:
    def __init__(self, contract, packets, market_data_type=1, fail_request=False):
        self.contract = contract
        self.packets = list(packets)
        self.market_data_type = market_data_type
        self.fail_request = fail_request
        self.pendingTickersEvent = FakeEvent()
        self.errorEvent = FakeEvent()
        self.ticker = None
        self.tickers_by_key = {}
        self.cancelled = []
        self.requests = []
        self.clock = None

    def reqMktData(self, contract, *_args):
        self.requests.append(contract)
        if self.fail_request:
            raise RuntimeError("subscription failed")
        key = web_server.market_data_contract_key(contract)
        self.ticker = self.tickers_by_key.setdefault(key, PacketTicker(contract, self.market_data_type))
        return self.ticker

    def sleep(self, _seconds):
        if self.clock is not None:
            self.clock.value += _seconds
        if not self.packets:
            return
        packet = self.packets.pop(0)
        if len(packet) == 5:
            contract, side, price, size, timestamp = packet
            ticker = self.tickers_by_key[web_server.market_data_contract_key(contract)]
        else:
            side, price, size, timestamp = packet
            ticker = self.ticker
        if side == "bid":
            ticker.bid, ticker.bidSize, tick_type = price, size, 1
        elif side == "ask":
            ticker.ask, ticker.askSize, tick_type = price, size, 2
        elif side == "last":
            ticker.last, tick_type = price, 4
        elif side == "close":
            ticker.close = ticker.prevClose = price
            tick_type = 9
        else:
            raise ValueError(side)
        ticker.ticks = [SimpleNamespace(tickType=tick_type, price=price, size=size, time=timestamp)]
        self.pendingTickersEvent.emit([ticker])
        ticker.ticks = []

    def cancelMktData(self, contract):
        self.cancelled.append(contract)


class ManualQuoteObservationTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.contract = SimpleNamespace(symbol="NVDA", conId=101, secType="STK", currency="USD")
        self.key = web_server.market_data_contract_key(self.contract)

    def test_cached_ticker_needs_new_price_tick_for_manual_price_replacement(self):
        for packets, expected in (([], False), ([('last', 90, 1, self.now)], True)):
            with self.subTest(fresh_tick=expected):
                ib = PacketIB(self.contract, packets)
                cached = PacketTicker(self.contract)
                cached.last = 80
                ib.tickers_by_key[self.key] = cached
                observed = web_server._DirectPriceRefreshObservations(required_contract_keys={self.key})
                with mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=0.02), \
                     mock.patch.object(web_server, "get_ib_delayed_price_extra_wait_seconds", return_value=0):
                    tickers, _ = web_server.request_ib_tickers_batched(
                        ib, [self.contract], "price_fetch", quote_observations=observed,
                    )
                self.assertEqual(observed.ready(tickers[0], self.key), expected)
                self.assertEqual(web_server.extract_price(tickers[0]), 90 if expected else 80)
                self.assertFalse(ib.pendingTickersEvent.handlers)

    def test_price_fetch_reports_only_observed_direct_quotes_as_fresh(self):
        class RefreshIB(PacketIB):
            def positions(self):
                return []

            def portfolio(self):
                return []

            def qualifyContracts(self, *_contracts):
                return [self.contract]

        for packets, expected in (([], []), ([('last', 90, 1, self.now)], ['NVDA'])):
            with self.subTest(fresh_symbols=expected):
                ib = RefreshIB(self.contract, packets)
                cached = PacketTicker(self.contract)
                cached.last = 80
                ib.tickers_by_key[self.key] = cached
                with mock.patch.object(web_server, "get_ib_connection", return_value=ib), \
                     mock.patch.object(web_server, "ensure_event_loop"), \
                     mock.patch.dict(sys.modules, {"ib_insync": SimpleNamespace(
                         Stock=lambda *_args: self.contract,
                     )}), \
                     mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=0.02), \
                     mock.patch.object(web_server, "get_ib_delayed_price_extra_wait_seconds", return_value=0):
                    details = web_server.fetch_ib_prices(
                        ['NVDA'], return_details=True, require_fresh_symbols={'NVDA'},
                    )
                self.assertEqual(details['fresh_quote_symbols'], expected)
                self.assertEqual(details['price_sources']['NVDA'], 'last')
                self.assertEqual(details['prices']['NVDA'], 90 if expected else 80)

    def test_frozen_and_previous_close_ticks_do_not_replace_manual_prices(self):
        class RefreshIB(PacketIB):
            def positions(self):
                return []

            def portfolio(self):
                return []

            def qualifyContracts(self, *_contracts):
                return [self.contract]

        for data_type, side in ((2, 'last'), (4, 'last'), (2, 'close'), (1, 'close')):
            with self.subTest(market_data_type=data_type, side=side):
                ib = RefreshIB(self.contract, [(side, 80, 1, self.now)], market_data_type=data_type)
                with mock.patch.object(web_server, "get_ib_connection", return_value=ib), \
                     mock.patch.object(web_server, "ensure_event_loop"), \
                     mock.patch.dict(sys.modules, {"ib_insync": SimpleNamespace(
                         Stock=lambda *_args: self.contract,
                     )}), \
                     mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=0.02), \
                     mock.patch.object(web_server, "get_ib_delayed_price_extra_wait_seconds", return_value=0):
                    details = web_server.fetch_ib_prices(
                        ['NVDA'], return_details=True, require_fresh_symbols={'NVDA'},
                    )
                self.assertEqual(details['prices']['NVDA'], 80)
                self.assertEqual(details['fresh_quote_symbols'], [])

    def test_delayed_price_observation_uses_extra_wait_window(self):
        class DelayedIB(PacketIB):
            def __init__(self, contract, packets):
                super().__init__(contract, packets, market_data_type=3)
                self.clock = SimpleNamespace(value=0.0)
                self.sleep_count = 0

            def reqMktData(self, contract, *_args):
                ticker = super().reqMktData(contract, *_args)
                for handler in list(self.errorEvent.handlers):
                    handler(1, 10167, 'Delayed market data', contract)
                return ticker

            def sleep(self, seconds):
                self.sleep_count += 1
                if self.sleep_count == 1:
                    self.clock.value += seconds
                    return
                super().sleep(seconds)

        ib = DelayedIB(self.contract, [('last', 90, 1, self.now)])
        cached = PacketTicker(self.contract, market_data_type=3)
        cached.last = 80
        ib.tickers_by_key[self.key] = cached
        observed = web_server._DirectPriceRefreshObservations(required_contract_keys={self.key})
        with mock.patch.object(web_server.time, "monotonic", side_effect=lambda: ib.clock.value), \
             mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=0.2), \
             mock.patch.object(web_server, "get_ib_delayed_price_extra_wait_seconds", return_value=0.6):
            tickers, _ = web_server.request_ib_tickers_batched(
                ib, [self.contract], 'price_fetch', quote_observations=observed,
            )
        self.assertEqual(ib.sleep_count, 2)
        self.assertEqual(web_server.extract_price(tickers[0]), 90)
        self.assertTrue(observed.ready(tickers[0], self.key))

    def collect(self, packets, market_data_type=1, fail_request=False):
        ib = PacketIB(self.contract, packets, market_data_type, fail_request)
        observations = web_server._ManualQuoteObservations()
        with mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=0.02), \
             mock.patch.object(web_server, "get_ib_delayed_price_extra_wait_seconds", return_value=0):
            tickers, diagnostics = web_server.request_ib_tickers_batched(
                ib, [self.contract], "positions_api", quote_observations=observations,
            )
        return ib, tickers, diagnostics, observations

    def proof(self, ib, diagnostics, observations):
        return web_server._manual_quote_proof_from_ticker(
            ib.ticker, self.key, self.now.isoformat(), diagnostics.get("NVDA"),
            observations=observations, now=self.now,
        )

    def buy_status(self, proof):
        row = verified_row(
            price_last_successful_at=self.now.isoformat(), manual_quote_proof=proof,
        )
        return web_server.evaluate_manual_execution_trigger(row, {"buy_trigger_price": 80}, self.now)["status"]

    def observed_ticker(self, market_data_type=1, **values):
        ticker = PacketTicker(self.contract, market_data_type)
        for field, value in values.items():
            setattr(ticker, field, value)
        observations = web_server._ManualQuoteObservations()
        observations.register(ticker, self.contract)
        return ticker, observations

    def emit_price_tick(self, ticker, observations, field, price, size=10):
        tick_type = {"bid": 1, "ask": 2, "last": 4, "close": 9}[field]
        setattr(ticker, field, price)
        if field in {"bid", "ask"}:
            setattr(ticker, field + "Size", size)
        if field == "close":
            ticker.prevClose = price
        ticker.ticks = [SimpleNamespace(
            tickType=tick_type, price=price, size=size, time=self.now,
        )]
        observations.observe([ticker])
        ticker.ticks = []

    def position_row(self, ticker, observations):
        position = SimpleNamespace(contract=self.contract, position=1, avgCost=80)
        return web_server._build_live_position_rows(
            [position], {self.key: ticker}, self.now.isoformat(),
            quote_observations=observations,
        )[0]

    def test_separate_bid_and_ask_packets_survive_transient_tick_clearing(self):
        ib, tickers, diagnostics, observations = self.collect([
            ("bid", 78, 10, self.now), ("ask", 79, 10, self.now),
        ])
        self.assertEqual(tickers, [ib.ticker])
        self.assertEqual(ib.ticker.ticks, [])
        self.assertEqual(len(ib.pendingTickersEvent.handlers), 0)
        self.assertEqual(len(ib.errorEvent.handlers), 0)
        proof = self.proof(ib, diagnostics, observations)
        self.assertEqual((proof["bid"], proof["ask"]), (78, 79))
        self.assertEqual(proof["bid_tick_at"], self.now.isoformat())
        self.assertEqual(proof["ask_tick_at"], self.now.isoformat())

    def test_streaming_freshness_requires_matching_current_acquisition_tick(self):
        cases = (
            ([('last', 120, 1, self.now)], 1, 'last', 'streaming_live'),
            ([('bid', 119, 10, self.now), ('ask', 121, 10, self.now)], 1,
             'marketPrice', 'streaming_live'),
            ([('last', 120, 1, self.now)], 3, 'delayed_last', 'streaming_delayed'),
            ([('close', 100, 1, self.now)], 1, 'close', 'snapshot'),
            ([('last', 100, 1, self.now)], 2, 'frozen_last', 'snapshot'),
            ([('last', 100, 1, self.now)], 4, 'delayed_frozen_last', 'snapshot'),
        )
        for packets, data_type, source, expected in cases:
            with self.subTest(source=source):
                ib, _tickers, diagnostics, observations = self.collect(packets, data_type)
                self.assertEqual(expected, observations.acquisition_kind(
                    ib.ticker, self.key, source, diagnostics.get('NVDA') or {},
                ))

        ib, _tickers, diagnostics, observations = self.collect([])
        ib.ticker.last = 120
        self.assertIsNone(observations.acquisition_kind(
            ib.ticker, self.key, 'last', diagnostics.get('NVDA') or {},
        ))

        ib, _tickers, diagnostics, observations = self.collect([('last', 120, 1, self.now)])
        self.assertIsNone(observations.acquisition_kind(
            ib.ticker, self.key, 'marketPrice', diagnostics.get('NVDA') or {},
        ))

    def test_streaming_evidence_belongs_to_the_ticker_and_feed_that_emitted_it(self):
        observations = web_server._ManualQuoteObservations()
        ticked = PacketTicker(self.contract, market_data_type=1)
        unevidenced = PacketTicker(self.contract, market_data_type=1)
        observations.register(ticked, self.contract)
        observations.register(unevidenced, self.contract)
        ticked.last = 120
        ticked.ticks = [SimpleNamespace(tickType=4, price=120, size=1, time=self.now)]
        observations.observe([ticked])
        unevidenced.last = 120
        self.assertEqual("streaming_live", observations.acquisition_kind(
            ticked, self.key, "last", {},
        ))
        self.assertIsNone(observations.acquisition_kind(
            unevidenced, self.key, "last", {},
        ))

        first_side = PacketTicker(self.contract, market_data_type=1)
        second_side = PacketTicker(self.contract, market_data_type=1)
        observations = web_server._ManualQuoteObservations()
        observations.register(first_side, self.contract)
        observations.register(second_side, self.contract)
        self.emit_price_tick(first_side, observations, "bid", 99)
        second_side.bid, second_side.bidSize = 99, 10
        self.emit_price_tick(second_side, observations, "ask", 101)
        self.assertIsNone(web_server._manual_quote_proof_from_ticker(
            second_side, self.key, self.now.isoformat(), {}, observations, self.now,
        ))

        frozen = PacketTicker(self.contract, market_data_type=2)
        observations.register(frozen, self.contract)
        frozen.last = 120
        frozen.ticks = [SimpleNamespace(tickType=4, price=120, size=1, time=self.now)]
        observations.observe([frozen])
        frozen.marketDataType = 1
        self.assertIsNone(observations.acquisition_kind(
            frozen, self.key, "last", {},
        ))

    def test_selected_last_requires_matching_current_last_tick_value(self):
        ticker, observations = self.observed_ticker()
        self.emit_price_tick(ticker, observations, "last", 120)
        row = self.position_row(ticker, observations)
        self.assertEqual((120, "last", "streaming_live"),
                         (row["price"], row["price_source"], row["acquisition_kind"]))

        with sqlite3.connect(":memory:") as conn:
            action_plan_prices.init_schema(conn)
            self.assertTrue(action_plan_prices.persist_observation(conn, "A", "NVDA", row))
            saved = action_plan_prices.load_observations(conn, "A")["NVDA"][0]
        self.assertEqual((120, "streaming_live"),
                         (saved["price"], saved["acquisition_kind"]))

        ticker.last = 100
        row = self.position_row(ticker, observations)
        self.assertEqual((100, "last", None),
                         (row["price"], row["price_source"], row["acquisition_kind"]))

        for fresh_side in ("bid", "ask"):
            with self.subTest(fresh_side=fresh_side):
                ticker, observations = self.observed_ticker(
                    last=100, bid=99, ask=101, bidSize=10, askSize=10,
                )
                self.emit_price_tick(ticker, observations, fresh_side,
                                     99 if fresh_side == "bid" else 101)
                row = self.position_row(ticker, observations)
                self.assertEqual((100, "last", None),
                                 (row["price"], row["price_source"], row["acquisition_kind"]))

    def test_new_last_keeps_its_receipt_when_accompanying_sides_are_older(self):
        ticker, observations = self.observed_ticker()
        side_time = self.now - timedelta(minutes=2)
        for side, price, tick_type in (("bid", 119, 1), ("ask", 121, 2)):
            setattr(ticker, side, price)
            setattr(ticker, side + "Size", 10)
            ticker.ticks = [SimpleNamespace(tickType=tick_type, price=price,
                                            size=10, time=side_time)]
            observations.observe([ticker])
            ticker.ticks = []
        self.emit_price_tick(ticker, observations, "last", 120)
        row = self.position_row(ticker, observations)
        proof = web_server._manual_quote_proof_from_ticker(
            ticker, self.key, self.now.isoformat(), {}, observations, self.now,
        )
        self.assertIsNotNone(proof)
        observation = {**row, **{key: proof[key] for key in
                                 ("bid", "ask", "bid_tick_at", "ask_tick_at")}}
        saved = {**row, "price": 115, "market_observed_at":
                 (self.now - timedelta(minutes=1)).isoformat(), "acquisition_kind": None}
        self.assertEqual((120, "last", "streaming_live"),
                         (observation["price"], observation["price_source"],
                          observation["acquisition_kind"]))
        selected = action_plan_prices.resolve_price(row, {}, [saved, observation])
        self.assertEqual((120, None, self.now.isoformat()),
                         (selected["price"], selected["market_observed_at"], selected["retrieved_at"]))

    def test_selected_midpoint_requires_both_matching_current_side_values(self):
        ticker, observations = self.observed_ticker(ask=121, askSize=10)
        self.emit_price_tick(ticker, observations, "bid", 119)
        row = self.position_row(ticker, observations)
        self.assertEqual((120, "marketPrice", None),
                         (row["price"], row["price_source"], row["acquisition_kind"]))

        ticker, observations = self.observed_ticker()
        self.emit_price_tick(ticker, observations, "bid", 119)
        self.emit_price_tick(ticker, observations, "ask", 121)
        row = self.position_row(ticker, observations)
        self.assertEqual((120, "marketPrice", "streaming_live"),
                         (row["price"], row["price_source"], row["acquisition_kind"]))

        ticker.bid = 117
        row = self.position_row(ticker, observations)
        self.assertEqual((119, "marketPrice", None),
                         (row["price"], row["price_source"], row["acquisition_kind"]))

    def test_matching_delayed_values_stream_but_closes_and_feed_transitions_do_not(self):
        delayed, observations = self.observed_ticker(market_data_type=3)
        self.emit_price_tick(delayed, observations, "last", 120)
        row = self.position_row(delayed, observations)
        self.assertEqual((120, "delayed_last", "streaming_delayed"),
                         (row["price"], row["price_source"], row["acquisition_kind"]))

        delayed.marketDataType = 1
        row = self.position_row(delayed, observations)
        self.assertEqual((120, "last", None),
                         (row["price"], row["price_source"], row["acquisition_kind"]))

        frozen, observations = self.observed_ticker(market_data_type=2)
        self.emit_price_tick(frozen, observations, "last", 120)
        self.assertEqual("snapshot", self.position_row(frozen, observations)["acquisition_kind"])

        closing, observations = self.observed_ticker()
        self.emit_price_tick(closing, observations, "close", 98)
        row = self.position_row(closing, observations)
        self.assertEqual((98, "close", "snapshot"),
                         (row["price"], row["price_source"], row["acquisition_kind"]))

        previous, observations = self.observed_ticker(prevClose=97)
        row = self.position_row(previous, observations)
        self.assertEqual((97, "prevClose", "snapshot"),
                         (row["price"], row["price_source"], row["acquisition_kind"]))

    def test_only_one_side_or_final_fields_without_events_cannot_verify(self):
        for packets in ([('bid', 78, 10, self.now)], [('ask', 79, 10, self.now)], []):
            with self.subTest(packets=packets):
                ib, _tickers, diagnostics, observations = self.collect(packets)
                if not packets:
                    ib.ticker.bid, ib.ticker.ask = 78, 79
                    ib.ticker.bidSize = ib.ticker.askSize = 10
                    ib.ticker.ticks = [
                        SimpleNamespace(tickType=1, price=78, size=10, time=self.now),
                        SimpleNamespace(tickType=2, price=79, size=10, time=self.now),
                    ]
                proof = self.proof(ib, diagnostics, observations)
                self.assertIsNone(proof)
                self.assertEqual(self.buy_status(proof), "waiting")

    def test_stale_or_nonlive_side_cannot_verify(self):
        stale = self.now - timedelta(minutes=6)
        for packets, data_type in (
            ([("bid", 78, 10, stale), ("ask", 79, 10, self.now)], 1),
            ([("bid", 78, 10, self.now), ("ask", 79, 10, stale)], 1),
            ([("bid", 78, 10, self.now), ("ask", 79, 10, self.now)], 2),
            ([("bid", 78, 10, self.now), ("ask", 79, 10, self.now)], 3),
        ):
            with self.subTest(packets=packets, data_type=data_type):
                ib, _tickers, diagnostics, observations = self.collect(packets, data_type)
                proof = self.proof(ib, diagnostics, observations)
                self.assertIsNone(proof)
                self.assertEqual(self.buy_status(proof), "waiting")

    def test_failed_requests_remove_handlers_and_do_not_accumulate(self):
        for _ in range(2):
            ib, tickers, diagnostics, observations = self.collect([], fail_request=True)
            self.assertEqual(tickers, [])
            self.assertEqual(len(ib.pendingTickersEvent.handlers), 0)
            self.assertEqual(len(ib.errorEvent.handlers), 0)
            self.assertIsNone(self.proof(ib, diagnostics, observations))

        ib = PacketIB(self.contract, [("bid", 78, 10, self.now)])
        observations = web_server._ManualQuoteObservations()
        with mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=0.02):
            web_server.request_ib_tickers_batched(ib, [self.contract], "positions_api", quote_observations=observations)
        self.assertEqual(len(ib.pendingTickersEvent.handlers), 0)
        ib.packets = [("bid", 78, 10, self.now), ("ask", 79, 10, self.now)]
        second = web_server._ManualQuoteObservations()
        with mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=0.02):
            web_server.request_ib_tickers_batched(ib, [self.contract], "positions_api", quote_observations=second)
        self.assertEqual(len(ib.pendingTickersEvent.handlers), 0)
        self.assertIsNotNone(self.proof(ib, {}, second))

    def test_event_handler_removed_when_market_data_wait_raises(self):
        ib = PacketIB(self.contract, [])
        ib.sleep = mock.Mock(side_effect=RuntimeError("market data failed"))
        observations = web_server._ManualQuoteObservations()
        with mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=1):
            with self.assertRaisesRegex(RuntimeError, "market data failed"):
                web_server.request_ib_tickers_batched(
                    ib, [self.contract], "positions_api", quote_observations=observations,
                )
        self.assertEqual(len(ib.pendingTickersEvent.handlers), 0)
        self.assertEqual(len(ib.errorEvent.handlers), 0)

    def test_unregistered_contract_event_cannot_supply_missing_side(self):
        ib = PacketIB(self.contract, [("bid", 78, 10, self.now)])
        foreign_contract = SimpleNamespace(symbol="NVDA", conId=202, secType="STK", currency="USD")
        foreign = PacketTicker(foreign_contract)
        original_sleep = ib.sleep

        def emit_foreign(seconds):
            original_sleep(seconds)
            foreign.ask, foreign.askSize = 79, 10
            foreign.ticks = [SimpleNamespace(tickType=2, price=79, size=10, time=self.now)]
            ib.pendingTickersEvent.emit([foreign])
            foreign.ticks = []

        ib.sleep = emit_foreign
        observations = web_server._ManualQuoteObservations()
        with mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=0.02):
            web_server.request_ib_tickers_batched(ib, [self.contract], "positions_api", quote_observations=observations)
        self.assertIsNone(self.proof(ib, {}, observations))
        self.assertIsNone(web_server._manual_quote_proof_from_ticker(
            ib.ticker, web_server.market_data_contract_key(foreign_contract), self.now.isoformat(), {},
            observations=observations, now=self.now,
        ))

    def test_latest_quote_field_must_still_match_observation(self):
        ib, _tickers, diagnostics, observations = self.collect([
            ("bid", 78, 10, self.now), ("ask", 79, 10, self.now),
        ])
        ib.ticker.bidSize = 0
        self.assertIsNone(self.proof(ib, diagnostics, observations))
        ib.ticker.bidSize = 10
        ib.ticker.ask = 81
        self.assertIsNone(self.proof(ib, diagnostics, observations))

    def test_side_specific_trigger_comparisons_use_observed_quote(self):
        cases = (
            ("Add", 78, 79, {"buy_trigger_price": 80}, "eligible"),
            ("Add", 80, 81, {"buy_trigger_price": 80}, "waiting"),
            ("Trim", 121, 122, {"sell_trigger_price": 120}, "eligible"),
            ("Sell", 119, 120, {"sell_trigger_price": 120}, "waiting"),
            ("Sell", 89, 90, {"sell_trigger_price": 90, "sell_trigger_direction": "at_or_below"}, "eligible"),
        )
        for action, bid, ask, preference, expected in cases:
            with self.subTest(action=action, bid=bid, ask=ask, preference=preference):
                ib, _tickers, diagnostics, observations = self.collect([
                    ("bid", bid, 10, self.now), ("ask", ask, 10, self.now),
                ])
                proof = self.proof(ib, diagnostics, observations)
                row = verified_row(
                    action=action, price_last_successful_at=self.now.isoformat(),
                    manual_quote_proof=proof,
                )
                result = web_server.evaluate_manual_execution_trigger(row, preference, self.now)
                self.assertEqual(result["status"], expected)
                self.assertEqual(result["verified_price"], ask if action == "Add" else bid)

    def test_observed_quote_controls_buy_and_sell_funding(self):
        ib, _tickers, diagnostics, observations = self.collect([
            ("last", 100, 1, self.now), ("bid", 78, 10, self.now), ("ask", 79, 10, self.now),
        ])
        proof = self.proof(ib, diagnostics, observations)
        candidate = linear_candidate(
            "NVDA", current_price=80, current_position_market_value=80,
            current_position_weight=0.08, price_last_successful_at=self.now.isoformat(),
            manual_quote_proof=proof,
        )
        preference = {"buy_trigger_price": 79, "reserve_enabled": True, "reserve_percentage": 100}
        blocked = web_server.compute_linear_action_plan(
            [dict(candidate, manual_quote_proof=None)], 100_000, 20_000,
            linear_settings(), manual_triggers={"NVDA": preference},
        )["manual_execution"]
        self.assertEqual(blocked["rows"][0]["manual_trigger_status"], "waiting")
        self.assertEqual(blocked["rows"][0]["manual_verified_price"], 80)
        self.assertGreater(blocked["rows"][0]["requested_reservation"], 0)
        self.assertEqual(blocked["rows"][0]["executable_action_amount"], 0)
        payload = web_server.compute_linear_action_plan(
            [candidate], 100_000, 20_000, linear_settings(), manual_triggers={"NVDA": preference},
        )["manual_execution"]
        row = payload["rows"][0]
        self.assertEqual(row["manual_trigger_status"], "eligible")
        self.assertEqual(row["manual_verified_price"], 79)
        self.assertEqual(row["requested_reservation"], 0)
        self.assertGreater(row["executable_action_amount"], 0)

        sell_ib, _tickers, sell_diagnostics, sell_observations = self.collect([
            ("last", 120, 1, self.now), ("bid", 121, 10, self.now), ("ask", 122, 10, self.now),
        ])
        sell_proof = self.proof(sell_ib, sell_diagnostics, sell_observations)
        sell_candidate = linear_candidate(
            "NVDA", rating="Sell", current_price=120, current_position_market_value=1_200,
            current_position_weight=1.2, owned_share_quantity=10,
            price_last_successful_at=self.now.isoformat(), manual_quote_proof=sell_proof,
        )
        blocked_sell = web_server.compute_linear_action_plan(
            [dict(sell_candidate, manual_quote_proof=None)], 100_000, 0,
            linear_settings(action_min_cash_unallocated_target=0, linear_max_reserve_pct=0),
            manual_triggers={"NVDA": {"sell_trigger_price": 121}},
        )["manual_execution"]
        self.assertEqual(blocked_sell["summary"]["executable_sell_trim_proceeds"], 0)
        sell_payload = web_server.compute_linear_action_plan(
            [sell_candidate], 100_000, 0,
            linear_settings(action_min_cash_unallocated_target=0, linear_max_reserve_pct=0),
            manual_triggers={"NVDA": {"sell_trigger_price": 121}},
        )["manual_execution"]
        self.assertEqual(sell_payload["rows"][0]["manual_trigger_status"], "eligible")
        self.assertEqual(sell_payload["summary"]["executable_sell_trim_proceeds"], 1_210)

    def test_last_price_does_not_end_collection_before_live_bid_and_ask(self):
        clock = SimpleNamespace(value=0.0)
        ib = PacketIB(self.contract, [
            ("last", 100, 1, self.now),
            ("bid", 99, 10, self.now),
            ("ask", 101, 10, self.now),
        ])
        ib.clock = clock
        observations = web_server._ManualQuoteObservations()
        with mock.patch.object(web_server.time, "monotonic", side_effect=lambda: clock.value), \
             mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=2):
            tickers, diagnostics = web_server.request_ib_tickers_batched(
                ib, [self.contract], "positions_api", quote_observations=observations,
            )
        self.assertEqual(tickers, [ib.ticker])
        self.assertEqual(ib.packets, [])
        self.assertLess(clock.value, 2)
        self.assertEqual(len(ib.requests), 1)
        self.assertEqual(ib.cancelled, [self.contract])
        self.assertEqual(len(ib.pendingTickersEvent.handlers), 0)
        self.assertEqual((self.proof(ib, diagnostics, observations)["bid"],
                          self.proof(ib, diagnostics, observations)["ask"]), (99, 101))

    def test_previous_close_does_not_end_collection_before_live_quote(self):
        clock = SimpleNamespace(value=0.0)
        ib = PacketIB(self.contract, [
            ("close", 100, 1, self.now),
            ("bid", 98, 10, self.now),
            ("ask", 99, 10, self.now),
        ])
        ib.clock = clock
        observations = web_server._ManualQuoteObservations()
        with mock.patch.object(web_server.time, "monotonic", side_effect=lambda: clock.value), \
             mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=2):
            web_server.request_ib_tickers_batched(
                ib, [self.contract], "positions_api", quote_observations=observations,
            )
        self.assertEqual(ib.packets, [])
        self.assertLess(clock.value, 2)
        self.assertEqual((self.proof(ib, {}, observations)["bid"],
                          self.proof(ib, {}, observations)["ask"]), (98, 99))

    def test_one_sided_quote_uses_one_batch_deadline_and_keeps_last_price(self):
        clock = SimpleNamespace(value=0.0)
        ib = PacketIB(self.contract, [
            ("last", 100, 1, self.now), ("bid", 99, 10, self.now),
        ])
        ib.clock = clock
        observations = web_server._ManualQuoteObservations()
        with mock.patch.object(web_server.time, "monotonic", side_effect=lambda: clock.value), \
             mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=1):
            tickers, diagnostics = web_server.request_ib_tickers_batched(
                ib, [self.contract], "positions_api", quote_observations=observations,
            )
        self.assertEqual(clock.value, 1)
        self.assertEqual(web_server.extract_price(tickers[0]), 100)
        self.assertIsNone(self.proof(ib, diagnostics, observations))
        self.assertEqual(self.buy_status(None), "waiting")
        self.assertEqual(ib.cancelled, [self.contract])
        self.assertEqual(len(ib.pendingTickersEvent.handlers), 0)

    def test_nonlive_last_price_does_not_wait_for_impossible_proof(self):
        for market_data_type in (2, 3, 4):
            with self.subTest(market_data_type=market_data_type):
                clock = SimpleNamespace(value=0.0)
                ib = PacketIB(self.contract, [("last", 100, 1, self.now)], market_data_type)
                ib.clock = clock
                observations = web_server._ManualQuoteObservations()
                with mock.patch.object(web_server.time, "monotonic", side_effect=lambda: clock.value), \
                     mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=2):
                    tickers, diagnostics = web_server.request_ib_tickers_batched(
                        ib, [self.contract], "positions_api", quote_observations=observations,
                    )
                self.assertLess(clock.value, 2)
                self.assertEqual(web_server.extract_price(tickers[0]), 100)
                self.assertIsNone(self.proof(ib, diagnostics, observations))

    def test_multiple_contracts_share_one_bounded_verification_window(self):
        msft = SimpleNamespace(symbol="MSFT", conId=202, secType="STK", currency="USD")
        asml = SimpleNamespace(symbol="ASML", conId=303, secType="STK", currency="USD")
        clock = SimpleNamespace(value=0.0)
        ib = PacketIB(self.contract, [
            (self.contract, "bid", 99, 10, self.now),
            (msft, "last", 200, 1, self.now),
            (asml, "bid", 98, 10, self.now),
            (self.contract, "ask", 101, 10, self.now),
            (asml, "ask", 99, 10, self.now),
        ])
        ib.clock = clock
        observations = web_server._ManualQuoteObservations()
        with mock.patch.object(web_server.time, "monotonic", side_effect=lambda: clock.value), \
             mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=2):
            tickers, _diagnostics = web_server.request_ib_tickers_batched(
                ib, [self.contract, msft, asml], "positions_api", quote_observations=observations,
            )
        self.assertEqual(len(tickers), 3)
        self.assertEqual(len(ib.requests), 3)
        self.assertEqual(clock.value, 2)
        self.assertEqual(
            {web_server.market_data_contract_key(contract) for contract in ib.cancelled},
            {web_server.market_data_contract_key(contract) for contract in (self.contract, msft, asml)},
        )
        for contract in (self.contract, asml):
            key = web_server.market_data_contract_key(contract)
            proof = web_server._manual_quote_proof_from_ticker(
                ib.tickers_by_key[key], key, self.now.isoformat(), {}, observations=observations, now=self.now,
            )
            self.assertIsNotNone(proof)
        self.assertIsNone(web_server._manual_quote_proof_from_ticker(
            ib.tickers_by_key[web_server.market_data_contract_key(msft)],
            web_server.market_data_contract_key(msft), self.now.isoformat(), {},
            observations=observations, now=self.now,
        ))

    def test_incomplete_manual_quote_does_not_retry_usable_last_price(self):
        clock = SimpleNamespace(value=0.0)
        ib = PacketIB(self.contract, [("last", 100, 1, self.now), ("bid", 99, 10, self.now)])
        ib.clock = clock
        observations = web_server._ManualQuoteObservations()
        with mock.patch.object(web_server.time, "monotonic", side_effect=lambda: clock.value), \
             mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=1):
            tickers, diagnostics, refresh = web_server.request_ib_tickers_with_retry(
                ib, [self.contract], "positions_api", quote_observations=observations,
            )
        self.assertEqual(clock.value, 1)
        self.assertEqual(len(ib.requests), 1)
        self.assertEqual(refresh["retry_contracts"], 0)
        self.assertEqual(web_server.extract_price(tickers[self.key]), 100)
        self.assertIsNone(self.proof(ib, diagnostics, observations))

    def test_general_price_caller_still_stops_after_last_price(self):
        clock = SimpleNamespace(value=0.0)
        ib = PacketIB(self.contract, [
            ("last", 100, 1, self.now), ("bid", 99, 10, self.now), ("ask", 101, 10, self.now),
        ])
        ib.clock = clock
        with mock.patch.object(web_server.time, "monotonic", side_effect=lambda: clock.value), \
             mock.patch.object(web_server, "get_ib_price_wait_seconds", return_value=2):
            tickers, _diagnostics = web_server.request_ib_tickers_batched(ib, [self.contract], "price_fetch")
        self.assertEqual(clock.value, 0.25)
        self.assertEqual(web_server.extract_price(tickers[0]), 100)
        self.assertEqual(len(ib.packets), 2)


if __name__ == "__main__":
    unittest.main()
