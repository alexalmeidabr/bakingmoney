const test = require('node:test');
const assert = require('node:assert/strict');
const {createPaperDashboard} = require('./static/paper_trading.js');

class Element {
  constructor(elements) { this.elements=elements; this.children = []; this.events = {}; this.attrs={}; this.value = ''; this.disabled = false; this.checked = false; this.hidden=false; this.open=false; this.active = true; this.classList = {contains: () => this.active}; }
  set id(v) {this._id=v;if(this.elements)this.elements.set(v,this);} get id(){return this._id;}
  appendChild(e) { this.children.push(e); return e; }
  replaceChildren() { this.children = []; }
  addEventListener(name, fn) { this.events[name] = fn; }
  setAttribute(k,v) {this.attrs[k]=v;}
  showModal(){this.open=true;} close(){this.open=false;}
}
const response = data => ({ok: true, json: async () => data});
const previewProof = (time='2026-12-16T12:00:00Z') => ({version:'validated_preview_v1',validated_at:time,expires_at:new Date(Date.parse(time)+300000).toISOString()});
const status = (patch = {}) => ({server_time:'2026-12-16T12:00:00Z',current_plan:{id:'a'.repeat(32),state:'preview',revision:1,preview_status:'complete',validation:previewProof(),plan:{rows:[]}},
  broker_connection:{state:'connected',age_seconds:0,preview_id:'p1',server_time:'2026-12-16T12:00:00Z'},
  control: {state: 'paused', revision:1, account: 'DU123', settings: {schedule_mode: 'daily', interval_minutes: 30},
    operation_receipts:{preview:{id:'p1',status:'completed',cycle_id:'a'.repeat(32),finished_at:'2026-12-16T12:00:00Z'}},
    last_snapshot: {nav: 10000, observed_at: '2026-12-16T12:00:00Z'}}, permission: {allowed: true, configured: true, account: 'DU123', client_id: 21}, csrf_token: 'secret', cycles: [], orders: [], fills: [], events: [], total_orders: 0, ...patch});
function harness(fetcher, options = {}) {
  const elements = new Map(), timers = new Map(); let timerId = 0;
  const document = {hidden: false, getElementById(id) { if (!elements.has(id)) elements.set(id, new Element(elements)); return elements.get(id); }, createElement: () => new Element(elements), addEventListener() {}};
  const calls = [];
  const app = createPaperDashboard({document, now: options.now, fetch: async (...args) => { calls.push(args); return fetcher ? fetcher(...args) : response(status()); }, setTimeout(fn, ms) { timers.set(++timerId, {fn, ms}); return timerId; }, clearTimeout(id) { timers.delete(id); }, AbortController});
  return {app, document, elements, calls, timers, el: id => document.getElementById(id)};
}
const texts = e => [e.textContent || '', ...e.children.flatMap(texts)].join(' ');

test('cash cards use the shared account portfolio and keep margin capacity out of cash figures',async()=>{
  const data=status();
  data.control.last_snapshot={account:'DU123',nav:115619.48,available_funds:86742.88,cash:442.07,settled_cash:321.45,verified_proceeds:120.62};
  data.portfolio_summary={account_id:'DU123',portfolio_value_used:115619.48,actual_cash:442.07,
    cash_equivalent_value:2710.8,cash_like_available:3152.87,updated_at:'2026-12-30T18:35:00Z'};
  const h=harness(()=>response(data));await h.app.refresh();
  const text=texts(h.el('paper-summary'));
  assert.match(text,/Actual Cash.*442\.07/);
  assert.match(text,/Settled .*321\.45/);
  assert.match(text,/Verified sales .*120\.62/);
  assert.match(text,/Cash-like Holdings.*2,710\.80/);
  assert.match(text,/Cash-like Available.*3,152\.87/);
  assert.doesNotMatch(text,/86,743|Available funds/);
  data.portfolio_summary.cash_equivalent_valuation_complete=false;await h.app.refresh();
  assert.match(texts(h.el('paper-summary')),/Cash-like Available Price unavailable/);
  data.portfolio_summary.account_id='DU_OTHER';await h.app.refresh();
  assert.doesNotMatch(texts(h.el('paper-summary')),/3,152|442|2,710|321\.45/);
  assert.match(h.el('paper-observed').textContent,/balances unavailable/);
});

test('unresolved order review is explicit and unavailable to run until a new preview',async()=>{
  const ref='bm-paper-old',now=Date.parse('2026-12-28T19:00:00Z');
  const order={id:'old',cycle_id:'old-cycle',ref,symbol:'NU',side:'BUY',quantity:600,limit_price:13.24,filled:0,state:'UNCERTAIN',order_id:5021};
  const data=status({open_orders:[order],orders:[order],activity:{pending_orders:1,working:true}});
  const h=harness((url,opts)=>response(data),{now:()=>now});await h.app.refresh();
  assert.equal(h.el('paper-review-order').hidden,false);assert.equal(h.el('paper-review-order').disabled,false,texts(h.el('paper-message')));
  assert.equal(h.el('paper-run').disabled,true);
  h.el('paper-review-order').events.click();assert.equal(h.el('paper-order-dialog').open,true);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
  await h.app.mutate('review-order');
  let post=h.calls.find(([,o])=>o.method==='POST');assert.match(post[0],/review-order$/);
  assert.deepEqual(JSON.parse(post[1].body),{account:'DU123',expected_revision:1,order_ref:ref});
  data.control.order_recovery={id:'a'.repeat(32),account:'DU123',ref,revision:1,eligible:true,
    expires_at:'2026-12-28T19:02:00Z',evidence:{order,observed_at:'2026-12-28T19:00:00Z',holdings:[],blockers:[]}};
  await h.app.refresh();assert.equal(h.el('paper-resolve-order').disabled,true);
  h.el('paper-order-attest').checked=true;h.el('paper-order-ack').checked=true;
  h.el('paper-order-reason').value='Checked TWS Orders, Trades and Portfolio; no NU execution.';
  h.el('paper-order-reason').events.input();assert.equal(h.el('paper-resolve-order').disabled,false);
  await h.app.mutate('resolve-order');
  post=h.calls.filter(([,o])=>o.method==='POST').at(-1);
  assert.match(post[0],/resolve-order$/);assert.equal(JSON.parse(post[1].body).acknowledge_no_broker_receipt,true);
  data.control.revision=2;await h.app.refresh();assert.equal(h.el('paper-resolve-order').disabled,true);
  assert.equal(h.el('paper-order-attest').checked,false);
  order.state='REVIEWED_NOT_EXECUTED';order.reason='Manually reviewed; no broker receipt.';
  data.open_orders=[];data.activity={pending_orders:0,working:false};data.control.order_recovery=null;
  data.control.order_resolution_requires_preview=true;await h.app.refresh();
  assert.equal(h.el('paper-review-order').hidden,true);assert.equal(h.el('paper-run').disabled,true);
  assert.match(texts(h.el('paper-history')),/Manually reviewed/);
});

test('ineligible or expired evidence cannot be confirmed even with checked boxes',async()=>{
  const order={ref:'bm-paper-old',cycle_id:'old-cycle',state:'UNCERTAIN',symbol:'NU'};
  const data=status({orders:[order],open_orders:[order]});
  data.control.order_recovery={id:'a'.repeat(32),ref:order.ref,account:'DU123',revision:1,eligible:false,
    expires_at:'2026-12-28T19:02:00Z',evidence:{order,observed_at:'2026-12-28T19:00:00Z',holdings:[],blockers:['TWS still reports a working order']}};
  const h=harness(()=>response(data),{now:()=>Date.parse('2026-12-28T19:03:00Z')});await h.app.refresh();
  h.el('paper-review-order').events.click();h.el('paper-order-attest').checked=true;h.el('paper-order-ack').checked=true;
  h.el('paper-order-reason').value='Checked TWS manually.';h.el('paper-order-reason').events.input();
  await h.app.mutate('resolve-order');assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
  assert.match(texts(h.el('paper-order-evidence')),/still reports a working order/);
});

test('cached local status is disclosed without acting as broker confirmation or implicit consent',async()=>{
  const order={ref:'bm-paper-old',cycle_id:'old-cycle',state:'UNCERTAIN',symbol:'NU'};
  const data=status({orders:[order],open_orders:[order]});
  data.control.order_recovery={id:'a'.repeat(32),ref:order.ref,account:'DU123',revision:1,eligible:true,
    expires_at:'2026-12-28T19:02:00Z',evidence:{order,observed_at:'2026-12-28T19:00:00Z',holdings:[],blockers:[],
      cached_diagnostics:[{identity_source:'local_cache',status:'Cancelled',broker_details:{warning:'<script>old warning</script>'}}]}};
  const h=harness(()=>response(data),{now:()=>Date.parse('2026-12-28T19:00:00Z')});await h.app.refresh();
  h.el('paper-review-order').events.click();
  assert.match(texts(h.el('paper-order-evidence')),/not accept it as broker confirmation/);
  assert.match(texts(h.el('paper-order-evidence')),/Preserved local cached status/);
  assert.match(texts(h.el('paper-order-evidence')),/<script>old warning<\/script>/);
  assert.equal(h.el('paper-resolve-order').disabled,true);
  assert.equal(h.el('paper-order-attest').checked,false);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
  data.control.order_recovery.eligible=false;
  data.control.order_recovery.evidence.blockers=['Broker order history contains this order.'];
  await h.app.refresh();
  assert.match(texts(h.el('paper-order-evidence')),/Broker order history contains this order/);
  assert.doesNotMatch(texts(h.el('paper-order-evidence')),/returned no matching fresh order receipt/);
});

test('order review progress and failures remain inside the dialog despite background pause messages',async()=>{
  const order={ref:'bm-paper-old',cycle_id:'old-cycle',state:'UNCERTAIN',symbol:'NU'};
  const data=status({orders:[order],open_orders:[order]});
  data.control.cancel_requested=true;
  data.control.reason='An order is missing from broker history; reconcile before enabling.';
  data.control.operation_receipts={'review-order':{id:'check1',account:'DU123',order_ref:order.ref,status:'queued'}};
  const h=harness(()=>response(data));await h.app.refresh();h.el('paper-review-order').events.click();
  assert.match(texts(h.el('paper-order-evidence')),/Evidence check: Queued/);
  data.control.operation_receipts['review-order'].status='running';await h.app.refresh();
  assert.match(texts(h.el('paper-order-evidence')),/Checking broker evidence/);
  Object.assign(data.control.operation_receipts['review-order'],{status:'failed',message:'Dedicated broker evidence check failed'});
  data.control.revision++;await h.app.refresh();
  assert.match(texts(h.el('paper-order-evidence')),/Evidence check: Failed.*Dedicated broker evidence check failed/);
  assert.equal(h.el('paper-resolve-order').disabled,true);
  data.control.operation_receipts['review-order'].order_ref='bm-paper-other';await h.app.refresh();
  assert.doesNotMatch(texts(h.el('paper-order-evidence')),/Dedicated broker evidence check failed/);
});

const orderReviewData=()=>{
  const order={ref:'bm-paper-old',cycle_id:'old-cycle',state:'UNCERTAIN',symbol:'NU'};
  const data=status({orders:[order],open_orders:[order],broker_connection:{state:'connected',age_seconds:0,server_time:'2026-12-29T10:00:00Z'}});
  data.control.order_recovery={id:'a'.repeat(32),ref:order.ref,account:'DU123',revision:1,eligible:true,
    expires_at:'2026-12-29T10:02:00Z',evidence:{order,observed_at:'2026-12-29T10:00:00Z',holdings:[],blockers:[]}};
  data.control.operation_receipts={'review-order':{id:'check1',account:'DU123',order_ref:order.ref,revision:1,
    status:'completed',finished_at:'2026-12-29T10:00:00Z',message:'Broker evidence check completed.'}};
  return data;
};

const consentToOrderReview=h=>{
  h.el('paper-order-attest').checked=true;h.el('paper-order-ack').checked=true;
  h.el('paper-order-reason').value='Reviewed TWS Orders, Trades and Portfolio; removed untransmitted copy.';
  h.el('paper-order-reason').events.input();
};
const commitOrderReview=data=>{
  const proposal=data.control.order_recovery;
  data.control.last_order_resolution={ref:proposal.ref,review_id:proposal.id,resolved_at:'2026-12-29T10:00:20Z'};
  data.control.order_resolution_requires_preview=true;data.control.order_recovery=null;data.control.revision++;
  data.orders[0].state='REVIEWED_NOT_EXECUTED';data.open_orders=[];
  data.control.operation_receipts['resolve-order']={id:'resolve1',account:'DU123',order_ref:proposal.ref,
    review_id:proposal.id,status:'completed',message:'Manual order finding recorded; execution remains paused.'};
};

test('recorded finding closes only after saved confirmation and leaves persistent next steps without trading',async()=>{
  const data=orderReviewData();
  const h=harness((url,opts)=>opts.method==='POST'?{...response({}),status:202}:response(data),
    {now:()=>Date.parse('2026-12-29T10:00:00Z')});
  await h.app.refresh();h.el('paper-review-order').events.click();consentToOrderReview(h);
  await h.app.mutate('resolve-order');
  assert.equal(h.el('paper-order-dialog').open,true,'queue acceptance is not a recorded finding');
  assert.equal(h.el('paper-order-result').hidden,true);
  data.control.operation_receipts['resolve-order']={id:'resolve1',account:'DU123',order_ref:'bm-paper-old',
    review_id:data.control.order_recovery.id,status:'running'};
  await h.app.refresh();assert.equal(h.el('paper-order-dialog').open,true);
  commitOrderReview(data);await h.app.refresh();
  assert.equal(h.el('paper-order-dialog').open,false);
  assert.equal(h.el('paper-order-attest').checked,false);assert.equal(h.el('paper-order-ack').checked,false);
  assert.equal(h.el('paper-order-reason').value,'');
  assert.equal(h.el('paper-order-result').hidden,false);
  assert.match(h.el('paper-order-result').textContent,/recorded.*paused.*Sync broker.*Preview plan/);
  assert.equal(h.el('paper-run').disabled,true);assert.equal(h.el('paper-arm').disabled,true);
  await h.app.refresh();assert.equal(h.el('paper-order-result').hidden,false);
  assert.deepEqual(h.calls.filter(([,o])=>o.method==='POST').map(([url])=>url),['/api/paper-trading/resolve-order']);
  data.control.order_resolution_requires_preview=false;await h.app.refresh();
  assert.equal(h.el('paper-order-result').hidden,true);
});

test('lost submission reply reconciles a committed finding without resending the request',async()=>{
  const data=orderReviewData();
  const h=harness((url,opts)=>{
    if(opts.method==='POST'){commitOrderReview(data);throw new Error('Reply lost after commit');}
    return response(data);
  },{now:()=>Date.parse('2026-12-29T10:00:00Z')});
  await h.app.refresh();h.el('paper-review-order').events.click();consentToOrderReview(h);
  await h.app.mutate('resolve-order');
  assert.equal(h.el('paper-order-dialog').open,false);
  assert.equal(h.el('paper-order-result').hidden,false);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,1);
});

test('failed or unknown recording outcomes keep the dialog and never display saved success',async()=>{
  for(const kind of ['rejected','unknown','failed','interrupted']){
    const data=orderReviewData();
    const h=harness((url,opts)=>{
      if(opts.method==='POST'){
        if(kind==='rejected')return {ok:false,status:409,json:async()=>({error:'Evidence changed; check again.'})};
        if(kind==='unknown')throw new Error('Network unavailable');
        data.control.operation_receipts['resolve-order']={id:'resolve1',account:'DU123',order_ref:'bm-paper-old',
          review_id:data.control.order_recovery.id,status:kind,message:'Evidence changed; check again.'};
        return {...response({}),status:202};
      }
      return response(data);
    },{now:()=>Date.parse('2026-12-29T10:00:00Z')});
    await h.app.refresh();h.el('paper-review-order').events.click();consentToOrderReview(h);
    await h.app.mutate('resolve-order');
    assert.equal(h.el('paper-order-dialog').open,true,kind);
    assert.equal(h.el('paper-order-result').hidden,true,kind);
    assert.match(texts(h.el('paper-order-evidence')),/Manual finding: (Failed|Interrupted|Outcome unknown)/);
    assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,1);
  }
});

test('old, mismatched, conflicted or unavailable saved status cannot close a new review',async()=>{
  for(const kind of ['old','reference','review','account','selected','conflict','still-open','unavailable']){
    const data=orderReviewData();let unavailable=false;
    if(kind==='old')data.control.last_order_resolution={ref:'bm-paper-old',review_id:'old-review'};
    const h=harness((url,opts)=>{
      if(opts.method==='POST')return {...response({}),status:202};
      if(unavailable)throw new Error('Status unavailable');
      return response(data);
    },{now:()=>Date.parse('2026-12-29T10:00:00Z')});
    await h.app.refresh();h.el('paper-review-order').events.click();consentToOrderReview(h);
    await h.app.mutate('resolve-order');
    assert.equal(h.el('paper-order-dialog').open,true,kind);
    if(kind==='old')continue;
    commitOrderReview(data);
    if(kind==='reference')data.control.last_order_resolution.ref='bm-paper-other';
    if(kind==='review')data.control.last_order_resolution.review_id='different-review';
    if(kind==='account')data.control.account='DU999';
    if(kind==='selected')h.el('paper-order-select').value='bm-paper-other';
    if(kind==='conflict')data.control.order_resolution_conflict={reason:'Broker evidence reappeared'};
    if(kind==='still-open')data.open_orders=[{ref:'bm-paper-old',state:'UNCERTAIN'}];
    if(kind==='unavailable')unavailable=true;
    await h.app.refresh();
    // Account changes close all account-bound dialogs but must not report success.
    if(kind!=='account')assert.equal(h.el('paper-order-dialog').open,true,kind);
    if(['account','conflict','still-open','unavailable'].includes(kind))assert.equal(h.el('paper-order-result').hidden,true,kind);
    assert.doesNotMatch(texts(h.el('paper-message')),/Manual finding recorded/);
    assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,1);
  }
});

test('successful review of one order still points to remaining unresolved orders',async()=>{
  const data=orderReviewData();
  const h=harness((url,opts)=>{
    if(opts.method==='POST'){
      commitOrderReview(data);data.open_orders=[{id:'second',cycle_id:'second-cycle',ref:'bm-paper-second',symbol:'NU',state:'UNCERTAIN'}];
      return {...response({}),status:202};
    }
    return response(data);
  },{now:()=>Date.parse('2026-12-29T10:00:00Z')});
  await h.app.refresh();h.el('paper-review-order').events.click();consentToOrderReview(h);
  await h.app.mutate('resolve-order');
  assert.equal(h.el('paper-order-dialog').open,false,texts(h.el('paper-message')));
  assert.match(h.el('paper-order-result').textContent,/remaining unresolved orders/);
  assert.equal(h.el('paper-review-order').hidden,false);
  assert.equal(h.el('paper-run').disabled,true);
});

test('both separate acknowledgements remain required for recording a finding',async()=>{
  const data=orderReviewData();
  const h=harness(()=>response(data),{now:()=>Date.parse('2026-12-29T10:00:00Z')});
  await h.app.refresh();h.el('paper-review-order').events.click();
  h.el('paper-order-reason').value='Checked TWS Orders, Trades and Portfolio.';
  for(const id of ['paper-order-attest','paper-order-ack']){
    h.el('paper-order-attest').checked=false;h.el('paper-order-ack').checked=false;
    h.el(id).checked=true;h.el('paper-order-reason').events.input();
    assert.equal(h.el('paper-resolve-order').disabled,true);
    await h.app.mutate('resolve-order');
  }
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('completed check from before restart is dated history when its proposal is gone',async()=>{
  const data=orderReviewData();data.control.revision=10;data.control.order_recovery=null;
  const previous='2026-12-28T18:00:00Z';data.control.operation_receipts['review-order'].finished_at=previous;
  const h=harness(()=>response(data),{now:()=>Date.parse('2026-12-29T10:00:00Z')});await h.app.refresh();
  h.el('paper-review-order').events.click();const text=texts(h.el('paper-order-evidence'));
  assert.ok(text.includes(new Date(previous).toLocaleString()));
  assert.match(text,/Last checked:.*check again/);
  assert.doesNotMatch(text,/Evidence check: Completed|Eligible for your explicit review/);
  assert.equal(h.el('paper-resolve-order').disabled,true);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('changed controls or mismatched proposals cannot make a completed receipt look current',async()=>{
  for(const change of [data=>data.control.revision++,data=>data.control.order_recovery=null,
      data=>data.control.order_recovery.ref='bm-paper-other',data=>data.control.order_recovery.account='DU999',
      data=>data.control.order_recovery.expires_at='invalid',data=>data.control.operation_receipts['review-order'].revision=0]){
    const data=orderReviewData();change(data);
    const h=harness(()=>response(data),{now:()=>Date.parse('2026-12-29T10:00:00Z')});await h.app.refresh();
    h.el('paper-review-order').events.click();
    assert.match(texts(h.el('paper-order-evidence')),/Last checked:.*check again/);
    assert.doesNotMatch(texts(h.el('paper-order-evidence')),/Evidence check: Completed/);
    assert.equal(h.el('paper-resolve-order').disabled,true);
  }
});

test('open review ages to historical evidence and clears consent without another request',async()=>{
  const data=orderReviewData();let now=Date.parse('2026-12-29T10:00:00Z');
  const h=harness(()=>response(data),{now:()=>now});await h.app.refresh();h.el('paper-review-order').events.click();
  assert.match(texts(h.el('paper-order-evidence')),/Evidence check: Completed/);
  h.el('paper-order-attest').checked=true;h.el('paper-order-ack').checked=true;
  h.el('paper-order-reason').value='Checked TWS Orders, Trades and Portfolio.';h.el('paper-order-reason').events.input();
  assert.equal(h.el('paper-resolve-order').disabled,false);
  const count=h.calls.length;now+=120001;
  const [id,tick]=[...h.timers].find(([,timer])=>timer.ms===15000);h.timers.delete(id);tick.fn();
  assert.equal(h.calls.length,count);
  assert.match(texts(h.el('paper-order-evidence')),/Last checked:.*check again/);
  assert.doesNotMatch(texts(h.el('paper-order-evidence')),/Evidence check: Completed|Eligible for your explicit review/);
  assert.equal(h.el('paper-resolve-order').disabled,true);assert.equal(h.el('paper-order-attest').checked,false);
  assert.equal(h.el('paper-order-ack').checked,false);
  await h.app.mutate('resolve-order');assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('a fresh matching proposal replaces historical completion without carrying consent',async()=>{
  const data=orderReviewData(),fresh=data.control.order_recovery;
  data.control.order_recovery=null;data.control.operation_receipts['review-order'].revision=0;
  const h=harness(()=>response(data),{now:()=>Date.parse('2026-12-29T10:00:00Z')});await h.app.refresh();
  h.el('paper-review-order').events.click();assert.match(texts(h.el('paper-order-evidence')),/Last checked:/);
  data.control.order_recovery=fresh;Object.assign(data.control.operation_receipts['review-order'],{id:'check2',revision:1});
  await h.app.refresh();
  assert.match(texts(h.el('paper-order-evidence')),/Evidence check: Completed/);
  assert.match(texts(h.el('paper-order-evidence')),/Eligible for your explicit review/);
  assert.doesNotMatch(texts(h.el('paper-order-evidence')),/Last checked:/);
  assert.equal(h.el('paper-resolve-order').disabled,true);assert.equal(h.el('paper-order-attest').checked,false);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('unavailable status cannot keep showing current evidence completion',async()=>{
  const data=orderReviewData();let unavailable=false;
  const h=harness(()=>{if(unavailable)throw new Error('Status unavailable');return response(data);},
    {now:()=>Date.parse('2026-12-29T10:00:00Z')});
  await h.app.refresh();h.el('paper-review-order').events.click();
  assert.match(texts(h.el('paper-order-evidence')),/Evidence check: Completed/);
  unavailable=true;await h.app.refresh();
  assert.match(texts(h.el('paper-order-evidence')),/Last checked:.*check again/);
  assert.doesNotMatch(texts(h.el('paper-order-evidence')),/Evidence check: Completed|Eligible for your explicit review/);
  assert.equal(h.el('paper-resolve-order').disabled,true);
});

test('rejected or network-uncertain evidence requests show their outcome inside the modal',async()=>{
  for(const rejected of [true,false]){
    const order={ref:'bm-paper-old',cycle_id:'old-cycle',state:'UNCERTAIN',symbol:'NU'};
    const data=status({orders:[order],open_orders:[order]});
    const h=harness((url,opts)=>{
      if(opts.method==='POST'){
        if(rejected)return {ok:false,status:409,json:async()=>({error:'Check refused: newer control revision'})};
        throw new Error('Connection lost during evidence request');
      }
      return response(data);
    });
    await h.app.refresh();h.el('paper-review-order').events.click();await h.app.mutate('review-order');
    assert.match(texts(h.el('paper-order-evidence')),rejected?/Evidence check: Failed.*newer control revision/:/Evidence check: Outcome unknown.*Connection lost/);
    assert.equal(h.el('paper-resolve-order').disabled,true);
    assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,1);
  }
});

test('submission outcomes and delayed broker messages remain visible without preview checks',async()=>{
  const order={id:'nu-order',cycle_id:'latest',row_index:0,symbol:'AAA',side:'BUY',quantity:600,filled:0,
    limit_price:13.24,state:'UNTRANSMITTED',reason:'TWS reports this order as untransmitted.',
    submission:[{kind:'dispatch',time:'2026-12-28T16:27:40Z',data:{order_id:5021,transmit:true,what_if:false,exchange:'SMART',tif:'DAY'}},
      {kind:'warning',time:'2026-12-28T16:27:41Z',data:{status:'PendingSubmit',warning:'Review TWS precaution'}},
      {kind:'error',time:'2026-12-28T16:27:42Z',data:{code:201,message:'<script>raw rejection</script>'}}]};
  const data=status({current_plan:currentPlan({state:'abandoned',orders:[order],preview_results:[],checks:{}}),
    orders:[order],open_orders:[order],activity:{pending_orders:1,working:false}});
  const h=harness(()=>response(data));await h.app.refresh();
  let rendered=texts(h.el('paper-plan-table'));
  assert.match(rendered,/Awaiting transmission/);
  assert.match(rendered,/order 5021, transmit=true, whatIf=false/);
  assert.match(rendered,/Review TWS precaution/);
  assert.match(rendered,/Broker message 201: <script>raw rejection<\/script>/);
  assert.equal(h.el('paper-run').disabled,true);
  order.state='REJECTION_PENDING';await h.app.refresh();
  assert.match(texts(h.el('paper-plan-table')),/Rejected — confirmation pending/);
  order.state='UNCERTAIN';await h.app.refresh();
  assert.match(texts(h.el('paper-plan-table')),/Outcome unknown/);
  assert.equal(h.calls.filter(([,opts])=>opts.method==='POST').length,0);
});

test('TWS size limit error is visible outside collapsed evidence and in unresolved review',async()=>{
  const issue={code:383,message:'719 exceeds Size Limit 500 <script>warning</script>',
    summary:'TWS error 383: 719 exceeds Size Limit 500 <script>warning</script>',
    guidance:'Review TWS Presets > Stocks > Precautionary Settings > Size Limit. Changing this limit does not resolve the existing order.'};
  const order={id:'grab-order',ref:'bm-paper-grab',account:'DU123',cycle_id:'latest',row_index:0,
    symbol:'GRAB',side:'BUY',quantity:719,filled:0,limit_price:2.64,state:'REJECTION_PENDING',
    reason:'Broker confirmation is missing; cash and turnover remain reserved.',broker_issue:issue};
  const data=status({current_plan:currentPlan({state:'abandoned',orders:[order],preview_results:[],checks:{}}),
    orders:[order],open_orders:[order],activity:{pending_orders:1,working:false}});
  const h=harness(()=>response(data));await h.app.refresh();
  const find=(n,p)=>p(n)?n:n.children.map(c=>find(c,p)).find(Boolean);
  const inline=find(h.el('paper-plan-table'),n=>n.textContent===issue.summary);
  assert.ok(inline);
  const cell=find(h.el('paper-plan-table'),n=>n.children.includes(inline));
  assert.equal(cell.children[0],inline);
  assert.equal(cell.children[2].open,false);
  assert.match(texts(h.el('paper-plan-table')),/Changing this limit does not resolve/);
  assert.match(texts(h.el('paper-plan-table')),/<script>warning<\/script>/);
  h.el('paper-review-order').events.click();
  assert.match(texts(h.el('paper-order-evidence')),/TWS error 383: 719 exceeds Size Limit 500/);
  assert.match(texts(h.el('paper-order-evidence')),/Changing this limit does not resolve/);
  assert.equal(h.el('paper-order-attest').checked,false);
  assert.equal(h.el('paper-resolve-order').disabled,true);
  assert.equal(h.el('paper-run').disabled,true);
  assert.equal(h.calls.filter(([,opts])=>opts.method==='POST').length,0);
});

test('resolved orders retain the historical TWS error without obsolete recovery instructions',async()=>{
  for(const state of ['FILLED','CANCELLED','REJECTED','REVIEWED_NOT_EXECUTED']){
    const order={id:'grab-resolved',ref:'bm-paper-resolved',account:'DU123',cycle_id:'latest',row_index:0,
      symbol:'GRAB',side:'BUY',quantity:719,filled:state==='FILLED'?719:0,limit_price:2.64,state,
      broker_issue:{code:383,summary:'TWS error 383: Recorded size-limit rejection',
        guidance:'Changing this limit does not resolve the existing order. Use Review unresolved order.'}};
    const data=status({current_plan:currentPlan({state:'abandoned',orders:[order],preview_results:[],checks:{}}),
      orders:[order],open_orders:[],activity:{pending_orders:0,working:false}});
    const h=harness(()=>response(data));await h.app.refresh();
    for(const parent of [h.el('paper-plan-table'),h.el('paper-history')]){
      assert.match(texts(parent),/Recorded size-limit rejection/);
      assert.doesNotMatch(texts(parent),/Changing this limit does not resolve|Use Review unresolved order/);
    }
    assert.equal(h.calls.filter(([,opts])=>opts.method==='POST').length,0);
  }
});

const workflowData=()=>{
  const data=status({server_time:'2026-12-25T10:02:00Z',current_plan:currentPlan({revision:1,validation:previewProof('2026-12-25T10:01:00Z')})});
  data.control.operation_receipts={
    reconcile:{id:'s1',status:'completed',finished_at:'2026-12-25T10:00:00Z'},
    preview:{id:'p1',status:'completed',cycle_id:'latest',finished_at:'2026-12-25T10:01:00Z'}};
  data.broker_connection={state:'connected',age_seconds:0,sync_id:'s1',preview_id:'p1',server_time:'2026-12-25T10:02:00Z'};
  return data;
};

test('historical preview never looks ready even when the current plan stale flag is false',async()=>{
  const data=workflowData();data.control.operation_receipts.preview.finished_at='2026-12-24T16:08:51Z';
  data.current_plan.state='abandoned';data.current_plan.stale=false;
  const h=harness(()=>response(data));await h.app.refresh();
  assert.match(h.el('paper-preview-status').textContent,/Outdated/);
  assert.doesNotMatch(h.el('paper-preview-status').className,/completed/);
  assert.ok(h.el('paper-preview-detail').textContent.includes(new Date('2026-12-24T16:08:51Z').toLocaleString()));
});

test('only a current bound preview with executable trades is shown ready',async()=>{
  const data=workflowData();const h=harness(()=>response(data));await h.app.refresh();
  assert.equal(h.el('paper-preview-status').textContent,'Ready');
  for(const change of [()=>data.current_plan.validation=null,()=>data.current_plan.id='different',
      ()=>data.current_plan.revision=2,()=>data.current_plan.preview_status='checking',()=>data.current_plan.validation.expires_at=data.server_time,
      ()=>data.control.command={name:'reconcile'}]){
    Object.assign(data,workflowData());change();await h.app.refresh();
    assert.doesNotMatch(h.el('paper-preview-status').className,/completed/);
  }
});

test('connection loss retires preview readiness and consent until a new bound preview',async()=>{
  for(const change of [data=>data.broker_connection.state='disconnected',
      data=>data.broker_connection.state='unknown',data=>data.broker_connection=null,
      data=>data.broker_connection.preview_id=null,data=>data.broker_connection.preview_id='other',
      data=>data.broker_connection.age_seconds=76]) {
    const data=workflowData(),h=harness(()=>response(data));
    await h.app.refresh();await h.app.mutate('run');
    assert.equal(h.el('paper-confirm-dialog').open,true);
    change(data);await h.app.refresh();
    assert.doesNotMatch(h.el('paper-preview-status').className,/completed/);
    assert.equal(h.el('paper-run').disabled,true);
    assert.equal(h.el('paper-confirm-dialog').open,false);
    await h.el('paper-confirm-submit').events.click();
    assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
    // A successful sync on the replacement connection does not bind the old preview.
    data.broker_connection={state:'connected',age_seconds:0,sync_id:'s2',preview_id:null,server_time:data.server_time};
    await h.app.refresh();
    assert.equal(h.el('paper-run').disabled,true);
    assert.equal(h.el('paper-confirm-dialog').open,false);
    data.current_plan.id='new-preview';data.control.operation_receipts.preview={
      id:'p2',status:'completed',cycle_id:'new-preview',finished_at:data.server_time};
    data.broker_connection.preview_id='p2';await h.app.refresh();
    assert.equal(h.el('paper-run').disabled,false);
    assert.equal(h.el('paper-confirm-dialog').open,false);
    assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
  }
});

test('normal same-connection sync preserves preview readiness and open Execute confirmation',async()=>{
  const data=workflowData(),h=harness(()=>response(data));
  await h.app.refresh();await h.app.mutate('run');
  data.control.operation_receipts.reconcile={id:'s2',status:'completed',finished_at:data.server_time};
  data.broker_connection.sync_id='s2';await h.app.refresh();
  assert.equal(h.el('paper-preview-status').textContent,'Ready');
  assert.equal(h.el('paper-run').disabled,false);
  assert.equal(h.el('paper-confirm-dialog').open,true);
  assert.equal(h.el('paper-confirm-submit').disabled,false);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('connection evidence ages out locally and closes pending Execute consent',async()=>{
  let now=Date.parse('2026-12-25T10:02:00Z');
  const data=workflowData(),h=harness(()=>response(data),{now:()=>now});
  await h.app.refresh();await h.app.mutate('run');
  now+=76000;[...h.timers.values()].find(t=>t.ms===15000).fn();
  assert.equal(h.el('paper-run').disabled,true);
  assert.equal(h.el('paper-confirm-dialog').open,false);
  assert.doesNotMatch(h.el('paper-preview-status').className,/completed/);
  await h.el('paper-confirm-submit').events.click();
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('scheduled preparation retires Ready before the replacement cycle is created',async()=>{
  const data=workflowData();
  Object.assign(data.control,{state:'running',busy:false,operation:null,command:null});
  data.control.settings.schedule_mode='daily';
  data.activity={pending_orders:0,active_cycles:0,working:false};
  const h=harness(()=>response(data));await h.app.refresh();
  assert.equal(h.el('paper-preview-status').textContent,'Ready');
  for(const [stage,label] of [['market_data','Collecting quotes'],['allocation_model','Calculating allocations']]){
    data.control.preparation={status:'running',stage,completed:0,total:75,elapsed_seconds:2};
    data.activity.working=true;
    await h.app.refresh();
    assert.equal(h.el('paper-preview-status').textContent,'Previous preview');
    assert.doesNotMatch(h.el('paper-preview-status').className,/completed/);
    assert.match(h.el('paper-preview-detail').textContent,/replacement plan is being prepared/i);
    assert.ok(h.el('paper-progress').textContent.includes(label));
    assert.equal(h.el('paper-run').disabled,true);
  }
  data.control.preparation.status='complete';
  data.current_plan={...data.current_plan,id:'scheduled',state:'active',preview_status:null,preview_results:[]};
  data.activity.active_cycles=1;
  await h.app.refresh();
  assert.equal(h.el('paper-preview-status').textContent,'Previous preview');
  assert.doesNotMatch(h.el('paper-preview-status').className,/completed/);
});

test('all-blocked holiday preview completes without claiming executable readiness',async()=>{
  const data=workflowData();data.current_plan.preview_results=[{row_index:0,state:'blocked',reason:'Broker-reported trading session is closed or unavailable'}];
  const h=harness(()=>response(data));await h.app.refresh();
  assert.equal(h.el('paper-preview-status').textContent,'No executable trades');
  assert.doesNotMatch(h.el('paper-preview-status').className,/completed/);
  assert.match(h.el('paper-preview-detail').textContent,/0 planned.*1 blocked/);
});

test('Execute requires a validated preview and ages to disabled without another request',async()=>{
  let now=Date.parse('2030-01-01T10:00:00Z');
  const data=workflowData();const h=harness(()=>response(data),{now:()=>now});
  data.current_plan.validation.expires_at=new Date(Date.parse(data.server_time)+30000).toISOString();
  await h.app.refresh();assert.equal(h.el('paper-run').disabled,false);
  await h.app.mutate('run');
  assert.match(h.el('paper-confirm-description').textContent,/validated preview.*Allocation targets stay fixed/);
  now+=31000;[...h.timers.values()].find(t=>t.ms===15000).fn();
  assert.equal(h.el('paper-run').disabled,true);
  assert.equal(h.el('paper-confirm-submit').disabled,true);
  await h.el('paper-confirm-submit').events.click();
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
  data.current_plan=null;await h.app.refresh();
  await h.app.mutate('run');assert.equal(h.el('paper-run').disabled,true);
  assert.match(h.el('paper-readiness').textContent,/Preview plan before Execute/);
});

test('replacing a preview at the same control revision invalidates open Execute consent',async()=>{
  const data=workflowData();const h=harness(()=>response(data));
  await h.app.refresh();await h.app.mutate('run');
  data.current_plan.id='b'.repeat(32);data.control.operation_receipts.preview.cycle_id=data.current_plan.id;
  await h.app.refresh();assert.equal(h.el('paper-confirm-submit').disabled,true);
  await h.el('paper-confirm-submit').events.click();
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
  assert.match(h.el('paper-message').textContent,/preview changed/);
});

test('fresh sync is a muted manual resync action and ages without new requests',async()=>{
  let now=Date.parse('2026-12-25T10:02:00Z');const data=workflowData();
  const h=harness((url,options)=>options.method==='POST'?response({}):response(data),{now:()=>now});
  await h.app.refresh();
  assert.equal(h.el('paper-sync-button-label').textContent,'Sync again');
  assert.equal(h.el('paper-reconcile').disabled,false);
  assert.match(h.el('paper-reconcile').className,/paper-sync-fresh/);
  now+=6*60000;[...h.timers.values()].find(t=>t.ms===15000).fn();
  assert.equal(h.el('paper-sync-button-label').textContent,'Sync broker');
  assert.match(h.el('paper-preview-status').textContent,/Outdated/);
  assert.equal(h.calls.length,1);
  await h.app.mutate('reconcile');
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,1);
});

test('fee range reservation and exact holdings discrepancy are readable',async()=>{
  const plan=currentPlan();
  plan.checks={'0':{broker_preview:{status:'PreSubmitted',commission:1.7976931348623157e308,
    minCommission:1,maxCommission:3,commissionCurrency:'USD',commission_source:'maximum_range',reserved_commission:3}}};
  const data=status({current_plan:plan});
  data.control.reason='Paper holdings changed outside verified executions; review and reconcile before enabling.';
  data.control.last_reconciliation_issue={account:'DU123',reason:data.control.reason,observed_at:'2026-12-24T16:09:52Z',
    differences:[{symbol:'ADBE',conid:'123',expected:15,observed:0,baseline:0,baseline_executions:0,verified_executions:15}],pending_executions:[]};
  const h=harness(()=>response(data));await h.app.refresh();
  assert.match(texts(h.el('paper-plan-table')),/Fee reserved.*3\.00.*range maximum/i);
  assert.match(texts(h.el('paper-reconciliation-evidence')),/ADBE.*expected 15.*broker reported 0/i);
  assert.equal(h.el('paper-reconciliation-detail').hidden,false);
  data.control.reason='Paused locally.';await h.app.refresh();
  assert.equal(h.el('paper-reconciliation-detail').hidden,true);
});

test('order details show the actual spread check and retain broker warnings as text',async()=>{
  const plan=currentPlan();
  plan.checks={'0':{quote:{bid:100,ask:100.1,observed_at:'2026-12-24T09:00:00Z'},spread_pct:.09995,max_spread_pct:.5,
    broker_preview:{status:'PreSubmitted',commission:1.25,minCommission:1,maxCommission:3,commissionCurrency:'USD',warningText:'<img src=x onerror=alert(1)>',messages:[{code:399,message:'Request warning'}]}},
    '1':{quote:{bid:99,ask:101},spread_pct:2,max_spread_pct:.5}};
  const h=harness(()=>response(status({current_plan:plan})));await h.app.refresh();
  const text=texts(h.el('paper-plan-table'));
  assert.match(text,/Bid.*100.*Ask.*100\.10/);
  assert.match(text,/Spread.*2%.*Limit.*0\.5%/);
  assert.match(text,/Commission estimate.*1\.25.*USD/);
  assert.match(text,/Minimum commission.*1.*Maximum commission.*3/);
  assert.ok(text.includes('<img src=x onerror=alert(1)>'));
  assert.match(text,/Broker message 399: Request warning/);
});

test('settings open in a dedicated dialog and Cancel discards unsaved edits',async()=>{
  const data=status();data.control.settings.max_order_pct=8;
  const h=harness(()=>response(data));await h.app.refresh();
  assert.equal(typeof h.el('paper-open-settings').events.click,'function');
  assert.equal(h.el('paper-settings-dialog').open,false);
  h.el('paper-open-settings').events.click();
  assert.equal(h.el('paper-settings-dialog').open,true);
  const field=h.el('paper-setting-max_order_pct');field.value='5';field.events.change();
  assert.equal(h.el('paper-run').disabled,true);
  h.el('paper-settings-cancel').events.click();
  assert.equal(h.el('paper-settings-dialog').open,false);
  assert.equal(field.value,'8');
  assert.equal(h.el('paper-run').disabled,false);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('settings save closes only on success and keeps rejected edits and error visible',async()=>{
  let accept=false;
  const h=harness((url,options)=>options.method==='POST'
    ?{ok:accept,status:accept?200:400,json:async()=>({error:'Invalid trading limit'})}:response(status()));
  await h.app.refresh();h.el('paper-open-settings').events.click();
  const field=h.el('paper-setting-max_order_pct');field.value='5';field.events.change();
  await h.app.mutate('settings');
  assert.equal(h.el('paper-settings-dialog').open,true);
  assert.equal(field.value,'5');
  assert.equal(h.el('paper-settings-feedback').hidden,false);
  assert.match(h.el('paper-settings-feedback').textContent,/Invalid trading limit/);
  accept=true;await h.app.mutate('settings');
  assert.equal(h.el('paper-settings-dialog').open,false);
});

test('Escape discards edits and leaving the view closes the native settings modal',async()=>{
  const h=harness();await h.app.refresh();
  h.el('paper-open-settings').events.click();
  const field=h.el('paper-setting-max_order_pct');field.value='5';field.events.change();
  let prevented=false;
  h.el('paper-settings-dialog').events.cancel({preventDefault(){prevented=true;}});
  assert.equal(prevented,true);assert.equal(h.el('paper-settings-dialog').open,false);
  h.el('paper-open-settings').events.click();
  h.el('paper-trading').active=false;h.app.syncVisibility();
  assert.equal(h.el('paper-settings-dialog').open,false);
});

test('switching browser tabs preserves the open settings draft without saving it',async()=>{
  const data=status();data.control.settings.max_order_pct=8;
  const h=harness(()=>response(data));await h.app.refresh();
  h.el('paper-open-settings').events.click();
  const field=h.el('paper-setting-max_order_pct');field.value='5';field.events.change();
  h.document.hidden=true;h.app.syncVisibility();
  assert.equal(h.el('paper-settings-dialog').open,true);
  assert.equal(field.value,'5');
  h.document.hidden=false;h.app.syncVisibility();await new Promise(setImmediate);
  assert.equal(h.el('paper-settings-dialog').open,true);
  assert.equal(field.value,'5');
  assert.equal(h.el('paper-unsaved').hidden,false);
  assert.equal(h.el('paper-run').disabled,true);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
  h.el('paper-settings-cancel').events.click();
  assert.equal(field.value,'8');
});

test('route departure while the document is hidden still discards the settings draft',async()=>{
  const data=status();data.control.settings.max_order_pct=8;
  const h=harness(()=>response(data));await h.app.refresh();
  h.el('paper-open-settings').events.click();
  const field=h.el('paper-setting-max_order_pct');field.value='5';field.events.change();
  h.document.hidden=true;h.app.syncVisibility();
  h.el('paper-trading').active=false;h.app.syncVisibility();
  assert.equal(h.el('paper-settings-dialog').open,false);
  h.el('paper-trading').active=true;h.document.hidden=false;h.app.syncVisibility();await new Promise(setImmediate);
  h.el('paper-open-settings').events.click();
  assert.equal(field.value,'8');
  assert.equal(h.el('paper-unsaved').hidden,true);
});

test('completed sync ages locally and disconnected or restarted TWS cannot look current',async()=>{
  let now=Date.parse('2026-12-24T08:01:00Z');
  const data=status();
  data.control.operation_receipts={reconcile:{id:'r1',status:'completed',finished_at:'2026-12-24T08:00:04Z'}};
  data.broker_connection={state:'connected',age_seconds:0,sync_id:'r1',server_time:new Date(now).toISOString()};
  const h=harness(()=>response(data),{now:()=>now});await h.app.refresh();
  assert.match(h.el('paper-sync-status').textContent,/Synced/);
  assert.match(h.el('paper-sync-connection').textContent,/TWS connected/);
  const ageTimer=[...h.timers.values()].find(t=>t.ms===15000);
  assert.ok(ageTimer);
  now+=6*60000;ageTimer.fn();
  assert.doesNotMatch(h.el('paper-sync-status').className,/completed/);
  assert.match(h.el('paper-sync-status').textContent,/Outdated/);
  assert.equal(h.calls.length,1,'Local aging must not perform broker or HTTP requests');
  data.broker_connection={state:'disconnected',age_seconds:0,server_time:new Date(now).toISOString()};
  await h.app.refresh();assert.match(h.el('paper-sync-connection').textContent,/TWS disconnected/);
  data.broker_connection={state:'unknown',server_time:new Date(now).toISOString()};
  await h.app.refresh();assert.match(h.el('paper-sync-status').textContent,/Sync required|Outdated/);
  assert.match(h.el('paper-sync-detail').textContent,/Last successful sync/);
  assert.doesNotMatch(h.el('paper-sync-status').className,/completed/);
});

test('idle connection checks only read status once per minute and stop when hidden',async()=>{
  const data=status({broker_connection:{state:'disconnected',age_seconds:0}});
  const h=harness(()=>response(data));await h.app.refresh();
  assert.ok(![...h.timers.values()].some(t=>t.ms===5000));
  const [id,poll]=[...h.timers.entries()].find(([,t])=>t.ms===60000);
  h.timers.delete(id);poll.fn();await new Promise(setImmediate);
  assert.equal(h.calls.length,2);
  assert.ok(h.calls.every(([,options])=>options.method==='GET'));
  h.document.hidden=true;h.app.syncVisibility();
  assert.equal(h.timers.size,0);
});

test('expanded order explanations stay open across minute status checks',async()=>{
  const plan=currentPlan({state:'abandoned',interruption_reason:'Paper holdings changed outside verified executions; review and reconcile before enabling.'});
  const h=harness(()=>response(status({current_plan:plan,broker_connection:{state:'disconnected',age_seconds:0}})));
  await h.app.refresh();
  const reasons=()=>{const result=[];const walk=e=>{if(e.className==='paper-row-reason')result.push(e);e.children.forEach(walk);};walk(h.el('paper-history'));return result;};
  const before=reasons()[0];before.open=true;before.events.toggle?.();
  await h.app.refresh();
  assert.notEqual(reasons()[0],before);
  assert.equal(reasons()[0].open,true);
  assert.match(texts(reasons()[0]),/reconcile before enabling/);
});

test('fresh sync uses server time and loses its green status when connection evidence expires',async()=>{
  let now=Date.parse('2030-01-01T10:00:00Z');
  const data=status({broker_connection:{state:'connected',age_seconds:0,sync_id:'r1',server_time:'2026-12-24T08:00:04Z'}});
  data.control.operation_receipts={reconcile:{id:'r1',status:'completed',finished_at:'2026-12-24T08:00:04Z'}};
  const h=harness(()=>response(data),{now:()=>now});await h.app.refresh();
  assert.match(h.el('paper-sync-status').textContent,/Synced/);
  now+=80000;[...h.timers.values()].find(t=>t.ms===15000).fn();
  assert.match(h.el('paper-sync-status').textContent,/Sync required/);
  assert.match(h.el('paper-sync-connection').textContent,/not checked recently/);
  assert.doesNotMatch(h.el('paper-sync-status').className,/completed/);
});

test('a later accepted request replaces local failure with its own server receipt',async()=>{
  let data=status();data.control.operation_receipts={reconcile:{id:'old',status:'completed'}};
  const h=harness((url,options)=>{if(options.method==='POST')throw Error('offline');return response(data);});
  await h.app.refresh();await h.app.mutate('reconcile');
  assert.match(h.el('paper-sync-status').textContent,/unknown/i);
  data.control.operation_receipts.reconcile={id:'new',status:'running'};
  await h.app.refresh();assert.match(h.el('paper-sync-status').textContent,/Syncing broker/);
  data.control.operation_receipts.reconcile={id:'new',status:'completed',finished_at:'2026-12-24T08:03:00Z'};
  await h.app.refresh();assert.match(h.el('paper-sync-status').textContent,/Sync required/);
});

test('a completed but stale preview asks for another preview with a warning',async()=>{
  const data=status({current_plan:currentPlan({stale:true})});
  data.control.operation_receipts={preview:{id:'preview-1',status:'completed',cycle_id:'latest'}};
  const h=harness(()=>response(data));await h.app.refresh();
  assert.match(h.el('paper-preview-status').textContent,/Outdated/);
  assert.match(h.el('paper-preview-status').className,/interrupted/);
});

test('queued broker sync never claims completion merely from HTTP acceptance',async()=>{
  let data=status();
  const h=harness((url,options)=>{
    if(options.method==='POST'){
      data=status();data.control.command={name:'reconcile'};
      data.control.operation_receipts={reconcile:{id:'r1',status:'queued',requested_at:'2026-12-24T08:00:00Z'}};
      return {...response({}),status:202};
    }
    return response(data);
  });
  await h.app.refresh();await h.app.mutate('reconcile');
  assert.match(h.el('paper-sync-status').textContent,/Queued/);
  assert.doesNotMatch(h.el('paper-sync-status').textContent,/Completed/);
  assert.equal(h.el('paper-reconcile').disabled,true);
});

test('historical completion stays visible as history without claiming current connectivity',async()=>{
  const data=status();data.control.operation_receipts={reconcile:{id:'r1',status:'completed',finished_at:'2026-12-24T08:00:04Z'}};
  const h=harness(()=>response(data));await h.app.refresh();await h.app.refresh();
  assert.match(h.el('paper-sync-status').textContent,/Sync required/);
  assert.match(h.el('paper-sync-detail').textContent,/Last successful sync/);
  assert.ok(h.el('paper-sync-detail').textContent.includes(new Date('2026-12-24T08:00:04Z').toLocaleString()));
  assert.ok(![...h.timers.values()].some(t=>t.ms===5000));
});

test('a rejected new sync cannot keep showing the previous Completed result',async()=>{
  const data=status();data.control.operation_receipts={reconcile:{id:'old',status:'completed',finished_at:'2026-12-24T08:00:04Z'}};
  const h=harness((url,options)=>options.method==='POST'
    ?{ok:false,status:409,json:async()=>({error:'Broker operation already queued.'})}:response(data));
  await h.app.refresh();await h.app.mutate('reconcile');
  assert.match(h.el('paper-sync-status').textContent,/Failed/);
  assert.match(h.el('paper-sync-detail').textContent,/already queued/);
});

test('a network-uncertain new sync cannot be presented as completed',async()=>{
  const data=status();data.control.operation_receipts={reconcile:{id:'old',status:'completed',finished_at:'2026-12-24T08:00:04Z'}};
  const h=harness((url,options)=>{if(options.method==='POST')throw Error('connection lost');return response(data);});
  await h.app.refresh();await h.app.mutate('reconcile');
  assert.match(h.el('paper-sync-status').textContent,/Outcome unknown/);
});

test('failed and interrupted operations retain their reason instead of showing success',async()=>{
  const data=status();const h=harness(()=>response(data));
  for(const state of ['failed','interrupted']){
    data.control.operation_receipts={preview:{id:'r1',status:state,message:'Broker evidence needs review.'}};
    await h.app.refresh();
    assert.match(h.el('paper-preview-status').textContent,state==='failed'?/Failed/:/Interrupted/);
    assert.match(h.el('paper-preview-detail').textContent,/Broker evidence needs review/);
  }
});

test('baseline recovery displays reviewed holdings and requires a separate confirmation',async()=>{
  const data=status(); data.control.baseline_recovery={id:'a'.repeat(32),snapshot:{positions:{'1':{symbol:'AAA',quantity:7}}}};
  const h=harness(()=>response(data));await h.app.refresh();
  assert.equal(h.el('paper-recover').hidden,false);
  assert.equal(h.el('paper-preview').disabled,true);
  await h.app.mutate('recover');
  assert.equal(h.el('paper-confirm-dialog').open,true);
  assert.match(h.el('paper-confirm-description').textContent,/DU123.*Execution stays paused.*No orders/);
  assert.match(texts(h.el('paper-confirm-holdings')),/AAA.*7/);
  assert.match(h.el('paper-confirm-submit').textContent,/Accept reviewed holdings/);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
  await h.el('paper-confirm-submit').events.click();
  const call=h.calls.find(([url,o])=>url.endsWith('/recover') && o.method==='POST');
  assert.deepEqual(JSON.parse(call[1].body),{account:'DU123',expected_revision:1,recovery_id:'a'.repeat(32)});
});

test('a replaced baseline proposal closes an old confirmation without accepting it',async()=>{
  const data=status();data.control.baseline_recovery={id:'a'.repeat(32),snapshot:{positions:{}}};
  const h=harness(()=>response(data));await h.app.refresh();await h.app.mutate('recover');
  data.control.baseline_recovery.id='b'.repeat(32);
  await h.app.refresh();
  assert.equal(h.el('paper-confirm-dialog').open,false);
  await h.el('paper-confirm-submit').events.click();
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('baseline recovery is unavailable without a pending local review',async()=>{
  const h=harness(()=>response(status()));await h.app.refresh();
  assert.equal(h.el('paper-recover').hidden,true);
  await h.app.mutate('recover');
  assert.equal(h.el('paper-confirm-dialog').open,false);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('preparation displays stage counts and elapsed time then stops idle polling',async()=>{
  let data=status();data.control.preparation={stage:'market_data',completed:42,total:75,status:'running',elapsed_seconds:12.4};
  const h=harness(()=>response(data));await h.app.refresh();
  assert.equal(h.el('paper-progress').hidden,false);
  assert.match(h.el('paper-progress').textContent,/Collecting quotes.*42\/75.*12\.4/);
  assert.ok([...h.timers.values()].some(t=>t.ms===5000));
  data=status();data.control.preparation={stage:'order_checks',completed:17,total:17,status:'complete',elapsed_seconds:18.2};
  await h.app.refresh();assert.match(h.el('paper-progress').textContent,/18\.2/);
  assert.ok(![...h.timers.values()].some(t=>t.ms===5000));
});

test('cancelled preparation never displays active progress',async()=>{
  const data=status();data.control.preparation={stage:'market_data',completed:42,total:75,status:'cancelled',elapsed_seconds:12};
  const h=harness(()=>response(data));await h.app.refresh();
  assert.match(h.el('paper-progress').textContent,/cancelled/i);
  assert.ok(![...h.timers.values()].some(t=>t.ms===5000));
});
const currentPlan = (patch={}) => ({id:'latest',state:'preview',preview_status:'complete',stale:false,
  created_at:'2026-12-18T15:00:00Z',plan:{rows:[
    {symbol:'AAA',action:'Add',target_weight_mid:9.486475,execution_contract:{conid:1}},
    {symbol:'BBB',action:'Trim',target_weight_mid:4.123456,execution_contract:{conid:2}}]},
  preview_results:[{row_index:0,state:'planned',side:'BUY',quantity:93,limit_price:100.1,estimated_value:9309.3,estimated_fee:1},
    {row_index:1,state:'blocked',reason:'Spread too wide'}],blocked:[],orders:[],...patch});

test('paused unresolved orders retain the pause reason and label unattempted trades as interrupted',async()=>{
  const reason='Broker order identity differs from its durable intent.';
  const order={id:'o1',cycle_id:'latest',row_index:0,symbol:'AAA',side:'BUY',quantity:7,filled:7,limit_price:100,state:'SUBMITTING'};
  let data=status({current_plan:currentPlan({state:'abandoned',interruption_reason:reason,
    preview_status:null,preview_results:[],orders:[order]}),orders:[order],open_orders:[order],
    activity:{pending_orders:1,working:true},monitor_running:true});
  data.control.reason=reason;
  const h=harness(()=>response(data));await h.app.refresh();
  assert.equal(h.el('paper-execution-message').hidden,false);
  assert.ok(h.el('paper-execution-message').textContent.includes(reason));
  assert.match(h.el('paper-readiness').textContent,/paused.*reconcil/i);
  assert.doesNotMatch(h.el('paper-readiness').textContent,/Orders are being checked/);
  assert.match(texts(h.el('paper-plan-table')),/BBB.*Not attempted.*Broker order identity/);
  assert.match(h.el('paper-plan-summary').textContent,/interrupted.*1 not attempted/i);
  assert.equal(h.el('paper-run').disabled,true);
  // A later Sync must not replace the cycle's own interruption explanation.
  data.control.reason='Broker sync completed; execution remains paused.';
  await h.app.refresh();
  assert.match(texts(h.el('paper-plan-table')),/BBB.*Not attempted.*Broker order identity/);
  order.state='FILLED';data.open_orders=[];
  data.activity={pending_orders:0,working:false};
  await h.app.refresh();
  assert.match(texts(h.el('paper-plan-table')),/AAA.*Filled/);
  assert.match(texts(h.el('paper-summary')),/Idle.*no open orders/);
  assert.ok(![...h.timers.values()].some(t=>t.ms===5000));
  assert.equal(h.calls.filter(([,opts])=>opts.method==='POST').length,0);
});

test('legacy abandoned plans use a neutral interruption explanation and keep actual blockers',async()=>{
  const plan=currentPlan({state:'abandoned',preview_status:null,preview_results:[],
    blocked:[{row_index:0,reason:'Spread too wide'}]});
  const h=harness(()=>response(status({current_plan:plan})));await h.app.refresh();
  const table=texts(h.el('paper-plan-table'));
  assert.match(table,/AAA.*Blocked.*Spread too wide/);
  assert.match(table,/BBB.*Not attempted.*Execution stopped/);
  assert.doesNotMatch(table,/Skipped|No order was submitted/);
});

test('latest plan displays estimates and later validation blockers above collapsed history', async()=>{
  const h=harness(()=>response(status({current_plan:currentPlan()})));await h.app.refresh();
  const table=texts(h.el('paper-plan-table'));
  assert.match(table,/AAA.*Buy.*9.49%.*93.*9,309.30.*100.10.*Planned/);
  assert.match(table,/BBB.*Sell.*4.12%.*Blocked.*Spread too wide/);
  assert.match(h.el('paper-plan-summary').textContent,/1 planned.*1 blocked/);
  assert.match(h.el('paper-plan-note').textContent,/fresh.*skip blocked/i);
});

test('displayed limits retain sub-cent precision for low-priced stocks',async()=>{
  const plan=currentPlan();plan.preview_results[0]={...plan.preview_results[0],limit_price:0.1456};
  const h=harness(()=>response(status({current_plan:plan})));await h.app.refresh();
  assert.match(texts(h.el('paper-plan-table')),/\$0\.1456/);
});

test('linked orders replace proposals only by cycle and row index on every page', async()=>{
  const order={id:'o1',cycle_id:'latest',row_index:0,symbol:'AAA',side:'BUY',quantity:90,filled:20,limit_price:101,state:'PARTIAL'};
  const other={...order,id:'o2',cycle_id:'older',symbol:'AAA',quantity:5,state:'SUBMITTED'};
  const h=harness(()=>response(status({current_plan:currentPlan({orders:[order]}),orders:[],open_orders:[order,other]})));
  await h.app.refresh();const table=h.el('paper-plan-table');
  assert.equal(table.children[1].children.length,3);
  assert.match(texts(table),/Partially filled/);
  assert.match(texts(table),/Submitted/);
  assert.doesNotMatch(texts(table),/Planned/);
});

test('incomplete legacy and stale plans never claim planned readiness',async()=>{
  let plan=currentPlan();const h=harness(()=>response(status({current_plan:plan})));
  for(const patch of [{preview_status:'checking'},{preview_status:'incomplete'},{preview_status:null},{stale:true}]) {
    plan=currentPlan(patch);await h.app.refresh();
    assert.doesNotMatch(texts(h.el('paper-plan-table')),/Planned/);
    assert.match(h.el('paper-plan-summary').textContent,/checking|incomplete|preview|outdated/i);
  }
});

test('operation labels distinguish preview sync execution and idle monitoring',async()=>{
  let data=status({monitor_running:true});const h=harness(()=>response(data));
  await h.app.refresh();assert.match(texts(h.el('paper-summary')),/Idle.*no open orders/);
  for(const [operation,label] of [['preview','Preparing preview'],['reconcile','Syncing broker'],['run','Executing plan']]){
    data=status({monitor_running:true});Object.assign(data.control,{busy:true,operation});
    await h.app.refresh();assert.ok(texts(h.el('paper-summary')).includes(label));
    assert.doesNotMatch(h.el('paper-readiness').textContent,/Follow its orders/);
  }
  data=status({monitor_running:false,activity:{pending_orders:2,working:true}});
  await h.app.refresh();assert.match(texts(h.el('paper-summary')),/Stopped/);
});

test('working order slots and final monitoring have distinct status labels',async()=>{
  const plan=currentPlan({state:'active',next_index:1});
  plan.plan.settings={max_working_orders:2};
  const data=status({current_plan:plan,activity:{pending_orders:2,working:true},monitor_running:true});
  data.control.state='manual';
  const h=harness(()=>response(data));await h.app.refresh();
  assert.match(texts(h.el('paper-summary')),/Waiting for an order slot/);
  plan.next_index=2;
  await h.app.refresh();
  assert.match(texts(h.el('paper-summary')),/Monitoring submitted orders/);
  data.control.state='paused';data.control.reason='Reconciliation needs review.';
  await h.app.refresh();
  assert.doesNotMatch(texts(h.el('paper-summary')),/Waiting for an order slot/);
  assert.match(h.el('paper-execution-message').textContent,/Reconciliation needs review/);
});

test('working order setting is typed and execution confirmation discloses the limit',async()=>{
  const data=status();data.control.settings.max_working_orders=3;
  const h=harness(()=>response(data));await h.app.refresh();
  const input=h.el('paper-setting-max_working_orders');
  assert.equal(input.step,'1');assert.equal(input.min,1);assert.equal(input.max,10);
  await h.app.mutate('run');
  assert.match(h.el('paper-confirm-description').textContent,/Up to 3 working orders.*reserve cash and estimated fees/);
  h.el('paper-confirm-cancel').events.click();
  input.value='4';input.events.change();
  await h.app.mutate('settings');
  const post=h.calls.find(([url,o])=>url.endsWith('/settings') && o.method==='POST');
  assert.deepEqual(JSON.parse(post[1].body),{settings:{max_working_orders:4}});
});

test('broker sync waits for current commands but remains available for unresolved orders', async () => {
  let data=status(); const h=harness(()=>response(data));
  for(const control of [{busy:true},{command:{name:'preview'}}]) {
    data=status();Object.assign(data.control,control);await h.app.refresh();
    assert.equal(h.el('paper-reconcile').disabled,true);
    await h.app.mutate('reconcile');
    assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
  }
  data=status({activity:{pending_orders:1,working:true},orders:[{state:'UNCERTAIN'}]});
  await h.app.refresh();assert.equal(h.el('paper-reconcile').disabled,false);
});

test('pause reasons remain visible while order permission is disabled and clear when execution resumes', async () => {
  let data=status(); data.permission.allowed=false;
  data.control.reason="'IB' object has no attribute 'cancelPositions'";
  const h=harness(()=>response(data)); await h.app.refresh();
  assert.equal(h.el('paper-execution-message').hidden,false);
  assert.match(h.el('paper-execution-message').textContent,/Last pause reason/);
  assert.match(h.el('paper-execution-message').textContent,/cancelPositions/);
  assert.match(h.el('paper-readiness').textContent,/disabled/);
  await h.app.refresh();
  assert.equal(h.el('paper-execution-message').hidden,false);
  data=status(); data.control.state='manual'; await h.app.refresh();
  assert.equal(h.el('paper-execution-message').hidden,true);
});

test('polling preserves the open approval until status finishes and the user confirms again', async () => {
  for(const action of ['run','arm']) {
    let hold=false,resolve;
    const data=status();data.control.state='running';
    const h=harness((url,opts)=>opts.method==='GET' && hold ? new Promise(done=>{resolve=done;}) : response(data));
    await h.app.refresh();await h.app.mutate(action);
    assert.equal(h.el('paper-confirm-dialog').open,true);
    const [id,poll]=[...h.timers.entries()].find(([,t])=>t.ms===60000);
    h.timers.delete(id);hold=true;poll.fn();
    assert.equal(h.el('paper-confirm-submit').disabled,true);
    assert.match(h.el('paper-confirm-submit').textContent,/Refreshing status/);
    await h.el('paper-confirm-submit').events.click();
    assert.equal(h.el('paper-confirm-dialog').open,true);
    assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
    hold=false;resolve(response(data));
    for(let i=0;i<12;i++)await Promise.resolve();
    assert.equal(h.el('paper-confirm-submit').disabled,false);
    assert.doesNotMatch(h.el('paper-confirm-submit').textContent,/Refreshing status/);
    assert.equal(h.el('paper-confirm-dialog').open,true);
    assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
    await h.el('paper-confirm-submit').events.click();
    assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,1);
    assert.equal(h.el('paper-confirm-dialog').open,false);
  }
});

test('failed refreshes retain last successful status time until recovery', async () => {
  let time=Date.UTC(2026,11,17,13),fail=false;
  const h=harness(()=>{if(fail)throw Error('offline');return response(status());},{now:()=>time});
  await h.app.refresh();const successful=new Date(time).toLocaleTimeString();
  assert.ok(h.el('paper-updated').textContent.includes(successful));
  fail=true;time+=60000;await h.app.refresh();
  assert.ok(h.el('paper-updated').textContent.includes(successful));
  assert.ok(!h.el('paper-updated').textContent.includes(new Date(time).toLocaleTimeString()));
  assert.match(h.el('paper-updated').textContent,/Reconnecting/);
  time+=60000;await h.app.refresh();assert.ok(h.el('paper-updated').textContent.includes(successful));
  fail=false;time+=60000;await h.app.refresh();
  assert.ok(h.el('paper-updated').textContent.includes(new Date(time).toLocaleTimeString()));
});

test('an initial failed read does not invent a successful update timestamp', async () => {
  const h=harness(()=>{throw Error('offline');});await h.app.refresh();
  assert.match(h.el('paper-updated').textContent,/Not updated yet/);
  assert.match(h.el('paper-updated').textContent,/Reconnecting/);
});

test('idle paused view has no recurring poll; global pending work uses five seconds then stops', async () => {
  let data=status({broker_connection:null}); const h=harness(()=>response(data)); await h.app.refresh();
  assert.equal(h.timers.size,0);
  data=status({broker_connection:null,activity:{pending_orders:2,active_cycles:0,working:true},orders:[{state:'FILLED'}]});
  await h.app.refresh();
  assert.deepEqual([...h.timers.values()].map(t=>t.ms),[5000]);
  data=status({broker_connection:null}); await h.app.refresh(); assert.equal(h.timers.size,0);
});

test('an armed idle schedule refreshes once per minute instead of five seconds', async () => {
  const data=status({broker_connection:null});data.control.state='running';const h=harness(()=>response(data));await h.app.refresh();
  assert.deepEqual([...h.timers.values()].map(t=>t.ms),[60000]);
});

test('manual selection hides schedule parameters and save submits manual mode', async () => {
  const h=harness();await h.app.refresh(); const mode=h.el('paper-setting-schedule_mode');
  mode.value='manual';mode.events.change();
  assert.equal(h.el('paper-schedule-fields').hidden,true);
  assert.equal(h.el('paper-run').disabled,true);
  assert.equal(h.el('paper-unsaved').hidden,false);
  await h.app.mutate('settings');
  const post=h.calls.find(([,o])=>o.method==='POST');
  assert.deepEqual(JSON.parse(post[1].body),{settings:{schedule_mode:'manual'}});
});

test('saved Manual mode keeps schedule control hidden and permits confirmed one-off runs', async () => {
  const data=status();data.control.settings.schedule_mode='manual';const h=harness(()=>response(data));await h.app.refresh();
  assert.equal(h.el('paper-arm').hidden,true);assert.equal(h.el('paper-arm').disabled,true);
  await h.app.mutate('run');assert.equal(h.el('paper-confirm-dialog').open,true);
  await h.el('paper-confirm-cancel').events.click();assert.equal(h.el('paper-confirm-dialog').open,false);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('confirmation becomes invalid when the execution revision changes', async () => {
  let data=status();data.control.revision=1;const h=harness(()=>response(data));await h.app.refresh();await h.app.mutate('run');
  data=status();data.control.revision=2;await h.app.refresh();await h.el('paper-confirm-submit').events.click();
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
  assert.match(h.el('paper-message').textContent,/state changed|no longer available/);
});

test('confirmation carries its original revision even if another tab changes unseen server state', async () => {
  let serverRevision=1;
  const h=harness((url,opts)=>{
    if(opts.method==='POST'){
      assert.equal(JSON.parse(opts.body).expected_revision,1);
      return {ok:false,status:409,json:async()=>({error:'This confirmation is stale.'})};
    }
    const data=status();data.control.revision=serverRevision;return response(data);
  });
  await h.app.refresh();await h.app.mutate('run');serverRevision=3;
  await h.el('paper-confirm-submit').events.click();
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,1);
  assert.match(h.el('paper-message').textContent,/confirmation is stale/);
});

test('every parameter has keyboard-accessible explanatory help', async () => {
  const h=harness();await h.app.refresh();
  const helpButtons=[]; for(const parent of ['mode','schedule','sizing','market','initial']){
    for(const field of h.el(`paper-${parent}-fields`).children){
      const info=field.children[0].children.find(n=>n.attrs['aria-controls']);
      assert.ok(info);helpButtons.push(info);
      const target=h.el(info.attrs['aria-controls']);assert.ok(target.textContent.length>40);assert.equal(target.hidden,true);
      info.events.click();assert.equal(target.hidden,false);assert.equal(info.attrs['aria-expanded'],'true');
      info.events.keydown({key:'Escape'});assert.equal(target.hidden,true);
    }
  }
  assert.equal(helpButtons.length,24);
});

test('hours are automatic without a selector and are explained before execution',async()=>{
  const data=status();data.control.settings={schedule_mode:'manual',trading_session:'auto'};
  const h=harness(()=>response(data));await h.app.refresh();
  assert.equal(h.elements.has('paper-setting-trading_session'),false);
  await h.app.mutate('run');
  assert.match(h.el('paper-confirm-description').textContent,/Trading hours are automatic/);
  assert.equal(h.el('paper-arm').disabled,true);
  assert.match(h.el('paper-session-badge').textContent,/Automatic/);
});

test('order hours stay attached to their own intent when the selected policy changes',async()=>{
  const order={id:'o1',cycle_id:'latest',row_index:0,symbol:'AAA',side:'BUY',quantity:7,filled:7,
    limit_price:100,state:'FILLED',trading_session:'extended'};
  const plan=currentPlan({orders:[order]});plan.plan.settings={trading_session:'extended'};
  const data=status({current_plan:plan,orders:[order]});data.control.settings.trading_session='regular';
  const h=harness(()=>response(data));await h.app.refresh();
  assert.match(texts(h.el('paper-plan-table')),/AAA.*Buy.*Extended/);
  assert.match(texts(h.el('paper-plan-table')),/BBB.*Sell.*Extended/);
  assert.match(texts(h.el('paper-history')),/Submitted orders.*Allowed hours.*AAA.*BUY.*Extended/);
  assert.match(h.el('paper-session-badge').textContent,/Automatic/);
});

test('manual run confirms identified account without typing and posts only after approval', async () => {
  const h = harness(); await h.app.refresh();
  assert.equal(h.el('paper-run').disabled, false);
  await h.app.mutate('run');
  assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 0);
  assert.equal(h.el('paper-confirm-dialog').open,true);
  assert.match(h.el('paper-confirm-description').textContent,/DU123/);
  await h.el('paper-confirm-submit').events.click();
  const post = h.calls.find(([, o]) => o.method === 'POST');
  assert.equal(post[0], '/api/paper-trading/run');
  assert.deepEqual(JSON.parse(post[1].body), {account: 'DU123',expected_revision:1,preview_id:'a'.repeat(32)});
  assert.equal(h.el('paper-confirm-dialog').open,false);
});

test('disabled execution explains environment permission without authorizing automatic trading', async () => {
  const data = status(); data.permission.allowed = false;
  const h = harness(() => response(data)); await h.app.refresh();
  assert.equal(h.el('paper-run').disabled, true);
  assert.match(h.el('paper-readiness').textContent, /Paper order access is disabled/);
  assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 0);
});

test('active one-off cycle disables starting another plan', async () => {
  const data = status(); data.control.state = 'manual'; data.control.last_cycle_id = 'cycle1';
  data.cycles = [{id: 'cycle1', state: 'active'}];
  const h = harness(() => response(data)); await h.app.refresh();
  assert.equal(h.el('paper-run').disabled, true);
  assert.equal(h.el('paper-arm').disabled, true);
  await h.app.mutate('run');
  assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 0);
});

test('verified DUR account appears in the header and can be confirmed', async () => {
  const data = status(); data.control.account = data.permission.account = 'DUR12345';
  const h = harness(() => response(data)); await h.app.refresh();
  assert.equal(h.el('paper-arm').disabled, false);
  assert.equal(h.el('paper-account').textContent,'DUR12345');
  await h.app.mutate('run'); assert.match(h.el('paper-confirm-description').textContent,/DUR12345/);
});

test('requires a current token and verified binding before confirming a schedule', async () => {
  const h = harness();
  assert.equal(h.el('paper-arm').disabled, true);
  await h.app.refresh();
  assert.equal(h.el('paper-arm').disabled, false);
  await h.app.mutate('arm');
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
  await h.el('paper-confirm-submit').events.click();
  const post = h.calls.find(([, o]) => o.method === 'POST');
  assert.equal(post[1].headers['X-Paper-Token'], 'secret');
  assert.deepEqual(JSON.parse(post[1].body), {account: 'DU123',expected_revision:1});
});
test('missing token or disabled environment blocks every write including direct calls', async () => {
  for (const data of [status({csrf_token: undefined}), status({permission: {allowed: false, account: 'DU123'}})]) {
    const h = harness(() => response(data)); await h.app.refresh();
    await h.app.mutate('arm'); await h.app.mutate('run');
    assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 0);
  }
});
test('one in-flight mutation, no automatic retry, explicit uncertain outcome', async () => {
  let reject;
  const h = harness((url, opts) => opts.method === 'POST' ? new Promise((_, no) => { reject = no; }) : response(status()));
  await h.app.refresh();
  const pending = h.app.mutate('preview'); await h.app.mutate('preview');
  reject(new Error('offline')); await pending;
  assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 1);
  assert.match(h.el('paper-message').textContent, /uncertain|unknown/i);
});
test('hiding aborts reads and ignores stale responses; visible polling is read-only', async () => {
  let resolve, signal;
  const h = harness((url, opts) => { signal = opts.signal; return new Promise(ok => { resolve = ok; }); });
  const pending = h.app.refresh();
  h.document.hidden = true; h.app.syncVisibility();
  assert.equal(signal.aborted, true);
  resolve(response(status())); await pending;
  assert.equal(h.el('paper-arm').disabled, true);
  assert.equal(h.timers.size, 0);
  assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 0);
});
test('renders untrusted text safely and pages histories without executing trades', async () => {
  const hostile = '<img src=x onerror=alert(1)>';
  const h = harness(() => response(status({orders: [{symbol: hostile, state: 'uncertain'}], events: [{message: hostile}], total_orders: 101})));
  await h.app.refresh();
  assert.ok(texts(h.el('paper-history')).includes(hostile));
  await h.el('paper-next').events.click();
  assert.ok(h.calls.at(-1)[0].includes('offset=50'));
  assert.ok(h.calls.every(([, opts]) => opts.method !== 'POST'));
});
test('settings preserve dirty edits across polls and submit typed patch', async () => {
  const h = harness(); await h.app.refresh();
  const field = h.el('paper-setting-interval_minutes'); field.value = '60'; field.events.input();
  await h.app.refresh(); assert.equal(field.value, '60');
  await h.app.mutate('settings');
  const post = h.calls.find(([, o]) => o.method === 'POST');
  assert.equal(JSON.parse(post[1].body).settings.interval_minutes, 60);
});
test('account changes cancel confirmation; failures disable writes and back off', async () => {
  let data = status(), fail = false;
  const h = harness(() => { if (fail) throw new Error('offline'); return response(data); });
  await h.app.refresh(); await h.app.mutate('run');
  assert.equal(h.el('paper-confirm-dialog').open,true);
  data = status({permission: {allowed: true, account: 'DU456'}, control: {account: 'DU456', settings: {}}});
  await h.app.refresh(); assert.equal(h.el('paper-confirm-dialog').open, false);
  await h.el('paper-confirm-submit').events.click();
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
  fail = true; await h.app.refresh();
  assert.equal(h.el('paper-preview').disabled, true);
  assert.ok([...h.timers.values()].some(t => t.ms >= 10000));
});
test('returning during an aborted command reloads current status after settlement', async () => {
  let finish;
  const h = harness((url, opts) => opts.method === 'POST' ? new Promise(ok => { finish = ok; }) : response(status()));
  await h.app.refresh();
  const pending = h.app.mutate('preview');
  h.document.hidden = true; h.app.syncVisibility();
  h.document.hidden = false; h.app.syncVisibility();
  finish(response({})); await pending;
  assert.equal(h.calls.filter(([, o]) => o.method === 'GET').length, 2);
  assert.equal(h.el('paper-preview').disabled, false);
});
test('navigation aborts pending read and reentry starts exactly one fresh read', async () => {
  let finish;
  const h = harness(() => new Promise(ok => { finish = ok; }));
  const pending = h.app.refresh();
  h.el('paper-trading').active = false; h.app.syncVisibility();
  finish(response(status())); await pending;
  h.el('paper-trading').active = true; h.app.syncVisibility(); h.app.syncVisibility();
  assert.equal(h.calls.length, 2);
  finish(response(status())); await Promise.resolve(); await Promise.resolve();
});
test('hung reads expire at ten seconds, abort, disable writes and back off', async () => {
  let hung = false, signal;
  const h = harness((url, opts) => { signal = opts.signal; return hung ? new Promise(() => {}) : response(status()); });
  await h.app.refresh(); hung = true;
  const pending = h.app.refresh();
  const deadline = [...h.timers.entries()].find(([, t]) => t.ms === 10000);
  assert.ok(deadline, 'read has a 10-second deadline');
  h.timers.delete(deadline[0]); deadline[1].fn();
  await pending;
  assert.equal(signal.aborted, true);
  assert.equal(h.el('paper-preview').disabled, true);
  assert.match(h.el('paper-message').textContent, /timed out/i);
  assert.deepEqual([...h.timers.values()].map(t => t.ms), [10000]);
});
test('mutation deadline gives unknown outcome and refreshes without retrying', async () => {
  let signal;
  const h = harness((url, opts) => {
    if (opts.method === 'POST') { signal = opts.signal; return new Promise(() => {}); }
    return response(status({broker_connection:null}));
  });
  await h.app.refresh();
  const pending = h.app.mutate('preview');
  const deadline = [...h.timers.entries()].find(([, t]) => t.ms === 20000);
  assert.ok(deadline, 'mutation has a 20-second deadline');
  h.timers.delete(deadline[0]); deadline[1].fn(); await pending;
  assert.equal(signal.aborted, true);
  assert.match(h.el('paper-message').textContent, /unknown|uncertain/i);
  assert.equal(h.calls.filter(([, o]) => o.method === 'POST').length, 1);
  assert.equal(h.calls.filter(([, o]) => o.method === 'GET').length, 2);
  assert.deepEqual([...h.timers.values()].map(t => t.ms), []);
});
test('settle and hide clean deadlines; stale callbacks cannot abort a newer request', async () => {
  let finish;
  const h = harness(() => new Promise(ok => { finish = ok; }));
  const first = h.app.refresh();
  const oldDeadline = [...h.timers.values()].find(t => t.ms === 10000);
  assert.ok(oldDeadline);
  h.document.hidden = true; h.app.syncVisibility();
  assert.equal(h.timers.size, 0);
  await first;
  h.document.hidden = false;
  const second = h.app.refresh(), newerSignal = h.calls.at(-1)[1].signal;
  oldDeadline.fn();
  assert.equal(newerSignal.aborted, false);
  finish(response(status({broker_connection:null}))); await second;
  assert.deepEqual([...h.timers.values()].map(t => t.ms), []);
});
test('server monitor status distinguishes idle, stopped and unavailable', async () => {
  let monitor = true;
  const h = harness(() => response(status({monitor_running: monitor})));
  await h.app.refresh(); assert.match(texts(h.el('paper-summary')), /Order monitor Idle/);
  monitor = false; await h.app.refresh(); assert.match(texts(h.el('paper-summary')), /Order monitor Stopped/);
  monitor = undefined; await h.app.refresh(); assert.match(texts(h.el('paper-summary')), /Order monitor Unavailable/);
});
test('deadline also bounds hung response JSON parsing and ignores late old data', async () => {
  let resolveBody, first = true;
  const h = harness(() => {
    if (first) { first = false; return {ok: true, json: () => new Promise(ok => { resolveBody = ok; })}; }
    return response(status({control: {state: 'new-current-state', account: 'DU123', settings: {}}}));
  });
  const pending = h.app.refresh(); await Promise.resolve(); await Promise.resolve();
  const [id, deadline] = [...h.timers.entries()].find(([, t]) => t.ms === 10000);
  h.timers.delete(id); deadline.fn(); await pending;
  await h.app.refresh();
  resolveBody(status({control: {state: 'old-state', account: 'DU123', settings: {}}}));
  await Promise.resolve(); await Promise.resolve();
  assert.match(texts(h.el('paper-summary')), /new-current-state/);
  assert.doesNotMatch(texts(h.el('paper-summary')), /old-state/);
});
test('hiding a hung mutation clears its deadline and stale callback cannot abort reentry', async () => {
  let hungRead = false;
  const h = harness((url, opts) => opts.method === 'POST' || hungRead ? new Promise(() => {}) : response(status()));
  await h.app.refresh();
  const pending = h.app.mutate('preview');
  const oldDeadline = [...h.timers.values()].find(t => t.ms === 20000);
  h.document.hidden = true; h.app.syncVisibility();
  assert.equal(h.timers.size, 0); await pending;
  hungRead = true; h.document.hidden = false; h.app.syncVisibility();
  const currentSignal = h.calls.at(-1)[1].signal;
  oldDeadline.fn(); assert.equal(currentSignal.aborted, false);
  h.document.hidden = true; h.app.syncVisibility();
});

test('missing quote progress during preparation and execution keeps pause available',async()=>{
  const data=status({activity:{working:true,pending_orders:0,active_cycles:1},monitor_running:true});
  const reason='Fresh real-time bid/ask receipt evidence unavailable (missing sides: bid,ask; market data type: 1)';
  data.control.preparation={status:'running',quote_waits:[{symbol:'BKNG',attempt:1,limit:3,reason}]};
  const h=harness(()=>response(data));await h.app.refresh();
  assert.match(texts(h.el('paper-summary')),/BKNG quote retry 1 of 3/);
  assert.match(h.el('paper-readiness').textContent,/missing sides: bid,ask/);
  assert.ok([...h.timers.values()].some(t=>t.ms===1000));
  data.control.state='manual';data.control.preparation.status='complete';
  data.current_plan={id:'cycle',state:'active',next_index:1,created_at:'2026-12-29T17:29:14Z',
    plan:{settings:{quote_retries:3},rows:[{symbol:'BKNG',action:'Add'}]},checks:{'0':{quote_attempts:1}},
    quote_retries:[{symbol:'BKNG',row_index:0,quote_attempts:2,retry_at:'2026-12-29T17:29:22Z',reason}]};
  await h.app.refresh();
  assert.match(texts(h.el('paper-summary')),/BKNG quote retry 2 of 3.*Idle.*no open orders/);
  assert.match(texts(h.el('paper-plan-table')),/Waiting for quote.*Quote retry 2 of 3 due.*missing sides/);
  assert.equal(h.el('paper-pause').disabled,false);
  assert.equal(h.el('paper-stop').disabled,false);
  data.current_plan.state='completed';
  data.current_plan.blocked=[{row_index:0,reason:reason+' Quote unavailable after 3 retries.'}];
  await h.app.refresh();
  assert.match(texts(h.el('paper-plan-table')),/Blocked.*Quote unavailable after 3 retries/);
  assert.doesNotMatch(texts(h.el('paper-summary')),/quote retry/);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('quote settings can be disabled independently of broker and spread retries',async()=>{
  const data=status();
  Object.assign(data.control.settings,{quote_retries:3,quote_retry_seconds:2,quote_timeout_seconds:5});
  const h=harness(()=>response(data));await h.app.refresh();
  await h.app.mutate('run');
  assert.match(h.el('paper-confirm-description').textContent,/3 extra quote requests per symbol.*2 seconds/);
  h.el('paper-confirm-cancel').events.click();
  for(const [key,val] of [['quote_retries','0'],['quote_retry_seconds','4'],['quote_timeout_seconds','7']]){
    const f=h.el('paper-setting-'+key);
    assert.equal(f.step,'1');f.value=val;f.events.input();
  }
  await h.app.mutate('settings');
  const post=h.calls.find(([,o])=>o.method==='POST');
  assert.deepEqual(JSON.parse(post[1].body).settings,{quote_retries:0,quote_retry_seconds:4,quote_timeout_seconds:7});
});

test('sale-dependent preview and settled cash wait explain the buy without showing an open order',async()=>{
  const data=workflowData();
  data.monitor_running=true;
  const plan=data.current_plan;
  plan.plan.rows=[{symbol:'SGOV',action:'Trim'},{symbol:'ORCL',action:'Add'}];
  plan.preview_results=[{row_index:0,state:'planned',side:'SELL',quantity:4},
    {row_index:1,state:'blocked',funding_sales:['SGOV'],reason:'Only $217.00 usable.'}];
  const h=harness(()=>response(data)); await h.app.refresh();
  assert.match(texts(h.el('paper-plan-table')),/Needs sale proceeds.*confirmed proceeds from SGOV.*217/);
  assert.match(h.el('paper-preview-detail').textContent,/1 dependent on sale proceeds/);
  await h.app.mutate('run');
  assert.match(h.el('paper-confirm-description').textContent,/30-second balance/);
  h.el('paper-confirm-cancel').events.click();
  data.control.state='manual';
  data.activity={working:true,pending_orders:0,active_cycles:1};
  Object.assign(plan,{state:'active',next_index:2, funding_waits:[
    {row_index:1,retry_at:'2026-12-31T15:10:00Z',awaiting_sale:[0],reason:'Waiting for sale confirmation (SGOV).'}]});
  await h.app.refresh();
  assert.match(texts(h.el('paper-summary')),/Waiting for sale confirmation/);
  assert.match(texts(h.el('paper-plan-table')),/Waiting for sale.*SGOV/);
  assert.doesNotMatch(texts(h.el('paper-plan-table')),/Next balance check/);
  Object.assign(plan.funding_waits[0],{awaiting_sale:[],reason:'SGOV filled. Only $216.56 usable.'});
  await h.app.refresh();
  assert.match(texts(h.el('paper-summary')),/Waiting for usable cash.*no open orders/);
  assert.match(texts(h.el('paper-plan-table')),/Waiting for funds.*Next balance check.*SGOV filled.*216.56/);
  assert.match(h.el('paper-plan-note').textContent,/Pause to stop waiting/);
  assert.equal(h.el('paper-pause').disabled,false);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('allocation stays visible through a funding block and never replaces an actual order',async()=>{
  const data=workflowData(), plan=data.current_plan;
  const row={symbol:'STK',action:'Add',suggested_share_count:7,executable_action_amount:700};
  plan.plan.rows=[row];
  plan.preview_results=[{row_index:0,state:'blocked',funding_sales:['BILL'],reason:'Insufficient cash.'}];
  plan.checks={'0':{quote:{trading_session:'regular'},funding:{affordable_shares:2,limit_price:101,budget:250,minimum:300}}};
  const h=harness(()=>response(data));
  const table=()=>texts(h.el('paper-plan-table'));
  for (const state of ['preview','active','completed']) {
    plan.state=state;
    plan.funding_waits=state==='active'?[{row_index:0,reason:'Checking balance.',retry_at:data.server_time}]:[];
    plan.blocked=state==='completed'?[{row_index:0,reason:'Insufficient cash.'}]:[];
    await h.app.refresh();
    assert.match(table(),/STK.*7 planned.*2 affordable.*\$700\.00.*\$101\.00.*checked/i);
    assert.match(table(),/7 shares.*\$707\.00.*\$457\.00 short/);
    assert.match(table(),/3 shares.*\$303\.00.*\$53\.00 short/);
  }
  plan.orders=[{id:'one',cycle_id:plan.id,row_index:0,symbol:'STK',side:'BUY',state:'FILLED',quantity:4,limit_price:102,filled:4}];
  await h.app.refresh();
  assert.match(table(),/STK.*4.*7 planned.*\$408\.00.*\$102\.00.*4.*Filled/);
  assert.doesNotMatch(table(),/affordable|short|checked/i);
  plan.orders=[]; delete row.suggested_share_count;delete row.executable_action_amount;
  await h.app.refresh();
  assert.doesNotMatch(table(),/7 planned|\$700\.00/);
});

test('final balance check supersedes preview estimates for waits and terminal blocks',async()=>{
  const data=workflowData(), plan=data.current_plan;
  plan.plan.rows=[{symbol:'AAA',action:'Add',suggested_share_count:6,executable_action_amount:600}];
  plan.checks={'0':{stage:'complete',quote:{trading_session:'regular'}}};
  const block={row_index:0,reason:'Balance changed',retry_at:data.server_time,
    funding:{affordable_shares:2,limit_price:101,budget:249,minimum:300}};
  const h=harness(()=>response(data));
  const row=()=>texts(h.el('paper-plan-table').children[1].children[0]);
  for (const state of ['active','completed']) {
    plan.state=state;
    plan.funding_waits=state==='active'?[block]:[];
    plan.blocked=state==='completed'?[block]:[];
    await h.app.refresh();
    assert.match(row(),/6 planned.*2 affordable.*\$600\.00.*\$101\.00.*last checked/);
    assert.match(row(),/Minimum trade.*\$303\.00.*\$54\.00 short/);
    assert.doesNotMatch(row(),/9,309\.30|100\.10/);
  }
  delete plan.plan.rows[0].executable_action_amount;
  await h.app.refresh();
  assert.doesNotMatch(row(),/9,309\.30/);
  plan.orders=[{id:'one',cycle_id:plan.id,row_index:0,symbol:'AAA',side:'BUY',state:'PARTIAL',quantity:5,limit_price:102,filled:1}];
  await h.app.refresh();
  assert.match(row(),/5.*6 planned.*\$510\.00.*\$102\.00.*1.*Partially filled/);
  assert.doesNotMatch(row(),/affordable|short|checked/i);
});

test('cash shortfall includes any unfunded reserve, buffer and fee',async()=>{
  const data=workflowData(), plan=data.current_plan;
  plan.plan.rows=[{symbol:'AAA',action:'Add',suggested_share_count:6,executable_action_amount:600}];
  plan.preview_results=[{row_index:0,state:'blocked',reason:'No available cash.'}];
  plan.checks={'0':{funding:{affordable_shares:0,limit_price:100,minimum:300,budget:0,
    cash:500,settled_cash:50,available_funds:1000,reserve_and_commitments:30,buffer:100,fee:1}}};
  const h=harness(()=>response(data));await h.app.refresh();
  const text=texts(h.el('paper-plan-table'));
  assert.match(text,/6 planned.*0 affordable/);
  assert.match(text,/Action plan.*\$681\.00 short/);
  assert.match(text,/Minimum trade.*\$381\.00 short/);
  plan.checks['0'].funding.cash_ceiling=120;
  plan.checks['0'].cash_policy={cash_ceiling:120,verified_proceeds:70,protected_cash:100,
                                commitments:30,fee:1,budget:0};
  await h.app.refresh();
  const updated=texts(h.el('paper-plan-table'));
  assert.match(updated,/Minimum trade.*\$311\.00 short/);
  assert.match(updated,/No Borrowing.*Verified sales \$70\.00.*Eligible cash \$120\.00.*Buy budget \$0\.00/);
});

test('exact minimum at a decimal limit does not require an extra share',async()=>{
  const data=workflowData(), plan=data.current_plan;
  plan.plan.rows=[{symbol:'AAA',action:'Add',suggested_share_count:20,executable_action_amount:408}];
  plan.preview_results=[{row_index:0,state:'blocked',reason:'Insufficient cash.'}];
  plan.checks={'0':{funding:{affordable_shares:14,limit_price:20.40,minimum:306,budget:300}}};
  const h=harness(()=>response(data));await h.app.refresh();
  assert.match(texts(h.el('paper-plan-table')),/Minimum trade.*15 shares.*\$306\.00.*\$6\.00 short/);
});

test('a later spread block does not show the old preview size as an order',async()=>{
  const data=workflowData(), plan=data.current_plan;
  plan.plan.rows=[{symbol:'AAA',action:'Add',suggested_share_count:95,executable_action_amount:9500}];
  plan.state='completed';
  plan.blocked=[{row_index:0,reason:'Spread too wide'}];
  const h=harness(()=>response(data));await h.app.refresh();
  const text=texts(h.el('paper-plan-table'));
  assert.match(text,/95 planned.*\$9,500\.00.*Blocked/);
  assert.doesNotMatch(text,/9,309\.30|100\.10/);
});

test('spread wait shows the check number and due time without creating working orders',async()=>{
  const data=status({activity:{working:true,pending_orders:0,active_cycles:1},monitor_running:true});
  data.control.state='manual';
  data.current_plan={id:'cycle',state:'active',next_index:1,created_at:'2026-12-29T16:38:47Z',
    plan:{settings:{spread_retries:2},rows:[{symbol:'INOD',action:'Add'}]},
    checks:{'0':{spread_pct:.7645,max_spread_pct:.5,previous_spreads:[{checked_at:'2026-12-29T16:39:00Z',reason:'Earlier wide spread'}]}},
    spread_retries:[{row_index:0,attempt:2,retry_at:'2026-12-29T16:43:00Z',reason:'Spread too wide'}]};
  const h=harness(()=>response(data));await h.app.refresh();
  assert.match(texts(h.el('paper-summary')),/Waiting for spread checks.*Idle.*no open orders/);
  assert.match(texts(h.el('paper-plan-table')),/Waiting for spread.*Recheck 2 of 2 due.*Spread too wide.*Earlier wide spread/);
  assert.equal(h.el('paper-run').disabled,true);
  assert.equal(h.el('paper-pause').disabled,false);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('spread settings support explicit opt-in and clearing the regular override',async()=>{
  const data=status();
  Object.assign(data.control.settings,{regular_max_spread_pct:.8,spread_retries:2,spread_retry_minutes:3});
  const h=harness(()=>response(data));await h.app.refresh();
  await h.app.mutate('run');
  assert.match(h.el('paper-confirm-description').textContent,/Regular hours spread limit 0\.8%/);
  assert.match(h.el('paper-confirm-description').textContent,/2 extra checks per trade, 3 min apart.*automatically/);
  h.el('paper-confirm-cancel').events.click();
  const field=key=>h.el('paper-setting-'+key);
  assert.equal(field('spread_retries').step,'1');
  for(const [key,val] of [['regular_max_spread_pct',''],['spread_retries','0'],['spread_retry_minutes','4']]){
    field(key).value=val;field(key).events.input();
  }
  await h.app.mutate('settings');
  const post=h.calls.find(([,o])=>o.method==='POST');
  assert.deepEqual(JSON.parse(post[1].body).settings,{regular_max_spread_pct:null,spread_retries:0,spread_retry_minutes:4});
});

test('broker read recovery displays current progress without disabling local stop or submitting',async()=>{
  const data=status();
  data.control.state='manual';
  data.control.snapshot_retry={revision:1,attempt:2,limit:3,context:'Before submitting CRM',reason:'TWS timed out while reading positions.'};
  const h=harness(()=>response(data));await h.app.refresh();
  assert.match(texts(h.el('paper-summary')),/Broker retry 2 of 3/);
  assert.match(h.el('paper-readiness').textContent,/CRM.*timed out.*positions.*Retrying broker snapshot 2 of 3/);
  assert.equal(h.el('paper-reconcile').disabled,true);
  assert.equal(h.el('paper-run').disabled,true);
  assert.equal(h.el('paper-stop').disabled,false);
  assert.equal(h.el('paper-pause').disabled,false);
  assert.ok([...h.timers.values()].some(t=>t.ms===1000));
  data.control.revision++;data.control.state='paused';await h.app.refresh();
  assert.doesNotMatch(texts(h.el('paper-summary')),/Broker retry/);
  assert.doesNotMatch(h.el('paper-readiness').textContent,/Retrying/);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('broker retries are separate from minute-based spread checks and can be disabled',async()=>{
  const data=status();
  Object.assign(data.control.settings,{snapshot_retries:3,snapshot_retry_seconds:2,spread_retries:2,spread_retry_minutes:4});
  const h=harness(()=>response(data));await h.app.refresh();
  await h.app.mutate('run');
  assert.match(h.el('paper-confirm-description').textContent,/broker read may retry up to 3 times.*2 extra checks per trade, 4 min/);
  h.el('paper-confirm-cancel').events.click();
  for(const [key,val] of [['snapshot_retries','0'],['snapshot_retry_seconds','7']]){
    const f=h.el('paper-setting-'+key);
    assert.equal(f.step,'1');f.value=val;f.events.input();
  }
  await h.app.mutate('settings');
  const post=h.calls.find(([,o])=>o.method==='POST');
  assert.deepEqual(JSON.parse(post[1].body).settings,{snapshot_retries:0,snapshot_retry_seconds:7});
});
const completedExecutionStatus=()=>{
  const data=status(), plan=data.current_plan;
  data.control.revision=2;
  data.control.operation_receipts.preview.revision=0;
  data.control.reason='Manual paper cycle completed; automatic trading remains off.';
  data.control.settings.schedule_mode='manual';
  Object.assign(plan,{state:'completed',next_index:2,blocked:[],orders:[],interruption_reason:null});
  plan.plan={account:'DU123',rows:[{symbol:'NU'},{symbol:'SGOV'}]};
  plan.orders=plan.plan.rows.map((r,i)=>({symbol:r.symbol,cycle_id:plan.id,account:'DU123',
    row_index:i,state:'FILLED',quantity:10+i,filled:10+i}));
  data.activity={pending_orders:0,active_cycles:0,working:false};
  return data;
};

test('all filled manual cycle displays Completed through refresh and history pagination until next preview',async()=>{
  let data=completedExecutionStatus();
  const h=harness(()=>response(data));await h.app.refresh();
  assert.match(texts(h.el('paper-summary')),/Execution Completed/);
  assert.equal(h.el('paper-preview-status').textContent,'Executed');
  assert.equal(h.el('paper-execution-message').hidden,true);
  assert.match(h.el('paper-readiness').textContent,/All orders filled/);
  assert.doesNotMatch(h.el('paper-readiness').textContent,/expire|paused|Run Preview plan before Execute/);
  assert.equal(h.el('paper-run').disabled,true);
  assert.equal(h.el('paper-preview').disabled,false);
  assert.match(h.el('paper-mode-summary').textContent,/Schedule off/);
  // The current cycle contains complete order evidence even on another history page.
  data.orders=[{state:'FILLED',cycle_id:'older'}];data.cycles=[];
  data.server_time='2026-12-17T12:00:00Z';
  data.control.reason='Broker sync completed; execution remains paused.';
  await h.app.refresh();assert.match(texts(h.el('paper-summary')),/Execution Completed/);
  const reloaded=harness(()=>response(data));await reloaded.app.refresh();
  assert.match(texts(reloaded.el('paper-summary')),/Execution Completed/);
  data.control.operation='preview';data.control.busy=true;
  data.control.operation_receipts.preview={id:'p2',status:'running'};
  await h.app.refresh();assert.doesNotMatch(texts(h.el('paper-summary')),/Execution Completed/);
  assert.match(texts(h.el('paper-summary')),/Preparing preview/);
  data=status();await h.app.refresh();
  assert.doesNotMatch(texts(h.el('paper-summary')),/Execution Completed/);
  assert.equal(h.calls.filter(([,o])=>o.method==='POST').length,0);
});

test('completion never conceals pauses, incomplete fills, blocked rows or missing evidence',async()=>{
  const changes=[
    d=>d.control.revision++,
    d=>d.control.cancel_requested=true,
    d=>d.control.baseline_recovery={id:'review'},
    d=>d.control.order_resolution_conflict=true,
    d=>d.control.order_resolution_requires_preview=true,
    d=>d.current_plan.blocked=[{row_index:0,reason:'Quote unavailable'}],
    d=>d.current_plan.interruption_reason='Broker disconnected',
    d=>d.current_plan.orders[0].state='REJECTED',
    d=>d.current_plan.orders[0].state='CANCELLED',
    d=>d.current_plan.orders[0].state='REVIEWED_NOT_EXECUTED',
    d=>d.current_plan.orders[0].state='UNCERTAIN',
    d=>d.current_plan.orders[0].filled--,
    d=>d.current_plan.orders[0].quantity=0,
    d=>d.current_plan.orders.pop(),
    d=>d.current_plan.orders[1].row_index=0,
    d=>d.current_plan.orders[0].account='DU999',
    d=>d.current_plan.orders[0].cycle_id='older',
    d=>d.current_plan.next_index=1,
    d=>d.current_plan.state='active',
    d=>d.current_plan.plan.rows=[],
    d=>d.current_plan.orders=undefined,
    d=>d.current_plan.revision=undefined,
    d=>d.control.operation_receipts.preview.revision=undefined,
    d=>d.control.operation_receipts.preview.revision=-1,
    d=>d.control.operation_receipts.preview.revision='0',
    d=>d.control.operation_receipts.preview={id:'p2',status:'failed'},
    d=>d.activity={pending_orders:1,working:true},
  ];
  for(const change of changes){
    const data=completedExecutionStatus();change(data);
    const h=harness(()=>response(data));await h.app.refresh();
    assert.doesNotMatch(texts(h.el('paper-summary')),/Execution Completed/,String(change));
    assert.notEqual(h.el('paper-preview-status').textContent,'Executed',String(change));
  }
});

test('starting a new preview immediately replaces Completed while the request is in flight',async()=>{
  const data=completedExecutionStatus();let release;
  const h=harness((url,opts)=>opts.method==='POST'?new Promise(resolve=>{release=resolve;}):response(data));
  await h.app.refresh();assert.equal(h.el('paper-execution-status').textContent,'Completed');
  const pending=h.app.mutate('preview');
  assert.equal(h.el('paper-execution-status').textContent,'Preparing preview');
  assert.notEqual(h.el('paper-preview-status').textContent,'Executed');
  release({ok:true,status:202,json:async()=>({})});await pending;
  assert.notEqual(h.el('paper-execution-status').textContent,'Completed');
});


test('pausing after a scheduled execution never reports successful manual completion',async()=>{
  const data=completedExecutionStatus();
  // Executing a preview with the schedule on does not advance its revision.
  // A subsequent explicit Pause advances controls by one, just as completion
  // does for a manual run. The preview receipt distinguishes the two paths.
  data.control.settings.schedule_mode='daily';
  data.control.operation_receipts.preview.revision=data.current_plan.revision;
  data.control.reason='Paused locally; open orders continue to be monitored.';
  const h=harness(()=>response(data));await h.app.refresh();
  assert.equal(h.el('paper-execution-status').textContent,'Paused');
  assert.equal(h.el('paper-execution-message').hidden,false);
  assert.match(h.el('paper-execution-message').textContent,/Paused locally/);
  assert.notEqual(h.el('paper-preview-status').textContent,'Executed');
});


test('Pause replaces Completed immediately while its request is in flight',async()=>{
  const data=completedExecutionStatus();let release;
  const h=harness((url,opts)=>opts.method==='POST'?new Promise(resolve=>{release=resolve;}):response(data));
  await h.app.refresh();assert.equal(h.el('paper-execution-status').textContent,'Completed');
  const pending=h.app.mutate('pause');
  assert.equal(h.el('paper-execution-status').textContent,'Pausing execution');
  assert.notEqual(h.el('paper-preview-status').textContent,'Executed');
  data.control.revision++;
  data.control.reason='Paused locally; open orders continue to be monitored.';
  release({ok:true,status:200,json:async()=>({})});await pending;
  assert.equal(h.el('paper-execution-status').textContent,'Paused');
  assert.equal(h.el('paper-execution-message').hidden,false);
});

test('manual execution with a configured daily schedule still displays Completed with schedule off',async()=>{
  const data=completedExecutionStatus();data.control.settings.schedule_mode='daily';
  const h=harness(()=>response(data));await h.app.refresh();
  assert.equal(h.el('paper-execution-status').textContent,'Completed');
  assert.match(h.el('paper-mode-summary').textContent,/Schedule off/);
});
