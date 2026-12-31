/* Paper execution is server-owned; this view refreshes only as activity requires. */
(function (host) {
  'use strict';
  function createPaperDashboard(env) {
    const doc = env.document, root = doc.getElementById('paper-trading');
    const el = id => doc.getElementById(id);
    const actions = ['preview', 'arm', 'run', 'reconcile', 'recover', 'pause', 'stop', 'settings','review-order','resolve-order'];
    const actionLabels = {preview: 'Preview', arm: 'Schedule activation', run: 'Paper execution', reconcile: 'Broker sync', recover:'Baseline recovery', pause: 'Pause', stop: 'Stop and cancel', settings: 'Settings'};
    // key, label, input type, group, min/options, max, explanation
    const fields = [
      ['schedule_mode', 'Trading mode', 'select', 'mode', ['manual','daily','interval'], null, 'Manual runs only when you click Execute action plan. Daily evaluates once in a 30-minute window after your chosen delay. Interval repeats during regular US market hours. Save changes to apply the mode; saving pauses execution.'],
      ['minutes_after_open', 'Delay after market open', 'number', 'schedule', 0, 300, 'Minutes after the regular US market opens before the first evaluation. Uses New York time and daylight saving. Daily evaluations missed beyond the 30-minute window are not replayed.'],
      ['interval_minutes', 'Repeat every (minutes)', 'number', 'schedule', 15, 240, 'Time between action-plan evaluations in Interval mode. Orders are still restricted to the instrument’s regular trading session.'],
      ['min_trade_usd', 'Minimum trade · USD', 'number', 'sizing', 1, 100000, 'Skip a trade if its final whole-share value is below this amount. The action plan’s minimum also applies when it is higher.'],
      ['max_order_pct', 'Maximum order · % NAV', 'number', 'sizing', .1, 10, 'Maximum value of one order as a percentage of fresh net liquidation value (NAV). Larger allocation gaps may remain for another evaluation.'],
      ['max_position_pct', 'Maximum position · % NAV', 'number', 'sizing', .1, 10, 'Limits buys toward this maximum portfolio weight. A tighter company cap from the action plan still applies.'],
      ['daily_turnover_pct', 'Daily turnover · % NAV', 'number', 'sizing', .1, 100, 'Maximum gross trading value for the New York trading day. Buys and sells both count, including fills and outstanding order commitments.'],
      ['cash_buffer_usd', 'Minimum cash buffer · USD', 'number', 'sizing', 100, 1000000, 'No Borrowing keeps at least this much USD cash within the Action Plan reserve. Confirmed sale proceeds can fund buys before settlement. Open buys and fees are deducted separately.'],
      ['max_working_orders', 'Maximum working orders', 'number', 'sizing', 1, 10, 'Maximum number of owned orders awaiting a final broker outcome at once. Later eligible trades can be submitted while earlier orders wait for fills. Pending buys reserve cash and fees; all orders reserve turnover. Cancellations keep their slot until acknowledged. Set 1 to wait for each order.'],
      ['initial_deployment_enabled', 'Allow first cash deployment', 'checkbox', 'initial', null, null, 'Allow a separate turnover limit for the first cycle of an empty paper portfolio with no prior executor orders. Other order, position, cash and price limits still apply.'],
      ['initial_turnover_pct', 'First deployment · % NAV', 'number', 'initial', .1, 100, 'Gross turnover limit for that first empty-portfolio cycle, when the option above is enabled. It replaces the regular daily turnover limit for that cycle only.'],
      ['max_spread_pct', 'Default maximum spread · %', 'number', 'market', .01, 1, 'The spread is the difference between ask and bid divided by their midpoint. This limit applies to extended hours and to regular hours unless you set a separate regular limit.'],
      ['regular_max_spread_pct', 'Regular hours maximum spread · %', 'number', 'market', .01, 1, 'Optional. Leave blank to use the default. A higher limit allows wider spreads during broker-confirmed regular hours only.'],
      ['spread_retries', 'Extra spread checks per trade', 'number', 'market', 0, 5, 'Set 0 to turn off or 1 to 5 to recheck wide spreads during the same regular session. A passing check can submit the order automatically. Pause to stop waiting. Submitted orders are never retried.'],
      ['spread_retry_minutes', 'Minutes between spread checks', 'number', 'market', 1, 30, 'Wait 1 to 30 whole minutes after each wide spread. Other trades continue. Checks stop when the cycle is paused or the regular session ends.'],
      ['snapshot_retries', 'Broker snapshot retries', 'number', 'market', 0, 3, 'Retry a timed-out or disconnected broker read up to 3 times. Each retry reconnects and reads the whole account. Enter 0 to pause on the first failure. Orders are never resent.'],
      ['snapshot_retry_seconds', 'Seconds between broker retries', 'number', 'market', 1, 10, 'Wait 1 to 10 whole seconds before each new connection. Broker response time is additional. Pause or Stop interrupts recovery.'],
      ['quote_retries', 'Missing quote retries', 'number', 'market', 0, 5, 'Preview and Execution can request a new live bid and ask when either side is missing. Set 0 to disable or 1 to 5 extra requests per symbol. No order is resent.'],
      ['quote_retry_seconds', 'Seconds between quote retries', 'number', 'market', 1, 10, 'Minimum wait after a missing bid or ask before opening another market data request. Other eligible trades can continue.'],
      ['quote_timeout_seconds', 'Quote request timeout · seconds', 'number', 'market', 1, 10, 'Time allowed for each request to receive both live prices and halt status. Increasing this does not increase the maximum allowed quote age.'],
      ['max_quote_age_seconds', 'Maximum quote age · seconds', 'number', 'market', 1, 10, 'Maximum age of a live bid/ask observation at execution. Delayed or frozen quotes are never accepted.'],
      ['max_price_drift_pct', 'Maximum price drift · %', 'number', 'market', .01, 2, 'Skip a trade when the current bid/ask midpoint differs from the frozen action-plan price by more than this percentage.'],
      ['limit_buffer_pct', 'Limit-price buffer · %', 'number', 'market', 0, .25, 'Buy limits may be this percentage above the ask; sell limits may be this percentage below the bid, rounded to the market tick. Orders remain DAY limit orders. There is no market-order fallback.'],
      ['order_timeout_seconds', 'Cancel unfilled after · seconds', 'number', 'market', 30, 600, 'Request cancellation when an order reaches this age. Partial fills remain recorded and monitoring continues until the broker confirms cancellation.'],
    ];
    let data = null, valid = false, busy = false, read = null, write = null, timer = null, pendingAction = null;
    let generation = 0, failures = 0, offset = 0, accountKey = '', dirty = new Set(), active = false;
    let statusFailed = false, expandedCycles = new Set(), confirmation = null, confirming = false, toastTimer = null, lastSuccessfulRefresh = null;
    let localOperations = {}, connectionReceivedAt = null, ageTimer = null, ageGeneration = 0;
    const expandedReasons = new Set();
    const terminal = new Set(['FILLED','CANCELLED','REJECTED','REVIEWED_NOT_EXECUTED']);
    const reviewable = new Set(['UNCERTAIN','UNTRANSMITTED','REJECTION_PENDING','SUBMITTING']);
    let orderReviewKey='', submittedOrderReview=null;
    Object.assign(actionLabels,{'review-order':'Order evidence check','resolve-order':'Manual order review'});
    const orderLabels = {SUBMITTING:'Submitting',SUBMITTED:'Submitted',PARTIAL:'Partially filled',FILLED:'Filled',CANCELLED:'Cancelled',REJECTED:'Rejected',UNTRANSMITTED:'Awaiting transmission',REJECTION_PENDING:'Rejected — confirmation pending',CANCEL_REQUESTED:'Cancellation requested',UNCERTAIN:'Outcome unknown'};
    const orderTone = state => state==='REVIEWED_NOT_EXECUTED'?'neutral':['UNCERTAIN','REJECTED','UNTRANSMITTED','REJECTION_PENDING'].includes(state) ? 'blocked' : 'submitted';
    orderLabels.REVIEWED_NOT_EXECUTED='Manually reviewed — not executed';
    const visible = () => !doc.hidden && root.classList.contains('active');
    const node = (tag, text, parent) => {
      const n = doc.createElement(tag); if (text !== undefined) n.textContent = text;
      if (parent) parent.appendChild(n); return n;
    };
    const value = v => v == null ? '—' : typeof v === 'object' ? JSON.stringify(v) : String(v);
    const money = v => Number.isFinite(v) ? new Intl.NumberFormat('en-US', {style:'currency',currency:'USD',maximumFractionDigits:0}).format(v) : '—';
    const dollars = v => Number.isFinite(v) ? new Intl.NumberFormat('en-US', {style:'currency',currency:'USD',minimumFractionDigits:2,maximumFractionDigits:2}).format(v) : '-';
    const price = v => Number.isFinite(v) ? new Intl.NumberFormat('en-US', {style:'currency',currency:'USD',minimumFractionDigits:2,maximumFractionDigits:8}).format(v) : '-';
    const percent = v => Number.isFinite(v) ? `${v.toFixed(2)}%` : '-';
    const sessionName = v => v === 'auto' ? 'Automatic' : v === 'extended' ? 'Extended' : 'Regular';
    function snapshotProgress() {
      const control=data?.control, progress=control?.snapshot_retry;
      return progress && progress.revision===control.revision ? progress : null;
    }
    function quoteProgress() {
      const prep=data?.control?.preparation, plan=data?.current_plan;
      if(prep?.status==='running' && prep.quote_waits?.length) return prep.quote_waits[0];
      if(plan?.state==='active' && plan.quote_retries?.length){
        const row=plan.quote_retries[0];
        return {symbol:row.symbol,attempt:row.quote_attempts,limit:plan.plan.settings.quote_retries,reason:row.reason};
      }
      return null;
    }
    function operation() {
      const retry=snapshotProgress();
      if(retry)return `Broker retry ${retry.attempt} of ${retry.limit}`;
      const quote=quoteProgress();
      if(quote)return `${quote.symbol} quote retry ${quote.attempt} of ${quote.limit}`;
      const command = pendingAction || data?.control?.operation || data?.control?.command?.name;
      if (command) return ({preview:'Preparing preview',reconcile:'Syncing broker',recover:'Reconciling reviewed holdings',run:'Executing plan',arm:'Enabling schedule',stop:'Cancelling orders',pause:'Pausing execution',settings:'Saving settings'})[command] || '';
      if (data?.control?.busy) return 'Checking paper account';
      if (!['manual','running'].includes(data?.control?.state)) return '';
      const plan=data?.current_plan, count=data?.activity?.pending_orders || 0;
      if (plan?.state === 'active' && plan.funding_waits?.length)
        return plan.funding_waits.every(r=>r.awaiting_sale?.length) ? 'Waiting for sale confirmation' : 'Waiting for usable cash';
      if (plan?.state === 'active' && plan.spread_retries?.length && plan.next_index >= plan.plan.rows.length)
        return 'Waiting for spread checks';
      if (plan?.state === 'active' && count) {
        if (plan.next_index >= (plan.plan?.rows?.length || 0)) return 'Monitoring submitted orders';
        if (count >= (plan.plan?.settings?.max_working_orders || 5)) return 'Waiting for an order slot';
      }
      return data.control.state === 'manual' ? 'Executing plan' : '';
    }
    function completedExecution() {
      const c=data?.control, plan=data?.current_plan, rows=plan?.plan?.rows, orders=plan?.orders;
      const preview=c?.operation_receipts?.preview;
      // Manual activation advances the preview revision, then completion
      // advances controls once more. Scheduled execution skips the first bump.
      // A later Pause, Stop, settings change or restart retains its own status.
      return valid && exactAccount() && c.state==='paused' && !operation() && !working()
        && !localOperations.preview && !c.cancel_requested && !c.baseline_recovery
        && !c.order_resolution_conflict && !c.order_resolution_requires_preview
        && plan?.state==='completed' && Number.isInteger(plan.revision) && c.revision===plan.revision+1
        && preview?.status==='completed' && preview.cycle_id===plan.id
        && Number.isInteger(preview.revision) && preview.revision>=0 && plan.revision===preview.revision+1
        && plan.plan.account===c.account && !plan.interruption_reason
        && !plan.blocked?.length && !plan.spread_retries?.length && !plan.quote_retries?.length
        && Array.isArray(rows) && rows.length>0 && plan.next_index===rows.length
        && Array.isArray(orders) && orders.length===rows.length
        && rows.every((row,index)=>orders.filter(o=>o.row_index===index && o.symbol===row.symbol
          && o.cycle_id===plan.id && o.account===c.account && o.state==='FILLED'
          && Number.isFinite(o.quantity) && o.quantity>0 && o.filled===o.quantity).length===1);
    }
    const shortReason = reason => {
      if (!reason) return '-';
      if (reason.startsWith('Quote retry ')) return reason.split('. ')[0];
      const exhausted = reason.match(/Quote unavailable after \d+ retr(?:y|ies)/);
      if (exhausted) return exhausted[0];
      if (/market data error (354|2186)/i.test(reason)) return 'Real-time API market data unavailable';
      if (/Fresh real-time bid\/ask/.test(reason)) return 'Fresh real-time bid/ask unavailable';
      return reason.length > 120 ? `${reason.slice(0,117)}...` : reason;
    };
    const permission = () => data?.permission || {};
    const exactAccount = () => /^DUR?[0-9]+$/.test(permission().account || '') && permission().account === data?.control?.account;
    const working = () => !!snapshotProgress() || data?.activity?.working === true || !!data?.control?.busy || !!data?.control?.command || data?.control?.state === 'manual'
      || data?.control?.preparation?.status === 'running'
      || (data?.orders || []).some(o => !terminal.has(o.state)) || (data?.cycles || []).some(c => c.state === 'active');
    function message(text, tone = 'info') {
      if (toastTimer) env.clearTimeout(toastTimer); toastTimer = null;
      el('paper-message').textContent = text; el('paper-toast').hidden = !text;
      el('paper-toast').className = `paper-toast ${tone}`;
      if(el('paper-settings-dialog').open){
        el('paper-settings-feedback').textContent=text;
        el('paper-settings-feedback').hidden=!text;
      }
      if (text && tone !== 'error') toastTimer = env.setTimeout(() => { el('paper-toast').hidden = true; toastTimer = null; }, 6000);
    }
    function closeConfirmation() { confirmation = null; if (el('paper-confirm-dialog').open) el('paper-confirm-dialog').close(); }
    function discardSettings() {
      if (busy) return;
      dirty.clear();
      if (el('paper-settings-dialog').open) el('paper-settings-dialog').close();
      if (data) render();
    }
    function workflowStatus() {
      const connection=data?.broker_connection;
      const elapsed=connectionReceivedAt===null?Infinity:Math.max(0,((env.now || Date.now)()-connectionReceivedAt)/1000);
      const connectionKnown=valid && Number.isFinite(connection?.age_seconds) && connection.age_seconds+elapsed<=75;
      const state=connectionKnown?connection.state:'unknown';
      const ageOf=receipt=>(Date.parse(connection?.server_time)-Date.parse(receipt?.finished_at))/1000+elapsed;
      const recent=age=>Number.isFinite(age) && age>=0 && age<=300;
      const fullTime=receipt=>Number.isFinite(Date.parse(receipt?.finished_at))?new Date(receipt.finished_at).toLocaleString():'time unavailable';
      let syncFresh=false;
      for (const [action,prefix,label] of [['reconcile','sync','sync'],['preview','preview','preview']]) {
        const saved=data?.control?.operation_receipts?.[action];
        if(localOperations[action] && (saved?.id || null)!==localOperations[action].baseline)delete localOperations[action];
        const receipt=localOperations[action] || saved;
        const status=receipt?.status;
        let text=({sending:'Sending request',unknown:'Outcome unknown',queued:'Queued',running:action==='reconcile'?'Syncing broker':'Preparing preview',completed:'Completed',failed:'Failed',interrupted:'Interrupted'})[status] || `Ready to ${label}`;
        if (status==='completed' && receipt.finished_at) text+=` · ${new Date(receipt.finished_at).toLocaleTimeString()}`;
        let tone=status || 'idle';
        let detail=receipt?.message || '';
        if(action==='reconcile') {
          el('paper-sync-connection').textContent=state==='connected'?'TWS connected':state==='disconnected'?'TWS disconnected':'TWS connection not checked recently';
          if(status==='completed') {
            const age=ageOf(receipt);
            const current=recent(age) && state==='connected' && connection.sync_id===receipt.id;
            syncFresh=current;
            text=current?'Synced':Number.isFinite(age) && age>300?'Outdated — sync again':'Sync required';
            tone=current?'completed':'interrupted';
            detail=`Last successful sync: ${fullTime(receipt)}. ${current?'Sync completed in this connection.':'Run Sync broker to refresh broker data.'}`;
          }
        }
        if(action==='preview' && status==='completed') {
          const plan=data?.current_plan;
          const preparing=data?.control?.preparation?.status==='running';
          const historical=preparing || plan?.state==='active' || plan?.state==='completed';
          const completed=completedExecution();
          const matches=plan?.id===receipt.cycle_id && plan?.state==='preview' && plan?.preview_status==='complete';
          const current=valid && !dirty.size && !operation() && !working() && matches && previewCurrent();
          const results=matches?plan.preview_results || []:[];
          const planned=results.filter(r=>r.state==='planned').length, conditional=results.filter(r=>r.funding_sales?.length).length;
          const blocked=results.filter(r=>r.state==='blocked').length-conditional;
          text=completed?'Executed':current?(planned?'Ready':'No executable trades'):historical?'Previous preview':'Outdated — preview again';
          tone=completed || current && planned?'completed':historical?'idle':'interrupted';
          detail=`Last completed preview: ${fullTime(receipt)}.${matches?` ${planned} planned · ${blocked} blocked.`:''}`;
          if(conditional)detail+=` ${conditional} dependent on sale proceeds.`;
          if(completed)detail+=' All orders filled. Start a new preview when you want to prepare another plan.';
          else if(current)detail+=` Execute this plan before ${new Date(plan.validation.expires_at).toLocaleTimeString()}. Fresh quotes, broker balances and fees are checked again.`;
          if(current && !planned)detail+=' Checks completed; no trades are currently eligible.';
          else if(!current && !completed)detail+=dirty.size?' Save settings, then preview again.':preparing?' A replacement plan is being prepared; these preview results are historical.':plan?.state==='active'?' Execution has started; these preview results are historical.':' Run a new preview to check current holdings and market conditions.';
        }
        el(`paper-${prefix}-status`).textContent=text;
        el(`paper-${prefix}-status`).className=`paper-operation-status ${tone}`;
        el(`paper-${prefix}-detail`).textContent=detail;
        el(`paper-${prefix}-detail`).hidden=!detail;
      }
      el('paper-sync-button-label').textContent=syncFresh?'Sync again':'Sync broker';
      el('paper-reconcile').className=syncFresh?'paper-sync-fresh':'';
      el('paper-reconcile').setAttribute('title',syncFresh?'Recently synced. You can refresh broker holdings again manually.':'Read current holdings, balances and orders from the paper broker.');
    }
    function previewConnectionCurrent() {
      const connection=data?.broker_connection, receipt=data?.control?.operation_receipts?.preview;
      const elapsed=connectionReceivedAt===null?Infinity:Math.max(0,((env.now || Date.now)()-connectionReceivedAt)/1000);
      return connection?.state==='connected' && Number.isFinite(connection.age_seconds)
        && connection.age_seconds>=0 && connection.age_seconds+elapsed<=75
        && receipt?.status==='completed' && receipt.id && receipt.cycle_id===data?.current_plan?.id
        && connection.preview_id===receipt.id;
    }
    function previewCurrent() {
      const plan=data?.current_plan, proof=plan?.validation;
      const elapsed=connectionReceivedAt===null?Infinity:Math.max(0,((env.now || Date.now)()-connectionReceivedAt)/1000);
      const server=Date.parse(data?.server_time || data?.broker_connection?.server_time);
      const now=server+elapsed*1000;
      return plan?.state==='preview' && plan.preview_status==='complete' && !plan.stale
        && plan.revision===data?.control?.revision && proof?.version==='validated_preview_v1'
        && previewConnectionCurrent()
        && Date.parse(proof.validated_at)<=now && now<Date.parse(proof.expires_at);
    }
    function permitted(action) {
      if (!visible() || !valid || !data?.csrf_token || busy || confirming) return false;
      if (['review-order','resolve-order'].includes(action)) {
        const c=data.control,p=c.order_recovery;
        if(read || dirty.size || !exactAccount() || permission().configured===false || c.state!=='paused'
            || c.busy || c.command || c.order_resolution_conflict) return false;
        if(action==='review-order')return (data.open_orders || []).some(o=>reviewable.has(o.state));
        return permission().allowed && p?.eligible && currentOrderReview(el('paper-order-select').value)
          && el('paper-order-attest').checked && el('paper-order-ack').checked
          && el('paper-order-reason').value.trim().length>=10 && el('paper-order-reason').value.trim().length<=1000;
      }
      if (['arm','run'].includes(action) && (read || !permission().allowed || !exactAccount() || permission().configured === false || dirty.size)) return false;
      if (['arm','run'].includes(action) && data.control.order_resolution_requires_preview) return false;
      if (action==='run' && !previewCurrent()) return false;
      if (['arm','run','preview'].includes(action) && data.control.order_resolution_conflict) return false;
      if (action === 'arm' && data?.control?.settings?.schedule_mode === 'manual') return false;
      if (action === 'reconcile' && (snapshotProgress() || data?.control?.busy || data?.control?.command)) return false;
      if (action === 'recover' && (read || working() || dirty.size || !exactAccount() || data.control.state !== 'paused' || !data.control.baseline_recovery)) return false;
      if (['arm','run','preview'].includes(action) && data?.control?.baseline_recovery) return false;
      if (['arm','run','preview'].includes(action) && working()) return false;
      return true;
    }
    function controls() {
      if(confirmation?.action==='run' && !previewConnectionCurrent()) {
        closeConfirmation();
        message('Broker connection evidence changed or expired. Run Preview plan again before Execute.', 'error');
      }
      workflowStatus();
      const execution=el('paper-execution-status');
      if(execution)execution.textContent=valid ? operation() || (completedExecution()?'Completed':({paused:'Paused',running:'Scheduled',manual:'Executing once'})[data.control.state] || value(data.control.state)) : 'Unavailable';
      renderOrderResolution();
      renderOrderReview();
      actions.forEach(a => { el(`paper-${a}`).disabled = !permitted(a); });
      el('paper-recover').hidden = !data?.control?.baseline_recovery;
      el('paper-review-order').hidden=!(data?.open_orders || []).some(o=>reviewable.has(o.state));
      el('paper-check-order').disabled=!permitted('review-order');
      el('paper-open-settings').disabled=busy;
      el('paper-settings-cancel').disabled=busy;
      el('paper-settings-close').disabled=busy;
      el('paper-confirm-submit').disabled = !confirmation || !permitted(confirmation.action);
      if(confirmation?.action==='run' && confirmation.preview_id!==data.current_plan?.id) el('paper-confirm-submit').disabled=true;
      if (confirmation) el('paper-confirm-submit').textContent = read ? 'Refreshing status…' : confirmation.action === 'recover' ? 'Accept reviewed holdings' : confirmation.action === 'run' ? 'Execute on paper account' : 'Enable schedule';
      const mode = el('paper-setting-schedule_mode').value || data?.control?.settings?.schedule_mode || 'manual';
      el('paper-schedule-fields').hidden = mode === 'manual';
      el('paper-field-interval_minutes').hidden = mode !== 'interval';
      el('paper-field-initial_turnover_pct').hidden = !el('paper-setting-initial_deployment_enabled').checked;
      el('paper-arm').hidden = data?.control?.settings?.schedule_mode === 'manual';
      const retry=snapshotProgress();
      let readiness = '';
      if (!valid) readiness = 'Status unavailable. Refresh to reconnect.';
      else if (retry) readiness = `${retry.context}. ${retry.reason} Retrying broker snapshot ${retry.attempt} of ${retry.limit}. No new orders until reconciliation succeeds.`;
      else if (quoteProgress()) readiness = `${operation()}. ${quoteProgress().reason} Both live prices are required before placing an order.`;
      else if (!permission().configured || !exactAccount()) readiness = 'The paper account needs configuration or verification.';
      else if (!data.csrf_token) readiness = 'Open the local BakingMoney dashboard to execute paper trades.';
      else if (!permission().allowed) readiness = 'Paper order access is disabled.';
      else if (dirty.size) readiness = 'Save your changes before executing. Saving pauses the schedule.';
      else if (data.control.baseline_recovery) readiness = 'Review the broker holdings baseline before preparing or executing another plan.';
      else if (working()) readiness = operation() ? `${operation()}. Follow progress in Plan & orders below.`
        : data.control.state === 'paused' ? 'Execution is paused. Broker order status still needs reconciliation; see the pause reason below.'
        : 'Orders are being checked. Follow their status below.';
      else if (completedExecution()) readiness = 'All orders filled. Start a new preview to prepare another action plan. Automatic trading remains off.';
      else if (!previewCurrent()) readiness = data.current_plan?.stale_reason || 'Run Preview plan before Execute. Previews expire after at most five minutes or at session close.';
      el('paper-readiness').textContent = readiness; el('paper-readiness').hidden = !readiness;
      const pauseReason = valid && !completedExecution() && data?.control?.state === 'paused' ? data.control.reason : '';
      el('paper-execution-message').textContent = pauseReason ? `Last pause reason: ${pauseReason}` : '';
      el('paper-execution-message').hidden = !pauseReason;
      const issue=data?.control?.last_reconciliation_issue;
      const showIssue=valid && pauseReason && issue?.reason===pauseReason && issue.account===data.control.account;
      el('paper-reconciliation-detail').hidden=!showIssue;
      const evidence=el('paper-reconciliation-evidence');evidence.replaceChildren();
      if(showIssue){
        node('p',`Interrupted check: ${new Date(issue.observed_at).toLocaleString()}. These are the values at the interruption. Sync broker to check current holdings.`,evidence);
        for(const item of issue.differences || [])node('p',`${item.symbol} (contract ${item.conid}): expected ${value(item.expected)} shares; broker reported ${value(item.observed)}. Last verified holdings ${value(item.baseline)}; verified execution totals ${value(item.baseline_executions)} → ${value(item.verified_executions)}.`,evidence);
        for(const item of issue.pending_executions || [])node('p',`${item.symbol}: broker reported ${value(item.filled)} filled shares; execution reports prove ${value(item.witnessed)}.`,evidence);
      }
      el('paper-unsaved').hidden = !dirty.size;
      const progress=data?.control?.preparation;
      const stages={starting:'Starting preparation',market_data:'Collecting quotes',allocation_model:'Calculating allocations',order_checks:'Checking proposed trades'};
      const seconds=Number.isFinite(progress?.elapsed_seconds) ? progress.elapsed_seconds.toFixed(1) : '-';
      const count=Number.isInteger(progress?.total) ? `: ${progress.completed}/${progress.total}` : '';
      el('paper-progress').textContent = progress?.status === 'running'
        ? `${stages[progress.stage] || 'Preparing plan'}${count} · Elapsed ${seconds}s`
        : progress ? `Last preparation ${progress.status === 'complete' ? 'completed' : progress.status} in ${seconds}s.` : '';
      el('paper-progress').hidden = !progress;
      const currentSetting = key => dirty.has(key) ? el(`paper-setting-${key}`).value : data?.control?.settings?.[key];
      const modeLabel = {manual:'Manual only',daily:'Daily schedule',interval:'Interval schedule'}[currentSetting('schedule_mode')] || 'Manual only';
      const sessionText = 'Automatic hours';
      el('paper-session-badge').textContent = sessionText;
      el('paper-mode-summary').textContent = `${modeLabel} / ${sessionText} · ${data?.control?.state === 'running' ? 'Schedule enabled' : 'Schedule off'}${dirty.size ? ' · Unsaved changes' : ''}`;
      el('paper-sizing-summary').textContent = `Minimum trade ${money(Number(currentSetting('min_trade_usd')))} · Maximum order ${Number.isFinite(Number(currentSetting('max_order_pct'))) ? Number(currentSetting('max_order_pct')) + '%' : '-'}${dirty.size ? ' · Unsaved changes' : ''}`;
      el('paper-refresh').disabled = !!read || busy || !visible();
      el('paper-prev').disabled = !!read || busy || offset === 0;
      const counts = [data?.total_orders,data?.total_fills,data?.total_events,data?.total_cycles].filter(Number.isFinite);
      el('paper-next').disabled = !!read || busy || !data || !counts.some(n => offset + 50 < n);
      fields.forEach(([key]) => { el(`paper-setting-${key}`).disabled = busy || !valid || !data?.csrf_token; });
    }
    function reasonDetails(cell, row) {
      const detail=node('details',undefined,cell);detail.className='paper-row-reason';
      const key=JSON.stringify([data?.current_plan?.id,row.id,row.symbol,row.reason]);
      detail.open=expandedReasons.has(key);
      detail.addEventListener('toggle',()=>{if(detail.open)expandedReasons.add(key);else expandedReasons.delete(key);});
      return detail;
    }
    function currentOrderReview(ref){
      const c=data?.control,p=c?.order_recovery;
      return valid && !!p && c.state==='paused' && !c.order_resolution_conflict && p.ref===ref
        && p.account===permission().account && p.revision===c.revision
        && Date.parse(p.expires_at)>(env.now || Date.now)();
    }
    function orderOperation(action,ref){
      const saved=data?.control?.operation_receipts?.[action],local=localOperations[action];
      if(local && saved?.id && saved.id!==local.baseline && saved.account===local.account && saved.order_ref===local.order_ref)delete localOperations[action];
      const result=localOperations[action] || saved;
      return result && result.account===permission().account && result.order_ref===ref?result:null;
    }
    function renderOrderResolution(){
      const c=data?.control,resolution=c?.last_order_resolution;
      const recorded=valid && !read && !busy && exactAccount() && c.state==='paused' && !c.order_resolution_conflict
        && resolution?.review_id && !(data.open_orders || []).some(o=>o.ref===resolution.ref);
      const remaining=(data?.open_orders || []).some(o=>reviewable.has(o.state));
      const text=remaining
        ? 'Manual finding recorded. Execution remains paused. Review the remaining unresolved orders, then Sync broker and run a new preview.'
        : 'Manual finding recorded. Execution remains paused. Next: Sync broker, then run Preview plan.';
      const banner=el('paper-order-result');
      banner.hidden=!(recorded && c.order_resolution_requires_preview);
      banner.textContent=banner.hidden?'':text;
      if(recorded && submittedOrderReview && submittedOrderReview.account===permission().account
          && submittedOrderReview.order_ref===resolution.ref && submittedOrderReview.review_id===resolution.review_id
          && el('paper-order-dialog').open && el('paper-order-select').value===resolution.ref){
        submittedOrderReview=null;
        el('paper-order-dialog').close();
        el('paper-order-attest').checked=false;el('paper-order-ack').checked=false;
        el('paper-order-reason').value='';
        message(text,'success');
      }
    }
    function renderOrderReview(){
      if(!data)return;
      const c=data.control,p=c.order_recovery,ref=el('paper-order-select').value;
      const current=currentOrderReview(ref);
      const key=JSON.stringify([permission().account,c.revision,p?.id,ref,current]);
      if(key!==orderReviewKey){
        orderReviewKey=key;el('paper-order-attest').checked=false;el('paper-order-ack').checked=false;
      }
      const parent=el('paper-order-evidence');parent.replaceChildren();
      const selected=(data.open_orders || []).find(o=>o.ref===ref);
      renderBrokerIssue(parent,selected?.broker_issue,selected?.state);
      if(c.last_order_resolution?.ref===ref && !(data.open_orders || []).some(o=>o.ref===ref)){
        node('p','Manual resolution recorded. Execution remains paused. Sync broker and run a new preview.',parent);return;
      }
      let pending=false;
      for(const action of ['review-order','resolve-order']){
        const job=orderOperation(action,ref);
        if(!job || action==='resolve-order' && p && job.review_id && job.review_id!==p.id)continue;
        const label=action==='review-order'?'Evidence check':'Manual finding';
        if(action==='review-order' && job.status==='completed' && (!current || job.revision!==c.revision)){
          const when=Number.isFinite(Date.parse(job.finished_at))?new Date(job.finished_at).toLocaleString():'time unavailable';
          node('p',`Last checked: ${when} — check again.`,parent);
          continue;
        }
        const status={sending:'Sending request',queued:'Queued',running:action==='review-order'?'Checking broker evidence':'Recording manual finding',
          completed:'Completed',failed:'Failed',interrupted:'Interrupted',unknown:'Outcome unknown'}[job.status];
        if(status)node('p',`${label}: ${status}. ${job.message || ''}`,parent);
        if(['sending','queued','running'].includes(job.status))pending=true;
      }
      if(pending)return;
      if(!current){
        node('p',c.busy || c.command?'Checking broker evidence…':p?'Evidence review is out of date. Check broker evidence again.':'Select the order, then check fresh broker evidence. '+(c.reason || ''),parent);
        if(p?.ref===ref && p.account===permission().account){
          for(const reason of p.evidence?.blockers || [])node('p',`Previous check: ${reason}`,parent);
        }
        return;
      }
      const e=p.evidence,o=e.order;
      node('p',`${o.symbol} · ${o.side} ${o.quantity} at ${price(o.limit_price)} · ${p.account} · API order ${o.order_id ?? 'unknown'}`,parent);
      node('p',`Reference: ${o.ref}`,parent);
      node('p',`Broker checked ${new Date(e.observed_at).toLocaleString()}. Review expires ${new Date(p.expires_at).toLocaleString()}.`,parent);
      node('p',p.eligible?'Eligible for your explicit review. Broker absence is not a cancellation receipt.':'Cannot resolve this order manually:',parent);
      if(e.cached_diagnostics?.length){
        node('p','A local cached status remains. Your manual finding would preserve this diagnostic, not accept it as broker confirmation. Fresh broker checks must contain no matching receipt and all safeguards must pass.',parent);
        const cache=node('details',undefined,parent);node('summary','Preserved local cached status',cache);
        node('pre',JSON.stringify(e.cached_diagnostics,null,2),cache);
      }
      for(const reason of e.blockers || [])node('p',reason,parent);
      table('Verified holdings',[['symbol','Symbol'],['expected','Expected shares'],['actual','Broker shares']],e.holdings || [],parent);
    }
    function renderBrokerIssue(parent,issue,state){
      if(!issue)return;
      node('p',issue.summary,parent);
      if(issue.guidance && reviewable.has(state))node('p',issue.guidance,parent);
    }
    function table(title, columns, rows, parent) {
      node('h3', title, parent);
      const wrap = node('div', undefined, parent); wrap.className = 'table-wrap';
      const t = node('table', undefined, wrap), head = node('tr', undefined, node('thead', undefined, t));
      columns.forEach(([,label]) => node('th', label, head));
      const body = node('tbody', undefined, t);
      if (!rows.length) { const cell = node('td','No records yet.',node('tr',undefined,body)); cell.colSpan = columns.length; }
      rows.forEach(row => { const tr = node('tr',undefined,body); columns.forEach(([key,,format]) => {
        const text = format ? format(row[key]) : value(row[key]);
        const cell = node('td',undefined,tr);
        if (row.sizing?.[key]) {
          const [main,note]=row.sizing[key];
          cell.textContent=main;
          if(note)node('small',note,cell).className='paper-size-note';
        } else if (key === 'state') {
          const badge = node('span',text,cell); badge.className = `paper-state ${row.tone || 'neutral'}`;
        } else if (key === 'reason' && (row.check || row.sizing?.details.length || row.submission?.length || row.resolution || row.broker_issue)) {
          const check=row.check || {}, broker=check.broker_preview, q=check.quote;
          renderBrokerIssue(cell,row.broker_issue,row.native_state);
          const detail=reasonDetails(cell,row);
          node('summary',row.broker_issue ? 'Reconciliation / broker evidence' : row[key] ? text : row.submission?.length ? 'Submission details / broker messages' : broker?.commission_source==='maximum_range' ? 'Fee range used / check details' : broker?.warningText || broker?.messages?.length ? 'Broker warning / check details' : 'Check details',detail);
          if(row[key])node('p',row[key],detail);
          for(const line of row.sizing?.details || [])node('p',line,detail);
          if(row.resolution){
            node('p',`Manual review: ${new Date(row.resolution.resolved_at).toLocaleString()}. No broker cancellation receipt.`,detail);
            node('p',row.resolution.request.reason,detail);
            const audit=node('details',undefined,detail);node('summary','Preserved order-review evidence',audit);node('pre',JSON.stringify(row.resolution,null,2),audit);
          }
          if(q){
            node('p',`Bid ${price(q.bid)} · Ask ${price(q.ask)}`,detail);
            if(q.observed_at)node('p',`Quote received ${new Date(q.observed_at).toLocaleString()}`,detail);
          }
          if(Number.isFinite(check.spread_pct))node('p',`Spread ${value(check.spread_pct)}% · Limit ${value(check.max_spread_pct)}%`,detail);
          // A final balance block supersedes the earlier WhatIf budget.
          const policy=row.funding ? null : check.cash_policy;
          if(Number.isFinite(policy?.budget))
            node('p',`No Borrowing · Verified sales ${price(policy.verified_proceeds)}. Eligible cash ${price(policy.cash_ceiling)}. Protected cash ${price(policy.protected_cash)}, commitments ${price(policy.commitments)}, fee ${price(policy.fee)}. Buy budget ${price(policy.budget)}.`,detail);
          if(check.quote_attempts)node('p',`Live quote retries used · ${check.quote_attempts}`,detail);
          for(const prior of check.previous_spreads || [])
            node('p',`Previous check ${new Date(prior.checked_at).toLocaleString()} · ${prior.reason}`,detail);
          if(broker){
            const supplied=v=>v==null?'Not supplied':Math.abs(Number(v))>=1e100?'Not supplied (IBKR unset)':value(v);
            node('p',`TWS preview status: ${supplied(broker.status)}`,detail);
            node('p',`Commission estimate: ${supplied(broker.commission)} · Currency: ${supplied(broker.commissionCurrency)}`,detail);
            node('p',`Minimum commission: ${supplied(broker.minCommission)} · Maximum commission: ${supplied(broker.maxCommission)}`,detail);
            if(Number.isFinite(broker.reserved_commission))node('p',`Fee reserved: ${price(broker.reserved_commission)} (${broker.commission_source==='maximum_range'?'broker range maximum':'single broker estimate'})`,detail);
            if(broker.warningText)node('p',`Broker warning: ${broker.warningText}`,detail);
            for(const item of (broker.messages || []).slice(0,20))node('p',`Broker message ${value(item.code)}: ${value(item.message)}`,detail);
            if(broker.error)node('p',`Broker error${broker.error_code!=null?' '+broker.error_code:''}: ${broker.error}`,detail);
          }
          for(const event of row.submission || []){
            const item=event.data || {}, at=new Date(event.time).toLocaleString();
            if(event.kind==='dispatch')node('p',`Dispatch ${at}: order ${value(item.order_id)}, transmit=${value(item.transmit)}, whatIf=${value(item.what_if)}, ${value(item.exchange)} ${value(item.tif)}`,detail);
            else {
              if(item.status)node('p',`TWS ${event.kind} ${at}: ${item.status}${item.transmit===false?' — untransmitted':''}`,detail);
              if(item.message)node('p',`Broker message${item.code!=null?' '+item.code:''}: ${item.message}`,detail);
              if(item.warning)node('p',`Broker warning: ${item.warning}`,detail);
              if(item.why_held)node('p',`Held reason: ${item.why_held}`,detail);
              if(item.advanced_error)node('p',`Broker rejection details: ${item.advanced_error}`,detail);
              for(const log of item.log || [])if(log.message)node('p',`Order log${log.code?' '+log.code:''}: ${log.message}`,detail);
            }
          }
          if(row.submission?.length){
            const raw=node('details',undefined,detail);node('summary','Recorded submission evidence (dispatch, latest errors and latest 50 events)',raw);
            node('pre',JSON.stringify(row.submission,null,2),raw);
          }
        } else if (key === 'reason' && row[key] && text !== row[key]) {
          const detail = reasonDetails(cell,row);
          node('summary',text,detail); node('p',row[key],detail);
        } else cell.textContent = text;
      }); });
      return t;
    }
    // Display the original allocation separately from broker and preview quantities.
    // Never reconstruct a missing plan from target weights or affordable shares.
    function planSizing(item,entry) {
      const count=item.suggested_share_count, amount=item.executable_action_amount;
      const planned=Number.isSafeInteger(count) && count>0;
      const funding=!entry.native_state && (entry.funding || entry.check?.funding);
      const sizing={details:[]};
      if(funding || (planned && entry.quantity==null)) {
        sizing.quantity=[planned ? `${count} planned` : '—'];
        sizing.estimated_value=Number.isFinite(amount) && amount>0 ? [dollars(amount),'planned'] : ['—'];
        if(funding)sizing.limit_price=['—'];
      } else if(planned && count!==entry.quantity) {
        sizing.quantity=[value(entry.quantity),`${count} planned`];
      }
      if(!funding)return sizing;
      const {affordable_shares:affordable,limit_price:limit,budget,minimum}=funding;
      if(Number.isSafeInteger(affordable) && affordable>=0)
        sizing.quantity.push(`${affordable} affordable`);
      if(!Number.isFinite(limit) || limit<=0)return sizing;
      sizing.limit_price=[price(limit),'last checked'];
      if(!Number.isFinite(budget))return sizing;
      // The order budget stops at zero. Include any uncovered reserve and
      // costs when reporting how much extra cash would actually be needed.
      const {cash,settled_cash,available_funds,reserve_and_commitments,buffer,fee}=funding;
      const balances=Number.isFinite(funding.cash_ceiling) ? [funding.cash_ceiling] : [cash,settled_cash,available_funds];
      const costs=[reserve_and_commitments,buffer,fee];
      const net=budget===0 && [...balances,...costs].every(Number.isFinite)
        ? Math.min(0,Math.min(...balances)-reserve_and_commitments-buffer-fee) : budget;
      const explain=(label,n)=>{
        const cost=n*limit, gap=cost-net;
        sizing.details.push(`${label} · ${n} ${n===1?'share':'shares'} at ${price(limit)} = ${dollars(cost)}${gap>0 ? ` (${dollars(gap)} short)` : ''}.`);
      };
      if(planned)explain('Action plan',count);
      if(Number.isFinite(minimum) && minimum>0) {
        // Compare whole-share value as execution does. Division alone can
        // round an exact threshold slightly above an integer.
        const whole=Math.floor(minimum/limit);
        explain('Minimum trade',whole*limit<minimum ? whole+1 : whole);
      }
      return sizing;
    }
    function renderPlan(parent) {
      const current = data.current_plan, rows = current?.plan?.rows || [], results = current?.preview_results || [];
      const linked = current?.orders || [], seen = new Set();
      const orderRow = (order, item={}) => {
        seen.add(order.id);
        return {...order,side:order.side === 'BUY' ? 'Buy' : 'Sell',target_weight_mid:item.target_weight_mid,
          native_state:order.state,
          check:order.cycle_id===current?.id ? current.checks?.[String(order.row_index)] : null,
          estimated_value:Number.isFinite(order.quantity) && Number.isFinite(order.limit_price) ? order.quantity*order.limit_price : null,
          state:orderLabels[order.state] || order.state,tone:orderTone(order.state)};
      };
      const entries = rows.map((item,index)=>{
        const order = linked.find(o=>o.cycle_id === current.id && o.row_index === index);
        if (order) return orderRow(order,item);
        const result = results.find(r=>r.row_index === index);
        const funding = current.state === 'active' && current.funding_waits?.find(r=>r.row_index === index);
        if (funding) return {...item, check:current.checks?.[String(index)], side:'Buy', tone:'blocked',
          state:funding.awaiting_sale?.length ? 'Waiting for sale' : 'Waiting for funds',
          trading_session:funding.trading_session, funding:funding.funding,
          reason:funding.awaiting_sale?.length ? funding.reason :
            `Next balance check at ${new Date(funding.retry_at).toLocaleTimeString()}. ${funding.reason}`};
        if (current.state === 'preview' && !current.stale && result?.funding_sales?.length)
          return {...item, check:current.checks?.[String(index)], side:'Buy', state:'Needs sale proceeds', tone:'blocked',
            trading_session:current.checks?.[String(index)]?.quote?.trading_session,
            reason:`Depends on confirmed proceeds from ${result.funding_sales.join(', ')}. ${result.reason}`};
        const missing = current.state === 'active' && current.quote_retries?.find(r=>r.row_index === index);
        if (missing) return {...item, check:current.checks?.[String(index)], side:/Trim|Sell/.test(item.action) ? 'Sell' : 'Buy',
          state:'Waiting for quote', tone:'blocked', trading_session:missing.trading_session,
          reason:`Quote retry ${missing.quote_attempts} of ${current.plan.settings.quote_retries} due ${new Date(missing.retry_at).toLocaleTimeString()}. ${missing.reason}`};
        const waiting = current.state === 'active' && current.spread_retries?.find(r=>r.row_index === index);
        if (waiting) return {...item, check:current.checks?.[String(index)], side:/Trim|Sell/.test(item.action) ? 'Sell' : 'Buy',
          state:'Waiting for spread', tone:'blocked', trading_session:'regular',
          reason:`Recheck ${waiting.attempt} of ${current.plan.settings.spread_retries} due ${new Date(waiting.retry_at).toLocaleTimeString()}. ${waiting.reason}`};
        const block = (current.blocked || []).find(b=>b.row_index === index || (b.row_index == null && b.symbol === item.symbol));
        const reason = block?.reason || (current.state === 'preview' && result?.state === 'blocked' ? result.reason : '') || item.execution_blocked_reason;
        let state = reason ? 'Blocked' : current.state === 'preview' ? 'Needs preview' : current.state === 'active' ? 'Awaiting execution'
          : current.state === 'abandoned' ? 'Not attempted' : 'Skipped';
        if (current.state === 'preview' && !reason) {
          if (current.stale) state='Needs preview';
          else if (current.preview_status === 'checking') state='Checking';
          else if (current.preview_status === 'complete' && result?.state === 'planned') state='Planned';
        }
        // Even a previous success needs review after settings or control changes.
        if (current.stale) state='Needs preview';
        // A terminal block supersedes the earlier preview's size and price.
        return {...item,...(block ? {} : result),check:current.checks?.[String(index)],funding:block?.funding,
          side:result?.side === 'SELL' || /Trim|Sell/.test(item.action) ? 'Sell' : 'Buy',
          trading_session:result?.trading_session || current.plan.settings?.trading_session || 'regular',
          state,tone:state === 'Blocked' ? 'blocked' : state === 'Planned' ? 'planned' : 'neutral',
          reason:reason || (state === 'Not attempted' ? `Execution stopped before this trade was attempted. ${current.interruption_reason || 'Run a new preview before executing.'}`
            : state === 'Needs preview' ? 'Run a new preview to check this trade.' : state === 'Checking' ? 'Preview checks are in progress.' : state === 'Skipped' ? 'No order was submitted for this trade.' : null)};
      });
      entries.forEach((entry,index)=>{entry.sizing=planSizing(rows[index],entry);});
      [...linked,...(data.open_orders || [])].forEach(order=>{if(!seen.has(order.id))entries.push(orderRow(order));});
      const summary=node('p','',parent); summary.id='paper-plan-summary'; summary.className='paper-plan-summary'; summary.setAttribute('role','status');
      const counts = ['Planned','Needs sale proceeds','Waiting for sale','Waiting for funds','Waiting for quote','Waiting for spread','Blocked','Needs preview','Checking','Not attempted'].map(state=>[state,entries.filter(r=>r.state === state).length]).filter(([,n])=>n);
      const stateNote = current?.state === 'abandoned' ? 'Execution interrupted. ' : current?.stale ? 'Preview outdated. ' : current?.preview_status === 'incomplete' ? 'Preview incomplete. ' : current?.preview_status === 'checking' ? 'Preview checking. ' : current?.state === 'preview' && !current.preview_status ? 'Saved plan needs a new preview. ' : '';
      summary.textContent = stateNote + (current ? `${counts.map(([s,n])=>`${n} ${s.toLowerCase()}`).join(' · ') || 'Broker order status shown below'} · Updated ${new Date(current.created_at).toLocaleString()}` : 'Sync broker, then preview your action plan.');
      const note=node('p','Estimates only. Execution checks fresh quotes and balances and may skip blocked trades. Cash and turnover limits may reduce actual orders.',parent);
      if(current?.state==='preview' && current.plan?.settings?.spread_retries)
        note.textContent='Preview does not schedule spread checks. During execution, wide spreads may be checked again in the same regular session.';
      if(current?.state==='active' && (current.spread_retries?.length || current.quote_retries?.length))
        note.textContent='Other trades can continue. Waiting trades may execute automatically after fresh checks. Pause to stop further submissions.';
      if((current?.state==='active' && current.funding_waits?.length) || (current?.state==='preview' && results.some(r=>r.funding_sales?.length)))
        note.textContent='After sales fill, buys can submit automatically if settled cash or verified sale proceeds cover the purchase and all checks pass within 30 seconds. Pause to stop waiting. If funds remain unavailable, run a new preview after settlement.';
      note.id='paper-plan-note'; note.className='paper-hint';
      const t=table('Plan & orders',[['symbol','Symbol'],['side','Side'],['trading_session','Allowed hours',sessionName],['target_weight_mid','Target',percent],['quantity','Shares'],['estimated_value','Est. value · USD',dollars],['limit_price','Limit · USD',price],['filled','Filled'],['state','Status'],['reason','Details',shortReason]],entries,parent);
      t.id='paper-plan-table';
    }
    function render() {
      const c = data.control, p = permission(), snap = c.last_snapshot || {};
      el('paper-account').textContent = p.account || 'Account not configured';
      el('paper-account-state').textContent = p.configured && exactAccount() ? 'Verified paper account' : 'Setup required';
      const status = el('paper-summary'); status.replaceChildren();
      const stateLabels = {paused:'Paused',running:'Scheduled',manual:'Executing once'};
      const kpi = (label, text, tone='', detail='') => {
        const card = node('div',undefined,status);
        card.className=`paper-kpi ${tone}`;
        node('span',label,card);
        const amount = node('strong',text,card);
        if(detail)node('small',detail,card);
        return amount;
      };
      const pending=data.activity?.pending_orders ?? (data.orders || []).filter(o=>!terminal.has(o.state)).length;
      kpi('Execution',operation() || (completedExecution()?'Completed':stateLabels[c.state] || value(c.state)),completedExecution() || c.state !== 'paused' || operation() ? 'accent' : '').id='paper-execution-status';
      kpi('Order monitor',data.monitor_running === true ? pending ? `Monitoring ${pending} ${pending === 1 ? 'order' : 'orders'}` : 'Idle · no open orders' : data.monitor_running === false ? 'Stopped' : 'Unavailable',data.monitor_running === true ? '' : 'warning');
      kpi('Pending orders',String(pending));
      const cash = data.portfolio_summary?.account_id === c.account ? data.portfolio_summary : {};
      kpi('Portfolio value',money(cash.portfolio_value_used));
      const settled = cash.account_id && snap.account===cash.account_id && Number.isFinite(snap.settled_cash)
        ? `Settled ${dollars(snap.settled_cash)}` + (snap.verified_proceeds>0 ? ` · Verified sales ${dollars(snap.verified_proceeds)}` : '') : '';
      kpi('Actual Cash',dollars(cash.actual_cash),'',settled);
      const valued = cash.cash_equivalent_valuation_complete !== false;
      kpi('Cash-like Holdings',valued ? dollars(cash.cash_equivalent_value) : 'Price unavailable');
      const available = kpi('Cash-like Available',valued ? dollars(cash.cash_like_available) : 'Price unavailable');
      available.title='Actual cash plus cash-equivalent holdings such as SGOV. No Borrowing uses only settled USD and verified sale proceeds within actual cash and broker limits, less the reserve, commitments and fees.';
      const modes = {manual:'Manual only',daily:'Daily schedule',interval:'Interval schedule'};
      el('paper-mode-status').textContent = `${modes[c.settings?.schedule_mode] || 'Manual only'} / Automatic hours · ${c.state === 'running' ? 'Enabled' : 'Schedule off'}`;
      el('paper-observed').textContent = (snap.observed_at ? `Broker data: ${new Date(snap.observed_at).toLocaleString()}` : 'Broker data will appear after Preview or Sync broker.')
        + (cash.updated_at ? ` · Portfolio saved: ${new Date(cash.updated_at).toLocaleString()}` : ' · Portfolio balances unavailable. Sync broker.');
      fields.forEach(([key,,type]) => { if (dirty.has(key)) return; const input=el(`paper-setting-${key}`),v=c.settings?.[key]; if(type==='checkbox')input.checked=v===true;else input.value=v==null?'':String(v); });
      const history=el('paper-history'); history.replaceChildren();
      renderPlan(history);
      const orders=node('details',undefined,history); node('summary','Order history',orders);
      orders.open=expandedCycles.has('orders'); orders.addEventListener('toggle',()=>{if(orders.open)expandedCycles.add('orders');else expandedCycles.delete('orders');});
      table('Submitted orders',[['symbol','Symbol'],['side','Side'],['trading_session','Allowed hours',sessionName],['quantity','Shares'],['filled','Filled'],['limit_price','Limit · USD',price],['state','Status'],['reason','Details']],(data.orders || []).map(o=>({...o,native_state:o.state,state:orderLabels[o.state] || o.state,tone:orderTone(o.state)})),orders);
      const cycles=node('details',undefined,history); cycles.className='paper-history-detail'; node('summary','Plans and execution details',cycles);
      cycles.open=expandedCycles.has('plans'); cycles.addEventListener('toggle',()=>{if(cycles.open)expandedCycles.add('plans');else expandedCycles.delete('plans');});
      (data.cycles || []).forEach(cycle=>{
        const detail=node('details',undefined,cycles); detail.open=expandedCycles.has(String(cycle.id));
        detail.addEventListener('toggle',()=>{if(detail.open)expandedCycles.add(String(cycle.id));else expandedCycles.delete(String(cycle.id));});
        node('summary',`${value(cycle.state)} · ${value(cycle.created_at)}`,detail);
        const blocked=cycle.blocked || []; blocked.forEach(b=>node('p',`${b.symbol || ''}: ${b.reason || value(b)}`,detail));
        table('Action plan',[['symbol','Symbol'],['action','Action'],['target_weight_mid','Target',percent],['execution_blocked_reason','Details',shortReason]],cycle.plan?.rows || [],detail);
        const audit=node('details',undefined,detail); node('summary','Technical reference',audit); node('pre',value(cycle),audit);
      });
      table('Fills',[['exec_id','Execution'],['quantity','Shares'],['price','Price · USD'],['commission','Fee · USD'],['time','Time']],data.fills || [],history);
      const events=node('details',undefined,history); node('summary','Activity log',events);
      events.open=expandedCycles.has('events'); events.addEventListener('toggle',()=>{if(events.open)expandedCycles.add('events');else expandedCycles.delete('events');});
      table('Events',[['time','Time'],['message','Message']],data.events || [],events);
      el('paper-page').textContent=`Page ${Math.floor(offset/50)+1} · ${data.total_orders || 0} orders`;
      controls();
    }
    function schedule() {
      if(timer)env.clearTimeout(timer); timer=null;
      if(ageTimer)env.clearTimeout(ageTimer);ageTimer=null;
      const delay = failures ? Math.min(60000,5000*(2**failures)) : snapshotProgress() || quoteProgress() ? 1000 : working() ? 5000 : data?.broker_connection || data?.control?.state==='running' ? 60000 : null;
      const updated = lastSuccessfulRefresh ? `Updated ${lastSuccessfulRefresh.toLocaleTimeString()}` : 'Not updated yet';
      el('paper-updated').textContent=`${updated} · ${failures?'Reconnecting':delay && delay<=5000?'Live updates':'Idle · status checked each minute'}`;
      if(visible() && delay)timer=env.setTimeout(()=>{timer=null;refresh();},delay);
      const seq=++ageGeneration;
      function ageStatus(){
        if(seq!==ageGeneration)return;
        ageTimer=null;
        if(visible()) {controls();ageTimer=env.setTimeout(ageStatus,15000);}
      }
      if(visible() && valid && (data?.broker_connection || data?.control?.order_recovery))ageTimer=env.setTimeout(ageStatus,15000);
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
        if (accountKey && accountKey !== nextKey) { closeConfirmation();el('paper-order-dialog').close();submittedOrderReview=null; dirty.clear();localOperations={};expandedReasons.clear();if(el('paper-settings-dialog').open)el('paper-settings-dialog').close(); }
        if (confirmation?.action === 'recover' && confirmation.recovery_id !== payload.control.baseline_recovery?.id) closeConfirmation();
        accountKey = nextKey; data = payload; valid = true; failures = 0;
        connectionReceivedAt=(env.now || Date.now)();render();
        lastSuccessfulRefresh = new Date((env.now || Date.now)());
        if (statusFailed) message('Status refreshed.'); statusFailed = false;
      } catch (error) {
        if (seq !== generation || (request.signal.aborted && !request.timedOut)) return;
        valid = false; statusFailed = true; failures = Math.min(failures + 1, 4);
        message(`Status unavailable. ${error.message}`, 'error');
      } finally {
        if (read === request) read = null;
        controls(); if (seq === generation) schedule();
      }
    }
    async function mutate(action, approval = null) {
      if (!actions.includes(action)) return;
      if (!permitted(action)) {
        if (approval && read) message('Status is refreshing. Please wait, then confirm again.');
        else if (approval) { closeConfirmation(); message('This action is no longer available. Review current status before confirming again.', 'error'); }
        return;
      }
      if (['arm', 'run', 'recover'].includes(action)) {
        if (!approval) {
          confirming = true; controls();
          await refresh();
          confirming = false; controls();
          if (!permitted(action)) return;
          confirmation = {action, key: accountKey, revision: data.control.revision, recovery_id:data.control.baseline_recovery?.id, preview_id:data.current_plan?.id};
          el('paper-confirm-holdings').replaceChildren();
          el('paper-confirm-title').textContent = action === 'recover' ? 'Review paper holdings baseline?' : action === 'run' ? 'Execute paper action plan?' : 'Enable scheduled paper trading?';
          el('paper-confirm-description').textContent = action === 'recover'
            ? `Review these current broker holdings for paper account ${permission().account}. Accepting initializes the reconciliation checkpoint for older saved records. Execution stays paused; interrupted trades will not resume. No orders will be sent. TWS holdings and execution evidence are checked again before saving.`
            : action === 'run'
            ? `Execute this validated preview on paper account ${permission().account} before ${new Date(data.current_plan.validation.expires_at).toLocaleTimeString()}. Allocation targets stay fixed. Trade quotes, broker holdings, balances, fees and risk limits are checked again; quantities and eligibility may change. ${data.control.state === 'running' ? 'Your schedule will stay enabled.' : 'The schedule will stay off.'}`
            : `Allow the saved schedule to submit paper orders on ${permission().account}, using your saved limits.`;
          if (action === 'run') el('paper-confirm-description').textContent += ' Trading hours are automatic: regular sessions first, or supported extended sessions for manual execution. Closed or unknown sessions block new orders.';
          if (['run','arm'].includes(action)) el('paper-confirm-description').textContent += ` Up to ${data.control.settings?.max_working_orders || 5} working orders at once. Pending buys reserve cash and estimated fees.`;
          if (['run','arm'].includes(action)) {
            const settings=data.control.settings;
            if(action==='arm' || data.current_plan?.plan?.rows?.some(r=>/Trim|Sell/.test(r.action)))
              el('paper-confirm-description').textContent += ' After a sale fills, a buy short of cash can submit automatically during a 30-second balance recheck window. Pause to stop waiting.';
            const count=settings?.spread_retries || 0, minutes=settings?.spread_retry_minutes;
            if(settings?.quote_retries)
              el('paper-confirm-description').textContent += ` Missing live prices can trigger up to ${settings.quote_retries} extra quote requests per symbol, at least ${settings.quote_retry_seconds} seconds apart. A trade can submit automatically after fresh checks.`;
            if(settings?.snapshot_retries)
              el('paper-confirm-description').textContent += ` A broker read may retry up to ${settings.snapshot_retries} times. Execution can continue after reconciliation and fresh checks.`;
            if(settings?.regular_max_spread_pct!=null)
              el('paper-confirm-description').textContent += ` Regular hours spread limit ${settings.regular_max_spread_pct}%.`;
            el('paper-confirm-description').textContent += count
              ? ` Wide spreads during regular hours can trigger up to ${count} extra checks per trade, ${minutes} min apart. A trade may submit automatically if all checks pass. Pause to stop waiting.`
              : ' Blocked trades are skipped.';
          }
          if (action === 'recover') table('Current broker holdings', [['symbol','Symbol'],['sec_type','Type'],['currency','Currency'],['quantity','Shares']],
            Object.values(data.control.baseline_recovery.snapshot.positions), el('paper-confirm-holdings'));
          el('paper-confirm-submit').textContent = action === 'recover' ? 'Accept reviewed holdings' : action === 'run' ? 'Execute on paper account' : 'Enable schedule';
          el('paper-confirm-dialog').showModal();
          controls();
          return;
        }
        if (approval.key !== accountKey || approval.revision !== data.control.revision || approval.action !== action
            || action === 'recover' && approval.recovery_id !== data.control.baseline_recovery?.id) {
          closeConfirmation();
          message('The account or execution state changed. Review current status and try again.', 'error'); return;
        }
        closeConfirmation();
      }
      let body = {};
      if(action==='review-order')body={account:permission().account,expected_revision:data.control.revision,order_ref:el('paper-order-select').value};
      if(action==='resolve-order')body={account:permission().account,expected_revision:data.control.revision,
        order_ref:el('paper-order-select').value,review_id:data.control.order_recovery.id,
        confirm_not_executed:el('paper-order-attest').checked,acknowledge_no_broker_receipt:el('paper-order-ack').checked,
        reason:el('paper-order-reason').value.trim()};
      if (['arm', 'run'].includes(action)) body = {account: permission().account, expected_revision: approval.revision};
      if (action==='run') {
        if(approval.preview_id!==data.current_plan?.id) { closeConfirmation(); message('The preview changed. Review and confirm the new preview.', 'error'); return; }
        body.preview_id=approval.preview_id;
      }
      if (action === 'recover') body = {account:permission().account,expected_revision:approval.revision,recovery_id:approval.recovery_id};
      if (action === 'settings') {
        const patch = {};
        for (const [key, , type] of fields) {
          if (!dirty.has(key)) continue;
          const input = el(`paper-setting-${key}`);
          if (type === 'checkbox') patch[key] = input.checked;
          else if (type === 'select') patch[key] = input.value;
          else if (key === 'regular_max_spread_pct' && !input.value.trim() && !input.validity?.badInput) patch[key]=null;
          else {
            if (!input.value.trim() || !Number.isFinite(Number(input.value))) { message(`Enter a finite value for ${key}.`); return; }
            patch[key] = Number(input.value);
          }
        }
        if (!Object.keys(patch).length) { message('No settings changes to save.'); return; }
        body = {settings: patch};
      }
      const tracked=['reconcile','preview','review-order','resolve-order'].includes(action);
      if(action==='resolve-order')submittedOrderReview={account:body.account,order_ref:body.order_ref,review_id:body.review_id};
      if(tracked)localOperations[action]={baseline:data?.control?.operation_receipts?.[action]?.id || null,status:'sending',
        account:body.account,order_ref:body.order_ref,review_id:body.review_id};
      busy = true; pendingAction=action;
      if (timer) env.clearTimeout(timer); timer = null;
      if (read) { read.abort(); read = null; }
      const seq = ++generation, request = startRequest(20000, seq); write = request;
      const token = data.csrf_token; controls();
      message(`Sending ${action}…`);
      let rejected=false;
      try {
        const {res, payload} = await request.fetch(`/api/paper-trading/${action}`, {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json', 'X-Paper-Token': token}, body: JSON.stringify(body)});
        if (seq !== generation || request.signal.aborted || !visible()) return;
        if (!res.ok) { rejected=true;throw new Error(payload.error || payload.message || `HTTP ${res.status}`); }
        if(tracked)localOperations[action].status='queued';
        if (action === 'settings') {
          dirty.clear();
          if (el('paper-settings-dialog').open) el('paper-settings-dialog').close();
        }

        message(`${actionLabels[action]} ${res.status === 202 ? 'requested. Follow progress below.' : 'saved.'}`, 'success');
      } catch (error) {
        if(tracked && localOperations[action])Object.assign(localOperations[action],{status:rejected?'failed':'unknown',message:error.message});
        if (seq === generation && visible()) message(`${actionLabels[action]}: outcome unknown or request rejected. ${error.message}. Refresh status before trying again.`, 'error');
      } finally {
        if (write === request) write = null;
        busy = false; pendingAction=null; valid = false; controls();
        if (visible()) await refresh();
      }
    }
    function syncVisibility() {
      const now = visible();
      if (!now) {
        ++generation; if (timer) env.clearTimeout(timer); timer = null;
        if(ageTimer)env.clearTimeout(ageTimer);ageTimer=null;
        ++ageGeneration;
        if (toastTimer) env.clearTimeout(toastTimer); toastTimer = null;
        if (read) read.abort(); read = null;
        if (write) { if(localOperations[pendingAction])localOperations[pendingAction].status='unknown';write.abort(); message('Command outcome unknown after leaving the view. Read status and reconcile before another command.', 'error'); }
        if (!root.classList.contains('active') && el('paper-settings-dialog').open) {
          el('paper-settings-dialog').close(); dirty.clear();
        }
        valid = false; closeConfirmation(); active = false; controls();
        el('paper-order-dialog').close();submittedOrderReview=null;el('paper-order-attest').checked=false;el('paper-order-ack').checked=false;
      } else if (!active) { active = true; refresh(); }
    }

    fields.forEach(([key,label,type,group,min,max,help])=>{
      const wrapper=node('div',undefined,el(`paper-${group}-fields`)); wrapper.className='paper-field'; wrapper.id=`paper-field-${key}`;
      const heading=node('div',undefined,wrapper); heading.className='paper-field-heading';
      const labelNode=node('label',label,heading); labelNode.htmlFor=`paper-setting-${key}`;
      const info=node('button','i',heading); info.type='button'; info.className='paper-info'; info.setAttribute('aria-label',`About ${label}`); info.setAttribute('aria-expanded','false'); info.setAttribute('aria-controls',`paper-help-${key}`);
      const explanation=node('div',help,wrapper); explanation.id=`paper-help-${key}`; explanation.className='paper-help'; explanation.hidden=true;
      const toggle=()=>{explanation.hidden=!explanation.hidden;info.setAttribute('aria-expanded',String(!explanation.hidden));};
      info.addEventListener('click',toggle); info.addEventListener('keydown',e=>{if(e.key==='Escape'){explanation.hidden=true;info.setAttribute('aria-expanded','false');}});
      const input=node(type==='select'?'select':'input',undefined,wrapper); input.id=`paper-setting-${key}`;
      if(type==='select')min.forEach(v=>{const option=node('option',({manual:'Manual only',daily:'Daily',interval:'Interval',regular:'Regular hours only',extended:'Extended hours (manual)'})[v] || v,input);option.value=v;});
      else {input.type=type || 'number';input.step=['minutes_after_open','interval_minutes','max_working_orders','spread_retries','spread_retry_minutes','snapshot_retries','snapshot_retry_seconds','quote_retries','quote_retry_seconds','quote_timeout_seconds'].includes(key)?'1':'any';if(min!=null)input.min=min;if(max!=null)input.max=max;}
      if(key==='regular_max_spread_pct')input.placeholder='Use default';
      const changed=()=>{dirty.add(key);controls();}; input.addEventListener('input',changed);input.addEventListener('change',changed);
    });
    actions.filter(action=>action!=='review-order').forEach(action=>el(`paper-${action}`).addEventListener('click',()=>mutate(action)));
    el('paper-review-order').addEventListener('click',()=>{
      if(!permitted('review-order'))return;
      const select=el('paper-order-select');select.replaceChildren();
      const orders=(data.open_orders || []).filter(o=>reviewable.has(o.state));
      orders.forEach(o=>{const option=node('option',`${o.symbol} · ${o.side} ${o.quantity} · order ${o.order_id ?? 'unknown'}`,select);option.value=o.ref;});
      select.value=orders[0]?.ref || '';orderReviewKey='';submittedOrderReview=null;
      renderOrderReview();el('paper-order-dialog').showModal();controls();
    });
    el('paper-check-order').addEventListener('click',()=>mutate('review-order'));
    el('paper-order-close').addEventListener('click',()=>el('paper-order-dialog').close());
    for(const id of ['paper-order-select','paper-order-attest','paper-order-ack','paper-order-reason'])el(id).addEventListener('input',controls);
    el('paper-open-settings').addEventListener('click',()=>{
      if(busy)return;
      closeConfirmation();
      el('paper-settings-feedback').hidden=true;
      if(!el('paper-settings-dialog').open)el('paper-settings-dialog').showModal();
    });
    el('paper-settings-cancel').addEventListener('click',discardSettings);
    el('paper-settings-close').addEventListener('click',discardSettings);
    el('paper-settings-dialog').addEventListener('cancel',event=>{event.preventDefault();discardSettings();});
    el('paper-confirm-submit').addEventListener('click',()=>{if(confirmation)return mutate(confirmation.action,confirmation);});
    el('paper-confirm-cancel').addEventListener('click',closeConfirmation);
    el('paper-confirm-dialog').addEventListener('cancel',()=>{confirmation=null;});
    el('paper-toast-dismiss').addEventListener('click',()=>message(''));
    el('paper-refresh').addEventListener('click',refresh);
    async function page(delta){if(read || busy)return;offset=Math.max(0,offset+delta);await refresh();}
    el('paper-prev').addEventListener('click',()=>page(-50));el('paper-next').addEventListener('click',()=>page(50));
    doc.addEventListener('visibilitychange',syncVisibility);
    if(env.MutationObserver)new env.MutationObserver(syncVisibility).observe(root,{attributes:true,attributeFilter:['class']});
    const portfolio=el('portfolio-account-select');
    if(portfolio)portfolio.addEventListener('change',()=>{++generation;valid=false;closeConfirmation();dirty.clear();if(el('paper-settings-dialog').open)el('paper-settings-dialog').close();if(read)read.abort();read=null;if(write)write.abort();controls();if(visible() && !busy)refresh();});
    controls();
    return {refresh,mutate,syncVisibility};
  }
  if(typeof module!=='undefined' && module.exports)module.exports={createPaperDashboard};
  if(host.document?.getElementById('paper-trading')){const dashboard=createPaperDashboard(host);dashboard.syncVisibility();}
})(typeof window!=='undefined'?window:globalThis);
