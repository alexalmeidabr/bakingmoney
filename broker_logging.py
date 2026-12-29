"""Keep expected closed-TWS retries quiet without changing shared loggers."""
from contextlib import contextmanager
import logging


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
