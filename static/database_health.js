/* Local diagnostics. DOM text nodes keep labels and errors out of HTML. */
(() => {
  const root = document.getElementById('database-health');
  if (!root) return;
  const content = document.getElementById('db-health-content');
  const status = document.getElementById('db-health-status');
  let busy = false, snapshot = null, controller = null;
  const node = (tag, text, parent) => {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    if (parent) parent.appendChild(element);
    return element;
  };
  const number = value => Number(value || 0).toLocaleString(undefined, {maximumFractionDigits: 1});
  const bytes = value => `${number(Number(value || 0) / 1048576)} MiB`;
  function table(title, headers, rows) {
    node('h3', title, content);
    const wrap = node('div', undefined, content); wrap.className = 'table-wrap';
    const t = node('table', undefined, wrap);
    const head = node('tr', undefined, node('thead', undefined, t));
    headers.forEach(h => node('th', h, head));
    const body = node('tbody', undefined, t);
    if (!rows.length) rows = [['No observations in this window.']];
    rows.forEach(row => {
      const tr = node('tr', undefined, body);
      row.forEach(value => node('td', String(value ?? 'Unavailable'), tr));
    });
  }
  function chart(title, kind) {
    node('h3', title, content);
    const points = snapshot.trend.filter(row => row.kind === kind);
    if (!points.length) { node('p', 'No observations yet.', content); return; }
    const max = Math.max(1, ...points.map(p => p.p95_ms));
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 800 150');
    svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', `${title}. Maximum ${number(max)} milliseconds.`);
    svg.style.cssText = 'width:100%;max-height:180px;background:#eef3f8;border-radius:8px';
    const line = document.createElementNS(ns, 'polyline');
    const from = Date.now() / 1000 - snapshot.hours * 3600;
    line.setAttribute('points', points.map(p => `${10 + Math.max(0, (p.timestamp - from) / (snapshot.hours * 3600)) * 780},${140 - p.p95_ms / max * 125}`).join(' '));
    line.setAttribute('fill', 'none'); line.setAttribute('stroke', '#2463a0'); line.setAttribute('stroke-width', '2');
    svg.appendChild(line); content.appendChild(svg);
    node('p', `5-minute buckets · p95 estimate · scale 0–${number(max)} ms · last ${snapshot.hours} hours. Gaps have no samples; the line connects observed buckets.`, content);
  }
  function render() {
    content.replaceChildren();
    const metrics = snapshot.metrics;
    const locks = metrics.filter(m => m.kind === 'db').reduce((n, m) => n + m.busy_errors, 0);
    const failures = metrics.filter(m => m.kind === 'http').reduce((n, m) => n + m.errors, 0);
    if (snapshot.coverage?.capacity_truncated) {
      const warning = node('p', 'Incomplete history: the storage limit prevents full coverage of this time window from being verified. All totals, error counts, percentiles and charts below describe retained samples only; zero errors does not establish an error-free window.', content);
      warning.className = 'status warning'; warning.setAttribute('role', 'alert');
    }
    node('p', `${snapshot.active_requests} active requests · ${locks} database busy/locked errors · ${failures} server errors`, content);
    if (locks) node('p', 'Database contention detected. Compare transaction duration with database calls and request timings below.', content);
    if (snapshot.history_error) node('p', snapshot.history_error, content);
    table('Databases', ['Database', 'File size', 'WAL size', 'Journal mode', 'Open connections', 'Free pages / total', 'Status'],
      Object.entries(snapshot.databases).map(([name, db]) => [name, bytes(db.bytes), bytes(db.wal_bytes), db.journal_mode,
        snapshot.open_connections[name], `${db.free_pages ?? '–'} / ${db.page_count ?? '–'}`, db.error || (db.exists ? 'Available' : 'Not created')]));
    table('Background activity', ['Worker', 'Thread available', 'Pending / queued'],
      Object.entries(snapshot.workers).map(([name, w]) => [name.toUpperCase(), w.running ? 'Yes' : 'Not started / stopped', w.pending ?? w.queued]));
    node('p', `Maintenance: ${snapshot.maintenance ? 'active' : 'idle'} · Restore recovery marker: ${snapshot.restore_recovery_pending ? 'present — recovery required' : 'absent'}`, content);
    chart('HTTP request duration', 'http'); chart('Database call duration', 'db');
    for (const [kind, title] of [['http', 'Endpoints (status code included)'], ['db', 'Database calls'],
      ['transaction', 'Transactions'], ['worker', 'AI and TWS queue / execution durations'], ['backup', 'Backup and restore requests']]) {
      table(title, ['Operation', 'Count', 'Average ms', 'p50 ms ≈', 'p95 ms ≈', 'Maximum ms', 'Errors', 'Busy/locked'],
        metrics.filter(m => m.kind === kind).sort((a, b) => b.p95_ms - a.p95_ms).map(m =>
          [m.label, m.count, number(m.average_ms), number(m.p50_ms), number(m.p95_ms), number(m.max_ms), m.errors, m.busy_errors]));
    }
    table('Recent backup activity (5-minute buckets)', ['Time', 'Requests', 'Rejected / failed', 'Maximum ms'],
      snapshot.trend.filter(m => m.kind === 'backup').slice(-20).reverse().map(m =>
        [new Date(m.timestamp * 1000).toLocaleString(), m.count, m.errors, number(m.max_ms)]));
    node('h3', 'Measurement coverage', content);
    if (snapshot.coverage?.capacity_lost_until) node('p', `History capacity: ${snapshot.coverage.series_limit} series. ${snapshot.coverage.dropped_series} series and ${snapshot.coverage.dropped_samples} samples recorded as discarded since collection began. Full coverage cannot be verified before ${new Date(snapshot.coverage.capacity_lost_until * 1000).toLocaleString()}.`, content);
    node('p', snapshot.first_sample_at ? `Earliest sample in this window: ${new Date(snapshot.first_sample_at * 1000).toLocaleString()}. Server started: ${new Date(snapshot.observed_since * 1000).toLocaleString()}.` : 'No samples in this window.', content);
    snapshot.notes.forEach(text => node('p', text, content));
  }
  async function refresh() {
    if (busy || document.hidden || !root.classList.contains('active')) return;
    busy = true; controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    try {
      const response = await fetch(`/api/admin/database-health?hours=${document.getElementById('db-health-hours').value}`, {signal: controller.signal});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || 'Unable to load diagnostics');
      snapshot = data; render(); status.textContent = `Updated ${new Date().toLocaleTimeString()}`;
    } catch (error) { status.textContent = `Could not refresh: ${error.message}. Previously loaded data may be stale.`; }
    finally { clearTimeout(timeout); busy = false; controller = null; }
  }
  document.getElementById('db-health-refresh').addEventListener('click', refresh);
  document.getElementById('db-health-hours').addEventListener('change', refresh);
  document.getElementById('db-health-download').addEventListener('click', () => {
    if (!snapshot) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify(snapshot, null, 2)], {type: 'application/json'}));
    const a = node('a'); a.href = url; a.download = 'BakingMoney_Database_Health.json'; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  new MutationObserver(() => { if (root.classList.contains('active')) refresh(); else controller?.abort(); })
    .observe(root, {attributes: true, attributeFilter: ['class']});
  document.addEventListener('visibilitychange', refresh);
  setInterval(() => { if (document.getElementById('db-health-auto').checked) refresh(); }, 30000);
})();
