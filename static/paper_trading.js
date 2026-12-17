/* Paper monitoring is server-owned. This view only polls and sends explicit local commands. */
(function (host) {
  'use strict';
  function createPaperDashboard(env) {
    const doc = env.document, root = doc.getElementById('paper-trading');
    const el = id => doc.getElementById(id);
    const actions = ['preview', 'arm', 'run', 'reconcile', 'pause', 'stop', 'settings'];
    const fields = [
      ['schedule_mode', 'Schedule', 'select', ['daily', 'interval']],
      ['minutes_after_open', 'Minutes after session open', 'number', 0, 300],
      ['interval_minutes', 'Interval (minutes)', 'number', 15, 240],
      ['min_trade_usd', 'Minimum trade (USD)'], ['max_order_pct', 'Maximum order (% NAV)'],
      ['max_position_pct', 'Maximum position (% NAV)'], ['daily_turnover_pct', 'Daily gross turnover (% NAV)'],
      ['initial_deployment_enabled', 'Allow initial empty-account deployment', 'checkbox'],
      ['initial_turnover_pct', 'Initial deployment turnover (% NAV)'], ['cash_buffer_usd', 'Extra execution cash buffer (USD)'],
      ['max_spread_pct', 'Maximum spread (%)'], ['max_quote_age_seconds', 'Maximum quote age (seconds)'],
      ['max_price_drift_pct', 'Maximum plan price drift (%)'], ['limit_buffer_pct', 'Limit buffer (%)'],
      ['order_timeout_seconds', 'Unfilled order timeout (seconds)'],
    ];
    let data = null, valid = false, busy = false, read = null, write = null, timer = null;
    let generation = 0, failures = 0, offset = 0, accountKey = '', dirty = new Set(), active = false;
    let statusFailed = false, expandedCycles = new Set();
    const visible = () => !doc.hidden && root.classList.contains('active');
    const node = (tag, text, parent) => {
      const n = doc.createElement(tag); if (text !== undefined) n.textContent = text;
      if (parent) parent.appendChild(n); return n;
    };
    const value = v => v == null ? 'Unavailable' : typeof v === 'object' ? JSON.stringify(v) : String(v);
    const message = text => { el('paper-message').textContent = text; };
    const permission = () => data?.permission || {};
    const exactAccount = () => permission().account && /^DUR?[0-9]+$/.test(permission().account)
      && permission().account === data?.control?.account;
    function permitted(action) {
      if (!visible() || !valid || !data?.csrf_token || busy) return false;
      if (['arm', 'run'].includes(action) && (!permission().allowed || !exactAccount() || permission().configured === false)) return false;
      if (['arm', 'run'].includes(action) && el('paper-account-confirm').value !== permission().account) return false;
      if (['arm', 'run', 'preview'].includes(action) && (data.control.busy || data.control.command ||
          (data.cycles || []).some(c => c.id === data.control.last_cycle_id && c.state === 'active'))) return false;
      return true;
    }
    function controls() {
      actions.forEach(a => { el(`paper-${a}`).disabled = !permitted(a); });
      const needs = [];
      if (!valid) needs.push('Load current status before executing.');
      else {
        if (!permission().configured || !exactAccount()) needs.push('Configure and verify the exact paper account first.');
        if (!permission().allowed) needs.push('Paper orders are disabled. Set IB_PAPER_TRADING_ALLOWED=true and restart BakingMoney to permit local paper execution.');
        if (!data.csrf_token) needs.push('Open BakingMoney in its local browser address to use trading controls.');
        if (data.control.busy || data.control.command) needs.push('A paper operation is already in progress.');
        if (data.control.state === 'manual') needs.push('One paper action-plan cycle is executing. Automatic trading is off.');
        else if (data.control.state === 'running') needs.push('Automatic paper trading is enabled.');
        else needs.push('Automatic paper trading is off. Execute action plan now runs just one cycle.');
        if (el('paper-account-confirm').value !== permission().account) needs.push('Type the exact configured paper account to authorize execution.');
      }
      el('paper-readiness').textContent = needs.join(' ');
      el('paper-refresh').disabled = !!read || busy || !visible();
      el('paper-prev').disabled = !!read || busy || offset === 0;
      const counts = [data?.total_orders, data?.total_fills, data?.total_events, data?.total_cycles].filter(Number.isFinite);
      const pageFull = ['orders', 'fills', 'events', 'cycles'].some(k => (data?.[k] || []).length === 50);
      el('paper-next').disabled = !!read || busy || !data || !(counts.some(n => offset + 50 < n) || pageFull);
      fields.forEach(([key]) => { el(`paper-setting-${key}`).disabled = busy || !valid || !data?.csrf_token; });
    }
    function table(title, columns, rows, parent) {
      node('h3', title, parent);
      const wrap = node('div', undefined, parent); wrap.className = 'table-wrap';
      const t = node('table', undefined, wrap), head = node('tr', undefined, node('thead', undefined, t));
      columns.forEach(([, label]) => node('th', label, head));
      const body = node('tbody', undefined, t);
      if (!rows.length) { const cell = node('td', 'No records on this page.', node('tr', undefined, body)); cell.colSpan = columns.length; }
      rows.forEach(row => { const tr = node('tr', undefined, body); columns.forEach(([key]) => node('td', value(row[key]), tr)); });
    }
    function render() {
      const c = data.control, p = permission();
      const status = el('paper-summary'); status.replaceChildren();
      node('p', `State: ${value(c.state)} · Reason: ${value(c.reason)}`, status);
      const monitoring = node('p', `Server monitor: ${data.monitor_running === true ? 'Running' : data.monitor_running === false ? 'Stopped — server monitoring is not running' : 'Unavailable — worker health could not be verified'}`, status);
      if (data.monitor_running !== true) { monitoring.className = 'status warning'; monitoring.setAttribute('role', 'alert'); }
      node('p', `Executor account: ${value(c.account)} · Configured account: ${value(p.account)} · Client: ${value(p.client_id)}`, status);
      node('p', `Environment permission: ${p.allowed ? 'Allowed' : 'Disabled'} · Configured: ${p.configured ? 'Yes' : 'No'} · Browser control: ${data.csrf_token ? 'Available' : 'Unavailable (local same-origin browser required)'}`, status);
      const snap = c.last_snapshot || {};
      node('p', `Latest broker observation: ${value(snap.observed_at)} · NAV: ${value(snap.nav)} · Cash: ${value(snap.cash)} · Settled cash: ${value(snap.settled_cash)} · Available funds: ${value(snap.available_funds)}`, status);
      node('p', `Status loaded: ${new Date().toLocaleTimeString()}. Broker values are from the observation above.`, status);
      const positions = snap.positions && typeof snap.positions === 'object' ? Object.values(snap.positions) : [];
      if (positions.length) table('Observed paper positions', [['symbol','Symbol'],['conid','Contract'],['quantity','Quantity'],['currency','Currency']], positions, status);
      fields.forEach(([key, , type]) => {
        if (dirty.has(key)) return;
        const input = el(`paper-setting-${key}`), v = c.settings?.[key];
        if (type === 'checkbox') input.checked = v === true;
        else input.value = v == null ? '' : String(v);
      });
      const history = el('paper-history'); history.replaceChildren();
      node('h3', `Latest plan / cycle ${value(c.last_cycle_id)}`, history);
      (data.cycles || []).forEach(cycle => {
        const detail = node('details', undefined, history);
        detail.open = expandedCycles.has(String(cycle.id));
        detail.addEventListener('toggle', () => {
          if (detail.open) expandedCycles.add(String(cycle.id)); else expandedCycles.delete(String(cycle.id));
        });
        node('summary', `Cycle ${value(cycle.id)} · ${value(cycle.state)} · ${value(cycle.created_at)}`, detail);
        node('p', `Blocked reasons: ${value(cycle.blocked)}`, detail);
        node('pre', value(cycle.plan), detail);
      });
      table('Orders (active and history)', [['id','ID'],['cycle_id','Cycle'],['symbol','Symbol'],['side','Side'],['quantity','Quantity'],['filled','Filled'],['limit_price','Limit'],['state','State'],['reason','Reason'],['ref','Reference'],['account','Account'],['client_id','Client'],['conid','Contract'],['perm_id','Permanent ID'],['order_id','Broker order'],['created_at','Created'],['updated_at','Updated']], data.orders || [], history);
      table('Fills and fees', [['exec_id','Execution'],['ref','Reference'],['quantity','Quantity'],['cum_qty','Cumulative'],['price','Price'],['commission','Fee (USD)'],['time','Time']], data.fills || [], history);
      table('Audit events', [['id','ID'],['time','Time'],['kind','Kind'],['message','Message']], data.events || [], history);
      el('paper-page').textContent = `Records ${offset + 1}–${offset + 50} · ${value(data.total_orders)} total orders. Each history uses the same page offset.`;
      controls();
    }
    function schedule() {
      if (timer) env.clearTimeout(timer);
      timer = null;
      if (visible()) timer = env.setTimeout(() => { timer = null; refresh(); }, Math.min(60000, 5000 * (2 ** failures)));
    }
    function startRequest(milliseconds, seq) {
      const controller = new env.AbortController();
      let settled = false, deadline = null, rejectStop;
      const stopped = new Promise((_, reject) => { rejectStop = reject; });
      const clearDeadline = () => { if (deadline !== null) env.clearTimeout(deadline); deadline = null; };
      const request = {
        signal: controller.signal, timedOut: false,
        abort(timedOut = false) {
          if (settled || controller.signal.aborted) return;
          clearDeadline(); request.timedOut = timedOut; controller.abort();
          rejectStop(new Error(timedOut ? `Request timed out after ${milliseconds / 1000} seconds` : 'Request cancelled'));
        },
        async fetch(url, options) {
          try {
            // Bound receipt and JSON parsing, even if a transport ignores abort.
            return await Promise.race([(async () => {
              const res = await env.fetch(url, {...options, signal: controller.signal});
              return {res, payload: await res.json()};
            })(), stopped]);
          } finally { settled = true; clearDeadline(); }
        },
      };
      deadline = env.setTimeout(() => {
        // A queued callback from an old view/request cannot affect its successor.
        if (!settled && seq === generation) request.abort(true);
      }, milliseconds);
      return request;
    }
    async function refresh() {
      if (!visible() || busy || read) return;
      if (timer) env.clearTimeout(timer); timer = null;
      const seq = generation, request = startRequest(10000, seq); read = request; controls();
      try {
        const {res, payload} = await request.fetch(`/api/paper-trading?offset=${offset}&limit=50`, {method: 'GET', cache: 'no-store', credentials: 'same-origin'});
        if (!res.ok) throw new Error(payload.error || payload.message || `HTTP ${res.status}`);
        if (seq !== generation || request.signal.aborted || !visible()) return;
        if (!payload.control || !payload.permission) throw new Error('Incomplete status response');
        const nextKey = `${payload.control.account}|${payload.permission.account}|${payload.csrf_token || ''}`;
        if (accountKey && accountKey !== nextKey) { el('paper-account-confirm').value = ''; dirty.clear(); }
        accountKey = nextKey; data = payload; valid = true; failures = 0; render();
        if (statusFailed) message('Status refreshed.'); statusFailed = false;
      } catch (error) {
        if (seq !== generation || (request.signal.aborted && !request.timedOut)) return;
        valid = false; statusFailed = true; failures = Math.min(failures + 1, 4);
        message(`Status unavailable; displayed data may be stale. ${error.message}`);
      } finally {
        if (read === request) read = null;
        controls(); if (seq === generation) schedule();
      }
    }
    async function mutate(action) {
      if (!actions.includes(action) || !permitted(action)) return;
      let body = {};
      if (['arm', 'run'].includes(action)) body = {account: el('paper-account-confirm').value};
      if (action === 'settings') {
        const patch = {};
        for (const [key, , type] of fields) {
          if (!dirty.has(key)) continue;
          const input = el(`paper-setting-${key}`);
          if (type === 'checkbox') patch[key] = input.checked;
          else if (type === 'select') patch[key] = input.value;
          else {
            if (!input.value.trim() || !Number.isFinite(Number(input.value))) { message(`Enter a finite value for ${key}.`); return; }
            patch[key] = Number(input.value);
          }
        }
        if (!Object.keys(patch).length) { message('No settings changes to save.'); return; }
        body = {settings: patch};
      }
      busy = true;
      if (timer) env.clearTimeout(timer); timer = null;
      if (read) { read.abort(); read = null; }
      const seq = ++generation, request = startRequest(20000, seq); write = request;
      const token = data.csrf_token; controls();
      message(`Sending ${action}…`);
      try {
        const {res, payload} = await request.fetch(`/api/paper-trading/${action}`, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json', 'X-Paper-Token': token}, body: JSON.stringify(body)});
        if (seq !== generation || request.signal.aborted || !visible()) return;
        if (!res.ok) throw new Error(payload.error || payload.message || `HTTP ${res.status}`);
        if (action === 'settings') dirty.clear();
        if (['arm', 'run'].includes(action)) el('paper-account-confirm').value = '';
        message(`${action}: ${res.status === 202 ? 'queued; check status and audit below' : 'accepted'}.`);
      } catch (error) {
        if (seq === generation && visible()) message(`${action} ${request.timedOut ? 'outcome unknown' : 'outcome uncertain or rejected'}: ${error.message}. Read status and reconcile before another command. No automatic retry.`);
      } finally {
        if (write === request) write = null;
        busy = false; valid = false; controls();
        if (visible()) await refresh();
      }
    }
    function syncVisibility() {
      const now = visible();
      if (!now) {
        ++generation; if (timer) env.clearTimeout(timer); timer = null;
        if (read) read.abort(); read = null;
        if (write) { write.abort(); message('Command outcome unknown after leaving the view. Read status and reconcile before another command.'); }
        valid = false; el('paper-account-confirm').value = ''; active = false; controls();
      } else if (!active) { active = true; refresh(); }
    }
    fields.forEach(([key, label, type, min, max]) => {
      const wrapper = node('label', undefined, el('paper-fields'));
      node('span', label, wrapper);
      const input = doc.createElement(type === 'select' ? 'select' : 'input'); input.id = `paper-setting-${key}`;
      // getElementById resolves the actual inserted input in a browser.
      wrapper.appendChild(input);
      const control = el(input.id);
      if (type === 'select') min.forEach(v => { const option = node('option', v, control); option.value = v; });
      else { control.type = type || 'number'; control.step = 'any'; if (min != null) control.min = min; if (max != null) control.max = max; }
      control.addEventListener('input', () => dirty.add(key));
      control.addEventListener('change', () => dirty.add(key));
    });
    actions.forEach(action => el(`paper-${action}`).addEventListener('click', () => mutate(action)));
    el('paper-account-confirm').addEventListener('input', controls);
    el('paper-refresh').addEventListener('click', refresh);
    async function page(delta) { if (read || busy) return; offset = Math.max(0, offset + delta); await refresh(); }
    el('paper-prev').addEventListener('click', () => page(-50));
    el('paper-next').addEventListener('click', () => page(50));
    doc.addEventListener('visibilitychange', syncVisibility);
    if (env.MutationObserver) new env.MutationObserver(syncVisibility).observe(root, {attributes: true, attributeFilter: ['class']});
    const portfolio = el('portfolio-account-select');
    if (portfolio) portfolio.addEventListener('change', () => {
      ++generation; valid = false; el('paper-account-confirm').value = ''; dirty.clear();
      if (read) read.abort(); read = null;
      if (write) write.abort();
      controls(); if (visible() && !busy) refresh();
    });
    controls();
    return {refresh, mutate, syncVisibility};
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = {createPaperDashboard};
  if (host.document?.getElementById('paper-trading')) {
    const dashboard = createPaperDashboard(host); dashboard.syncVisibility();
  }
})(typeof window !== 'undefined' ? window : globalThis);
