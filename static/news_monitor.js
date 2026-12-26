/* Aggregate saved News observations; this view never starts a scan. */
(function(scope) {
 'use strict';
 function create(win, host, reader) {
  const doc=win.document, pageSize=30;
  const decisions=['new','reviewing','covered','immaterial','watching','no_change','awaiting_approval','updated','blocked','failed'];
  let navigation={},active=false,mode='feed',generation=0,request=null,companies=[],offset=0;
  let filters={symbol:'',status:'',development:'',q:''};
  const el=(tag,text,cls)=>{const n=doc.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
  const button=(text,fn)=>{const n=el('button',text);n.type='button';n.addEventListener('click',fn);return n;};
  const fmt=value=>value?new Date(value).toLocaleString():'Not recorded';
  const badge=state=>{const n=el('span',reader.labels[state]||state,'news-badge');n.dataset.status=state;return n;};
  function close() {
   ++generation;active=false;request?.abort();request=null;
   if(mode==='story')reader.closeMonitorStory();
  }
  function configure(options){navigation=options;}
  async function open(){close();mode='feed';active=true;return load();}
  function showStory(symbol,id) {
   close();mode='story';active=true;
   host.replaceChildren();
   // The reader renders its shell synchronously. Commit browser history now,
   // so its Back control works while the bounded detail request is pending.
   void reader.openMonitorStory(host,symbol,id,()=>navigation.back?.(),s=>navigation.openCompany?.(s));
   return true;
  }
  function select(label, entries, value) {
   const wrapper=el('label',label,'monitor-filter');
   const input=el('select');input.setAttribute('aria-label',label);
   for(const [key,text] of entries){const option=el('option',text);option.value=key;input.append(option);}
   input.value=value;wrapper.append(input);return {wrapper,input};
  }
  function companyPicker() {
   const wrapper=el('label','Company','monitor-filter');
   const input=el('input');input.type='search';input.maxLength=200;input.autocomplete='off';
   input.setAttribute('aria-label','Company');input.setAttribute('list','news-monitor-companies');
   input.placeholder='All companies — type to search';
   input.title='Search by ticker or company name. Clear this field to include all companies.';
   input.value=filters.symbol;
   const suggestions=el('datalist');suggestions.id='news-monitor-companies';
   for(const company of companies){
    const option=el('option');option.value=company.symbol;option.label=company.company_name;suggestions.append(option);
   }
   if(filters.symbol&&!companies.some(c=>c.symbol===filters.symbol)){
    const option=el('option');option.value=filters.symbol;option.label='Not followed';suggestions.append(option);
   }
   input.addEventListener('input',()=>input.setCustomValidity(''));
   wrapper.append(input,suggestions);
   function symbol() {
    const value=input.value.trim().toLowerCase();
    if(!value)return '';
    const ticker=companies.find(c=>c.symbol.toLowerCase()===value);
    if(ticker)return ticker.symbol;
    if(filters.symbol&&filters.symbol.toLowerCase()===value)return filters.symbol;
    const names=companies.filter(c=>c.company_name.trim().toLowerCase()===value);
    return names.length===1?names[0].symbol:null;
   }
   return {wrapper,input,symbol};
  }
  function form(screen) {
   const form=el('form',undefined,'monitor-filters');
   const company=companyPicker();
   const decision=select('Decision',[['','All decisions'],...decisions.map(s=>[s,reader.labels[s]||s])],filters.status);
   const development=select('Development',[['','All stages'],['developing','Developing'],['resolved','Resolved'],['closed','Closed']],filters.development);
   const searchLabel=el('label','Search news','monitor-filter monitor-search');
   const search=el('input');search.type='search';search.maxLength=200;search.value=filters.q;
   search.placeholder='Headline, summary, company or symbol';search.setAttribute('aria-label','Search news');searchLabel.append(search);
   const apply=el('button','Apply filters');apply.type='submit';
   form.append(company.wrapper,decision.wrapper,development.wrapper,searchLabel,apply,
    button('Clear filters',()=>{filters={symbol:'',status:'',development:'',q:''};offset=0;void load();}));
   form.addEventListener('submit',e=>{e.preventDefault();const symbol=company.symbol();
    if(symbol===null){company.input.setCustomValidity('Choose a matching company, or clear the field for all companies.');company.input.reportValidity();return;}
    filters={symbol,status:decision.input.value,
    development:development.input.value,q:search.value.trim()};offset=0;void load();});
   screen.append(form);
  }
  function shell(message) {
   host.replaceChildren();const screen=el('div',undefined,'monitor-dashboard');host.append(screen);
   const toolbar=el('div',undefined,'news-toolbar monitor-toolbar');
   toolbar.append(el('p','Latest saved findings across followed companies.','status'),button('Refresh',()=>void load()));
   screen.append(toolbar);form(screen);
   const state=el('p',message,'status');state.setAttribute('role','status');screen.append(state);
   return {screen,state};
  }
  function metrics(screen,summary) {
   screen.append(el('h3','All followed companies','monitor-section-title'));
   const cards=el('div',undefined,'monitor-kpis');
   for(const [label,value,description] of [
    ['News items',summary.stories,'Latest revision of each story'],
    ['Developing',summary.developing,'Stories still developing'],
    ['Needs attention',summary.needs_attention,'Awaiting approval, blocked or failed stories'],
    ['Model updated',summary.updated,'Stories with a recorded model update'],
    ['Scan coverage',summary.successfully_scanned+' / '+summary.followed_companies,'Companies with a successful scan on record']
   ]) {
    const card=el('div',undefined,'monitor-kpi');card.append(el('span',label),el('strong',String(value)),el('small',description));cards.append(card);
   }
   screen.append(cards);
   if(summary.scan_issues)screen.append(el('p',summary.scan_issues+' companies have a failed or partial latest scan attempt. See Scan coverage.','status error'));
   if(summary.never_successfully_scanned)screen.append(el('p',summary.never_successfully_scanned+' companies have no successful scan on record.','status'));
  }
  function feed(screen,data) {
   screen.append(el('h3','Latest updates','monitor-section-title'));
   const rows=el('div',undefined,'news-table-wrap monitor-feed');
   rows.setAttribute('tabindex','0');rows.setAttribute('role','region');rows.setAttribute('aria-label','Latest news updates');
   const table=el('table',undefined,'news-table monitor-news-table'),head=el('thead'),header=el('tr'),body=el('tbody');
   table.append(el('caption','Latest news across followed companies'));
   for(const label of ['Company','News','Decision','Development','Last update','Source','Details']){
    const th=el('th',label);th.setAttribute('scope','col');if(label==='Details')th.className='news-actions';header.append(th);
   }
   head.append(header);table.append(head,body);
   if(!data.stories.length)rows.append(el('p',data.summary.stories?'No news matches these filters.':'No news findings recorded yet. Scan coverage below shows which companies have a successful scan on record.','status'));
   for(const story of data.stories) {
    const row=el('tr'),company=el('td',undefined,'news-company'),headline=el('td'),decision=el('td'),development=el('td'),sourceCell=el('td',undefined,'news-source');
    const symbol=button(story.symbol,()=>navigation.openCompany?.(story.symbol));symbol.className='news-title-link';
    company.append(symbol,el('small',story.company_name));
    const title=button(story.title,()=>navigation.openStory?.(story.symbol,story.id));title.className='news-title-link';
    const text=reader.readerText(story);
    headline.append(title,el('p',text.news,'news-row-summary'),el('p','Decision: '+text.decision,'news-row-decision'));
    decision.append(badge(story.status));development.append(badge(story.development));
    if(reader.interruptionText(story.review_execution))
      headline.append(el('p',reader.interruptionText(story.review_execution),'news-row-decision'));
    const source=story.primary_source,href=source&&reader.sourceURL(source.url);
    if(href){const link=el('a',source.label);link.href=href;link.target='_blank';link.rel='noopener noreferrer';
     sourceCell.append(link,el('small',source.evidence));}
    else sourceCell.append(el('span','Not recorded','status'));
    const action=el('td',undefined,'news-actions');
    const show=button('',()=>navigation.openStory?.(story.symbol,story.id));show.className='news-details-button';
    show.setAttribute('aria-label','View details: '+story.title);show.title='View details';action.append(show);
    row.append(company,headline,decision,development,el('td',fmt(story.updated_at),'news-date'),sourceCell,action);body.append(row);
   }
   if(data.stories.length)rows.append(table);
   screen.append(rows);
   const paging=el('div',undefined,'news-toolbar');
   const previous=button('Previous page',()=>{offset=Math.max(0,offset-pageSize);void load();});previous.disabled=offset===0;
   const next=button('Next page',()=>{offset+=pageSize;void load();});next.disabled=!data.has_more;
   paging.append(previous,el('span',(data.stories.length?offset+1:0)+'–'+(offset+data.stories.length)+' of '+data.total+' matching stories'),next);
   screen.append(paging);
  }
  function coverage(screen,rows) {
   const section=el('details',undefined,'monitor-coverage');section.append(el('summary','Scan coverage · '+rows.length+' companies'));
   section.append(el('p','Last successful scans are retained when a later attempt fails. No successful scan means coverage is unconfirmed.','status'));
   const wrapper=el('div',undefined,'table-wrap'),table=el('table'),head=el('thead'),header=el('tr');
   for(const label of ['Company','Last successful scan','Latest attempt','Result']){const th=el('th',label);th.setAttribute('scope','col');header.append(th);}
   head.append(header);table.append(head);const body=el('tbody');
   for(const company of rows) {
    const row=el('tr'),name=el('td');name.append(button(company.symbol,()=>navigation.openCompany?.(company.symbol)),el('small',company.company_name));
    const outcome=el('td');
    outcome.append(badge(company.news_supported===false?'Unsupported symbol':company.last_attempt?(company.last_attempt.status==='ok'?'Successful':company.last_attempt.status):'Not checked'));
    if(company.news_supported===false)outcome.append(el('small','News reporting currently does not support this symbol format.'));
    if(company.last_attempt?.note)outcome.append(el('small',company.last_attempt.note));
    row.append(name,el('td',fmt(company.last_success?.checked_at)),el('td',fmt(company.last_attempt?.checked_at)),outcome);body.append(row);
   }
   table.append(body);wrapper.append(table);section.append(wrapper);screen.append(section);
  }
  async function load(adjusted=false) {
   if(!active||mode!=='feed')return;
   request?.abort();const controller=new AbortController();request=controller;const current=++generation;
   const timeout=win.setTimeout(()=>controller.abort(),15000);
   shell('Loading News Monitor…');
   const query=new URLSearchParams({offset:String(offset),limit:String(pageSize)});
   for(const [key,value] of Object.entries(filters))if(value)query.set(key,value);
   try {
    const response=await win.fetch('/api/company-news?'+query,{cache:'no-store',signal:controller.signal});
    const data=await response.json();
    if(!active||current!==generation||mode!=='feed')return;
    if(!response.ok)throw new Error(data.error||'News Monitor is unavailable');
    companies=data.companies;
    if(!adjusted&&offset>0&&offset>=data.total){offset=Math.max(0,Math.floor((data.total-1)/pageSize)*pageSize);return load(true);}
    const {screen}=shell('Loaded '+fmt(new Date().toISOString())+'.');
    metrics(screen,data.summary);feed(screen,data);coverage(screen,data.companies);
   } catch(e) {
    if(active&&current===generation&&mode==='feed')shell('Could not load News Monitor: '+e.message);
   } finally {win.clearTimeout(timeout);if(request===controller)request=null;}
  }
  return {open,close,showStory,configure};
 }
 if(typeof module!=='undefined')module.exports={create};
 if(scope?.document)scope.NewsMonitor={...create(scope,scope.document.getElementById('news-monitor-content'),
  typeof CompanyNews!=='undefined'?CompanyNews:scope.CompanyNews),create};
})(typeof window!=='undefined'?window:null);

