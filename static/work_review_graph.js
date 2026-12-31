/* Recorded workflow only: opening this view never starts agents or analysis. */
(function (scope) {
 'use strict';
 const ongoing = run => ['running','blocked','failed'].includes(run.status);
 const phaseLabels = new Map([
  ['payload_preparation','Prepare models and aggregate'],
  ['economic_challenge','Independent model audit'],
  ['final_dry_run','Final dry run']
 ]);
 const parentSignal = context => context?.parent_progress_warning ?
  (context.parent_heartbeat_only?'Stage heartbeat overdue':'Stage progress overdue') : '';
 const phaseText = (run,phase) => {
  const label=phaseLabels.get(phase.phase);
  return label && run.progress_warning_nodes?.includes(phase.id) ? label+' – progress warning' : label;
 };
 function reviewStatus(run) {
  const label=run.presentation_label || (run.execution_status==='prepared' ? 'Prepared – awaiting start' : run.status);
  const context=run.validation_context;
  const phases=context?.active_phases?.map(p=>phaseText(run,p)).filter(Boolean);
  return phases?.length ? [label,...phases,parentSignal(context),context.supervisor_hold].filter(Boolean).join(' · ') : label;
 }
 const outcomes={no_change:'No change',supplement_only:'Evidence supplement only',awaiting_approval:'Awaiting approval',
  re_evaluation_required:'Re-evaluation in progress',dry_run_complete:'Dry run complete'};
 const outcomeLabel=run=>run.presentation_label ? reviewStatus(run) : (run.abandonment?'Abandoned - worker termination unverified':['cancelled','failed','blocked'].includes(run.status)?run.status:
  run.execution_status==='prepared'?reviewStatus(run):outcomes[run.review_outcome]||run.status);
 const duration = seconds => {
  if(typeof seconds!=='number'||!Number.isFinite(seconds)||seconds<0)return 'Unavailable';
  const n=Math.floor(seconds),pad=value=>String(value).padStart(2,'0');
  return pad(Math.floor(n/3600))+'h '+pad(Math.floor(n/60)%60)+'m '+pad(n%60)+'s';
 };
 const runtimeText = run => {
  const value=run.execution_status==='prepared'?'Not started':
   duration(Object.hasOwn(run,'execution_elapsed_seconds')?run.execution_elapsed_seconds:null);
  return 'Execution runtime: '+value+(run.execution_time_quality==='estimated'?' (estimated)':'')+
   ' · Total elapsed time: '+duration(Object.hasOwn(run,'total_elapsed_seconds')?run.total_elapsed_seconds:run.elapsed_seconds);
 };
 const blockerText = blocker => (blocker.stage||'Review')+' · '+blocker.category.replaceAll('_',' ')+': '+blocker.reason+
  (blocker.next_step?' '+blocker.next_step:'')+
  (blocker.affected_stages?.length?' Affected stages: '+blocker.affected_stages.join(', ')+'.':'');
 function infrastructurePanel(doc, recovery, onControl) {
  if(!recovery)return null;
  const el=(tag,text,cls)=>{const n=doc.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
  const panel=el('section',undefined,'wr-infrastructure');panel.setAttribute('aria-label','Infrastructure recovery');
  const stamp=at=>typeof at==='number'&&Number.isFinite(at)?new Date(at*1000).toLocaleString():'None scheduled';
  panel.append(el('h4','Infrastructure recovery'),el('strong',recovery.state.replaceAll('_',' ')),
   el('p',recovery.reason),el('p','Last interruption: '+stamp(recovery.interrupted_at)+' · '+recovery.last_interruption),
   el('p','Next check: '+stamp(recovery.next_check_at)+' · Checks: '+recovery.attempts+' / 5'),
   el('p','Recorded infrastructure downtime: '+duration(recovery.infrastructure_downtime_seconds)),
   el('p','Automatic continuation unavailable: a supported original-conversation Work host adapter is required.'));
  const history=el('details');history.append(el('summary','Readiness checks and notifications'));
  for(const check of recovery.checks||[])history.append(el('p',stamp(check.at)+' · '+check.outcome.replaceAll('_',' ')+': '+check.reason));
  for(const note of recovery.notifications||[])history.append(el('p',stamp(note.at)+' · '+note.message,'wr-recovery-notice'));
  panel.append(history);
  if(onControl && ['scheduled','paused'].includes(recovery.state)) {
   const decision=recovery.state==='paused'?'resume_checks':'pause';
   const button=el('button',decision==='pause'?'Pause recovery checks':'Resume recovery checks');button.type='button';
   button.addEventListener('click',async()=>{button.disabled=true;try{await onControl(decision);}catch(error){panel.append(el('p',error.message));button.disabled=false;}});
   panel.append(button);
  }
  return panel;
 }
 function selectRun(runs, mode, version) {
  if (mode === 'company') return runs.find(ongoing) || runs[0] || null;
  return (mode === 'active' ? runs.find(ongoing) : runs.find(r =>
   Number(r.stages?.save?.saved_version_id) === Number(version) &&
   (!r.version_view || Number(r.version_view.saved_version_id) === Number(version)))) || null;
 }
 const analyticalCoordination = node => node.origin==='stage' && node.kind==='coordinator';
 const coordinatorTask = node => node.kind==='coordinator' && !analyticalCoordination(node);
 const nodeKind = node => coordinatorTask(node)?'Coordinator task':analyticalCoordination(node)?
  (node.stage==='lead'?'Analytical Lead review':'Analytical validation'):node.kind==='agent'?'Agent':'System step';
 function coordinatorPanel(doc, recorded, {expanded=true,onToggle,onDetails,historical=false,taskVisibility,onHistoryToggle}={}) {
  const el=(tag,text,cls)=>{const n=doc.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
  const summary=recorded||{label:'Status not recorded',reason:'Coordinator activity was not recorded in this view.'};
  const section=el('section',undefined,'wr-coordinator-summary');section.setAttribute('aria-label','Workflow coordinator');
  section.append(el('h4','Workflow coordinator'),el('strong',summary.label,'wr-coordinator-status'));
  const info=el('button','ⓘ','wr-info');info.type='button';info.setAttribute('aria-label','Coordinator status details');
  info.addEventListener('click',()=>onDetails(summary));section.append(info,el('p',summary.reason,'wr-legend'));
  const last=summary.latest_activity;
  const stamp=at=>Number.isFinite(at)?new Date(at*1000).toLocaleString():'Not recorded';
  section.append(el('p',last?'Latest recorded activity: '+last.label+' · '+stamp(last.at)+' · Revision '+last.revision:
   'Latest recorded activity: unavailable.','wr-coordinator-latest'));
  if(historical)section.append(el('p','Historical coordinator status at the captured review revision.','wr-legend'));
  if(recorded)section.append(el('p',recorded.task_count+' current coordinator '+(recorded.task_count===1?'task':'tasks')+' · '+recorded.historical_task_count+' previous tasks','wr-legend'));
  if(taskVisibility){
   const {currentCount,historicalCount,historyShown}=taskVisibility;
   if(!currentCount)section.append(el('p',historicalCount?
    'All recorded coordinator tasks belong to previous attempts.':'No coordinator task cards are recorded in this view.','wr-coordinator-empty'));
   if(historicalCount)section.append(el('p',historyShown?
    'Previous coordinator tasks are shown as historical records; they do not establish current coordinator activity.':
    'Previous coordinator tasks are hidden by the history filter.','wr-coordinator-history'));
   if(historicalCount&&onHistoryToggle){const history=el('button',historyShown?'Hide previous coordinator tasks':'Show previous coordinator tasks');
    history.type='button';history.setAttribute('aria-pressed',String(historyShown));history.addEventListener('click',onHistoryToggle);section.append(history);}
  }
  const hasVisibleTasks=!taskVisibility||(taskVisibility.visibleCount??taskVisibility.currentCount)>0||
   taskVisibility.historyShown&&taskVisibility.historicalCount>0;
  if(onToggle&&hasVisibleTasks){const toggle=el('button',expanded?'Collapse coordinator tasks':'Expand coordinator tasks');toggle.type='button';
   toggle.setAttribute('aria-expanded',String(expanded));toggle.addEventListener('click',onToggle);section.append(toggle);}
  if(hasVisibleTasks)section.append(el('p','Collapsed tasks keep labeled connection anchors and information icons. Expand for duration and file counts.','wr-legend'));
  return section;
 }
 function visibleGraph(graph, showSystem = true, showHistory = false, showCoordinatorHistory = false) {
  const all = new Map((graph.nodes || []).filter(n => showHistory || !n.historical || showCoordinatorHistory&&coordinatorTask(n)).map(n => [n.id,n]));
  const nodes = [...all.values()].filter(n => showSystem || n.kind === 'agent' || analyticalCoordination(n));
  const shown = new Set(nodes.map(n => n.id)), edges = [], keys = new Map();
  const add = edge => {
   const key = [edge.source,edge.target,edge.kind].join('|');
   if (!keys.has(key)) { const copy={...edge,artifacts:[...(edge.artifacts||[])]};keys.set(key,copy);edges.push(copy); }
   else {
    const saved=keys.get(key);
    for (const file of edge.artifacts||[]) if (!saved.artifacts.some(x=>x.path===file.path&&x.sha256===file.sha256&&x.bytes===file.bytes)) saved.artifacts.push(file);
    if (edge.viaHidden) saved.viaHidden=true;
   }
  };
  for (const edge of graph.edges || []) {
   if (!all.has(edge.source) || !all.has(edge.target) || !shown.has(edge.source)) continue;
   if (shown.has(edge.target)) { add(edge); continue; }
   const visit = (id, seen = new Set()) => {
    if (seen.has(id)) return;
    const next = new Set([...seen,id]);
    for (const e of graph.edges || []) if (e.source === id && all.has(e.target)) {
     if (shown.has(e.target)) add({source:edge.source,target:e.target,kind:'dependency',artifacts:[],viaHidden:true});
     else visit(e.target,next);
    }
   };
   visit(edge.target);
  }
  return {nodes,edges};
 }
 // Layout only. The journal's activity -> stage associations express containment.
 // Keep actual handoff endpoints and files on the individual cards.
 function reviewLayout(run,showSystem,showHistory,showCoordinatorHistory) {
  const raw=run.workflow||{nodes:[],edges:[]};
  const nodes=(raw.nodes||[]).filter(n=>!(run.save_required===false && n.origin==='stage' &&
   !n.historical && ['save','readback'].includes(n.stage) && n.status==='pending' &&
   !n.attempt && !n.lease_id && n.started_at==null && !n.artifacts?.length));
  const parent=nodes.find(n=>n.stage==='scenario_validation'&&n.origin==='stage'&&!n.historical);
  // The server checks the current lease and immutable event order. Older
  // responses without membership retain their original individual cards.
  const ids=new Set(run.validation_phase_ids||[]);
  const members=new Set(nodes.filter(n=>parent && ids.has(n.id) && n.origin==='activity' &&
   !n.historical && n.stage===parent.stage && phaseLabels.has(n.phase)).map(n=>n.id));
  // Resolve paths through hidden tasks before removing associations for grouped cards.
  const original=visibleGraph({nodes,edges:raw.edges},showSystem,showHistory,showCoordinatorHistory);
  const phases=original.nodes.filter(n=>members.has(n.id)).sort((a,b)=>a.started_at-b.started_at);
  if(!phases.length)return {graph:original,layout:original,parent:members.size?parent:null,phases};
  const graph={nodes:original.nodes,edges:original.edges.filter(e=>
   !(members.has(e.source)&&e.target===parent.id&&e.kind==='dependency'))};
  const anchor=id=>members.has(id)?parent.id:id;
  // When collapsed, external connections remain visible as dependencies.
  // Transfers between individual tasks keep their file links only when expanded.
  const groupedEdges=graph.edges.map(edge=>{
   const source=anchor(edge.source),target=anchor(edge.target);
   return source===edge.source&&target===edge.target?edge:{source,target,kind:'dependency',viaHidden:true};
  }).filter(e=>e.source!==e.target);
  const layout=visibleGraph({nodes:graph.nodes.filter(n=>!members.has(n.id)),edges:groupedEdges},true,true);
  // An unrelated operation can sit between two phases. Contracting that path
  // would produce a cycle, so retain the individual cards in that case.
  try {levels(layout);} catch {
   return {graph:original,layout:original,parent,phases:[]};
  }
  return {graph,layout,parent,phases};
 }
 function levels(graph) {
  const remaining = new Map(graph.nodes.map(n => [n.id,n])), rows = [], done = new Set();
  while (remaining.size) {
   const row = [...remaining.values()].filter(n => graph.edges.every(e => e.target !== n.id || done.has(e.source)));
   if (!row.length) throw new Error('Recorded workflow contains a cycle');
   rows.push(row);
   row.forEach(n => { done.add(n.id); remaining.delete(n.id); });
  }
  return rows;
 }
 // Keep this breakpoint aligned with the graph media rules in styles.css.
 const horizontalQuery='(min-width: 1024px)';
 const horizontalGraph = win => Boolean(win.matchMedia?.(horizontalQuery).matches);
 const fitScale = (width,height,availableWidth,availableHeight,horizontal) =>
  horizontal&&width>0&&height>0&&availableWidth>0&&availableHeight>0?
   Math.min(1,availableWidth/width,availableHeight/height):1;
 function edgePath(a,b,root,horizontal) {
  const x1=(horizontal?a.left+a.width:a.left+a.width/2)-root.left;
  const y1=(horizontal?a.top+a.height/2:a.bottom)-root.top;
  const x2=(horizontal?b.left-3:b.left+b.width/2)-root.left;
  const y2=(horizontal?b.top+b.height/2:b.top-3)-root.top;
  return horizontal ? `M ${x1} ${y1} C ${(x1+x2)/2} ${y1}, ${(x1+x2)/2} ${y2}, ${x2} ${y2}` :
   `M ${x1} ${y1} C ${x1} ${(y1+y2)/2}, ${x2} ${(y1+y2)/2}, ${x2} ${y2}`;
 }
 // Phases stack vertically in both layouts. Skip over intervening cards
 // on the right, and keep incoming mobile links clear of the stage header.
 function phasePath(a,b,root,horizontal,from,to) {
  const internal=from>=0&&to>=0;
  const incoming=!horizontal&&from<0&&to>=0;
  if(!horizontal&&from>=0&&to<0){
   const sx=a.left-root.left+a.width,sy=a.top-root.top+a.height/2;
   const tx=b.left-root.left+b.width/2,ty=b.top-root.top-3;
   const side=Math.min(root.width-3,sx+12+from*4);
   return 'M '+sx+' '+sy+' H '+side+' V '+(ty-10-from*4)+' H '+tx+' V '+ty;
  }
  if(!incoming&&(!internal||to===from+1))return edgePath(a,b,root,!internal&&horizontal);
  const sx=a.left-root.left+(incoming?a.width/2:a.width);
  const sy=a.top-root.top+(incoming?a.height:a.height/2);
  const tx=b.left-root.left+(incoming?-3:b.width+3);
  const ty=b.top-root.top+b.height/2;
  const side=incoming?Math.max(3,tx-12-to*4):tx+10;
  const start=incoming?' v 10 H '+side:' H '+side;
  return 'M '+sx+' '+sy+start+' V '+ty+' H '+tx;
 }
 function observeGraph(win,drawing,draw,viewport) {
  const observer=win.ResizeObserver?new win.ResizeObserver(draw):null;
  observer?.observe(drawing);
  if(viewport)observer?.observe(viewport);
  if(viewport)win.addEventListener?.('resize',draw);
  const media=win.matchMedia?.(horizontalQuery);
  media?.addEventListener('change',draw);
  return {disconnect(){observer?.disconnect();media?.removeEventListener('change',draw);if(viewport)win.removeEventListener?.('resize',draw);}};
 }
 async function readArtifact(fetcher, crypto, url, pin, signal) {
  if (!Number.isSafeInteger(pin.bytes) || pin.bytes < 0 || pin.bytes > 2 * 1024 * 1024) throw new Error('Use Download original for files larger than 2 MB.');
  const bytes = new Uint8Array(pin.bytes); let offset = 0;
  do {
   const reply = await fetcher(url+'?offset='+offset+'&limit=262144',{signal});
   const chunk = await reply.json();
   if (!reply.ok) throw new Error(chunk.error || 'File unavailable');
   if (chunk.sha256 !== pin.sha256 || chunk.bytes !== pin.bytes) throw new Error('File does not match the recorded handoff.');
   const raw = Uint8Array.from(atob(chunk.content_base64),x=>x.charCodeAt(0));
   if (chunk.offset !== offset || chunk.next_offset !== offset + raw.length ||
       chunk.next_offset > pin.bytes || (!raw.length && offset < pin.bytes) ||
       chunk.complete !== (chunk.next_offset === pin.bytes)) throw new Error('Invalid artifact read range.');
   bytes.set(raw,offset); offset = chunk.next_offset;
  } while (offset < pin.bytes);
  const digest = [...new Uint8Array(await crypto.subtle.digest('SHA-256',bytes))].map(x=>x.toString(16).padStart(2,'0')).join('');
  if (digest !== pin.sha256) throw new Error('File hash mismatch.');
  return {bytes,text:new TextDecoder('utf-8',{fatal:true}).decode(bytes)};
 }
  function enablePan(viewport, {onStart = () => {}, onFinish = () => {}} = {}) {
   let drag=null,suppressClick=false;
   function finish() {
    const pointerId=drag?.pointerId;drag=null;
    viewport.classList.remove('wr-panning');
    if(pointerId!==undefined&&viewport.hasPointerCapture(pointerId)) viewport.releasePointerCapture(pointerId);
    if(pointerId!==undefined) onFinish();
   }
   viewport.addEventListener('pointerdown',e=>{
    suppressClick=false;
    if(drag||!e.isPrimary||e.button!==0||e.pointerType==='touch'||
       e.target.closest('button, a, input, select, textarea, [role="button"], [contenteditable]')) return;
    // Leave the native scrollbars usable, including their gutter and border.
    const rect=viewport.getBoundingClientRect(),left=rect.left+viewport.clientLeft,top=rect.top+viewport.clientTop;
    if(e.clientX<left||e.clientX>=left+viewport.clientWidth||e.clientY<top||e.clientY>=top+viewport.clientHeight) return;
    drag={pointerId:e.pointerId,x:e.clientX,y:e.clientY,left:viewport.scrollLeft,top:viewport.scrollTop,moved:false};
    onStart();
    viewport.setPointerCapture(e.pointerId);viewport.focus({preventScroll:true});
    e.preventDefault();
   });
   viewport.addEventListener('pointermove',e=>{
    if(!drag||e.pointerId!==drag.pointerId) return;
    if(!(e.buttons&1)){finish();return;}
    const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
    if(!drag.moved&&Math.hypot(dx,dy)<4) return;
    drag.moved=true;suppressClick=true;viewport.classList.add('wr-panning');
    viewport.scrollLeft=drag.left-dx;viewport.scrollTop=drag.top-dy;
    e.preventDefault();
   });
   viewport.addEventListener('pointerup',e=>{if(e.pointerId===drag?.pointerId) finish();});
   viewport.addEventListener('pointercancel',e=>{if(e.pointerId===drag?.pointerId){suppressClick=false;finish();}});
   viewport.addEventListener('lostpointercapture',e=>{if(e.pointerId===drag?.pointerId) finish();});
   viewport.addEventListener('click',e=>{
    if(suppressClick){suppressClick=false;e.preventDefault();e.stopImmediatePropagation();}
   },true);
   return finish;
  }
 function highlightConnections(cards,links,selected) {
  for(const [id,card] of cards){
   card.classList.toggle('wr-selected',id===selected);
   card.setAttribute('aria-current',String(id===selected));
  }
  for(const {edge,path} of links)path.classList.toggle('wr-connected',Boolean(selected)&&(edge.source===selected||edge.target===selected));
 }
 function enableSelection(viewport,getSelected,onSelect) {
  viewport.addEventListener('click',event=>{
   // A stationary mouse click can be retargeted to the viewport by pan's
   // pointer capture. Hit-test the release point to recover the actual card.
   const target=event.target===viewport?
    viewport.ownerDocument.elementFromPoint?.(event.clientX,event.clientY):event.target;
   if(!target||target.closest('button, a, input, select, textarea, path'))return;
   const id=target.closest('.wr-node')?.dataset.workflowCard;
   onSelect(id&&id!==getSelected()?id:null);
  });
  viewport.addEventListener('keydown',event=>{
   if(event.key==='Escape'&&getSelected()){
    event.preventDefault();event.stopPropagation();onSelect(null);return;
   }
   const id=event.target.dataset.workflowCard;
   if(id&&['Enter',' '].includes(event.key)){
    event.preventDefault();event.stopPropagation();onSelect(id===getSelected()?null:id);
   }
  });
 }
 function revealGraphFocus(viewport) {
  viewport.addEventListener('focusin',event=>{
   // The scaled shell uses overflow:clip, so native focus scrolling stops at
   // its clip boundary. Move the outer viewport, keeping the canvas stationary.
   const r=event.target.getBoundingClientRect(),v=viewport.getBoundingClientRect();
   const left=v.left+viewport.clientLeft,top=v.top+viewport.clientTop;
   const right=left+viewport.clientWidth,bottom=top+viewport.clientHeight;
   viewport.scrollLeft+=r.left<left?r.left-left:r.right>right?Math.min(r.right-right,r.left-left):0;
   viewport.scrollTop+=r.top<top?r.top-top:r.bottom>bottom?Math.min(r.bottom-bottom,r.top-top):0;
  });
 }
 function create(win, host, onModeChange) {
  const doc = win.document, NS='http://www.w3.org/2000/svg';
  let showSystem = true, showHistory = false, showCoordinatorHistory = false, expanded = false, tasksExpanded = true, currentRun = null, context = {};
  let observer = null, dialog = null, stopPan = null, replacementDialog = null;
  let dragging = false, pendingRender = null, renderTimer = null;
  let graphZoom = 1, collapsedValidation = null;
  let selectedNode = null;
  const requests = new WeakMap();
  const el = (tag,text,cls) => { const n=doc.createElement(tag); if (text !== undefined) n.textContent=text; if (cls) n.className=cls; return n; };
  const button = (text,fn) => {const n=el('button',text);n.type='button';n.addEventListener('click',fn);return n;};
  const stamp = seconds => seconds ? new Date(seconds*1000).toLocaleString() : 'Not recorded';
  function closeDialog() { if (dialog?.open) dialog.close(); }
  function discardPendingRender() {
   pendingRender=null;
   if(renderTimer!==null) win.clearTimeout(renderTimer);
   renderTimer=null;
  }
  function clear() {
   discardPendingRender();
   stopPan?.();stopPan=null;
   observer?.disconnect(); observer=null; closeDialog();
   replacementDialog?.close();replacementDialog=null;
   currentRun=null;selectedNode=null; host.replaceChildren(); host.classList.remove('wr-expanded'); expanded=false;
  }
  function openDialog(title) {
   closeDialog();
   const returnFocus=doc.activeElement;
   const box=el('dialog',undefined,'wr-dialog'); dialog=box;
   const state={manifest:null,preview:null};requests.set(box,state);
   const heading=el('h3',title);heading.id='wr-dialog-heading';
   box.setAttribute('aria-labelledby',heading.id);
   const close=button('Close',()=>box.close());close.className='wr-close';
   box.append(close,heading);doc.body.append(box);
   box.addEventListener('close',()=>{
    state.manifest?.abort();state.preview?.abort();box.remove();
    if (dialog===box) dialog=null;
    if (returnFocus?.isConnected) returnFocus.focus();
   },{once:true});
   box.showModal();return box;
  }
  function preview(host,name,text) {
   host.replaceChildren();
   if (name.endsWith('.json')) {
    try {text=JSON.stringify(JSON.parse(text),null,2);} catch (_) {}
   }
   if (!name.endsWith('.md')) {host.append(el('pre',text));return;}
   let code=null;
   for (const line of text.split(/\r?\n/)) {
    if (/^\s*```/.test(line)) {if (code) code=null;else {code=el('pre','');host.append(code);}continue;}
    if (code) {code.append(doc.createTextNode(line+'\n'));continue;}
    const heading=/^(#{1,6})\s+(.+)$/.exec(line);
    host.append(el(heading?'h'+Math.min(6,heading[1].length+2):'p',heading?heading[2]:line));
   }
  }
  async function files(box, run, outputs, inputs) {
   const list=el('div',undefined,'wr-file-list'), state=el('p','Checking archived files…','status');
   const display=el('div',undefined,'wr-preview');box.append(list,state,display);
   const base='/api/evaluations/'+encodeURIComponent(run.symbol)+'/'+encodeURIComponent(run.id);
   const requestState=requests.get(box);requestState.manifest=new AbortController();const signal=requestState.manifest.signal;
   const timeout=win.setTimeout(()=>requestState.manifest.abort(),15000);
   try {
    const reply=await win.fetch(base,{signal});const data=await reply.json();
    if (!box.open) return;
    if (!reply.ok) throw new Error(data.error||'Archive unavailable');
    const manifest=data.evaluation;
    if (manifest.symbol!==run.symbol || manifest.run_id!==run.id || manifest.base_version_id!==run.base_version_id) throw new Error('Archive does not match this review.');
    state.textContent='Select a file to preview it. Original downloads preserve the saved bytes.';
    async function read(file,url) {
     requestState.preview?.abort();const readController=new AbortController();requestState.preview=readController;
     const timer=win.setTimeout(()=>readController.abort(),15000);
     display.replaceChildren(el('p','Loading '+file.path+'…','status'));
     try {
      const result=await readArtifact(win.fetch.bind(win),win.crypto,url,file,readController.signal);
      if (!box.open || requestState.preview!==readController) return;
      preview(display,file.path,result.text);
     } catch(e) {if (box.open && requestState.preview===readController) display.replaceChildren(el('p','Preview unavailable: '+e.message,'status'));}
     finally {win.clearTimeout(timer);}
    }
    function section(title, refs) {
     list.append(el('h4',title));
     if (!refs.length) {list.append(el('p','No files recorded.'));return;}
     for (const pin of refs) {
      const row=el('div',undefined,'wr-file'), saved=manifest.files?.[pin.path];
      const verified=saved && saved.sha256===pin.sha256 && saved.bytes===pin.bytes;
      row.append(el('span',pin.path+' · '+pin.bytes.toLocaleString()+' bytes'));
      if (verified) {
       const url=base+'/files/'+encodeURIComponent(pin.path);
       const show=button('Preview',()=>read(pin,url));
       show.disabled=!/\.(md|json|txt|csv|log)$/i.test(pin.path) || pin.bytes>2*1024*1024;
       const download=el('a','Download original');download.href=url+'?download=1';download.download=pin.path;
       row.append(show,download);
      } else row.append(el('small','Not available in the archive with this recorded hash.'));
      const hash=el('small','SHA-256 '+pin.sha256);row.append(hash);list.append(row);
     }
    }
    section('Outputs',outputs);
    section('Received files',inputs.flatMap(i=>i.artifacts||[]));
    const all=el('details');all.append(el('summary','All files in this review (ownership may be unrecorded)'));
    for (const file of Object.values(manifest.files||{})) {
     const row=el('div',undefined,'wr-file'),url=base+'/files/'+encodeURIComponent(file.path);
     row.append(el('span',file.path));
     const show=button('Preview',()=>read(file,url));show.disabled=!/\.(md|json|txt|csv|log)$/i.test(file.path)||file.bytes>2*1024*1024;
     const link=el('a','Download original');link.href=url+'?download=1';link.download=file.path;
     row.append(show,link);all.append(row);
    }
    list.append(all);
   } catch(e) {if (box.open) state.textContent='Files unavailable: '+e.message;}
   finally {win.clearTimeout(timeout);}
  }
  function nodeFiles(node) {
   return node.presentation_status==='awaiting_validation' ? node.output_bundle?.files||[] : node.artifacts||[];
  }
  const phaseDuration=node=>node.phase_running_seconds===null?'Not recorded':
   duration(node.phase_running_seconds??node.elapsed_seconds);
  const closedReview=run=>Boolean(run.abandonment)||run.status==='cancelled';
  function showNode(node) {
   const run=currentRun,box=openDialog(node.label);
   const validation=run.validation_context?.parent_id===node.id;
   const last=closedReview(run)&&node.status==='running'&&!awaitingReturn(node);
   const state=last?'Last reported running':validation?reviewStatus(run):status(node);
   box.append(el('p',nodeKind(node)+' · '+state+' · Elapsed '+duration(node.elapsed_seconds)));
   if(node.phase_running_seconds!==undefined)box.append(el('p','Recorded running time · '+phaseDuration(node)));
   if (node.agent_id) box.append(el('p','Agent: '+node.agent_id));
   if (node.attempt) box.append(el('p','Attempt '+node.attempt+(node.historical?' · Previous attempt':'')));
   if(node.reservation) box.append(el('p','Reservation '+node.reservation.phase.replaceAll('_',' ')));
   if(Number.isInteger(node.execution_attempts)) box.append(el('p','Analytical executions committed: '+node.execution_attempts+'/2'));
   box.append(el('h4','Task'),el('p',node.task||'Task details were not recorded.'));
   if(node.correction) {
    const c=node.correction;
    box.append(el('h4','Evidence correction'),el('p','Finding '+c.finding_id+' at '+c.path),
     el('p','Original: '+c.prior),el('p','Correction: '+(c.new??(c.mode==='remove_immaterial'?'Proposed removal; research gap retained.':'Awaiting coordinator proposal.'))),
     el('p','Rationale: '+(c.rationale||c.reason)),
     el('p','Independent verification: '+(c.verification_outcome||'Pending')));
    if(c.gap)box.append(el('p','Research gap: '+c.gap.detail+' Modeling impact: '+c.gap.modeling_impact));
   }
   box.append(el('h4','Latest progress'),el('p',node.presentation_status==='awaiting_reconciliation'?
    'Host finished. Reconcile the original return. Do not resend.':node.presentation_status==='awaiting_validation'?'Originals archived. Coordinator validation is pending. Do not resend.':node.message||'No progress message recorded.'));
   if(node.failure) box.append(el('p',node.failure.kind.replaceAll('_',' ')+': '+node.failure.reason),
    el('p','Last confirmed progress: '+stamp(node.failure.last_progress_at)+' · Elapsed at interruption: '+duration(node.failure.elapsed_seconds)));
   const legacy=node.legacy_output_recovery;
   if((node.output_contract||legacy) && node.historical) {
    box.append(el('p','Historical invocation. Current recovery checks do not apply to this attempt.'));
    if(node.output_bundle) box.append(el('p','Recorded bundle checkpoint: '+stamp(node.output_bundle.verified_at)+'. This is not a current integrity check.'));
   } else if(node.output_contract||legacy) {
    box.append(el('p',legacy?'Legacy originals reconciled at '+stamp(legacy.at)+'. Validation-only checkpoint; no author dispatched.':node.output_bundle?'Complete bundle verified at '+stamp(node.output_bundle.verified_at)+'. This is an archive checkpoint.':'Output contract registered; individual files may be preserved.'));
    const result=el('p','Current archive integrity has not been checked.');
    const check=button('Check durable recovery',async()=>{
     check.disabled=true;const controller=new AbortController();
     const timer=win.setTimeout(()=>controller.abort(),15000);requests.get(box).preview=controller;
     try {
      const response=await win.fetch('/api/review-runs/'+encodeURIComponent(run.id)+'/recovery',{cache:'no-store',signal:controller.signal});
      const data=await response.json();if(!response.ok)throw new Error(data.error||'Recovery unavailable');
      const p=node.origin==='activity'?data.recovery.activities[node.id]:data.recovery.stages[node.stage];
       if(dialog!==box)return;
       const expected=node.output_contract?.binding||legacy?.binding,actual=p?.binding;
       const sameMap=(a,b)=>a&&b&&Object.keys(a).length===Object.keys(b).length&&Object.entries(a).every(([key,value])=>b[key]===value);
       if(!expected||!actual||Object.keys(expected).length!==Object.keys(actual).length||
          !Object.entries(expected).every(([key,value])=>key==='methodology_hashes'?sameMap(value,actual[key]):actual[key]===value))
        throw new Error('Recovery response belongs to a different invocation; refresh the graph.');
      result.textContent=p.output_state.replaceAll('_',' ')+' · Analytical gate: '+p.analytical_gate+
       ' · Next: '+p.next_action.replaceAll('_',' ')+' · Missing files: '+(p.missing_files.join(', ')||'none')+
       ' · Invalid files: '+(p.invalid_files.join(', ')||'none');
     } catch(error) {if(dialog===box)result.textContent='Recovery status unavailable: '+error.message;}
     finally {win.clearTimeout(timer);check.disabled=false;}
    });box.append(check,result);
   }
   if (node.updates?.length) {
    const history=el('details');history.append(el('summary','Progress history'));
    for (const update of node.updates) history.append(el('p',stamp(update.at)+' · '+update.status+(update.message?' · '+update.message:'')));
    box.append(history);
   }
   box.append(el('p','Started: '+stamp(node.started_at)+' · Finished: '+stamp(node.finished_at)));
   const baseline=run.workflow?.execution_baseline;
   if (baseline && node.origin==='stage' && node.stage==='scenario_validation' && !node.historical) {
    const time=s=>Number.isFinite(s)?duration(s):'Unknown';
    box.append(el('h4','Review baseline'),
     el('p','First stage through validation: '+time(baseline.through_validation_seconds)),
     el('p','Time covered by stages: '+time(baseline.covered_stage_seconds)+
      ' / Outside recorded stages: '+time(baseline.outside_stage_seconds)),
     el('p','Scenario start spread: '+time(baseline.groups.scenarios.start_spread_seconds)));
    for (const [phase,label] of [['payload_preparation','Payload preparation'],
     ['economic_challenge','Independent economic challenge'],['final_dry_run','Final dry run']]) {
     const entry=baseline.validation_phases[phase];
     box.append(el('p',label+': '+time(entry.seconds)+' ('+entry.measured_completions+
      ' timed completions, '+entry.attempts+' activities)'));
    }
    const authors=baseline.primary_authors;
    box.append(el('p','Receipt-backed host spans for primary authors: '+authors.bound_host_spans+
     ' of '+authors.expected),el('p','Parallel stage time is counted once. Gaps and start spreads do not establish idle or queue time.'));
   }
   box.append(el('h4','Execution measurements'));
   const labels={ready_to_dispatch:'Ready to dispatch',dispatch_to_host_start:'Dispatch to host start',
    host_finish_to_output:'Host finish to output',output_to_local_validation:'Output to local validation',
    observed_host_span:'Observed host span',host_finish_to_archive:'Host finish to archive',
    local_validation_to_archive:'Local validation to archive',archive_to_delivery:'Archive to delivery'};
   if(!Object.keys(node.execution_measurements||{}).length) box.append(el('p','Execution milestones were not recorded.'));
   for(const [key,value] of Object.entries(node.execution_timings||{})) {
    const measured=value.status==='recorded'?duration(value.seconds):value.status==='clock_inconsistent'?'Clock inconsistent':'Not recorded';
    box.append(el('p',(labels[key]||key)+': '+measured));
   }
   for(const [name,value] of Object.entries(node.execution_measurements||{}))
    box.append(el('p',name.replaceAll('_',' ')+': '+stamp(value.occurred_at)+' · '+value.source+
     ' · Recorded '+stamp(value.observed_at)));
   box.append(el('p','Intervals reflect recorded observations or receipt-reported times, not model CPU time. File availability and handoffs do not prove agent reading.'));
   if (node.input_hash) box.append(el('p','Input SHA-256: '+node.input_hash,'wr-hash'));
   if (!node.inputs?.length) box.append(el('p','Exact incoming file handoffs were not recorded. Workflow dependencies appear as dashed arrows.'));
   void files(box,run,nodeFiles(node),node.inputs||[]);
  }
  function showEdge(edge) {
   const run=currentRun,byId=new Map(run.workflow.nodes.map(n=>[n.id,n]));
   const source=byId.get(edge.source),target=byId.get(edge.target);
   const box=openDialog((source?.label||'Source')+' → '+(target?.label||'Target'));
   if (edge.kind==='handoff') {
    box.append(el('p','Recorded file handoff.'));
    void files(box,run,[],[{artifacts:edge.artifacts}]);
   } else box.append(el('p',edge.viaHidden?'Workflow dependency through hidden steps. No direct file handoff is implied.':'Workflow dependency. Exact transferred files were not recorded for this connection.'));
  }
  function awaitingReturn(node) {
   return ['awaiting_validation','awaiting_reconciliation'].includes(node.presentation_status);
  }
  function status(node) {
   if(node.presentation_status==='awaiting_reconciliation')return 'Host finished - awaiting reconciliation';
   if(node.presentation_status==='awaiting_validation')return 'Returned - awaiting validation';
   if(node.presentation_status==='running_progress_warning')return 'Running – progress warning';
   if(node.presentation_status==='running')return 'Running';
   if (node.status==='running' && ['warning','blocked'].includes(node.health)) return 'Running · '+(node.health==='warning'?'progress overdue':'no recent progress');
   return node.status==='pending'?'Pending':node.status[0].toUpperCase()+node.status.slice(1);
  }
  function coordinatorSummary(run, target, hiddenTasks) {
   // Older servers/historical receipts may lack this projection. Never fall
   // back to review status, analytical agents or the last completed task.
   const recorded=run.workflow?.coordinator;
   const tasks=(run.workflow?.nodes||[]).filter(coordinatorTask);
   const taskVisibility={currentCount:tasks.filter(n=>!n.historical).length,
    visibleCount:tasks.filter(n=>!n.historical&&!hiddenTasks.has(n.id)).length,
    historicalCount:tasks.filter(n=>n.historical).length,historyShown:showHistory||showCoordinatorHistory};
   target.append(coordinatorPanel(doc,recorded,{expanded:tasksExpanded,historical:run.version_view?.historical,taskVisibility,
    onHistoryToggle:showHistory?undefined:()=>{showCoordinatorHistory=!showCoordinatorHistory;render(currentRun,context);},onDetails:summary=>{
    const box=openDialog('Workflow coordinator');
    box.append(el('p',summary.label),el('p',summary.reason),el('p',summary.scope||'No live coordinator status is available.'));
    if(recorded)box.append(el('p','Recorded through revision '+recorded.as_of_revision+'.'));
    if(summary.latest_activity?.message)box.append(el('p',summary.latest_activity.message));
   },onToggle:()=>{
    tasksExpanded=!tasksExpanded;render(currentRun,context);
   }}));
  }
  function render(run, nextContext) {
   const sameView=currentRun?.id===run?.id&&context.mode===nextContext.mode&&context.versionId===nextContext.versionId;
   if(!sameView){graphZoom=1;selectedNode=null;collapsedValidation=null;}
   if(sameView&&dragging){pendingRender={run,context:{...nextContext}};return;}
   discardPendingRender();
   stopPan?.();stopPan=null;
   const scroll=host.querySelector?.('.wr-viewport');
   const viewportFocused=scroll&&doc.activeElement===scroll;
   const position=sameView?{top:scroll?.scrollTop||0,left:scroll?.scrollLeft||0}:{top:0,left:0};
   if (currentRun?.id!==run?.id) {closeDialog();replacementDialog?.close();replacementDialog=null;expanded=false;}
   currentRun=run;context=nextContext;observer?.disconnect();
   const focused=doc.activeElement?.dataset?.workflowNode;
   const focusedControl=doc.activeElement?.dataset?.graphControl;
   const focusedCard=doc.activeElement?.dataset?.workflowCard;
   const coordinatorDetailsOpen=sameView&&Boolean(host.querySelector('.wr-coordinator-details')?.open);
   host.replaceChildren();host.classList.toggle('wr-expanded',expanded);
   const toolbar=el('div',undefined,'wr-toolbar');
   const selector=el('select');selector.setAttribute('aria-label','Review to display');
   for(const [value,label] of [['company','Company reviews'],['viewed','Viewed version'],['active','Active review']]) {
    const option=el('option',label);option.value=value;selector.append(option);
   }
   selector.value=context.mode;selector.addEventListener('change',()=>onModeChange(selector.value));
   toolbar.append(selector,button('Refresh',()=>onModeChange(context.mode,context.selectedRunId||null)));
   if(run && win.ReviewReplacement) {
    try {
     for(const pending of win.ReviewReplacement.pendingRequests(win,run.symbol))
      toolbar.append(button('Check pending replacement',()=>{replacementDialog=win.ReviewReplacement.open(win,
       {id:pending.run_id,symbol:run.symbol},next=>onModeChange('company',next.id),()=>currentRun?.symbol===run.symbol);}));
    }catch(_){host.append(el('p','Pending replacement storage is unavailable. Reconcile the original request before another replacement.'));}
   }
   if (context.mode === 'company') {
    const reviews=el('select');reviews.setAttribute('aria-label','Review run');
    const latest=el('option','Follow latest review');latest.value='';reviews.append(latest);
    const choices=[...(context.runs||[])];
    if(run && !choices.some(r=>r.id===run.id)) choices.push(run);
    for (const item of choices) {
     const option=el('option',item.id+' · '+outcomeLabel(item));
     option.value=item.id;reviews.append(option);
    }
    reviews.value=context.selectedRunId||'';
    reviews.addEventListener('change',()=>onModeChange('company',reviews.value||null));toolbar.append(reviews);
   }
   if(run?.routing) host.append(routingPanel(doc,run.routing));
   if(run && !run.routing && ongoing(run) && context.mode!=='viewed' && run.stages?.save?.status!=='completed' && win.ReviewReplacement) {
    toolbar.append(button('Abandon and start new review',()=>{replacementDialog=win.ReviewReplacement.open(win,run,
     next=>onModeChange('company',next.id),()=>currentRun?.id===run.id && currentRun?.symbol===run.symbol); }));
   }
   if(run?.abandonment)host.append(el('p','Abandoned: '+run.abandonment.reason+'. Replacement: '+run.abandonment.replacement_run_id+'. Original files and stage history retained; worker termination unverified.'));
   if(run?.replaces_run_id)host.append(el('p','Fresh review replacing '+run.replaces_run_id+'. Agents are coordinated in Work.'));
   if(run?.replaces_run_id && !run.abandonment && win.ReviewReplacement)toolbar.append(button('Copy Work continuation prompt',async()=>{
    try {await win.navigator.clipboard.writeText(win.ReviewReplacement.promptFor(run));host.append(el('p','Copied. Continue this exact review in Work.'));}
    catch(_){const box=openDialog('Work continuation prompt');preview(box,'continuation.txt',win.ReviewReplacement.promptFor(run));}
   }));
   const toggle=button(showSystem?'Hide coordinator & system steps':'Show coordinator & system steps',()=>{showSystem=!showSystem;render(currentRun,context);});
   toggle.setAttribute('aria-pressed',String(showSystem));toolbar.append(toggle);
   const history=button(showHistory?'Hide previous attempts':'Show previous attempts',()=>{showHistory=!showHistory;render(currentRun,context);});
   history.setAttribute('aria-pressed',String(showHistory));toolbar.append(history);
   toolbar.append(button(expanded?'Exit expanded view':'Expand graph',()=>{expanded=!expanded;render(currentRun,context);}));
   host.append(toolbar);
   if (!run) {host.append(el('p',context.mode==='viewed'?'No recorded review produced this version. Select Company reviews to inspect other work.':context.mode==='company'?'No reviews recorded yet. New work will appear while this section is open.':'No active review is recorded for this company.','status'));return;}
     const infra=infrastructurePanel(doc,run.infrastructure_recovery,context.mode==='viewed'?null:async decision=>{
      const event={action:'infrastructure_control',task_id:run.infrastructure_recovery.id,
       expected_revision:run.revision,event_id:'infra-control-'+win.crypto.randomUUID(),decision,
       reason:'User '+(decision==='pause'?'paused':'resumed')+' infrastructure readiness checks in Work Review'};
      const response=await win.fetch('/api/review-runs/'+encodeURIComponent(run.id)+'/events',
       {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(event)});
      const data=await response.json();if(!response.ok)throw new Error(data.error||'Recovery control outcome unavailable; refresh before retrying');
      render(data.run,context);
     });
     if(infra)host.append(infra);
   if(run.unresolved_blockers?.length) {
    const blockers=el('section',undefined,'wr-blockers');blockers.append(el('h4','Unresolved blockers'));
    for(const blocker of run.unresolved_blockers)blockers.append(el('p',blockerText(blocker)));
    host.append(blockers);
   }
   const reason=run.challenge_decision?.reason||run.events?.at(-1)?.reason;
   if(reason) host.append(el('p',reason,'wr-legend'));
   host.append(el('p',run.id+' · Starting version ID '+run.base_version_id+
    (run.stages?.save?.saved_version_id?' → Saved version ID '+run.stages.save.saved_version_id:
     run.save_required===false?' · Read-only · Save and readback excluded':' · No saved result yet'),'wr-lineage'));
   if (run.version_binding_status === 'unverified') host.append(el('p','Saved-version binding could not be verified. This is historical activity, not confirmed provenance for the viewed version.','status error'));
   if (run.version_view?.historical) host.append(el('p',run.version_view.snapshot_available
    ? 'Historical producing attempt. Select Active review for current progress.'
    : 'Historical producing attempt: retained save receipt only. The earlier graph was not captured. Select Active review for current progress.','wr-version-context wr-legend'));
   const {graph,layout,parent,phases}=reviewLayout(run,showSystem,showHistory,showCoordinatorHistory);
   const validation=parent && run.validation_context?.parent_id===parent.id ? run.validation_context : null;
   const closed=closedReview(run);
   const activeIds=closed&&parent?.status==='running'?run.validation_phase_ids:
    validation?.active_phases?.map(p=>p.id);
   const active=(run.workflow?.nodes||[]).filter(n=>activeIds?.includes(n.id)&&
    !n.historical&&n.status==='running'&&!awaitingReturn(n));
   const collapsed=phases.length>0&&collapsedValidation===parent.id;
   const phaseIds=new Set(phases.map(n=>n.id));
   const nodes=graph.nodes;
   const counted=active.length ? [...nodes.filter(n=>n!==parent),...active.filter(n=>!nodes.includes(n))] : nodes;
   const count=s=>counted.filter(n=>!n.historical&&
    (awaitingReturn(n)?n.presentation_status:n.status)===s).length;
   const runningLabel=closed&&count('running')?' last reported running':' running';
   if(closed&&count('running')&&!run.abandonment)host.append(el('p','Review closed. External worker termination unverified.','wr-legend'));
   host.append(el('p',count('running')+runningLabel+' · '+count('completed')+' completed · '+count('pending')+' pending'+
    (count('awaiting_reconciliation')?' / '+count('awaiting_reconciliation')+' awaiting reconciliation':'')+
    (count('blocked')?' / '+count('blocked')+' blocked':'')+
    (count('awaiting_validation')?' / '+count('awaiting_validation')+' awaiting validation':'')+
    (showSystem?'':' · Coordinator/system steps hidden'),'wr-summary'));
   const viewport=el('div',undefined,'wr-viewport');viewport.setAttribute('tabindex','0');viewport.setAttribute('aria-label','Work review graph');
   const frame=el('section',undefined,'wr-graph-frame'),header=el('div',undefined,'wr-graph-header');
   let scale=1;
   const control=(name,action)=>{const n=button(name,action);n.dataset.graphControl=name;return n;};
   header.append(control('Fit graph',()=>{graphZoom=null;draw();viewport.scrollLeft=0;viewport.scrollTop=0;}),
    control('Actual size',()=>{graphZoom=1;draw();}),
    control('Zoom out',()=>{graphZoom=Math.max(.05,scale-.1);draw();}),
    control('Zoom in',()=>{graphZoom=Math.min(2,scale+.1);draw();}));
   if(showSystem){
    const details=el('details',undefined,'wr-coordinator-details');details.open=coordinatorDetailsOpen;
    const summary=el('summary','Coordinator details');summary.dataset.graphControl='Coordinator details';
    details.append(summary);coordinatorSummary(run,details,collapsed?phaseIds:new Set());
    header.append(details);
   }
   const clocks=el('p',runtimeText(run),'wr-runtime');clocks.setAttribute('aria-label','Review timing');header.append(clocks);
   frame.append(header,viewport);host.append(frame);
   const drawing=el('div',undefined,'wr-graph'),svg=doc.createElementNS(NS,'svg');svg.classList.add('wr-edges');
   const hasTasks=layout.nodes.some(coordinatorTask);
   if(hasTasks)drawing.classList.add('wr-with-coordinator');
   if(!tasksExpanded)drawing.classList.add('wr-tasks-collapsed');
   const canvas=el('div',undefined,'wr-canvas');
   drawing.append(svg);canvas.append(drawing);viewport.append(canvas);
   stopPan=enablePan(viewport,{
    onStart:()=>{dragging=true;},
    onFinish:()=>{
     dragging=false;
     // Keep the viewport alive through pointerup/click and apply the newest poll next task.
     if(pendingRender&&renderTimer===null) renderTimer=win.setTimeout(()=>{
      renderTimer=null;
      const next=pendingRender;pendingRender=null;
      if(next) render(next.run,next.context);
     },0);
    }
   });
   let rows;
   try {rows=levels(layout);} catch(e) {drawing.append(el('p',e.message,'status error'));return;}
   const cards=new Map(),links=[];
   if(!nodes.some(n=>n.id===selectedNode))selectedNode=null;
   enableSelection(viewport,()=>selectedNode,id=>{selectedNode=id;highlightConnections(cards,links,selectedNode);});
   function nodeCard(node) {
     const isPhase=phaseIds.has(node.id);
     const title=isPhase?phaseLabels.get(node.phase):node.label;
     const card=el('section',undefined,'wr-node');card.dataset.state=awaitingReturn(node)?'pending':node.presentation_status==='running_progress_warning'?'warning':node.presentation_status==='running'?'running':node.health==='ok'?node.status:node.health||node.status;
     card.dataset.workflowCard=node.id;card.setAttribute('tabindex','0');card.setAttribute('role','group');
     card.setAttribute('aria-label',title+'. Press Enter to highlight connected arrows.');
     if(coordinatorTask(node))card.classList.add('wr-coordinator-task');
     if(analyticalCoordination(node))card.classList.add('wr-analytical-review');
     if(node.historical) card.classList.add('wr-historical');
     card.append(el('small',node===parent?'Validation stage':nodeKind(node),'wr-kind'));
     const info=button('ⓘ',()=>showNode(node));info.className='wr-info';info.dataset.workflowNode=node.id;
     info.setAttribute('aria-label','Details and files for '+node.label);card.append(info);
     const last=closed&&node.status==='running'&&!awaitingReturn(node);
     if(last)card.dataset.state='superseded';
     const current=!closed&&node===parent&&parent.status==='running'&&active.length>0;
     if(current)card.dataset.state=active.some(n=>run.progress_warning_nodes?.includes(n.id))?'warning':'running';
     const state=last?'Last reported running':current ?
      active.map(n=>phaseText(run,n)+' · '+phaseDuration(n)).join(' / ') : status(node);
     card.append(el('strong',title),el('span',state,'wr-status'));
     if(current&&parentSignal(validation))card.append(el('small',parentSignal(validation),'wr-parent-signal'));
     if(current&&validation.supervisor_hold)card.append(el('small',validation.supervisor_hold,'wr-parent-signal'));
     const observed=node.execution_timings?.observed_host_span?.seconds;
     const returned=awaitingReturn(node)||
      ((node.status==='blocked'||(node.status==='completed'&&node.checkpoint))&&node.reservation?.activation?.id?.startsWith('sub-'));
     const timing=returned?
      (Number.isFinite(observed)?'Host '+duration(observed)+' / ':'Host timing unavailable / '):isPhase?phaseDuration(node)+' · ':
      coordinatorTask(node)?(node.started_at!=null?duration(node.elapsed_seconds):node.status==='pending'?'Not started':'Unavailable')+' · ':
      node.started_at?duration(node.elapsed_seconds)+' · ':'';
     if(node===parent)card.append(el('small','Stage elapsed · '+duration(node.elapsed_seconds)));
     card.append(el('small',(node===parent?'':timing)+nodeFiles(node).length+' files'+
      (node.attempt?' · Attempt '+node.attempt:'')+(node.historical?' · Previous':''),'wr-task-metadata'));
     cards.set(node.id,card);
     return card;
   }
   let groupCard=null;
   function validationGroup() {
    const group=el('section',undefined,'wr-validation-group');
    groupCard=group;
    group.setAttribute('aria-label','Scenario validation and recorded phases');
    const toggle=control(collapsed?'Expand phases':'Collapse phases',()=>{
     collapsedValidation=collapsed?null:parent.id;
     if(!collapsed&&phaseIds.has(selectedNode))selectedNode=null;
     render(currentRun,context);
    });
    toggle.dataset.graphControl='Validation phases';
    toggle.setAttribute('aria-expanded',String(!collapsed));
    group.append(nodeCard(parent),toggle);
    if(!collapsed)for(const child of phases)group.append(nodeCard(child));
    return group;
   }
   for(const row of rows) {
    const line=el('div',undefined,'wr-level');
    const taskLane=el('div',undefined,'wr-coordinator-lane'),workLane=el('div',undefined,'wr-analytical-lane');
    if(hasTasks){
     taskLane.setAttribute('role','group');taskLane.setAttribute('aria-label','Coordinator tasks');
     if(row.some(coordinatorTask))taskLane.append(el('small','Coordinator tasks','wr-lane-label'));
     line.append(taskLane,workLane);
    }
    for(const node of row) {
     const target=hasTasks?(coordinatorTask(node)?taskLane:workLane):line;
     target.append(node===parent&&phases.length?validationGroup():nodeCard(node));
    }
    drawing.append(line);
   }
   function draw() {
    // Measure at natural size; transforms preserve text wrapping and card/arrow
    // geometry at fractional scales. The clipped shell owns scaled scroll bounds.
    const pan={left:viewport.scrollLeft,top:viewport.scrollTop};
    const css=win.getComputedStyle?.(viewport),px=value=>parseFloat(value)||0;
    const paddingX=css?px(css.paddingLeft)+px(css.paddingRight):32;
    const paddingY=css?px(css.paddingTop)+px(css.paddingBottom):32;
    const available=Math.max(1,viewport.clientWidth-paddingX);
    const limit=css?parseFloat(css.maxHeight):(win.innerHeight||900)*.7;
    const height=Number.isFinite(limit)?Math.max(1,limit-(css?.boxSizing==='content-box'?0:
     paddingY+px(css?.borderTopWidth)+px(css?.borderBottomWidth))):Infinity;
    if(drawing.style){
     canvas.style.width=available+'px';canvas.style.height='';
     drawing.style.transform='none';drawing.style.width='';drawing.style.minWidth='';
    }
    const root=drawing.getBoundingClientRect();if(!root.width||!root.height)return;
    svg.setAttribute('viewBox','0 0 '+root.width+' '+root.height);svg.replaceChildren();links.length=0;
    const defs=doc.createElementNS(NS,'defs'),marker=doc.createElementNS(NS,'marker');
    for(const [k,v] of Object.entries({id:'wr-arrow',viewBox:'0 0 10 10',refX:'9',refY:'5',markerWidth:'6',markerHeight:'6',orient:'auto'}))marker.setAttribute(k,v);
    const tip=doc.createElementNS(NS,'path');tip.setAttribute('d','M 0 0 L 10 5 L 0 10 Z');marker.append(tip);defs.append(marker);svg.append(defs);
    const horizontal=horizontalGraph(win);
    for(const edge of (collapsed?layout:graph).edges) {
     const source=!horizontal&&groupCard&&edge.source===parent.id?groupCard:cards.get(edge.source);
     const a=source?.getBoundingClientRect(),b=cards.get(edge.target)?.getBoundingClientRect();if(!a||!b)continue;
     const path=doc.createElementNS(NS,'path'),title=doc.createElementNS(NS,'title');
     path.setAttribute('d',phasePath(a,b,root,horizontal,
      phases.findIndex(p=>p.id===edge.source),phases.findIndex(p=>p.id===edge.target)));
     path.setAttribute('marker-end','url(#wr-arrow)');path.dataset.kind=edge.kind;
     path.setAttribute('tabindex','0');path.setAttribute('role','button');
     const label=(edge.kind==='handoff'?'Files: '+edge.artifacts.map(f=>f.path).join(', '):'Workflow dependency')+
      ' from '+cards.get(edge.source).querySelector('strong').textContent+' to '+cards.get(edge.target).querySelector('strong').textContent;
     title.textContent=label;path.setAttribute('aria-label',label);path.append(title);
     path.addEventListener('click',()=>showEdge(edge));path.addEventListener('keydown',e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();showEdge(edge);}});
     svg.append(path);
     links.push({edge,path});
    }
    if(drawing.style){
     drawing.style.width=root.width+'px';drawing.style.minWidth='0';
     scale=graphZoom??fitScale(root.width,root.height,available,height,horizontalGraph(win));
     drawing.style.transform='scale('+scale+')';
     canvas.style.width=root.width*scale+'px';canvas.style.height=root.height*scale+'px';
    }
    viewport.scrollLeft=pan.left;viewport.scrollTop=pan.top;
    highlightConnections(cards,links,selectedNode);
   }
   observer=observeGraph(win,drawing,draw,viewport);
   draw();highlightConnections(cards,links,selectedNode);viewport.scrollTop=position.top;viewport.scrollLeft=position.left;
   if(viewportFocused) viewport.focus({preventScroll:true});
   if(focused) [...host.querySelectorAll('[data-workflow-node]')].find(n=>n.dataset.workflowNode===focused)?.focus({preventScroll:true});
   if(focusedControl)[...host.querySelectorAll('button'),...host.querySelectorAll('summary')].find(n=>n.dataset.graphControl===focusedControl)?.focus({preventScroll:true});
   if(focusedCard)cards.get(focusedCard)?.focus({preventScroll:true});
   // Install after restoring existing focus so polling preserves the user's pan.
   revealGraphFocus(viewport);
  }
  doc.addEventListener('keydown',e=>{if(e.key==='Escape'&&expanded&&!dialog?.open){expanded=false;render(currentRun,context);}});
  return {render,clear};
 }
 function routingPanel(doc,r) {
    function el(name,text,klass) {
     const node=doc.createElement(name);
     if(klass) node.className=klass;
     if(text!==undefined) node.textContent=text;
     return node;
    }
    const heading={user_challenge:'User challenge',news:'News',company_update:'Company update'}[r.intent];
    const decision={five:'Five scenarios required',no_change:'No variable change',supplement_only:'Supplement only'}[r.outcome];
    const panel=el('section',undefined,'wr-routing');
    if(r.version==='fresh_review_v1') {
     panel.setAttribute('aria-label','Fresh full review');
     panel.append(el('strong','Fresh full review'));
     panel.append(el('p',r.reconciled?'Sealed analysis and predecessor mapping reconciled':
       r.sealed?'Independent audit sealed. Historical comparison available':'Historical comparison held until the independent audit is sealed'));
     if(r.hold || r.next_step) panel.append(el('p',r.hold || r.next_step));
     return panel;
    }
    panel.setAttribute('aria-label','Targeted review decision');
    panel.append(el('strong',heading+' · '+r.issue_id+' · revision '+r.revision),el('p',r.reason));
    if(r.intake) panel.append(el('p','Intake · '+r.intake.replaceAll('_',' ')));
    if(decision) panel.append(el('strong',decision));
    if(r.explanation) panel.append(el('p',r.explanation));
    if(r.finding) panel.append(el('p',r.finding));
    if(r.sensitivity) panel.append(el('p',r.sensitivity));
    if(r.hold) panel.append(el('p','On hold · '+r.hold));
    return panel;
 }
 const api={routingPanel,selectRun,visibleGraph,levels,edgePath,horizontalGraph,fitScale,observeGraph,readArtifact,enablePan,enableSelection,highlightConnections,revealGraphFocus,reviewStatus,duration,runtimeText,blockerText,infrastructurePanel,nodeKind,coordinatorTask,coordinatorPanel,create};
 if(typeof module!=='undefined')module.exports=api;
 if(scope)scope.WorkReviewGraph=api;
})(typeof window!=='undefined'?window:null);
