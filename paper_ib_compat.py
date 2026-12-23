"""Per-paper-client timestamp compatibility for the supported ib_insync protocol."""
from datetime import datetime, timezone
import re
from zoneinfo import ZoneInfo


def execution_clock(raw, tws_zone=''):
    from ib_insync.util import parseIBDatetime
    if re.fullmatch(r'\d{8}-\d{2}:\d{2}:\d{2}', raw):
        value = datetime.strptime(raw, '%Y%m%d-%H:%M:%S').replace(tzinfo=timezone.utc)
        source = 'broker_utc'
    else:
        value = parseIBDatetime(raw)
        if not isinstance(value, datetime): raise ValueError('Execution timestamp lacks a time')
        source = 'broker_zoned'
        if value.utcoffset() is None:
            if not tws_zone: raise ValueError('Unzoned execution timestamp requires explicit TWS timezone')
            value = value.replace(tzinfo=ZoneInfo(tws_zone))
            source = 'configured_tws_zone'
        # A local repeated/nonexistent DST clock cannot identify one instant.
        if value.replace(fold=0).utcoffset() != value.replace(fold=1).utcoffset():
            raise ValueError('Ambiguous/nonexistent local execution timestamp')
    if value.year < 2000: raise ValueError('Invalid execution timestamp')
    return value.astimezone(timezone.utc), source


def install_execution_clock(ib):
    """Normalize only this client's execution callback, before SDK UTC conversion.

    Unknown clocks retain fill identity/quantity but use the SDK epoch sentinel,
    which PaperBroker exposes as unknown. They never use callback receipt time.
    """
    evidence = {}
    decoder = getattr(ib.client, 'decoder', None)
    if decoder is None: return evidence  # Mock IB boundary.
    if ib.TimezoneTWS: ZoneInfo(ib.TimezoneTWS)
    original = decoder.handlers[11]
    original_callback = decoder.wrapper.execDetails
    active = []
    def observe(req_id, contract, execution):
        # SDK fills() retains the first Execution object, while reqExecutions
        # returns a new one. Keep raw clock proof on its actual observation.
        if active and execution.execId == active[-1][0]:
            execution._paper_time_evidence = dict(active[-1][1])
        original_callback(req_id, contract, execution)
    decoder.wrapper.execDetails = observe
    def decode(fields):
        # Protocol versions 157-176 supported by ib_insync use these 31 fields.
        if len(fields) != 31: raise ValueError('Unsupported execution callback layout')
        fields = list(fields)
        raw, exec_id = str(fields[15]), str(fields[14])
        record = dict(raw=raw, received_at=datetime.now(timezone.utc).isoformat())
        try:
            value, source = execution_clock(raw, ib.TimezoneTWS)
            fields[15] = value.strftime('%Y%m%d %H:%M:%S UTC')
            record.update(normalized=value.isoformat(), source=source)
        except (ValueError, TypeError, KeyError, OverflowError, OSError) as exc:
            fields[15] = '19700101 00:00:00 UTC'
            record.update(normalized=None, source='unknown', reason=str(exc))
        if len(evidence) >= 1000 and exec_id not in evidence: evidence.pop(next(iter(evidence)))
        evidence[exec_id] = record
        active.append((exec_id, record))
        try:
            original(fields)
        finally:
            active.pop()
    decoder.handlers[11] = decode
    return evidence
