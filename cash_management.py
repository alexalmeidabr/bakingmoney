"""Cash-equivalent funding overlay. Never changes equity targets or ratings."""
import math
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING

VERSION = 'cash_management_v1'
BUY = {'Add', 'Strong Add', 'Starter Buy'}
SELL = {'Sell', 'Strong Sell', 'Trim', 'Strong Trim'}


def number(value, default=0):
    if isinstance(value, bool):
        return default
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (ValueError, TypeError, OverflowError):
        return default


def configured_symbols(settings):
    if not settings.get('action_treat_cash_equivalents_as_cash', True):
        return []
    return list(dict.fromkeys(s.strip().upper() for s in
        str(settings.get('action_cash_equivalent_symbols', '') or '').split(',') if s.strip()))


def shares_for(amount, price, *, up=False):
    return int((Decimal(str(max(0, amount))) / Decimal(str(price))).to_integral_value(
        rounding=ROUND_CEILING if up else ROUND_FLOOR))


def overlay(rows, summary, portfolio, settings, instruments, *, cash_buffer=100):
    """Use actual cash once, not cash-like holdings as though already sold.

    The first configured symbol receives new cash. Releases can use all configured
    holdings in that order. Missing prices and short holdings hold cash management.
    Projected equity-sale proceeds are deliberately not swept before settlement.
    """
    symbols = configured_symbols(settings)
    result = dict(version=VERSION, symbols=symbols, destination=symbols[0] if symbols else None,
                  buy_amount=0., release_amount=0., raw_cash_after=number(portfolio.get('actual_cash')),
                  status='disabled', reason='Cash-equivalent treatment is disabled or no symbol is configured.')
    if not symbols:
        return [], result
    total = number(portfolio.get('portfolio_value_used'))
    cash = number(portfolio.get('actual_cash'))
    minimum_cash = max(0, total * number(settings.get('action_min_cash_unallocated_target')) / 100)
    paper = 'paper_cash_buffer_usd' in settings
    floor = max(minimum_cash, cash_buffer) if paper else minimum_cash + cash_buffer
    buy_demand = sum(max(0, number(r.get('executable_action_amount'))) for r in rows if r.get('action') in BUY)
    sale_proceeds = sum(max(0, number(r.get('executable_action_amount'))) for r in rows if r.get('action') in SELL)
    reservations = max(0, number(summary.get('fulfilled_reservations')))
    result.update(status='hold', raw_cash_floor=floor, equity_buy_amount=buy_demand,
                  planned_stock_sale_proceeds=sale_proceeds, reserved_cash=reservations, reason=None)
    if (total <= 0 or portfolio.get('actual_cash_source') == 'unknown'
            or summary.get('allocation_account_blocked')):
        result['reason'] = 'Verified account cash and allocation data are required for cash management.'
        return [], result
    if any(number(instruments.get(s, {}).get('owned_share_quantity')) < 0 for s in symbols):
        result['reason'] = 'Short cash-equivalent positions require manual review.'
        return [], result
    minimum = max(0, number(settings.get('action_min_executable_trade_amount')))
    # Planned sells reduce the release proposal, not the cash certified for an
    # order. Execution requires broker-confirmed funds after reconciliation.
    shortage = max(0, buy_demand + reservations + floor - cash - sale_proceeds)
    surplus = max(0, cash - buy_demand - reservations - floor)
    actions = []
    for symbol in symbols:
        item = instruments.get(symbol, {})
        price = number(item.get('current_price'))
        owned = max(0, number(item.get('owned_share_quantity')))
        releasing = shortage > .005 and owned >= 1
        parking = shortage <= .005 and symbol == symbols[0] and surplus > .005
        holding = not releasing and not parking
        if holding and symbol != symbols[0] and owned == 0:
            continue
        desired = 0 if holding else shortage if releasing else surplus
        quantity = (min(math.floor(owned), shares_for(desired, price, up=True)) if releasing
                    else shares_for(desired, price)) if price > 0 else 0
        amount = float(Decimal(str(price)) * quantity)
        market_value = owned * price if price > 0 else None if owned else 0
        target_value = max(0, market_value + (-amount if releasing else amount)) if market_value is not None else None
        target = min(100, target_value / total * 100) if target_value is not None else None
        funding = ('Paper purchases require confirmed sale proceeds or settled cash.' if paper else
                   'Sale proceeds must be settled before buying.')
        reason = ('Release cash-equivalent holdings to fund planned stock purchases. ' + funding
                  if releasing else 'Park actual cash left after planned stock purchases, manual reservations and the cash buffer.')
        if holding:
            reason = ('Price refresh required. A usable cash-equivalent price is required to verify this allocation.'
                      if price <= 0 else 'Cash-equivalent allocation. No executable addition or reduction is currently required.')
        blocked = price <= 0 or amount < minimum or quantity == 0
        status = ('Price refresh required' if price <= 0 else 'Below minimum trade amount' if blocked else
                  'Generates cash for stock buys' if releasing else 'Funded from residual actual cash')
        if holding and price > 0:
            status = 'No funding needed'
        row = dict(item, symbol=symbol, company_name=symbol+' cash equivalent',
            row_kind='cash_management', cash_management_version=VERSION,
            cash_management_action='hold' if holding else 'release' if releasing else 'park',
            cash_management_max_buy_amount=amount if not releasing else 0,
            cash_management_max_sell_shares=quantity if releasing else 0,
            linear_model_version=None, allocation_status='ready' if price > 0 else 'pending_data',
            linear_allocation_score=None,
            allocation_execution_blocked=price <= 0, rating='Cash equivalent',
            action='Hold' if holding else 'Watch' if blocked else 'Trim' if releasing else 'Add',
            recommended_action='Hold' if holding else 'Trim' if releasing else 'Add',
            executable_action='Hold' if holding else 'Watch' if blocked else 'Trim' if releasing else 'Add',
            action_amount_direction='none' if holding else 'trim' if releasing else 'add',
            target_weight_mid=target, target_weight_low=target, target_weight_high=target,
            final_target_mid=target, final_target_low=target, final_target_high=target,
            current_position_market_value=market_value,
            current_position_weight=market_value / total * 100 if market_value is not None else None,
            target_gap_amount=desired, position_gap_to_mid=target-market_value / total * 100 if market_value is not None else None,
            action_amount=0 if blocked else amount, executable_action_amount=0 if blocked else amount,
            suggested_share_count=0 if blocked else quantity,
            minimum_trade_size_blocked=not holding and blocked and price > 0,
            minimum_execution_amount=minimum, funding_status=status, reason=reason,
            action_amount_label='—' if blocked else ('Trim' if releasing else 'Add')+f' about ${amount:,.2f}',
            manual_trigger_status='no_manual_trigger', manual_trigger_blocked=False,
            requested_reservation=0., fulfilled_reservation=0., unfulfilled_reservation=0.,
            manual_executable=not blocked, manual_triggers_supported=False,
            price_verification_status='not_applicable',
            decision_path=[dict(title='Cash management', text=reason)],
            linear_explanation=reason, guardrails={})
        actions.append(row)
        if not blocked:
            if releasing:
                result['release_amount'] += amount
                shortage = max(0, shortage-amount)
            else:
                result['buy_amount'] += amount
                surplus = max(0, surplus-amount)
    result.update(status='planned' if any(r['executable_action_amount'] for r in actions) else 'hold',
                  raw_cash_after=max(0, cash+sale_proceeds-buy_demand-result['buy_amount']+result['release_amount']),
                  funding_shortfall=shortage,
                  reason=next((r['funding_status'] for r in actions
                               if not r['executable_action_amount'] and (r['cash_management_action'] != 'hold'
                                   or r['allocation_execution_blocked'])), None))
    if shortage > .005 and not result['reason']:
        result['reason'] = f'Cash-equivalent funding shortfall: ${shortage:,.2f}. Stock buys still require settled funds.'
    return actions, result
