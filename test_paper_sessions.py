from datetime import datetime, timezone
from types import SimpleNamespace as N
import unittest

from paper_sessions import broker_trade_date, session_window
import paper_sessions


def at(value): return datetime.fromisoformat(value)


class SessionTests(unittest.TestCase):
    hours = '20261222:20261221:2100-20261222:2000'

    def test_automatic_hours_prefer_regular_then_supported_extended(self):
        choose=getattr(paper_sessions,'automatic_session',None)
        self.assertIsNotNone(choose,'Automatic selection must use the broker calendars')
        regular='20261224:0930-1300'
        extended='20261224:0400-1700'
        self.assertEqual(choose(regular,extended,'America/New_York',at('2026-12-24T11:00:00-05:00'))[0],'regular')
        mode,window=choose(regular,extended,'America/New_York',at('2026-12-24T13:00:00-05:00'))
        self.assertEqual(mode,'extended')
        self.assertEqual(window[1],at('2026-12-24T22:00:00+00:00'))
        self.assertIsNone(choose(regular,extended,'America/New_York',at('2026-12-24T17:00:00-05:00')))

    def test_automatic_hours_do_not_invent_missing_or_closed_calendars(self):
        choose=getattr(paper_sessions,'automatic_session',None)
        self.assertIsNotNone(choose)
        now=at('2026-12-24T08:00:00-05:00')
        self.assertIsNone(choose('20261224:CLOSED','20261224:CLOSED','America/New_York',now))
        self.assertIsNone(choose('','','America/New_York',now))

    def test_european_morning_is_allowed_only_by_reported_extended_hours(self):
        now = at('2026-12-22T08:39:00+01:00')
        start, end = session_window(self.hours, 'America/New_York', now, extended=True)
        self.assertEqual(start, at('2026-12-22T02:00:00+00:00'))
        self.assertEqual(end, at('2026-12-23T01:00:00+00:00'))
        self.assertIsNone(session_window('20261222:0930-1600', 'America/New_York', now))
        self.assertIsNone(session_window('', 'America/New_York', now, extended=True))
        self.assertIsNone(session_window('20261222:CLOSED', 'America/New_York', now, extended=True))

    def test_extended_window_is_half_open_and_excludes_early_session(self):
        self.assertIsNotNone(session_window(self.hours, 'America/New_York', at('2026-12-21T21:00:00-05:00'), extended=True))
        self.assertIsNone(session_window(self.hours, 'America/New_York', at('2026-12-22T20:00:00-05:00'), extended=True))
        broad = '20261222:20261222:0000-20261223:0000'
        self.assertIsNone(session_window(broad, 'America/New_York', at('2026-12-22T20:30:00-05:00'), extended=True))

    def test_weekends_remain_closed_even_with_a_broad_broker_calendar(self):
        for day in (19, 20):
            hours = f'202612{day}:0000-2400'
            self.assertIsNone(session_window(hours, 'America/New_York', at(f'2026-12-{day}T08:00:00-05:00'), extended=True))

    def test_broker_gaps_and_early_close_are_not_overridden(self):
        hours = '20261224:0400-1200,1300-1700'
        self.assertIsNone(session_window(hours, 'America/New_York', at('2026-12-24T12:30:00-05:00'), extended=True))
        self.assertIsNone(session_window(hours, 'America/New_York', at('2026-12-24T17:00:00-05:00'), extended=True))

    def test_dst_uses_exchange_zone_rather_than_fixed_utc_offset(self):
        hours = '20270315:20270314:2100-20270315:2000'
        start, end = session_window(hours, 'America/New_York', at('2027-03-15T08:39:00+01:00'), extended=True)
        self.assertEqual(start, at('2027-03-15T01:00:00+00:00'))
        self.assertEqual(end, at('2027-03-16T00:00:00+00:00'))

    def test_malformed_calendar_or_naive_clock_is_not_accepted(self):
        for hours in ('nonsense', '20261222:0900-bad', '20261222:1600-1600'):
            with self.assertRaises(ValueError):
                session_window(hours, 'America/New_York', at('2026-12-22T15:00:00+00:00'), extended=True)
        with self.assertRaises(ValueError): session_window(self.hours, 'America/New_York', datetime(2026, 12, 22))

    def test_trade_date_does_not_reset_at_new_york_midnight(self):
        for when in ('2026-12-21T21:00:00-05:00', '2026-12-22T00:01:00-05:00', '2026-12-22T19:59:59-05:00'):
            self.assertEqual(broker_trade_date(at(when)), '2026-12-22')
        self.assertEqual(broker_trade_date(at('2026-12-22T21:00:00-05:00')), '2026-12-23')
        self.assertEqual(broker_trade_date(at('2026-12-20T21:00:00-05:00')), '2026-12-21')


if __name__ == '__main__': unittest.main()
