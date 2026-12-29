import logging
from types import SimpleNamespace
import unittest

from broker_logging import quiet_connection_refusals


class ConnectionLoggingTests(unittest.TestCase):
    def setUp(self):
        self.logger = logging.getLogger('test.broker.connection')
        self.client = SimpleNamespace(_logger=self.logger)

    def preamble(self):
        self.client._logger.info('Connecting to 127.0.0.1:7497 with clientId 21...')

    def refusal(self):
        self.preamble()
        self.client._logger.info('Disconnecting')
        self.client._logger.error('API connection failed: ConnectionRefusedError(22, "refused")')
        self.client._logger.error('Make sure API port on TWS/IBG is open')
        raise ConnectionRefusedError(22, 'refused')

    def test_refusal_details_remain_available_at_debug(self):
        with self.assertLogs(self.logger, level=logging.DEBUG) as logs:
            with self.assertRaises(ConnectionRefusedError):
                with quiet_connection_refusals(self.client):
                    self.refusal()
        self.assertEqual(len(logs.records), 4)
        self.assertEqual({r.levelno for r in logs.records}, {logging.DEBUG})
        self.assertIs(self.client._logger, self.logger)

    def test_timeout_keeps_original_errors_and_restores_logger(self):
        failure = TimeoutError('handshake timed out')
        with self.assertLogs(self.logger, level=logging.INFO) as logs:
            with self.assertRaises(TimeoutError) as raised:
                with quiet_connection_refusals(self.client):
                    self.preamble()
                    self.client._logger.info('Disconnecting')
                    self.client._logger.error('API connection failed: %r', failure)
                    raise failure
        self.assertIs(raised.exception, failure)
        self.assertEqual([r.levelno for r in logs.records],
                         [logging.INFO, logging.INFO, logging.ERROR])
        self.assertIn('TimeoutError', logs.records[-1].getMessage())
        self.assertIs(self.client._logger, self.logger)

    def test_successful_connection_keeps_preamble_and_success_logs(self):
        with self.assertLogs(self.logger, level=logging.INFO) as logs:
            with quiet_connection_refusals(self.client):
                self.preamble()
                self.client._logger.info('Connected')
                self.client._logger.info('API connection ready')
        self.assertEqual([r.getMessage() for r in logs.records][1:],
                         ['Connected', 'API connection ready'])
        self.assertEqual({r.levelno for r in logs.records}, {logging.INFO})
        self.assertIs(self.client._logger, self.logger)

    def test_other_clients_and_unexpected_errors_are_not_silenced(self):
        peer = SimpleNamespace(_logger=self.logger)
        filters, handlers, level = list(self.logger.filters), list(self.logger.handlers), self.logger.level
        with self.assertLogs(self.logger, level=logging.INFO) as logs:
            with self.assertRaises(ConnectionRefusedError):
                with quiet_connection_refusals(self.client):
                    peer._logger.error('A different client failed')
                    self.client._logger.error('Unexpected authentication error')
                    self.refusal()
        self.assertEqual([r.getMessage() for r in logs.records],
                         ['A different client failed', 'Unexpected authentication error'])
        self.assertEqual(self.logger.filters, filters)
        self.assertEqual(self.logger.handlers, handlers)
        self.assertEqual(self.logger.level, level)
        self.assertIs(peer._logger, self.logger)

    def test_cancellation_keeps_logs_and_exception(self):
        with self.assertLogs(self.logger, level=logging.INFO) as logs:
            with self.assertRaises(KeyboardInterrupt):
                with quiet_connection_refusals(self.client):
                    self.preamble()
                    raise KeyboardInterrupt()
        self.assertEqual(len(logs.records), 1)
        self.assertIs(self.client._logger, self.logger)

    def test_clients_without_an_sdk_logger_still_propagate_errors(self):
        client = SimpleNamespace()
        with self.assertRaises(ConnectionRefusedError):
            with quiet_connection_refusals(client):
                raise ConnectionRefusedError()
        self.assertFalse(hasattr(client, '_logger'))


if __name__ == '__main__':
    unittest.main()
