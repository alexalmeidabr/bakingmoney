"""Completed broker downloads and account-scoped paper portfolio publication."""
import asyncio
from contextlib import closing
from datetime import datetime


SUMMARY_TAGS = ('NetLiquidation,TotalCashValue,SettledCash,AvailableFunds,'
                'BuyingPower,ExcessLiquidity,$LEDGER:ALL')


def fresh_positions(ib):
    """Use the completed result and retain the reader's position subscription."""
    timeout = ib.RequestTimeout
    ib.RequestTimeout = timeout or 10
    completed = False
    try:
        ib.client.cancelPositions()
        rows = ib.reqPositions()
        completed = True
        return rows
    finally:
        try:
            if not completed:
                ib.client.cancelPositions()
        finally:
            ib.wrapper._endReq('positions')
            ib.RequestTimeout = timeout


def fresh_summary(ib):
    """Collect only this completed request's callbacks, preserving SDK delivery."""
    from ib_insync import AccountValue
    rows = {}
    req_id = ib.client.getReqId()
    future = ib.wrapper.startReq(req_id)
    wrapper = ib.wrapper
    original = wrapper.accountSummary
    absent = object()
    previous_override = wrapper.__dict__.get('accountSummary', absent)
    def observe(received_id, account, tag, value, currency):
        # The public event drops reqId. Capture it at the native callback while
        # forwarding every request's original SDK cache and event behavior.
        if received_id == req_id and not future.done():
            rows[(account, tag, currency)] = AccountValue(account, tag, value, currency, '')
        original(received_id, account, tag, value, currency)
    wrapper.accountSummary = observe
    try:
        ib.client.reqAccountSummary(req_id, 'All', SUMMARY_TAGS)
        ib._run(asyncio.wait_for(future, ib.RequestTimeout or 10))
        if not rows:
            raise ValueError('The completed broker summary contained no balances.')
        return list(rows.values())
    finally:
        if previous_override is absent:
            del wrapper.accountSummary
        else:
            wrapper.accountSummary = previous_override
        try:
            ib.client.cancelAccountSummary(req_id)
        finally:
            ib.wrapper._endReq(req_id)


def cache_is_newer(summary, observed_at):
    updated = (summary or {}).get('updated_at')
    return bool(updated and datetime.fromisoformat(updated) > datetime.fromisoformat(observed_at))


def paper_portfolio_matches(summary, cached, snapshot):
    actual = {(str(p.get('contract_key')), p['position'], p.get('avgCost')) for p in cached if p['position']}
    expected = {('conid:'+str(k), p['quantity'], p.get('avg_cost'))
                for k, p in snapshot['positions'].items() if p['quantity']}
    return bool(summary and summary.get('actual_cash') == snapshot['cash'] and actual == expected)


def publish_paper_portfolio(web, snapshot):
    """Publish only after the engine accepts holdings and execution lineage.

    Reuse contract-matched cached prices with their original timestamps. This
    operation requests no quotes and supplies no execution authorization.
    """
    account = snapshot['account']
    with closing(web.get_db_connection()) as conn:
        conn.execute('BEGIN IMMEDIATE')
        try:
            saved_account = web.get_ib_account(conn, account)
            if not saved_account or saved_account.get('connection_profile') != 'paper':
                raise ValueError('Portfolio publication requires the verified paper account.')
            read_started_at = snapshot.get('read_started_at')
            if not read_started_at:
                # Completion alone cannot order a read against another writer.
                return
            summary = web.load_portfolio_summary_cache(conn, account)
            if cache_is_newer(summary, read_started_at):
                return
            cached = web.load_positions_cache(conn, account)
            positions = []
            for key, p in snapshot['positions'].items():
                if not p['quantity']:
                    continue
                positions.append(dict(symbol=p['symbol'], position=p['quantity'], avgCost=p.get('avg_cost'),
                    currency=p['currency'], contract_key='conid:'+str(key), price=None, marketValue=None))
            if len({p['symbol'] for p in positions}) != len(positions):
                raise ValueError('Cannot publish multiple owned contracts under one symbol.')
            # Avoid rewriting the portfolio on every idle monitor tick. An
            # explicit Positions refresh continues to update market valuations.
            if paper_portfolio_matches(summary, cached, snapshot):
                return
            positions = web.overlay_cached_market_fields(positions, cached)
            web.save_positions_cache(conn, positions, account_id=account, commit=False, reconcile_legacy=False)
            web.save_portfolio_summary_cache(conn, dict(account_id=account, base_currency='USD',
                net_liquidation=snapshot['nav'], total_cash_value=snapshot['cash'], actual_cash=snapshot['cash'],
                settled_cash=snapshot['settled_cash'], available_funds=snapshot['available_funds'],
                ledger_cash_usd=snapshot['cash']), account_id=account, commit=False, reconcile_legacy=False)
            conn.commit()
        finally:
            if conn.in_transaction:
                conn.rollback()


def paper_cash_summary(web, account):
    """Use exactly the same saved portfolio and calculation as My Positions."""
    if not account:
        return None
    with closing(web.get_db_connection()) as conn:
        conn.execute('BEGIN')
        saved = web.get_ib_account(conn, account)
        if not saved or saved.get('connection_profile') != 'paper':
            return None
        summary = web.load_portfolio_summary_cache(conn, account)
        if not summary:
            return None
        positions = web.load_positions_cache(conn, account)
        result = web.build_portfolio_cash_summary(conn, positions, account_id=account)
        result.update(account_id=account, updated_at=summary['updated_at'])
        result['cash_equivalent_valuation_complete'] = not result['cash_equivalent_positions'] or all(
            web.safe_number(p.get('marketValue')) is not None
            for p in positions if p['symbol'] in result['cash_equivalent_symbols'])
        return result
