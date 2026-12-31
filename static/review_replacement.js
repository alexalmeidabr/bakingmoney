/* User-initiated journal replacement. Never dispatches an analytical worker. */
(function(scope) {
 'use strict';
 const key = id => 'bakingmoney.reviewReplacement.'+id;
 const supervisorVersion='work_supervisor_v1';
 function promptFor(run) {
  const boundary=run.supervisor_version===supervisorVersion
   ? 'Follow work-supervisor.md for this read-only work_supervisor_v1 journal. Verify the supervision queue and use prepare_assignment and checkpoint_assignment with current revisions. Do not save or switch modes.'
   : 'Stop before saving for approval of the exact proposal.';
  return `Continue the newly prepared BakingMoney ${run.review_kind} review ${run.id} for ${run.symbol}, pinned to saved Base ID ${run.base_version_id}. Do not create another journal.
The previous review ${run.replaces_run_id} was explicitly abandoned with worker termination unverified. Keep its original archive and history. No old stage, attempt, approval or analytical acceptance transfers automatically.
First verify the current adopted source bytes, complete input pins, baseline, recovery capabilities and fresh executor access. Confirm the scope with Alex before dispatching if it has not been supplied. Preserve any separate challenge intake; do not silently incorporate or cancel it.
Use the full current methodology, independent evidence/variable gates, five independent scenario authors when required, economic challenge and final validated read-only dry run. New authors require waiting-host identity, reserve, complete immutable contract and committed activation before a single assignment. Preserve originals and independent readback. Do not use the app AI rerun action.
Include work_review_run_id: "${run.id}" in every Work-agent submission. ${boundary} Opening this journal has dispatched no host and authorized no valuation, trade or settings change.`;
 }
 function pending(win, id) {
  const raw=win.sessionStorage.getItem(key(id));
  return raw ? JSON.parse(raw) : null;
 }
 function pendingRequests(win, symbol) {
  const result=[],storage=win.sessionStorage,prefix='bakingmoney.reviewReplacement.';
  for(let i=0;i<storage.length;i++) {
   const name=storage.key(i);
   if(name?.startsWith(prefix)) {
    const event=JSON.parse(storage.getItem(name));
    if(event?.replacement?.symbol===symbol)result.push({run_id:name.slice(prefix.length),event});
   }
  }
  return result;
 }
 function matchesSupervised(run,old,spec) {
  const pins=run.input_hashes||{};
  const intent=spec.full_intent;
  if(intent ? !run.full_intent || !['intent','reason','authorization_id'].every(k=>run.full_intent[k]===intent[k])
            : Boolean(run.full_intent))return false;
  return run.supervisor_version===supervisorVersion && run.save_required===false &&
   run.parent_run_id===old.id && run.base_version_id===spec.base_version_id && run.review_kind===spec.review_kind &&
   Object.keys(pins).length===Object.keys(spec.input_hashes).length &&
   Object.entries(spec.input_hashes).every(([name,hash])=>pins[name]===hash);
 }
 async function reconcile(win, old, event) {
  const reply=await win.fetch('/api/review-runs/'+encodeURIComponent(old.id),{signal:AbortSignal.timeout(15000)});
  const data=await reply.json();
  if(!reply.ok)throw Error(data.error||'Unable to check replacement');
  const a=data.run?.abandonment;
  if(a?.event_id!==event.event_id || a.replacement_run_id!==event.replacement.run_id)
   throw Error('Replacement is not confirmed. No new request was sent. Check again before taking another action.');
  const next=await win.fetch('/api/review-runs/'+encodeURIComponent(a.replacement_run_id),{signal:AbortSignal.timeout(15000)});
  const result=await next.json();
  const run=result.run,spec=event.replacement;
  if(!next.ok || run?.symbol!==old.symbol || run.replaces_run_id!==old.id || run.id!==spec.run_id ||
     (spec.supervised===true ? !matchesSupervised(run,old,spec) : Boolean(run.supervisor_version)))
   throw Error('Replacement record could not be verified. No new request was sent.');
  win.sessionStorage.removeItem(key(old.id));
  return result.run;
 }
 async function submitOnce(win, old, event) {
  if(pending(win,old.id))throw Error('An earlier request needs reconciliation; it will not be resent.');
  // Persist the exact identity/body before sending; an uncertain reply is GET-only.
  win.sessionStorage.setItem(key(old.id),JSON.stringify(event));
  const reply=await win.fetch('/api/review-runs/'+encodeURIComponent(old.id)+'/replace',{
   method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(event),signal:AbortSignal.timeout(15000)});
  const result=await reply.json();
  if(!reply.ok) {
   if([400,404,409].includes(reply.status))win.sessionStorage.removeItem(key(old.id));
   throw Error(result.error||'Replacement response unavailable; check status before proceeding.');
  }
  return reconcile(win,old,event);
 }
 function open(win, run, onPrepared, isCurrent=()=>true) {
  const doc=win.document,box=doc.createElement('dialog');box.className='wr-dialog wr-replacement';
  const add=(tag,text)=>{const n=doc.createElement(tag);if(text!==undefined)n.textContent=text;box.append(n);return n;};
  const title=add('h3','Abandon review and start a new one');title.id='replacement-title';box.setAttribute('aria-labelledby',title.id);
  add('p','The old review and all research stay in history. This does not stop or confirm termination of external workers. Late Work publications to the abandoned review will be rejected.');
  add('p','The replacement starts as an empty read-only journal. Continue it in Work after checking the review scope and current sources. Separate challenge intake stays intact.');
  const label=add('label','Reason for abandoning this review');const reason=add('textarea');reason.rows=3;reason.id='replacement-reason';label.htmlFor=reason.id;reason.maxLength=2000;
  const typeLabel=add('label','New review type');const type=add('select');type.id='replacement-kind';typeLabel.htmlFor=type.id;
  const full=doc.createElement('option');full.value='full';full.textContent='Full review';
  const challenge=doc.createElement('option');challenge.value='challenge';challenge.textContent='Challenge review';
  type.append(full,challenge);type.value=run.review_kind||'full';
  const supervised=add('input');supervised.type='checkbox';supervised.id='replacement-supervised';supervised.disabled=true;
  const phaseLabel=add('label','Phase 1 supervision unavailable');phaseLabel.htmlFor=supervised.id;
  const fullConsent=add('input');fullConsent.type='checkbox';fullConsent.id='replacement-full-intent';fullConsent.hidden=true;
  const consentLabel=add('label','I authorize a separate supervised full review for the reason above.');consentLabel.htmlFor=fullConsent.id;consentLabel.hidden=true;
  const acknowledge=add('input');acknowledge.type='checkbox';acknowledge.id='replacement-ack';
  const ackLabel=add('label','I understand this abandons the journal without confirming that external workers stopped.');ackLabel.htmlFor=acknowledge.id;
  const status=add('p','Checking current saved version and methodology…');status.setAttribute('role','status');
  const confirm=add('button','Abandon and prepare new review');confirm.type='button';confirm.disabled=true;
  const check=add('button','Check replacement status');check.type='button';check.hidden=true;
  const close=add('button','Close');close.type='button';close.addEventListener('click',()=>box.close());
  box.addEventListener('close',()=>box.remove(),{once:true});doc.body.append(box);box.showModal();
  let baseline=null,caps=null,busy=false,needsFullIntent=false;
  const current=()=>box.open && isCurrent();
  function enable(){
   supervised.disabled=busy||caps?.work_supervisor?.version!==supervisorVersion||caps.work_supervisor.read_only_replacement!==true;
   confirm.disabled=busy||!baseline||!caps||!reason.value?.trim()||!acknowledge.checked||(supervised.checked&&supervised.disabled)||
    (challenge.disabled && type.value!=='full')||(needsFullIntent&&(!supervised.checked||!fullConsent.checked));
  }
  type.addEventListener('change',enable);fullConsent.addEventListener('change',enable);
  supervised.addEventListener('change',enable);
  reason.addEventListener('input',enable);acknowledge.addEventListener('change',enable);
  function success(next) {
   if(!current())return;
   status.textContent='Old review abandoned. New journal '+next.id+' is ready; no analytical worker has been launched.';
   confirm.hidden=true;check.hidden=true;reason.disabled=true;type.disabled=true;acknowledge.disabled=true;
   const text=add('textarea');text.readOnly=true;text.rows=12;text.value=promptFor(next);text.setAttribute('aria-label','Prompt to continue the prepared review in Work');
   const copy=add('button','Copy Work continuation prompt');copy.type='button';copy.addEventListener('click',async()=>{
    try {await win.navigator.clipboard.writeText(text.value);status.textContent='Copied. Continue this exact journal in Work.';}
    catch(_){status.textContent='Select and copy the continuation prompt below.';}
   });
   const view=add('button','View new review');view.type='button';view.addEventListener('click',()=>{box.close();onPrepared(next);});
  }
  check.addEventListener('click',async()=>{
   check.disabled=true;
   try {const event=pending(win,run.id);if(!event)throw Error('No pending replacement request is recorded.');success(await reconcile(win,run,event));}
   catch(e){if(current())status.textContent=e.message;}
   finally{check.disabled=false;}
  });
  confirm.addEventListener('click',async()=>{
   if(!current()||confirm.disabled)return;
   busy=true;enable();
   const event={event_id:win.crypto.randomUUID(),expected_revision:run.revision,reason:reason.value.trim(),acknowledge_unverified_workers:true,
    replacement:{run_id:win.crypto.randomUUID(),symbol:run.symbol,base_version_id:baseline,input_hashes:caps.methodology_hashes,review_kind:type.value,save_required:false}};
   if(supervised.checked)event.replacement.supervised=true;
   if(needsFullIntent)event.replacement.full_intent={intent:'full',authorization_id:event.event_id,reason:event.reason};
   try {success(await submitOnce(win,run,event));}
   catch(e) {if(current()){status.textContent=e.message;check.hidden=!pending(win,run.id);}}
   finally {busy=confirm.hidden||Boolean(pending(win,run.id));enable();}
  });
  (async()=>{
   try {
    const prior=pending(win,run.id);
    if(prior){
     busy=true;check.hidden=false;reason.disabled=true;type.disabled=true;acknowledge.disabled=true;
     supervised.checked=prior.replacement.supervised===true;
     phaseLabel.textContent=supervised.checked?'Phase 1 supervision requested':'Phase 1 supervision was not requested';
     status.textContent='An earlier replacement request is uncertain. Check its status. It will not be resent.';
     return;
    }
    const responses=await Promise.all([win.fetch('/api/analysis/'+encodeURIComponent(run.symbol)),win.fetch('/api/work-review/capabilities')]);
    const [analysis,capabilities]=await Promise.all(responses.map(r=>r.json()));
    if(!current())return;
    if(responses.some(r=>!r.ok)||capabilities.review_replacement_version!=='review_replacement_v1')throw Error('Matching replacement capability is unavailable. No review was changed.');
    const versions=analysis.analysis?.versions||[];
    baseline=versions.reduce((a,b)=>a.version_number>b.version_number?a:b,{}).id;caps=capabilities;
    if(!baseline)throw Error('Latest saved version unavailable. No review was changed.');
    if(caps.targeted_review?.version==='targeted_review_v1'){
     challenge.disabled=true;
     challenge.textContent='New challenges require separate targeted intake in Work';
     needsFullIntent=Boolean(run.full_intent)||run.review_kind==='challenge';
     fullConsent.hidden=consentLabel.hidden=!needsFullIntent;
    }
    status.textContent='New review will use the latest saved Base ID '+baseline+'. The old review pins remain in its history.';enable();
    if(!supervised.disabled)phaseLabel.textContent='Use Phase 1 supervision for the new read-only review.';
   }catch(e){if(current())status.textContent=e.message;}
  })();
  return box;
 }
 const api={open,submitOnce,reconcile,promptFor,pendingRequests};
 if(typeof module!=='undefined'&&module.exports)module.exports=api;
 if(scope)scope.ReviewReplacement=api;
})(typeof window!=='undefined'?window:null);
