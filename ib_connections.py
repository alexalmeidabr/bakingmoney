"""Read-only IB session profiles and account identity checks (no trading API)."""
from contextvars import ContextVar
from dataclasses import dataclass


active_profile = ContextVar('ib_connection_profile', default='live')


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class IBProfile:
    id: str
    host: str
    port: int
    client_id: int
    expected_accounts: tuple = ()
    forbidden_accounts: tuple = ()
    error: str | None = None


def profile_settings(live_host, live_port, live_client_id, env):
    paper_account = str(env.get('IB_PAPER_ACCOUNT_ID', '')).strip()
    live_accounts = tuple(x.strip() for x in str(env.get('IB_LIVE_ACCOUNT_IDS', '')).split(',') if x.strip())
    result = {'live': IBProfile('live', live_host, live_port, live_client_id,
                                live_accounts, (paper_account,) if paper_account else ())}
    if str(env.get('IB_PAPER_ENABLED', '')).strip().lower() not in {'1', 'true', 'yes', 'on'}:
        return result
    host = str(env.get('IB_PAPER_HOST', live_host)).strip()
    error = None
    try:
        port = int(env.get('IB_PAPER_PORT', '7497'))
        client_id = int(env.get('IB_PAPER_CLIENT_ID', '20'))
        if not host or not 1 <= port <= 65535 or client_id < 0:
            raise ValueError()
    except (ValueError, TypeError):
        port, client_id = 7497, 20
        error = 'Invalid paper host, port or client ID.'
    aliases = {'localhost', '127.0.0.1', '::1'}
    same_host = host.lower() == str(live_host).lower() or {host.lower(), str(live_host).lower()} <= aliases
    if same_host and port == live_port:
        error = 'Live and paper profiles must use different endpoints.'
    if not paper_account:
        error = 'Set IB_PAPER_ACCOUNT_ID to the exact paper account ID shown in TWS.'
    if paper_account in live_accounts:
        error = 'The paper account cannot be listed in IB_LIVE_ACCOUNT_IDS.'
    result['paper'] = IBProfile('paper', host, port, client_id,
                                (paper_account,) if paper_account else (), (), error)
    return result


def validate_accounts(conn, profile, accounts):
    if profile.error:
        raise ProfileError(profile.error)
    accounts = sorted({str(a).strip() for a in accounts if str(a).strip()})
    if not accounts:
        raise ProfileError('TWS returned no managed accounts; saved data was preserved.')
    if profile.expected_accounts and set(accounts) != set(profile.expected_accounts):
        raise ProfileError('TWS accounts do not match the configured profile account IDs; saved data was preserved.')
    if set(accounts) & set(profile.forbidden_accounts):
        raise ProfileError('The configured paper account appeared on the live connection; saved data was preserved.')
    if conn is not None:
        for account in accounts:
            row = conn.execute('SELECT connection_profile FROM ib_accounts WHERE account_id = ?', (account,)).fetchone()
            if row and row['connection_profile'] and row['connection_profile'] != profile.id:
                raise ProfileError('An account is already bound to another connection profile; saved data was preserved.')
    return accounts


def bind_accounts(conn, profile, accounts):
    validate_accounts(conn, profile, accounts)
    for account in accounts:
        conn.execute('UPDATE ib_accounts SET connection_profile = ? WHERE account_id = ?', (profile.id, account))
