import sqlite3
import unittest

import ib_connections as profiles


class ProfileTests(unittest.TestCase):
    def test_connection_routes_are_available_without_trading_endpoints(self):
        import bakingmoney_mcp_server as mcp
        for method, path in [('GET', '/api/ib-connections'), ('POST', '/api/ib-connections/refresh')]:
            self.assertTrue(any(pattern.fullmatch(path) for pattern in mcp.ROUTES[method]))
        self.assertFalse(any(pattern.fullmatch('/api/orders') for pattern in mcp.ROUTES['POST']))

    def settings(self, **env):
        return profiles.profile_settings('127.0.0.1', 7496, 10, env)

    def test_existing_live_settings_are_preserved(self):
        live = self.settings()['live']
        self.assertEqual((live.host, live.port, live.client_id), ('127.0.0.1', 7496, 10))
        self.assertNotIn('paper', self.settings())

    def test_paper_requires_exact_account_identity(self):
        paper = self.settings(IB_PAPER_ENABLED='true')['paper']
        with self.assertRaisesRegex(profiles.ProfileError, 'IB_PAPER_ACCOUNT_ID'):
            profiles.validate_accounts(None, paper, ['DU123'])

    def test_wrong_account_on_paper_port_is_rejected(self):
        paper = self.settings(IB_PAPER_ENABLED='true', IB_PAPER_ACCOUNT_ID='DU123')['paper']
        self.assertEqual(paper.port, 7497)
        with self.assertRaises(profiles.ProfileError):
            profiles.validate_accounts(None, paper, ['U123'])
        with self.assertRaises(profiles.ProfileError):
            profiles.validate_accounts(None, paper, ['DU123', 'U123'])
        self.assertEqual(profiles.validate_accounts(None, paper, ['DU123']), ['DU123'])

    def test_duplicate_endpoint_and_invalid_port_disable_only_paper(self):
        for value in ('7496', 'no-port', '0', '65536'):
            settings = self.settings(IB_PAPER_ENABLED='true', IB_PAPER_PORT=value, IB_PAPER_ACCOUNT_ID='DU123')
            self.assertIsNone(settings['live'].error)
            with self.assertRaises(profiles.ProfileError):
                profiles.validate_accounts(None, settings['paper'], ['DU123'])

    def test_paper_account_cannot_arrive_on_live_profile(self):
        live = self.settings(IB_PAPER_ENABLED='true', IB_PAPER_ACCOUNT_ID='DU123')['live']
        with self.assertRaises(profiles.ProfileError):
            profiles.validate_accounts(None, live, ['DU123'])

    def test_bindings_cannot_be_reassigned(self):
        conn = sqlite3.connect(':memory:')
        self.addCleanup(conn.close)
        conn.row_factory = sqlite3.Row
        conn.execute('CREATE TABLE ib_accounts (account_id TEXT PRIMARY KEY, connection_profile TEXT)')
        conn.execute("INSERT INTO ib_accounts VALUES ('DU123', 'live')")
        paper = self.settings(IB_PAPER_ENABLED='true', IB_PAPER_ACCOUNT_ID='DU123')['paper']
        with self.assertRaises(profiles.ProfileError):
            profiles.validate_accounts(conn, paper, ['DU123'])
        self.assertEqual(conn.execute('SELECT connection_profile FROM ib_accounts').fetchone()[0], 'live')


if __name__ == '__main__':
    unittest.main()
