const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync('static/evaluation_archive.js', 'utf8');
function element(tag) {
  return {tag, children: [], textContent: '', append(...items) {this.children.push(...items);},
    appendChild(item) {this.children.push(item);}, replaceChildren() {this.children = [];},
    setAttribute(k,v) {this[k]=v;}};
}
function flatten(e) {return typeof e === 'string' ? e : e.textContent + e.children.map(flatten).join('');}
test('changing companies ignores an older archive response', async () => {
  const host = element('details');
  const pending = {};
  const ctx = {document: {getElementById: () => host, createElement: element},
    fetch: url => new Promise(resolve => {pending[url] = resolve;})};
  vm.runInNewContext(source,ctx);
  const first = ctx.EvaluationArchive.showCompany('NVDA',1);
  const second = ctx.EvaluationArchive.showCompany('MU',2);
  pending['/api/evaluations/MU']({ok:true,json:async()=>({accepted_versions:{},evaluations:[]})});
  await second;
  const text = flatten(host);
  pending['/api/evaluations/NVDA']({ok:true,json:async()=>({accepted_versions:{'1':{run_id:'wrong',components:{}}},evaluations:[]})});
  await first;
  assert.equal(flatten(host),text);
  assert.match(text,/No verified accepted document set/);
});
test('shows selected version references and encodes download URLs', async () => {
  const host = element('details');
  const ctx = {document:{getElementById:()=>host,createElement:element},fetch:async()=>({ok:true,json:async()=>({
    accepted_versions:{'1':{run_id:'run1',components:{report:{run_id:'run1',path:'report.md'}}}},
    evaluations:[{run_id:'run1',status:'accepted',saved_version_id:1,files:{'report.md':{path:'report.md',bytes:12}}}]
  })})};
  vm.runInNewContext(source,ctx);
  await ctx.EvaluationArchive.showCompany('NVDA',1);
  assert.match(flatten(host),/Accepted base version documents: run1/);
  const links = [];
  const walk = e => {if(e?.tag==='a') links.push(e);for(const child of e?.children||[]) walk(child);};
  walk(host);
  assert.equal(links.length,2);
  assert.equal(links[0].href,'/api/evaluations/NVDA/run1/files/report.md?download=1');
});
test('shows a historical cutoff as the original date without inventing a time', async () => {
  const host = element('details');
  const ctx = {document:{getElementById:()=>host,createElement:element},fetch:async()=>({ok:true,json:async()=>({
    accepted_versions:{},
    evaluations:[{run_id:'SHOP_20261214_full_926',status:'historical',historical:true,
      research_cutoff:'2026-12-14',research_cutoff_precision:'date',files:{}}]
  })})};
  vm.runInNewContext(source,ctx);
  await ctx.EvaluationArchive.showCompany('SHOP',1003);
  assert.match(flatten(host),/No verified accepted document set/);
  assert.ok(flatten(host).includes('Research cutoff: 2026-12-14 (date only)'));
  assert.doesNotMatch(flatten(host),/2026-12-14T00:00/);
});
