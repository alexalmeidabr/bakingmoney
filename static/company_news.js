/* Display recorded activity only. This module never starts a scan or mutates a review. */
const CompanyNews = (() => {
  const reviewUI = typeof module !== 'undefined' && module.exports ? require('./work_review_graph') : window.WorkReviewGraph;
  const labels = {
    new: 'New', reviewing: 'Reviewing', covered: 'Already covered', immaterial: 'Immaterial',
    watching: 'Watching', no_change: 'No model change', awaiting_approval: 'Awaiting approval',
    updated: 'Model updated', blocked: 'Blocked', failed: 'Failed',
    developing: 'Developing', resolved: 'Resolved', closed: 'Closed',
    running: 'Running', completed: 'Completed', stopped: 'Stopped'
  };
  function graphLevels(agents) {
    const byId = new Map(agents.map(node => [node.id, node]));
    const ranks = new Map();
    function rank(node, path = new Set()) {
      if (ranks.has(node.id)) return ranks.get(node.id);
      if (path.has(node.id)) throw new Error('Invalid workflow cycle');
      const next = new Set([...path,node.id]);
      const parents = (node.inputs || []).map(x => byId.get(x.agent_id));
      if (parents.some(parent => !parent)) throw new Error('Missing workflow dependency');
      const depth = parents.length ? 1 + Math.max(...parents.map(parent => rank(parent,next))) : 0;
      ranks.set(node.id,depth);
      return depth;
    }
    const levels = [];
    for (const agent of agents) (levels[rank(agent)] ??= []).push(agent);
    return levels;
  }
  function actorKind(actor) {
    // Future records declare kind. Legacy role declarations remain readable;
    // free-form task wording alone never identifies an overall coordinator.
    if(['agent','coordinator','system'].includes(actor.kind))return actor.kind;
    if(/^(coordinator|coordination|coordinator task)$/i.test(actor.stage)||/^Coordinator\s*(?:[—–:-]|$)/i.test(actor.label))return 'coordinator';
    return 'agent';
  }
  function analyticalLead(actor) {return /^(lead|lead_review|lead review)$/i.test(actor.stage);}

  function sourceURL(raw) {
    if (typeof raw !== 'string') return null;
    try {
      const url = new URL(raw);
      return ['http:','https:'].includes(url.protocol) && !url.username && !url.password ? url.href : null;
    } catch {
      return null;
    }
  }

  function readerText(story) {
    return {
      news: story.news_summary || story.title || 'News summary not recorded.',
      decision: story.decision_summary || 'A short decision explanation has not been recorded. See the execution log.'
    };
  }
  function failureText(execution) {
    if(execution?.presentation_label) {
      const blockers=(execution.unresolved_blockers||[]).map(b=>reviewUI.blockerText(b));
      return 'Work review: '+reviewUI.reviewStatus(execution)+'.'+(blockers.length?' Unresolved blockers: '+blockers.join(' '):'');
    }
    const messages = new Map([
      ['infrastructure_interruption','The review was interrupted by an execution-environment problem.'],
      ['missing_artifacts','Required review files are missing or unavailable.'],
      ['analytical_validation','The review has unresolved analytical findings.'],
      ['stall','The review has stopped making progress.']
    ]);
    const failures = execution?.failures || [];
    if (!failures.length) return '';
    const descriptions = new Set(failures.map(failure => messages.get(failure.kind) ||
      'The review has a recorded issue that needs attention.'));
    return [...descriptions].join(' ') + ' See the execution log.';
  }
  if (typeof document === 'undefined') return { graphLevels, sourceURL, labels, readerText, failureText, actorKind };
  const tab = document.getElementById('analysis-detail-news-tab');
  const companyPanel = document.getElementById('analysis-news-panel');
  let panel = companyPanel, monitorBack = null, monitorCompany = null;
  let active = false, symbol = null, view, dialog = null, layoutCleanup = null;
  let generation = 0, page = 0, filter = '';
  let graphSequence = 0;

  function el(tag, value, className) {
    const node = document.createElement(tag);
    if (value !== undefined) node.textContent = value;
    if (className) node.className = className;
    return node;
  }
  function button(label, fn) {
    const node = el('button',label);
    node.type = 'button';
    node.addEventListener('click',fn);
    return node;
  }
  function badge(status) {
    const node = el('span',labels[status] || status,'news-badge');
    node.dataset.status = status;
    return node;
  }
  function fmt(date) {
    return date ? new Date(date).toLocaleString() : 'Not recorded';
  }
  function base() {
    return '/api/company-news/' + encodeURIComponent(symbol);
  }
  async function get(url) {
    const response = await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(15000)});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'News data is unavailable.');
    return data;
  }
  function clearLayout() {
    if (layoutCleanup) layoutCleanup();
    layoutCleanup = null;
  }
  function setView(title) {
    clearLayout();
    panel.replaceChildren();
    view = el('div', undefined, 'news-view');
    view.append(el('h3',title));
    panel.append(view);
    return view;
  }
  function syncTabs() {
    if (!tab || !companyPanel) return;
    const selected = active && panel === companyPanel;
    tab.classList.toggle('active',selected);
    tab.setAttribute('aria-selected',String(selected));
    companyPanel.classList.toggle('hidden',!selected);
  }
  function close() {
    if (active) {
      generation++;
      clearLayout();
      if (dialog?.open) dialog.close();
    }
    active = false;
  }
  function setCompany(next) {
    if (next === symbol && panel === companyPanel) return;
    close();
    panel=companyPanel;monitorBack=null;monitorCompany=null;
    symbol = next;
    page = 0;
    filter = '';
    if (tab) tab.disabled = !symbol;
  }
  function open() {
    if (!symbol || active || !panel) return;
    active = true;
    syncTabs();
    list();
  }
  function closeMonitorStory() {
    if (panel === companyPanel) return;
    close();panel=companyPanel;symbol=null;monitorBack=null;monitorCompany=null;
    if (tab) tab.disabled = true;
    syncTabs();
  }
  async function openMonitorStory(host, nextSymbol, id, onBack, onCompany) {
    close();panel=host;symbol=nextSymbol;monitorBack=onBack;monitorCompany=onCompany;
    active=true;syncTabs();
    await details(id);
  }

  async function list(focus = false) {
    const request = ++generation;
    const screen = setView(symbol + ' News');
    const actions = el('div',undefined,'news-toolbar');
    const selector = el('select');
    selector.setAttribute('aria-label','Filter by decision');
    for (const [value,name] of [['','All decisions'],...Object.entries(labels).slice(0,10)]) {
      const option = el('option',name);
      option.value = value;
      selector.append(option);
    }
    selector.value = filter;
    selector.addEventListener('change',() => { filter=selector.value; page=0; list(true); });
    actions.append(selector,button('Refresh',() => list(true)));
    screen.append(actions);
    if (focus) selector.focus();
    const status = el('p','Loading news…','status');
    status.setAttribute('role','status');
    screen.append(status);
    try {
      const query = new URLSearchParams({offset:String(page*30)});
      if (filter) query.set('status',filter);
      const data = await get(base()+'?'+query);
      if (request !== generation || !active) return;
      status.textContent = 'Last successful scan: ' + fmt(data.last_success?.checked_at);
      if (data.last_attempt && data.last_attempt.status !== 'ok') {
        const {status:outcome,checked_at:when,note} = data.last_attempt;
        screen.append(el('p','Latest scan ' + (outcome === 'partial' ? 'was incomplete' : 'failed') +
          ': ' + fmt(when) + (note ? ' · ' + note : ''),'status error'));
      }
      if (!data.stories.length) screen.append(el('p',filter ? 'No stories match this decision.' :
        data.last_success ? 'No stories recorded.' : 'No stories recorded. Coverage has not been confirmed.','status'));
      const results = el('div',undefined,'news-table-wrap');
      results.setAttribute('tabindex','0');
      results.setAttribute('role','region');
      results.setAttribute('aria-label',symbol+' news list');
      const table = el('table',undefined,'news-table');
      const caption = el('caption',symbol+' news');
      const head = el('thead'), headings = el('tr'), body = el('tbody');
      for (const label of ['News','Decision','Development','Latest material update','Details']) {
        const th = el('th',label); th.setAttribute('scope','col');
        if (label==='Details') th.className='news-actions';
        headings.append(th);
      }
      head.append(headings); table.append(caption,head,body);
      for (const story of data.stories) {
        const row = el('tr'), headline = el('td'), decision = el('td'), development = el('td');
        const link = button(story.title,() => details(story.id)); link.className='news-title-link';
        const text = readerText(story);
        headline.append(link,el('p',text.news,'news-row-summary'),el('p','Decision: '+text.decision,'news-row-decision'));
        if (failureText(story.review_execution)) headline.append(el('p',failureText(story.review_execution),'news-row-decision'));
        decision.append(badge(story.status)); development.append(badge(story.development));
        const action = el('td',undefined,'news-actions');
        const show = button('',() => details(story.id)); show.className='news-details-button';
        show.setAttribute('aria-label','View details: '+story.title); show.title='View details';
        action.append(show);
        row.append(headline,decision,development,el('td',fmt(story.material_at),'news-date'),action);
        body.append(row);
      }
      results.append(table);
      if (data.stories.length) screen.append(results);
      if (page) actions.append(button('Previous page',() => { page--; list(true); }));
      if (data.has_more) actions.append(button('Next page',() => { page++; list(true); }));
    } catch (e) {
      if (request === generation && active) status.textContent = 'Could not load News: '+e.message;
    }
  }

  async function details(id, revision = null, historyOffset = 0) {
    const request = ++generation;
    const screen = setView(symbol + ' News');
    const back = button(monitorBack ? '← News Monitor' : '← All news',monitorBack || (() => list(true)));
    screen.append(back);
    if (monitorCompany) screen.append(button('Open company analysis',() => monitorCompany(symbol)));
    back.focus();
    const status = el('p','Loading story…','status');
    status.setAttribute('role','status');
    screen.append(status);
    const storyURL = base()+'/stories/'+encodeURIComponent(id);
    try {
      const query = new URLSearchParams({offset:String(historyOffset)});
      if (revision) query.set('revision',revision);
      const data = await get(storyURL+'?'+query);
      if (request !== generation || !active) return;
      const story = data.story;
      const text = readerText(story);
      status.remove();
      screen.append(el('h4',story.title),badge(story.status),badge(story.development),
        el('p',text.news,'news-story-summary'),
        el('p','Decision: '+text.decision,'news-story-decision'),
        el('small','First seen: '+fmt(story.first_seen_at)+' · Latest material update: '+fmt(story.material_at)+' · Record '+story.revision));
      if (failureText(story.review_execution)) screen.append(el('p',failureText(story.review_execution)));
      if (story.review_execution?.routing) screen.append(reviewUI.routingPanel(document,story.review_execution.routing));
      if (story.review_execution?.presentation_label) {
        screen.append(el('p',reviewUI.runtimeText(story.review_execution)));
        if(story.review_execution.execution_time_note)screen.append(el('p',story.review_execution.execution_time_note));
      }
      const log = el('details',undefined,'news-execution-log');
      log.append(el('summary','Execution log'));
      if (story.execution_log) log.append(el('pre',story.execution_log));
      if (story.summary) log.append(el('p','Recorded progress: '+story.summary));
      if (story.reason) log.append(el('p','Recorded decision details: '+story.reason));
      if (story.next_check) log.append(el('p','Recorded next check: '+story.next_check));
      for(const f of story.review_execution?.failures||[])
        log.append(el('p',f.kind.replaceAll('_',' ')+': '+f.invocation+' - '+f.reason+
          ' · Last confirmed progress '+fmt(new Date(f.last_progress_at*1000).toISOString())+
          ' · Elapsed at interruption '+reviewUI.duration(f.elapsed_seconds)));
      const lineage = [
        story.base_version_id && 'Compared against analysis ID '+story.base_version_id,
        story.saved_version_id && 'Saved analysis ID '+story.saved_version_id,
        story.review_run_id && 'Evaluation run '+story.review_run_id
      ].filter(Boolean);
      if (lineage.length) {
        const binding = el('p',lineage.join(' · '),'status');
        if (story.review_run_id) {
          const link = el('a','Journal record');
          link.href='/api/review-runs/'+encodeURIComponent(story.review_run_id);
          link.target='_blank';
          link.rel='noopener noreferrer';
          binding.append(' · ',link);
          const recovery=el('a','Durable recovery inventory');
          recovery.href=link.href+'/recovery';recovery.target='_blank';recovery.rel='noopener noreferrer';
          binding.append(' · ',recovery);
        }
        log.append(binding);
      }
      if (log.children.length === 1) log.append(el('p','No execution details recorded.'));
      const refs = el('ul');
      for (const source of story.sources) {
        const href = sourceURL(source.url);
        if (!href) continue;
        const row = el('li');
        const link = el('a',source.label);
        link.href = href;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        row.append(link,el('span',' · '+source.evidence+(source.published_at ? ' · '+fmt(source.published_at) : '')));
        refs.append(row);
      }
      screen.append(el('h4','Sources'),refs.childElementCount ? refs : el('p','No sources recorded.'));
      log.append(el('h4','Agent flow'));
      // Attach before drawing; ResizeObserver redraws when the log is opened.
      screen.append(log);
      if (story.agents.length) renderGraph(log,story.agents,storyURL,story.revision,
        revision ? undefined : story.review_execution?.coordinator,Boolean(revision));
      else log.append(el('p','No agent steps recorded.'));
      const history = el('details');
      history.append(el('summary','Story revision history'));
      if (revision) history.append(button('Show latest',() => details(id)));
      for (const entry of data.history) {
        history.append(button('Revision '+entry.revision+' · '+(labels[entry.status] || entry.status)+' · '+
          fmt(entry.updated_at),() => details(id,entry.revision,historyOffset)));
      }
      if (historyOffset) history.append(button('Newer records',() => details(id,story.revision,historyOffset-50)));
      if (data.history_has_more) history.append(button('Older records',() => details(id,story.revision,historyOffset+50)));
      history.open = Boolean(revision || historyOffset);
      log.append(history);
      log.open = Boolean(revision || historyOffset);
    } catch(e) {
      if (request === generation && active) {
        if (!status.isConnected) screen.append(status);
        status.textContent = 'Could not load story: '+e.message;
      }
    }
  }

  const svgNS = 'http://www.w3.org/2000/svg';
  function renderGraph(screen, agents, storyURL, revision, coordinator, historical) {
    const markerId = 'news-arrow-' + (++graphSequence);
    graphLevels(agents); // Validate original dependencies before projecting visibility.
    let showSystem=true,tasksExpanded=true;
    const recorded={nodes:agents.map(actor=>({...actor,kind:actorKind(actor),origin:analyticalLead(actor)?'stage':'activity'})),
      edges:agents.flatMap(actor=>actor.inputs.map(ref=>({source:ref.agent_id,target:actor.id,
        kind:ref.artifact_names.length?'handoff':'dependency',artifacts:[]})))};
    const section = el('div',undefined,'news-flow');
    const toolbar = el('div',undefined,'news-toolbar');
    const expand = button('Expand graph',() => {
      const expanded = section.classList.toggle('wr-expanded');
      expand.textContent = expanded ? 'Exit expanded view' : 'Expand graph';
      expand.setAttribute('aria-pressed',String(expanded));
      draw();
    });
    expand.setAttribute('aria-pressed','false');
    const visibility=button('Hide coordinator & system steps',()=>{
      showSystem=!showSystem;visibility.textContent=showSystem?'Hide coordinator & system steps':'Show coordinator & system steps';
      visibility.setAttribute('aria-pressed',String(showSystem));coordinatorSection.hidden=!showSystem;renderNodes();draw();
    });visibility.setAttribute('aria-pressed','true');
    toolbar.append(el('span',agents.filter(n=>n.state==='running').length+' running · '+
      agents.filter(n=>n.state==='completed').length+' completed · '+agents.length+' recorded steps','wr-summary'),visibility,expand);
    section.append(toolbar,el('p','Solid arrows: recorded file handoffs. Dashed arrows: workflow dependencies. Select ⓘ for step details and files.','wr-legend'));
    const coordinatorSection=reviewUI.coordinatorPanel(document,coordinator,{historical,expanded:tasksExpanded,onDetails:summary=>{
      if(dialog?.open)dialog.close();
      const current=el('dialog',undefined,'wr-dialog');dialog=current;
      const focus=document.activeElement;current.append(el('h3','Workflow coordinator'),el('p',summary.label),el('p',summary.reason),
        el('p',summary.scope||'Overall coordinator status is unavailable in this record.'));
      if(summary.latest_activity?.message)current.append(el('p',summary.latest_activity.message));
      current.append(button('Close',()=>current.close()));
      current.addEventListener('close',()=>{current.remove();if(dialog===current)dialog=null;if(focus?.isConnected)focus.focus();});
      document.body.append(current);current.showModal();
    },onToggle:()=>{
      tasksExpanded=!tasksExpanded;graph.classList.toggle('wr-tasks-collapsed',!tasksExpanded);
      const toggle=[...coordinatorSection.querySelectorAll('button')].find(n=>n.getAttribute('aria-expanded')!==undefined&&n.getAttribute('aria-expanded')!==null);
      toggle.textContent=tasksExpanded?'Collapse coordinator tasks':'Expand coordinator tasks';toggle.setAttribute('aria-expanded',String(tasksExpanded));draw();
    }});
    if(coordinator)coordinatorSection.append(el('p','Summary from the linked Work Review. News task cards retain their own recorded revision.','wr-legend'));
    section.append(coordinatorSection);
    const viewport = el('div',undefined,'wr-viewport news-viewport');
    viewport.setAttribute('tabindex','0');
    viewport.setAttribute('role','region');
    viewport.setAttribute('aria-label','News agent flow');
    const graph = el('div',undefined,'news-graph');
    const svg = document.createElementNS(svgNS,'svg');
    svg.classList.add('news-edges');
    svg.setAttribute('aria-hidden','true');
    graph.append(svg);
    const nodes = new Map(),links=[];
    let selectedNode=null;
    reviewUI.enableSelection(viewport,()=>selectedNode,id=>{selectedNode=id;reviewUI.highlightConnections(nodes,links,selectedNode);});
    let visible;
    function renderNodes(){
    nodes.clear();graph.replaceChildren(svg);
    visible=reviewUI.visibleGraph(recorded,showSystem,true);
    if(!visible.nodes.some(n=>n.id===selectedNode))selectedNode=null;
    const hasTasks=visible.nodes.some(node=>actorKind(node)==='coordinator'&&!analyticalLead(node));
    graph.classList.toggle('wr-with-coordinator',hasTasks);
    for (const level of reviewUI.levels(visible)) {
      const row = el('div',undefined,'news-level wr-level');
      const taskLane=el('div',undefined,'wr-coordinator-lane'),workLane=el('div',undefined,'wr-analytical-lane');
      if(hasTasks){taskLane.setAttribute('role','group');taskLane.setAttribute('aria-label','Coordinator tasks');
        if(level.some(n=>actorKind(n)==='coordinator'&&!analyticalLead(n)))taskLane.append(el('small','Coordinator tasks','wr-lane-label'));
        row.append(taskLane,workLane);}
      for (const actor of level) {
        const card = el('section',undefined,'wr-node news-node');
        card.dataset.workflowCard=actor.id;card.setAttribute('tabindex','0');card.setAttribute('role','group');
        card.setAttribute('aria-label',actor.label+'. Press Enter to highlight connected arrows.');
        card.dataset.state=actor.state;
        const task=actorKind(actor)==='coordinator'&&!analyticalLead(actor);
        if(task)card.classList.add('wr-coordinator-task');
        if(analyticalLead(actor))card.classList.add('wr-analytical-review');
        card.append(el('small',task?'Coordinator task':analyticalLead(actor)?'Analytical Lead review':actor.stage,'wr-kind'));
        const info = button('ⓘ',() => showArtifacts(storyURL,revision,actor,agents));
        info.className='wr-info';
        info.setAttribute('aria-label','Details and files for '+actor.label);
        card.append(info,el('strong',actor.label),el('span',labels[actor.state] || actor.state,'wr-status'));
        const elapsed = actor.started_at && actor.ended_at ? Math.max(0,Math.floor((new Date(actor.ended_at)-new Date(actor.started_at))/1000)) : null;
        const timing = elapsed === null ? (task?'Unavailable · ':'') : reviewUI.duration(elapsed)+' · ';
        card.append(el('small',timing+actor.artifacts.length+' files','wr-task-metadata'));
        (hasTasks?(task?taskLane:workLane):row).append(card);
        nodes.set(actor.id,card);
      }
      graph.append(row);
    }
    }
    renderNodes();
    viewport.append(graph); section.append(viewport); screen.append(section);
    const stopPan = window.WorkReviewGraph.enablePan(viewport);

    function draw() {
      if (!graph.clientWidth || !graph.clientHeight) return;
      const root = graph.getBoundingClientRect();
      svg.setAttribute('viewBox','0 0 '+root.width+' '+root.height);
      const defs=document.createElementNS(svgNS,'defs');
      const marker=document.createElementNS(svgNS,'marker');
      for (const [key,val] of Object.entries({id:markerId,viewBox:'0 0 10 10',refX:'9',refY:'5',markerWidth:'6',markerHeight:'6',orient:'auto'})) marker.setAttribute(key,val);
      const tip=document.createElementNS(svgNS,'path');
      tip.setAttribute('d','M 0 0 L 10 5 L 0 10 Z');
      marker.append(tip); defs.append(marker);
      svg.replaceChildren(defs);links.length=0;
      const bounds = id => {
        return nodes.get(id).getBoundingClientRect();
      };
      const seen = new Set();
      for (const edge of visible.edges) {
        const a=bounds(edge.source), b=bounds(edge.target);
        const key=reviewUI.edgePath(a,b,root,reviewUI.horizontalGraph(window));
        if (seen.has(key)) continue;
        seen.add(key);
        const path=document.createElementNS(svgNS,'path');
        path.setAttribute('d',key);
        path.setAttribute('marker-end','url(#'+markerId+')');
        path.dataset.kind=edge.kind;
        svg.append(path);
        links.push({edge,path});
      }
      reviewUI.highlightConnections(nodes,links,selectedNode);
    }
    const observer = reviewUI.observeGraph(window,graph,draw);
    const escape = event => {
      if (event.key==='Escape' && section.classList.contains('wr-expanded') && !dialog?.open) {
        expand.click(); expand.focus();
      }
    };
    document.addEventListener('keydown',escape);
    layoutCleanup = () => { stopPan(); observer.disconnect(); document.removeEventListener('keydown',escape); };
    draw();
  }

  function renderArtifact(host, name, content) {
    // Deliberately render a safe Markdown subset. Raw HTML, scripts, and external
    // media are never executed or loaded. Original bytes are downloadable.
    host.replaceChildren();
    if (!name.toLowerCase().endsWith('.md')) {
      host.append(el('pre',content));
      return;
    }
    let code = null, list = null;
    for (const line of content.split(/\r?\n/)) {
      if (/^\s*```/.test(line)) {
        list = null;
        if (code) code = null;
        else { code = el('pre',''); host.append(code); }
        continue;
      }
      if (code) { code.append(document.createTextNode(line+'\n')); continue; }
      const heading = /^(#{1,6})\s+(.+)$/.exec(line);
      const bullet = /^\s*[-*+]\s+(.+)$/.exec(line);
      if (bullet) {
        if (!list) { list=el('ul'); host.append(list); }
        list.append(el('li',bullet[1]));
      } else {
        list=null;
        if (heading) host.append(el('h'+Math.min(6,heading[1].length+2),heading[2]));
        else if (line) host.append(el('p',line));
      }
    }
  }

  function showArtifacts(storyURL, revision, actor, agents) {
    if (dialog?.open) dialog.close();
    const returnFocus=document.activeElement;
    dialog=el('dialog',undefined,'wr-dialog news-artifact-dialog');
    const current=dialog;
    current.setAttribute('aria-labelledby','news-artifact-title');
    const title=el('h3',actor.label);
    title.id='news-artifact-title';
    const details=el('div');
    details.append(el('p',(actorKind(actor)==='coordinator'&&!analyticalLead(actor)?'Coordinator task':analyticalLead(actor)?'Analytical Lead review':actor.stage)+' · '+(labels[actor.state] || actor.state)),
      el('h4','Latest progress'),el('p',actor.summary || 'No progress message recorded.'),
      el('p','Started: '+fmt(actor.started_at)+' · Ended: '+fmt(actor.ended_at)));
    details.append(el('h4','Received from'));
    for (const ref of actor.inputs) {
      const sender=agents.find(x=>x.id===ref.agent_id);
      details.append(el('p',sender.label+(ref.artifact_names.length ? ' · '+ref.artifact_names.join(', ') : ' · Workflow dependency')));
    }
    if (!actor.inputs.length) details.append(el('p','No incoming handoffs recorded.'));
    const picker=el('select');
    picker.setAttribute('aria-label','Handoff file');
    for (const file of actor.artifacts) {
      const option=el('option',file.name);
      option.value=file.name;
      picker.append(option);
    }
    const header=el('div',undefined,'news-toolbar');
    const preview=el('div',undefined,'news-artifact-preview');
    const status=el('p','','status');
    status.setAttribute('role','status');
    let objectURL=null, currentRead=0;
    const download=el('a','Download original');
    download.hidden=true;
    async function read() {
      const index=++currentRead, name=picker.value;
      if (objectURL) URL.revokeObjectURL(objectURL);
      download.removeAttribute('href');
      download.hidden=true;
      status.textContent='Loading '+name+'…';
      preview.replaceChildren();
      try {
        const pin=actor.artifacts.find(file => file.name === name);
        const origin=pin?.origin_revision ?? revision;
        const result=await get(storyURL+'/artifacts/'+encodeURIComponent(actor.id)+'/'+encodeURIComponent(name)+'?revision='+origin);
        if (result.sha256 !== pin?.sha256 || result.bytes !== pin?.bytes) throw new Error('Artifact does not match the recorded handoff.');
        if (!current.open || currentRead!==index) return;
        renderArtifact(preview,name,result.content);
        objectURL=URL.createObjectURL(new Blob([result.content],{type:'text/plain;charset=utf-8'}));
        download.href=objectURL;
        download.download=name;
        download.hidden=false;
        status.textContent=result.bytes+' bytes · SHA-256 '+result.sha256;
      } catch(e) {
        if (current.open && currentRead===index) status.textContent='Could not load handoff: '+e.message;
      }
    }
    picker.addEventListener('change',read);
    header.append(button('Close',() => current.close()));
    if (actor.artifacts.length) header.append(picker,download);
    current.append(title,header,details);
    if (actor.artifacts.length) current.append(el('h4','Output files'),status,preview);
    else current.append(el('p','No output files recorded.'));
    current.addEventListener('close',() => {
      if (objectURL) URL.revokeObjectURL(objectURL);
      current.remove();
      if (dialog===current) dialog=null;
      if (returnFocus?.isConnected) returnFocus.focus();
    });
    document.body.append(current);
    current.showModal();
    if (actor.artifacts.length) read();
  }

  return { tab, get active(){ return active; }, syncTabs, setCompany, open, close,
           openMonitorStory, closeMonitorStory, sourceURL, labels, readerText, failureText };
})();
if (typeof module !== 'undefined') module.exports = CompanyNews;

