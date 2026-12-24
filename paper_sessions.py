"""Broker-calendar session windows and US equity trading dates. No IB connection."""
from datetime import datetime, time, timedelta, timezone
import re
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo('America/New_York')


def automatic_session(liquid_hours, trading_hours, zone, now):
    """Select an open regular session before a supported extended session."""
    regular = session_window(liquid_hours, zone, now)
    if regular: return 'regular', regular
    extended = session_window(trading_hours, zone, now, extended=True)
    if extended: return 'extended', extended
    return None


def broker_trade_date(now):
    if now.utcoffset() is None: raise ValueError('A timezone-aware trading clock is required')
    local = now.astimezone(NEW_YORK)
    day = local.date() + timedelta(days=int(local.hour >= 20))
    while day.weekday() > 4: day += timedelta(days=1)
    return day.isoformat()


def session_window(hours, zone, now, *, extended=False):
    """Intersect actual IB hours with the supported SMART 23x5 session.

    EARLY (20:00-21:00 ET) and weekend trading are deliberately excluded.
    Broker-reported closures and breaks always take precedence.
    """
    if now.utcoffset() is None: raise ValueError('A timezone-aware trading clock is required')
    tz = ZoneInfo(zone)
    def parse(value, day):
        value = value if ':' in value else day + ':' + value
        if not re.fullmatch(r'\d{8}:\d{4}', value): raise ValueError('Malformed broker trading hours')
        date_text, clock = value.split(':')
        if clock == '2400':
            return datetime.strptime(date_text, '%Y%m%d').replace(tzinfo=tz) + timedelta(days=1)
        return datetime.strptime(value, '%Y%m%d:%H%M').replace(tzinfo=tz)
    policy = None
    if extended:
        local = now.astimezone(NEW_YORK)
        day = datetime.fromisoformat(broker_trade_date(now)).date()
        policy = (datetime.combine(day - timedelta(days=1), time(21), NEW_YORK),
                  datetime.combine(day, time(20), NEW_YORK))
        if not policy[0] <= local < policy[1]: return None
    for session in str(hours or '').split(';'):
        if not session: continue
        day, separator, periods = session.partition(':')
        if not separator or not re.fullmatch(r'\d{8}', day): raise ValueError('Malformed broker trading hours')
        if periods == 'CLOSED': continue
        for period in periods.split(','):
            parts = period.split('-')
            if len(parts) != 2: raise ValueError('Malformed broker trading hours')
            start, end = (parse(part, day) for part in parts)
            if ':' not in parts[1] and end < start: end += timedelta(days=1)
            if not start < end or end - start > timedelta(days=1): raise ValueError('Malformed broker trading hours')
            if policy: start, end = max(start, policy[0]), min(end, policy[1])
            if start <= now < end:
                return start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    return None
