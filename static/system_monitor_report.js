/* Compact, plain-text diagnostics for pasting into a chat. No live operations. */
((root, factory) => {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else root.BakingMoneyMonitorReport = api;
})(globalThis, () => {
  const MAX_CHARACTERS = 24000;
  const clean = (value, limit = 180) => value == null ? 'N/A' : String(value).replace(/[\r\n\t|]/g, ' ').slice(0, limit);
  const number = value => value == null || !Number.isFinite(Number(value)) ? 'N/A' : String(Math.round(Number(value) * 100) / 100);
  const ms = value => `${number(value)} ms`;
  const utc = value => {
    if (value == null) return 'N/A';
    const date = new Date(value);
    return Number.isFinite(date.getTime()) ? date.toISOString() : 'N/A';
  };
  const seconds = value => value == null ? null : value * 1000;
  const compare = key => (a, b) => Number(b[key] || 0) - Number(a[key] || 0);
  const counters = new Set(['contracts', 'batches', 'quotes_received', 'missing_quotes', 'retry_contracts',
    'retry_recovered', 'blocked_contracts', 'delayed_quotes', 'cached_quotes', 'fresh_quotes', 'timeouts',
    'outbound_requests', 'batch_index', 'first_quote_ms', 'queue_wait_ms']);

  function build(snapshot, options = {}) {
    if (!snapshot) throw new Error('Load System Monitor data before exporting.');
    const system = snapshot.system || {};
    const resolve = list => (list || []).map(item => typeof item === 'string' ? system.trace_details?.[item] : item).filter(Boolean);
    const metrics = snapshot.metrics || [];
    const rows = ['BakingMoney System Monitor — diagnostic report v1',
      'Please evaluate database, API and TWS performance, identify supported issues and distinguish missing evidence from confirmed problems.',
      `Export created (UTC): ${utc(options.exportedAt ?? Date.now())}`,
      `Snapshot loaded in browser (UTC): ${utc(options.loadedAt)}`,
      `Snapshot age at export: ${options.loadedAt == null ? 'N/A' : number(Math.max(0, ((options.exportedAt ?? Date.now()) - options.loadedAt) / 1000)) + ' s'}`,
      `Loaded time window: last ${number(snapshot.hours)} hours`,
      `Earliest retained sample (UTC): ${utc(seconds(snapshot.first_sample_at))}`,
      `Server started (UTC): ${utc(seconds(snapshot.observed_since))}`,
      'Scope: all System Monitor tabs and connections, regardless of the visible tab/filter.',
      'Durations are milliseconds. Percentiles are estimates. Nested/concurrent stages overlap: do not add them.',
      'Detailed samples reset on restart and are bounded; absence of a retained event does not prove it never happened.'];
    if (options.loadedAt == null) rows.push('WARNING: snapshot load time is unavailable.');
    if (options.refreshFailed) rows.push('WARNING: the most recent refresh failed; this is the last successfully loaded snapshot.');
    if (options.selectedHours != null && Number(options.selectedHours) !== Number(snapshot.hours)) {
      rows.push(`WARNING: the selector now requests ${number(options.selectedHours)} hours, but this report still contains the loaded ${number(snapshot.hours)}-hour window.`);
    }
    const coverage = snapshot.coverage || {};
    rows.push(`Aggregate history: ${coverage.capacity_truncated ? 'INCOMPLETE — retained samples only' : 'no capacity truncation reported'}; discarded series=${number(coverage.dropped_series)}, samples=${number(coverage.dropped_samples)}`);
    if (coverage.capacity_lost_until) rows.push(`Full coverage unverified before (UTC): ${utc(seconds(coverage.capacity_lost_until))}`);
    if (snapshot.history_error) rows.push(`History warning: ${clean(snapshot.history_error)}`);
    const response = snapshot.response_coverage || {};
    rows.push(`Server response trimmed: ${response.truncated ? 'YES' : 'no'}; omitted spans=${number(response.omitted_spans)}, traces=${number(response.omitted_traces)}, trend samples=${number(response.omitted_trend)}, metric rows=${number(response.omitted_metrics)}`);
    rows.push(`Detailed traces omitted at collection capacity: ${number(system.dropped_traces)}`);
    const total = (kind, key) => metrics.filter(m => m.kind === kind).reduce((sum, m) => sum + Number(m[key] || 0), 0);
    const totals = snapshot.error_totals || {};
    rows.push(`Current active HTTP requests=${number(snapshot.active_requests)}; retained database errors=${number(totals.database ?? total('db', 'errors'))}; busy/locked=${number(totals.busy ?? total('db', 'busy_errors'))}; HTTP server failures=${number(totals.server ?? total('http', 'errors'))}`);
    rows.push(`Maintenance=${snapshot.maintenance == null ? 'N/A' : snapshot.maintenance ? 'active' : 'idle'}; restore recovery pending=${snapshot.restore_recovery_pending == null ? 'N/A' : snapshot.restore_recovery_pending ? 'YES' : 'no'}`);

    function section(title, values, limit, format) {
      rows.push('', `${title} (showing ${Math.min(values.length, limit)} of ${values.length} returned observations)`);
      if (!values.length) rows.push('No returned observations.');
      else values.slice(0, limit).forEach(item => rows.push(format(item)));
    }
    section('Database files and current connections', Object.entries(snapshot.databases || {}), 8, ([name, db]) =>
      `${clean(name)}: size=${number(db.bytes == null ? null : db.bytes / 1048576)} MiB, WAL=${number(db.wal_bytes == null ? null : db.wal_bytes / 1048576)} MiB, journal=${clean(db.journal_mode)}, open=${number(snapshot.open_connections?.[name])}, free/total pages=${number(db.free_pages)}/${number(db.page_count)}, status=${db.error ? clean(db.error) : db.exists == null ? 'unobserved' : db.exists ? 'available' : 'not created'}`);
    section('Open connection ages', system.connections || [], 8, c =>
      `${clean(c.database)}: connection age=${number(c.age_seconds)} s, transaction age=${c.transaction_seconds == null ? 'no transaction' : number(c.transaction_seconds) + ' s'} (not exact write-lock occupancy)`);
    section('Background workers', Object.entries(snapshot.workers || {}), 8, ([name, w]) =>
      `${clean(name)}: thread=${w.running == null ? 'N/A' : w.running ? 'available' : 'not started/stopped'}, pending/queued=${number(w.pending ?? w.queued)}`);
    section('TWS connections', snapshot.tws_connections || [], 8, w => {
      const state = system.broker?.[w.profile] || {};
      const rate = system.broker_rates?.[w.profile] || {};
      return `${clean(w.profile)}: worker=${clean(w.worker_state)}, queued=${number(w.queued)}, socket=${state.connected == null ? 'unobserved' : state.connected ? 'connected' : 'disconnected'}, last socket observation UTC=${utc(seconds(state.checked_at))}, upstream=${clean(state.upstream)}, current trace=${clean(w.current?.trace_id)}, instrumented API calls last 1s/60s=${number(rate.last_second)}/${number(rate.last_minute)}`;
    });
    rows.push('TWS API call counts are instrumented invocations, not exact network message rates or remaining IBKR pacing allowance.');

    function metricSection(kind, title, limit) {
      const values = metrics.filter(m => m.kind === kind).sort(compare('max_ms'));
      section(title + ' — sorted by maximum duration', values, limit, m =>
        `${clean(m.label)}: n=${number(m.count)}, avg=${ms(m.average_ms)}, p50≈${ms(m.p50_ms)}, p95≈${ms(m.p95_ms)}, max=${ms(m.max_ms)}, errors=${number(m.errors)}, busy/locked=${number(m.busy_errors)}`);
    }
    metricSection('http', 'HTTP endpoints (status included)', 10);
    metricSection('db', 'Database calls', 8);
    metricSection('transaction', 'Transactions', 4);
    const active = resolve(system.active);
    const important = [...resolve(system.slow), ...resolve(system.recent).filter(t => t.status >= 400 || t.outcome === 'partial success')];
    const completed = resolve(system.recent);
    const seen = new Set();
    const traces = [...active, ...important, ...completed].filter(t => !seen.has(t.id) && seen.add(t.id));
    section('Selected traces — active first, then recent slow/failed, then recent completed', traces, 6, t => {
      const lines = [`${clean(t.id)}: ${clean(t.operation)}, ${clean(t.method)} ${clean(t.endpoint)}, outcome=${clean(t.outcome)}, status=${number(t.status)}, duration=${ms(t.duration_ms)}, started UTC=${utc(seconds(t.started_at))}, parent=${clean(t.parent_id)}`];
      if (t.admission_to_finish_ms != null) lines.push(`  Admission-to-finish/now=${ms(t.admission_to_finish_ms)}`);
      const measures = Object.entries(t.counters || {}).filter(([key]) => counters.has(key));
      if (measures.length) lines.push('  Counters: ' + measures.map(([key, value]) => `${key}=${number(value)}`).join(', '));
      const db = Object.entries(t.db || {}).sort((a, b) => Number(b[1].duration_ms || 0) - Number(a[1].duration_ms || 0));
      db.slice(0, 5).forEach(([key, m]) => lines.push(`  DB ${clean(key)}: calls=${number(m.count)}, total call time=${ms(m.duration_ms)}, errors=${number(m.errors)}`));
      if (db.length > 5) lines.push(`  ${db.length - 5} trace DB groups omitted from compact report.`);
      const spans = [...(t.spans || [])].sort((a, b) => Number(b.failed) - Number(a.failed) || Number(b.duration_ms ?? b.elapsed_ms ?? 0) - Number(a.duration_ms ?? a.elapsed_ms ?? 0));
      spans.slice(0, 6).forEach(s => lines.push(`  Stage ${clean(s.name)} [${clean(s.profile)}]: ${s.duration_ms == null ? 'active elapsed=' : 'duration='}${ms(s.duration_ms ?? s.elapsed_ms)}, offset=${ms(s.offset_ms)}, parent span=${clean(s.parent_id)}, failure=${s.failed ? clean(s.error_category || 'yes') : 'no'}`));
      lines.push(`  Stage coverage: ${Math.min(spans.length, 6)}/${spans.length} returned spans shown; ${number(t.dropped_spans)} omitted earlier by collection/response limits.`);
      return lines.join('\n');
    });
    section('Recent diagnostic events', system.events || [], 12, e =>
      `${utc(seconds(e.at))}: ${clean(e.kind)}, ${clean(e.profile || e.operation)}, ${clean(e.category)}, code=${clean(e.code)}, trace=${clean(e.trace_id || 'unlinked')}`);
    metricSection('api', 'API/background outcomes', 8);
    metricSection('stage', 'Application and broker stages', 10);
    metricSection('broker', 'Broker calls and message categories', 8);
    metricSection('worker', 'Worker queue/execution history', 4);
    metricSection('backup', 'Backup/restore history', 3);
    rows.push('', 'Compact report: section row limits are shown above. Full returned details are available through Export diagnostics JSON.');
    const report = rows.join('\n');
    if (report.length <= MAX_CHARACTERS) return report;
    const warning = '\n\nREPORT CHARACTER LIMIT REACHED: remaining compact detail omitted. Attach Export diagnostics JSON for deeper investigation.';
    const cutoff = report.lastIndexOf('\n', MAX_CHARACTERS - warning.length);
    return report.slice(0, cutoff > 0 ? cutoff : MAX_CHARACTERS - warning.length) + warning;
  }
  return {build, MAX_CHARACTERS};
});
