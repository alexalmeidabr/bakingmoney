"""Explicit, local-browser disposition of absent zero-fill paper intents.

Absence is not a broker cancellation receipt. Only fresh bounded evidence plus
an exact human attestation can release this intent; this module never trades.
"""
import json
from datetime import timedelta
import uuid

RESOLVED = 'REVIEWED_NOT_EXECUTED'
REVIEWABLE = {'UNCERTAIN', 'UNTRANSMITTED', 'REJECTION_PENDING', 'SUBMITTING'}
FIELDS = ('ref','account','client_id','conid','symbol','side','quantity','limit_price',
          'state','filled','perm_id','order_id','created_at','cycle_id','row_index')


def install(c):
    c.execute('''CREATE TABLE IF NOT EXISTS paper_order_resolutions (
        review_id TEXT PRIMARY KEY, ref TEXT UNIQUE NOT NULL, request_hash TEXT NOT NULL, receipt TEXT NOT NULL)''')
    index = c.execute("SELECT sql FROM sqlite_master WHERE name='paper_one_active_contract'").fetchone()
    if index and RESOLVED not in index[0]:
        c.execute('DROP INDEX paper_one_active_contract')
        c.execute("CREATE UNIQUE INDEX paper_one_active_contract ON paper_orders(account,conid) WHERE state NOT IN ('FILLED','CANCELLED','REJECTED','REVIEWED_NOT_EXECUTED')")


def receipt(store, review_id):
    with store.db() as c:
        row = c.execute('SELECT request_hash,receipt FROM paper_order_resolutions WHERE review_id=?', (review_id,)).fetchone()
    return (row['request_hash'], json.loads(row['receipt'])) if row else None


def _local(c):
    return dict(control=json.loads(c.execute('SELECT data FROM paper_control WHERE id=1').fetchone()[0]),
        orders=[dict(r) for r in c.execute('SELECT * FROM paper_orders ORDER BY ref')],
        fills=[dict(r) for r in c.execute('SELECT * FROM paper_fills ORDER BY exec_id')],
        active=c.execute("SELECT count(*) FROM paper_cycles WHERE state='active'").fetchone()[0])


def _key(local):
    from paper_execution import digest
    c = local['control']
    return digest(dict(revision=c['revision'], state=c['state'], account=c.get('account'),
        settings=c['settings'], baseline=c.get('last_snapshot'), last_cycle_id=c.get('last_cycle_id'),
        cancel_requested=c.get('cancel_requested'), conflict=c.get('order_resolution_conflict'),
        orders=[{k:o.get(k) for k in FIELDS} for o in local['orders']],
        fills=[{k:f.get(k) for k in ('exec_id','ref','account','client_id','conid','quantity','cum_qty','price','time')}
               for f in local['fills']], active=local['active']))


def _broker_evidence(data):
    # Bind source changes as well as financial identities. Local SDK diagnostics
    # are retained in full: acknowledging one never acknowledges a later update.
    orders=[]
    for remote in sorted(data['orders'],key=lambda x:str((x.get('ref'),x.get('perm_id'),x.get('order_id')))):
        item={k:remote.get(k) for k in ('ref','account','client_id','conid','symbol','side','quantity',
            'filled','status','outside_rth','perm_id','order_id','limit_price','identity_source')}
        if remote.get('identity_source')=='local_cache': item['cached_diagnostic']=remote
        orders.append(item)
    return dict(positions=[{k:p.get(k) for k in ('conid','symbol','quantity','sec_type','currency')}
            for _,p in sorted(data['positions'].items())],orders=orders,
        fills=[{k:f.get(k) for k in ('exec_id','ref','account','client_id','conid','quantity','cum_qty','price','perm_id')}
            for f in sorted(data['fills'],key=lambda x:x.get('exec_id',''))])


def _cached_zero_fill(order, remote):
    from paper_execution import number
    details=remote.get('broker_details') or {}
    if (remote.get('identity_source')!='local_cache' or remote.get('status') not in {'Cancelled','ApiCancelled','Inactive'}
            or details.get('what_if') is not False or details.get('transmit') is not True): return False
    if any(str(remote.get(k))!=str(order[k]) for k in ('ref','account','client_id','conid','symbol','side')): return False
    if any(order[k] not in (None,0) and remote.get(k)!=order[k] for k in ('perm_id','order_id')): return False
    try:
        return (number(remote.get('filled'))==0 and number(remote.get('quantity'))==number(order['quantity'])
            and number(remote.get('limit_price'))==number(order['limit_price'])
            and bool(remote.get('outside_rth',False))==(order.get('trading_session','regular')=='extended'))
    except (ValueError,TypeError,OverflowError): return False


def _acknowledged_cache(store, order, remote):
    from paper_execution import digest
    if not _cached_zero_fill(order,remote): return False
    with store.db() as c:
        row=c.execute('SELECT receipt FROM paper_order_resolutions WHERE ref=?',(order['ref'],)).fetchone()
    if not row: return False
    return any(digest(remote)==digest(old) for old in json.loads(row['receipt'])['final_evidence'].get('cached_diagnostics',[]))


def check_resolved_evidence(engine, orders, data):
    orders=list(orders);by_ref={o['ref']:o for o in orders}
    for kind,items in (('execution',data['fills']),('order',data['orders'])):
        for remote in items:
            local=by_ref.get(remote.get('ref'))
            if not local or local['state']!=RESOLVED: local=matching_resolved(orders,remote)
            if local and not (kind=='order' and _acknowledged_cache(engine.store,local,remote)):
                # This is an investigation hold, not acceptance of these fields.
                # Preserve even malformed or financially conflicting reports.
                with engine.action_lock: hold_conflict(engine,local,remote,kind)


def retain_pending_review(engine, data):
    from paper_execution import date, digest
    with engine.store.db() as c: local = _local(c)
    p = local['control'].get('order_recovery')
    return bool(p and local['control']['state']=='paused' and not local['active']
        and p['evidence']['local_key']==_key(local)
        and p['evidence']['broker_key']==digest(_broker_evidence(data))
        and date(p['created_at']) <= engine.clock() <= date(p['expires_at']))


def _evidence(engine, account, revision, ref):
    from paper_execution import TradingBlocked, TERMINAL, number, date, digest
    with engine.store.db() as c:
        c.execute('BEGIN'); local = _local(c)
    control = local['control']
    # A previous Stop must remain set, but cannot make absence review impossible:
    # the missing intent is precisely what prevents cancellation from finishing.
    # It stays bound in _key and is never cleared by checking or confirming here.
    if control['revision'] != revision or control['state'] != 'paused' or local['active']:
        raise TradingBlocked('Pause execution and refresh this order review; controls changed or a cycle is active.')
    if control.get('order_resolution_conflict'):
        raise TradingBlocked('Broker evidence appeared after a manual resolution; investigation is required.')
    if account != engine.broker.account or account != control.get('account'):
        raise TradingBlocked('Order review requires the exact configured paper account.')
    order = next((o for o in local['orders'] if o['ref'] == ref), None)
    if (not order or order['account'] != account or order['client_id'] != engine.broker.client_id
            or order['state'] not in REVIEWABLE):
        raise TradingBlocked('Choose a currently unresolved order owned by this paper executor.')
    data = engine.broker.snapshot(); engine._identity(data)
    check_resolved_evidence(engine,local['orders'],data)
    blockers = [];cached_diagnostics=[]
    if number(order['filled']) != 0 or any(f['ref'] == ref for f in local['fills']):
        blockers.append('This order has fill evidence; ordinary execution reconciliation is required.')
    age = (engine.clock() - date(order['created_at'])).total_seconds()
    if age < max(120, number(control['settings']['order_timeout_seconds'])):
        blockers.append('The submission is too recent; wait for its cancellation timeout and check again.')
    if any(o['ref'] != ref and o['state'] not in TERMINAL and o['state'] not in REVIEWABLE for o in local['orders']):
        blockers.append('Other working orders must finish or be cancelled before manual order review.')
    orders_by_ref = {o['ref']:o for o in local['orders']}
    for remote in data['orders']:
        if remote.get('account') != account: raise TradingBlocked('Foreign account in order-review snapshot.')
        if _cached_zero_fill(order,remote):
            cached_diagnostics.append(remote)
            continue  # Completed fresh queries contain no matching receipt.
        exact = (remote.get('ref') == ref
            or order['perm_id'] not in (None,0) and remote.get('perm_id') == order['perm_id']
            or order['order_id'] is not None and remote.get('client_id') == order['client_id'] and remote.get('order_id') == order['order_id'])
        ambiguous = remote.get('conid') == order['conid'] and remote.get('ref') not in orders_by_ref
        if exact or ambiguous:
            blockers.append('Broker order history contains this order or an ambiguous matching contract; use ordinary reconciliation.')
        if (remote.get('status') not in {'Filled','Cancelled','ApiCancelled','Inactive'}
                or remote.get('broker_details',{}).get('transmit') is False):
            blockers.append('TWS still reports a working or untransmitted order; resolve it in TWS first.')
    saved_fills = {f['exec_id']:f for f in local['fills']}
    for fill in data['fills']:
        if fill.get('account') != account: raise TradingBlocked('Foreign execution in order-review snapshot.')
        owned = orders_by_ref.get(fill.get('ref'))
        if fill.get('ref') == ref or fill.get('conid') == order['conid'] and not owned:
            blockers.append('Broker execution evidence may belong to this order; manual absence review is unavailable.')
        saved = saved_fills.get(fill.get('exec_id'))
        if not saved or any(str(fill.get(k)) != str(saved[k]) for k in ('ref','account','client_id','conid')) or any(
                number(fill.get(k)) != number(saved[k]) for k in ('quantity','cum_qty','price')):
            blockers.append('Unreconciled or conflicting broker executions exist; wait for ordinary reconciliation.')
        if owned and owned['perm_id'] not in (None,0) and fill.get('perm_id') not in (None,0,owned['perm_id']):
            blockers.append('Broker execution permanent identity differs from its durable intent.')
    baseline = control.get('last_snapshot') or {}
    expected = {str(k): number(p['quantity']) for k,p in baseline.get('positions',{}).items()}
    totals = {}
    for fill in local['fills']:
        owned = orders_by_ref.get(fill['ref'])
        if not owned: raise TradingBlocked('An execution lacks its original order intent.')
        key = str(fill['conid']); totals[key] = totals.get(key,0) + number(fill['quantity']) * (1 if owned['side']=='BUY' else -1)
    if baseline.get('execution_totals') is None or 'positions' not in baseline:
        blockers.append('A verified holdings/execution baseline is required before reviewing an absent order.')
    else:
        old = baseline['execution_totals']
        for key in totals.keys() | old.keys(): expected[key] = expected.get(key,0) + totals.get(key,0) - number(old.get(key,0))
    actual = {str(k):number(p['quantity']) for k,p in data['positions'].items()}
    if any(abs(actual.get(k,0)-expected.get(k,0)) > .000001 for k in actual.keys() | expected.keys()):
        blockers.append('Broker holdings differ from the verified baseline plus recorded executions.')
    witnessed = {}
    for fill in local['fills']: witnessed[fill['ref']] = witnessed.get(fill['ref'],0) + number(fill['quantity'])
    if any(number(o['filled']) > witnessed.get(o['ref'],0) for o in local['orders']):
        blockers.append('A reported fill still lacks complete deduplicated execution evidence.')
    semantic = _broker_evidence(data)
    with engine.store.db() as c:
        if _key(_local(c)) != _key(local): raise TradingBlocked('Order-review inputs changed during broker checks; check again.')
    return dict(order={k:order.get(k) for k in FIELDS}, blockers=sorted(set(blockers)),
        local_key=_key(local), broker_key=digest(semantic), observed_at=data['observed_at'],
        broker_evidence=semantic,cached_diagnostics=cached_diagnostics,
        baseline_at=baseline.get('observed_at'), holdings=[dict(conid=k,expected=expected.get(k,0),actual=actual.get(k,0),
        symbol=data['positions'].get(k,{}).get('symbol',k)) for k in sorted(actual.keys() | expected.keys())],
        broker_order_count=len(data['orders']), broker_execution_count=len(data['fills']))


def _stable(engine, account, revision, ref):
    from paper_execution import TradingBlocked
    first = _evidence(engine, account, revision, ref)
    engine.broker.pump(.25)
    second = _evidence(engine, account, revision, ref)
    if (first['local_key'],first['broker_key']) != (second['local_key'],second['broker_key']):
        raise TradingBlocked('Broker evidence changed between checks; review the new state before continuing.')
    return second


def prepare(engine, account, revision, ref):
    from paper_execution import TradingBlocked, stamp
    evidence = _stable(engine, account, revision, ref)
    proposal = dict(id=uuid.uuid4().hex, account=account, ref=ref, revision=revision,
        created_at=stamp(engine.clock()), expires_at=stamp(engine.clock()+timedelta(seconds=120)),
        eligible=not evidence['blockers'], evidence=evidence)
    with engine.action_lock:
        def publish(c):
            if c['revision'] != revision or c['state'] != 'paused': raise TradingBlocked('Order review was superseded by newer controls.')
            c['order_recovery'] = proposal
        engine.store.change(publish)
    return proposal


def resolve(engine, request):
    from paper_execution import TradingBlocked, date, stamp, digest, encode
    old = receipt(engine.store, request['review_id'])
    if old:
        if old[0] != digest(request): raise TradingBlocked('This manual review already has a different recorded confirmation.')
        return old[1]
    if request.get('confirm_not_executed') is not True or request.get('acknowledge_no_broker_receipt') is not True:
        raise TradingBlocked('Explicit TWS review and acknowledgement of the missing broker receipt are required.')
    if not isinstance(request.get('reason'),str) or not 10 <= len(request['reason'].strip()) <= 1000:
        raise TradingBlocked('Record a review explanation between 10 and 1000 characters.')
    def permission():
        if not engine.broker.allowed: raise TradingBlocked('Explicit paper permission was revoked; no resolution was recorded.')
        if hasattr(engine.broker,'_permission'): engine.broker._permission()
    permission()
    control = engine.store.control(); proposal = control.get('order_recovery') or {}
    if (proposal.get('id') != request['review_id'] or proposal.get('ref') != request['order_ref']
            or proposal.get('account') != request['account'] or proposal.get('revision') != request['expected_revision']
            or not proposal.get('eligible') or not date(proposal['created_at']) <= engine.clock() <= date(proposal['expires_at'])):
        raise TradingBlocked('This order review is stale or ineligible; check broker evidence again.')
    fresh = _stable(engine, request['account'], request['expected_revision'], request['order_ref'])
    prior = proposal['evidence']
    if fresh['blockers'] or (fresh['local_key'],fresh['broker_key']) != (prior['local_key'],prior['broker_key']):
        raise TradingBlocked('Broker or journal evidence changed; check and confirm a new review.')
    with engine.action_lock, engine.store.db() as c:
        c.execute('BEGIN IMMEDIATE'); local = _local(c); value = local['control']
        if (_key(local) != fresh['local_key'] or value.get('order_recovery') != proposal
                or value.get('command') or not date(proposal['created_at']) <= engine.clock() <= date(proposal['expires_at'])):
            raise TradingBlocked('New controls or evidence superseded this confirmation.')
        permission()
        if not 0 <= (engine.clock()-date(fresh['observed_at'])).total_seconds() <= 15:
            raise TradingBlocked('Broker evidence expired while waiting for the journal; check again.')
        original = next(o for o in local['orders'] if o['ref'] == request['order_ref'])
        result = dict(review_id=request['review_id'], ref=request['order_ref'], account=request['account'],
            resolved_at=stamp(engine.clock()), disposition=RESOLVED, broker_terminal_receipt=False,
            request=request, original_order=original, proposal=proposal, final_evidence=fresh)
        c.execute('INSERT INTO paper_order_resolutions VALUES (?,?,?,?)',
            (request['review_id'],request['order_ref'],digest(request),encode(result)))
        c.execute('UPDATE paper_orders SET state=?,reason=?,updated_at=? WHERE ref=?',
            (RESOLVED,'Manually reviewed as not executed; no broker cancellation receipt. Original intent retained.',stamp(engine.clock()),request['order_ref']))
        c.execute('INSERT INTO paper_events(time,kind,message) VALUES (?,?,?)', (stamp(engine.clock()),'order_reviewed',
            f"{original['symbol']} {original['ref']}: manually reviewed as not executed; no order replayed."))
        value.update(state='paused', reason='Unresolved order manually reviewed; Sync broker and run a new preview before execution.',
            order_recovery=None, order_resolution_requires_preview=True,
            last_order_resolution=dict(review_id=request['review_id'],ref=request['order_ref'],resolved_at=result['resolved_at']),
            revision=value['revision']+1)
        c.execute('UPDATE paper_control SET data=? WHERE id=1', (encode(value),))
    return result


def hold_conflict(engine, local, evidence, kind):
    from paper_execution import TradingBlocked, stamp, encode
    issue = dict(ref=local['ref'],symbol=local['symbol'],kind=kind,observed_at=stamp(engine.clock()))
    # Commit the raw observation and persistent latch together. A failure during
    # subsequent pause/cycle cleanup must not leave only an unlatched audit row.
    with engine.store.db() as c:
        c.execute('BEGIN IMMEDIATE')
        value=json.loads(c.execute('SELECT data FROM paper_control WHERE id=1').fetchone()[0])
        c.execute('INSERT INTO paper_order_evidence(ref,time,kind,data) VALUES (?,?,?,?)',
            (local['ref'],stamp(engine.clock()),'error',encode(dict(manual_resolution_conflict=True,issue=issue,evidence=evidence))))
        value['order_resolution_conflict']=issue
        c.execute('UPDATE paper_control SET data=? WHERE id=1',(encode(value),))
    message = 'Broker evidence appeared for a manually reviewed order; execution is held for investigation.'
    engine.store.pause(message,failure=True)
    raise TradingBlocked(message)


def matching_resolved(orders, evidence):
    for local in orders:
        if local['state'] != RESOLVED or str(evidence.get('account')) != str(local['account']):
            continue
        # A nonzero permanent ID identifies the order even when completedOrder
        # omits both API IDs, or other reported fields now conflict.
        if local['perm_id'] not in (None,0) and evidence.get('perm_id')==local['perm_id']: return local
        if any(str(evidence.get(k)) != str(local[k]) for k in ('client_id','conid')): continue
        if (not evidence.get('ref') or evidence.get('ref') == local['ref']
                or local['order_id'] is not None and evidence.get('order_id') == local['order_id']):
            return local
