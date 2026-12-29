"""Quiet expected broker chatter without changing shared loggers or callbacks' data."""
from collections import OrderedDict, deque
from contextlib import contextmanager
from dataclasses import astuple
import logging
import time


class _ConnectionAttemptLogger(logging.LoggerAdapter):
    def __init__(self, logger):
        super().__init__(logger, {})
        self.pending = []

    def log(self, level, msg, *args, **kwargs):
        if not self.isEnabledFor(level):
            return
        if self.expected(level, msg):
            self.pending.append((level, msg, args, kwargs))
        else:
            # Keep unrelated errors (including their exception context) live.
            self.flush(False)
            self.logger.log(level, msg, *args, **kwargs)

    @staticmethod
    def expected(level, msg):
        return isinstance(msg, str) and (
            level == logging.INFO and (
                msg.startswith('Connecting to ') or msg == 'Disconnecting')
            or level == logging.ERROR and (
                msg.startswith('API connection failed: ConnectionRefusedError(')
                or msg == 'Make sure API port on TWS/IBG is open'))

    def flush(self, refused):
        pending, self.pending = self.pending, []
        for level, msg, args, kwargs in pending:
            self.logger.log(logging.DEBUG if refused else level,
                            msg, *args, **kwargs)


@contextmanager
def quiet_connection_refusals(client):
    """Demote only a confirmed refusal's SDK chatter; propagate every exception.

    Buffer the connection preamble until its outcome is known. The adapter is
    installed on this thread-owned client instance only, so other broker clients
    and all shared logger levels, handlers and filters remain untouched.
    """
    logger = getattr(client, '_logger', None)
    if not isinstance(logger, (logging.Logger, logging.LoggerAdapter)):
        yield
        return
    attempt = _ConnectionAttemptLogger(logger)
    client._logger = attempt
    refused = False
    try:
        yield
    except ConnectionRefusedError:
        refused = True
        raise
    finally:
        client._logger = logger
        attempt.flush(refused)


class _SnapshotLogger(logging.LoggerAdapter):
    """Demote only a named INFO message inside one synchronous SDK callback."""
    prefix = None

    def log(self, level, msg, *args, **kwargs):
        if (level == logging.INFO and self.prefix and isinstance(msg, str)
                and msg.startswith(self.prefix)):
            level = logging.DEBUG
        self.logger.log(level, msg, *args, **kwargs)

    def call(self, prefix, callback, *args):
        previous, self.prefix = self.prefix, prefix
        try:
            return callback(*args)
        finally:
            self.prefix = previous


class _PaperSnapshotLogging:
    # A bounded, per-connection log cache only; never used for reconciliation.
    MAX_REPORTS = 2048
    UNSUBSCRIBE_SECONDS = 2
    UNSUBSCRIBE_MESSAGES = {
        'API client has been unsubscribed from account data.',
        'New account data requested from TWS. API client has been unsubscribed from account data.',
    }

    def __init__(self, ib, account):
        self.account = account
        self.reports = OrderedDict()
        self.cancellations = deque(maxlen=2)
        self.subscribed = None
        wrapper = ib.wrapper
        logger = _SnapshotLogger(wrapper._logger, {})
        wrapper._logger = logger
        execution_callback = wrapper.execDetails
        commission, error = wrapper.commissionReport, wrapper.error
        updates = ib.client.reqAccountUpdates

        def exec_details(reqId, contract, execution):
            key, signature = self.signature('execution', execution, contract)
            repeated = (reqId in wrapper._futures and signature is not None
                        and self.reports.get(key) == signature)
            result = logger.call('execDetails ' if repeated else None,
                                 execution_callback, reqId, contract, execution)
            self.remember(key, signature)
            return result

        def commission_report(commissionReport):
            key, signature = self.signature('commission', commissionReport)
            repeated = signature is not None and self.reports.get(key) == signature
            result = logger.call('commissionReport: ' if repeated else None, commission, commissionReport)
            # The SDK ignores commissions received before their execution. Do
            # not classify their first usable report as an already logged repeat.
            if commissionReport.execId in wrapper.fills:
                self.remember(key, signature)
            return result

        def broker_error(reqId, errorCode, errorString, advancedOrderRejectJson):
            now = time.monotonic()
            while self.cancellations and self.cancellations[0] <= now:
                self.cancellations.popleft()
            expected = (reqId == -1 and errorCode == 2100 and errorString in self.UNSUBSCRIBE_MESSAGES
                        and bool(self.cancellations))
            if expected:
                self.cancellations.popleft()
            return logger.call('Warning 2100, reqId -1: ' if expected else None,
                               error, reqId, errorCode, errorString, advancedOrderRejectJson)

        def account_updates(subscribe, acctCode):
            account = acctCode
            previous = self.subscribed
            cancellation = None
            if subscribe:
                if account != self.account or previous not in (None, account):
                    # A different subscription cannot be attributed to our refresh.
                    self.cancellations.clear()
                self.subscribed = account
            elif account == previous:
                if account == self.account:
                    cancellation = time.monotonic() + self.UNSUBSCRIBE_SECONDS
                    self.cancellations.append(cancellation)
                self.subscribed = None
            try:
                return updates(subscribe, account)
            except BaseException:
                self.subscribed = previous
                if cancellation in self.cancellations:
                    self.cancellations.remove(cancellation)
                raise

        wrapper.execDetails = exec_details
        wrapper.commissionReport = commission_report
        wrapper.error = broker_error
        ib.client.reqAccountUpdates = account_updates
        ib.disconnectedEvent += self.reset

    @staticmethod
    def signature(kind, report, contract=None):
        # Snapshot all typed fields, including commission/P&L corrections. Unknown
        # callback types remain visible; arbitrary repr text is never an identity.
        try:
            key = (kind, report.execId)
            if not report.execId:
                return key, None
            return key, (astuple(report), astuple(contract) if contract is not None else None)
        except (AttributeError, TypeError):
            return None, None

    def remember(self, key, signature):
        if signature is not None:
            self.reports[key] = signature
            self.reports.move_to_end(key)
            while len(self.reports) > self.MAX_REPORTS:
                self.reports.popitem(last=False)

    def reset(self):
        self.reports.clear()
        self.cancellations.clear()
        self.subscribed = None


def install_paper_snapshot_logging(ib, account):
    """Install before the execution-clock adapter, on this dedicated IB instance.

    First/changed reports and live executions keep INFO. Identical historical
    executions and commission repeats use DEBUG. Only a matching global 2100
    within two seconds of cancelling our known active subscription is expected.
    Every original callback, error event and exception still passes through.
    """
    if getattr(ib, '_paper_snapshot_logging', None) is not None:
        return
    wrapper = getattr(ib, 'wrapper', None)
    if not isinstance(getattr(wrapper, '_logger', None), (logging.Logger, logging.LoggerAdapter)):
        return  # Synthetic broker boundary without the SDK wrapper.
    ib._paper_snapshot_logging = _PaperSnapshotLogging(ib, account)
