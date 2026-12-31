(function (global) {
 'use strict';
 const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
 const uncertain = (id, message) => new Error(`${message}. Job ${id}: check its status before retrying; the worker may still finish.`);
 async function readJob(fetcher, id, timeoutMs) {
  const abort = new AbortController(); let timer;
  try {
   const result = (async () => {
    const reply = await fetcher(`/api/jobs/${encodeURIComponent(id)}`, {signal: abort.signal});
    if (!reply.ok) throw new Error('Unable to read job status');
    return (await reply.json()).job;
   })();
   return await Promise.race([result, new Promise((_, reject) => {
    timer = setTimeout(() => { abort.abort(); reject(new Error('Status read timed out')); }, Math.max(1, timeoutMs));
   })]);
  } finally { clearTimeout(timer); }
 }
 async function awaitJob(fetcher, response, options = {}) {
  if (response.status !== 202) return response;
  const accepted = await response.clone().json();
  const id = accepted.job?.id;
  if (!id || !/^[A-Za-z0-9_-]{1,100}$/.test(id)) return response;
  const now = options.now || Date.now;
  const deadline = now() + (options.timeoutMs ?? 30 * 60 * 1000);
  const sleep = options.sleep || wait;
  let readFailures = 0;
  while (now() < deadline) {
   let job;
   try { job = await readJob(fetcher, id, Math.min(options.readTimeoutMs ?? 15000, deadline - now())); }
   catch (error) {
    if (++readFailures > 2) throw uncertain(id, 'Status connection unavailable');
    await sleep(2000); continue;
   }
   if (!job) throw uncertain(id, 'Missing job status');
   readFailures = 0; options.onProgress?.(job);
   if (job.status === 'succeeded' || job.status === 'failed') {
    if (!job.result) throw uncertain(id, 'Job result unavailable');
    return new Response(JSON.stringify(job.result.data), {status: job.result.status_code, headers: {'Content-Type': 'application/json'}});
   }
   if (['blocked', 'interrupted'].includes(job.status)) throw uncertain(id, `Job ${job.status}`);
   await sleep(2000);
  }
  throw uncertain(id, 'Polling deadline reached');
 }
 const isAI = path => /^\/api\/(analysis(?:\/rerun-scenarios|\/[A-Za-z0-9._-]+\/rerun-scenarios)?|alerts\/check-recent-events|earnings-review\/[A-Za-z0-9._-]+\/\d+\/(?:generate-watchpoints|analyse-watchpoints))$/.test(path);
 function install(win) {
  const nativeFetch = win.fetch.bind(win); let pending = {};
  try {
   const stored = JSON.parse(win.sessionStorage.getItem('bakingmoney.pendingJobs') || '{}');
   if (stored && typeof stored === 'object' && !Array.isArray(stored)) pending = stored;
  } catch (_) {}
  const persist = () => { try { win.sessionStorage.setItem('bakingmoney.pendingJobs', JSON.stringify(pending)); } catch (_) {} };
  const progress = job => {
   const el = win.document.getElementById('review-job-status');
   if (el) { el.hidden = false; el.textContent = `AI operation ${job.status}: ${job.message || ''} (${Math.round(job.elapsed_seconds || 0)}s).`; }
  };
  win.fetch = async (input, init = {}) => {
   const path = typeof input === 'string' ? input.split('?')[0] : '';
   if ((init.method || 'GET').toUpperCase() !== 'POST' || !isAI(path)) return nativeFetch(input, init);
   const key = JSON.stringify([path, init.body || '']);
   const wasPending = Boolean(pending[key]);
   const entry = pending[key] || {request: win.crypto.randomUUID(), path}; pending[key] = entry; persist();
   let response;
   if (entry.id) response = new Response(JSON.stringify({job: {id: entry.id}}), {status: 202});
   else {
    response = await nativeFetch(input, {...init, headers: {...init.headers, 'X-Request-ID': entry.request}});
    if (response.status === 202) { entry.id = (await response.clone().json()).job?.id; persist(); }
    else if (!response.ok && wasPending) { renderRecovery(); return response; }
   }
   let result;
   try { result = await awaitJob(nativeFetch, response, {onProgress: job => { entry.status = job.status; persist(); progress(job); }}); }
   catch (error) { renderRecovery(); throw error; }
   delete pending[key]; persist(); return result;
  };
  function releasePending(key) {
   const entry = pending[key];
   if (!entry || !['interrupted', 'failed', 'succeeded'].includes(entry.status)) return false;
   if (!win.confirm('Confirm you checked the saved result and this job is no longer running. Clear its recovery record to allow a future new attempt? This does not start another job.')) return false;
   delete pending[key]; persist(); renderRecovery(); return true;
  }
  function renderRecovery() {
   const el = win.document.getElementById('review-job-status');
   if (!el || !win.document.createElement) return;
   el.hidden = false; el.replaceChildren();
   for (const [key, entry] of Object.entries(pending)) {
    const row = win.document.createElement('span');
    row.textContent = `${entry.path || 'AI operation'} — ${entry.status || 'status unknown'}; ${entry.id || entry.request}. `;
    const check = win.document.createElement('button'); check.type = 'button'; check.textContent = 'Check status'; check.onclick = () => recoverPending(key); row.appendChild(check);
    if (['interrupted', 'failed', 'succeeded'].includes(entry.status)) {
     const release = win.document.createElement('button'); release.type = 'button'; release.textContent = 'Clear after reconciliation'; release.onclick = () => releasePending(key); row.appendChild(release);
    }
    el.appendChild(row);
   }
   if (!Object.keys(pending).length) el.hidden = true;
  }
  async function recoverPending(onlyKey) {
   await Promise.all(Object.entries(pending).filter(([key]) => !onlyKey || key === onlyKey).map(async ([key, entry]) => {
    try {
     if (!entry.id) {
      const reply = await nativeFetch(`/api/jobs?request_id=${encodeURIComponent(entry.request)}`, {signal: AbortSignal.timeout(15000)});
      if (!reply.ok) throw new Error('Request not reconciled');
      entry.id = (await reply.json()).job?.id;
      if (!entry.id) throw new Error('Request not found');
     }
     const accepted = new Response(JSON.stringify({job: {id: entry.id}}), {status: 202});
     await awaitJob(nativeFetch, accepted, {onProgress: job => { entry.status = job.status; persist(); progress(job); }});
    } catch (error) { entry.lastError = error.message; }
    persist(); renderRecovery();
   }));
  }
  renderRecovery();
  if (Object.keys(pending).length) Promise.resolve().then(() => recoverPending());
  let timer = null; let generation = 0; let company = null; let polling = false;
  let request = null; let failures = 0;
  let versionId = null, mode = 'company', selectedRunId = null;
  const graphHost = win.document.getElementById('work-review-progress');
  const graph = win.WorkReviewGraph && graphHost ? win.WorkReviewGraph.create(win, graphHost, (next,runId=null) => {
   pauseCompany(); mode = next; selectedRunId = runId; polling = true; failures = 0; void refreshCompany();
  }) : null;
  const canPoll = () => visible() && (!graph || win.document.getElementById('work-review-details')?.open);
  const visible = () => {
   const detail = win.document.getElementById('analysis-detail-view');
   return Boolean(detail && !win.document.hidden && win.document.visibilityState !== 'hidden'
    && win.document.getElementById('analysis')?.classList.contains('active')
    && !detail.classList.contains('hidden'));
  };
  function pauseCompany() {
   ++generation;
   if (timer !== null) win.clearTimeout(timer);
   timer = null; request?.abort(); request = null;
  }
  function hideCompany() {
   pauseCompany(); company = null; polling = false; failures = 0;
   graph?.clear();
   const panel = win.document.getElementById('work-review-progress');
   if (panel) { panel.hidden = true; panel.textContent = ''; }
   const details = win.document.getElementById('work-review-details');
   if (details) { details.hidden = true; details.open = false; }
  }
  async function refreshCompany() {
   if (!company || !polling || !visible() || request) return;
   const current = ++generation, symbol = company;
   const panel = win.document.getElementById('work-review-progress'); if (!panel) return;
   const controller = new AbortController(); request = controller;
   const timeout = win.setTimeout(() => controller.abort(), 15000);
   let delay = 5000;
   try {
    const suffix = graph ? (mode==='company'?'&summary=1&limit=100':
     (mode === 'viewed' && versionId ? '&version_id=' + encodeURIComponent(versionId) : '&status=active') + '&limit=1&include_workflow=1') : '';
    const reply = await nativeFetch(`/api/review-runs?symbol=${encodeURIComponent(symbol)}${suffix}`, {signal: controller.signal});
    if (!reply.ok) throw new Error('Unable to read review progress');
    const runs = (await reply.json()).runs || [];
    if (current !== generation || !visible()) return;
    // Failed/blocked journals are resumable, unlike completed/cancelled runs.
    const ongoing = run => ['running', 'blocked', 'failed'].includes(run.status);
    let run = graph ? (mode==='company'&&selectedRunId ? runs.find(r=>r.id===selectedRunId) :
     win.WorkReviewGraph.selectRun(runs, mode, versionId)) : runs.find(ongoing) || runs[0];
    if (graph && mode==='company' && (selectedRunId || run) && !run?.workflow) {
     const id=selectedRunId||run.id;
     const detail=await nativeFetch('/api/review-runs/'+encodeURIComponent(id),{signal:controller.signal});
     if(!detail.ok)throw new Error('Unable to read selected review');
     run=(await detail.json()).run;
     if(!run || run.id!==id || run.symbol!==symbol)throw new Error('Selected review does not match this company');
    }
    if(current!==generation || !visible())return;
    panel.hidden = !run && !graph;
    const details = win.document.getElementById('work-review-details');
    const summary = win.document.getElementById('work-review-summary');
    if (details) details.hidden = !run && !graph;
    const reviewStatus = run && (win.WorkReviewGraph?.reviewStatus(run) || run.presentation_label ||
     (run.execution_status==='prepared'?'Prepared – awaiting start':run.status));
    if (summary) summary.textContent = run ? `Work review: ${reviewStatus}` : 'Work review status';
    // Keep hold and recovery guidance, even with a running validation lease.
    const phaseSummary = run?.validation_context &&
     (run.supervision?.summary==='Current work — scenario validation / continue current task' ||
      run.supervision?.summary===run.validation_context.supervisor_hold);
    if (summary && run?.supervision && mode === 'company' && !phaseSummary) {
     summary.textContent += ' · ' + run.supervision.summary;
    }
    if (graph) graph.render(run, {mode,versionId,runs,selectedRunId});
    else panel.textContent = '';
    if (run && !graph) {
     const stages = Object.entries(run.stages || {}).filter(([,s]) => s.status !== 'pending');
     panel.textContent = `Work review ${reviewStatus} - ${stages.map(([name,s]) => `${name.replaceAll('_',' ')}: ${(s.status==='running'?'running':s.health||s.status||'unknown').replaceAll('_',' ')}${s.message ? ' (' + s.message + ')' : ''}`).join('; ')}. External workers are coordinated in Work.`;
    }
    polling = Boolean(graph && mode==='company' || run && ongoing(run));
    if (run && !run.presentation_status?.startsWith('running') && run.status !== 'running') delay = mode==='company'&&graph?15000:30000;
    failures = 0;
   } catch (error) {
    if (current !== generation || !visible()) return;
    panel.hidden = false;
    const details = win.document.getElementById('work-review-details');
    const summary = win.document.getElementById('work-review-summary');
    if (details) details.hidden = false;
    if (summary) summary.textContent = 'Work review: status unavailable';
    panel.textContent = 'Review status unavailable: '+error.message+'. This does not mean the review stopped. Reopen company details to retry.';
    polling = ++failures < 3;
    delay = 5000 * (2 ** failures);
   } finally {
    win.clearTimeout(timeout);
    if (current === generation) request = null;
   }
   if (current === generation && polling && canPoll()) {
    timer = win.setTimeout(() => { timer = null; void refreshCompany(); }, delay);
   }
  }
  async function showCompany(symbol, selectedVersionId) {
   hideCompany(); company = symbol; versionId = selectedVersionId || null;
   mode = 'company'; selectedRunId=null; polling = Boolean(symbol);
   await refreshCompany();
  }
  win.document.addEventListener?.('visibilitychange', () => {
   if (!visible()) pauseCompany();
   else if (company && polling && canPoll() && timer === null && !request) void refreshCompany();
  });
  win.document.getElementById('work-review-details')?.addEventListener?.('toggle', () => {
   if (!graph || win.document.getElementById('work-review-details')?.hidden) return;
   if (!canPoll()) pauseCompany();
   else if (company && polling && timer === null && !request) void refreshCompany();
  });
  win.addEventListener?.('pagehide', hideCompany);
  return {showCompany, hideCompany, recoverPending, releasePending};
 }
 if (typeof module !== 'undefined' && module.exports) module.exports = {awaitJob, install, isAI};
 if (global?.document && global.fetch) global.ReviewProgress = install(global);
})(typeof window !== 'undefined' ? window : null);
