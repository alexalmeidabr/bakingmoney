const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync('static/app.js','utf8');
const html=fs.readFileSync('static/index.html','utf8');
const css=fs.readFileSync('static/styles.css','utf8');
function fn(name){
  const start=source.indexOf(`function ${name}(`);
  const next=source.indexOf('\nfunction ',start+1), asynchronous=source.indexOf('\nasync function ',start+1);
  return source.slice(start,Math.min(...[next,asynchronous,source.length].filter(n=>n>start)));
}
function el(){return {textContent:'',hidden:false,dataset:{},attributes:{},children:[],
  setAttribute(name,value){this.attributes[name]=value;},replaceChildren(){this.children=[];},appendChild(child){this.children.push(child);}};}

test('heading badge follows selected rating, clears while loading and uses safe text for unknown labels',()=>{
  const title=el(),badge=el();
  const ctx=vm.createContext({analysisDetailTitle:title,analysisRatingBadgeEl:badge});
  vm.runInContext(fn('renderAnalysisCompanyHeading'),ctx);
  ctx.renderAnalysisCompanyHeading('MU',{rating:'Buy'});
  assert.equal(title.textContent,'Analysis: MU'); assert.equal(badge.textContent,'Buy');
  assert.equal(badge.dataset.rating,'buy'); assert.equal(badge.hidden,false);
  ctx.renderAnalysisCompanyHeading('TEST');
  assert.equal(title.textContent,'Analysis: TEST'); assert.equal(badge.hidden,true); assert.equal(badge.textContent,'');
  ctx.renderAnalysisCompanyHeading('TEST',{rating:'Strong Sell'});
  assert.equal(badge.dataset.rating,'strong-sell');
  ctx.renderAnalysisCompanyHeading('TEST',{});
  assert.equal(badge.textContent,'Pending data');
  ctx.renderAnalysisCompanyHeading('TEST',{rating:'<img onerror=bad>'});
  assert.equal(badge.textContent,'<img onerror=bad>');
});

test('Rating Criteria content is version-specific and never retains the previous version when unavailable',()=>{
  const content=el(),meta=el(),calls=[];
  const ctx=vm.createContext({analysisDetailState:{symbol:'MU',versions:[{id:2,version_number:20}]},
    analysisDetailRatingTabEl:el(),
    analysisRatingCriteriaContentEl:content,analysisRatingVersionEl:meta,
    document:{createElement:()=>el()},
    BakingMoneyRatingV2:{renderExplanation(container,details){calls.push(details);container.appendChild({textContent:details.reason});}},
  });
  vm.runInContext(fn('renderAnalysisRatingCriteria'),ctx);
  const details={rating:'Buy',reason:'Buy criteria met'};
  ctx.renderAnalysisRatingCriteria({id:2,rating_details:details});
  assert.match(meta.textContent,/MU · Version 20/); assert.equal(calls[0],details);
  assert.equal(content.children.length,1);
  ctx.renderAnalysisRatingCriteria({id:3,version_number:21});
  assert.match(meta.textContent,/Version 21/); assert.equal(content.children.length,1);
  assert.match(content.children[0].textContent,/unavailable for this saved version/);
});

test('Rating Criteria is a sibling tab and company title is at the top-left above the account toolbar',()=>{
  assert.match(html,/id="analysis-detail-rating-tab"[^>]*role="tab"[^>]*aria-controls="analysis-rating-panel"/);
  assert.match(html,/id="analysis-rating-panel"[^>]*role="tabpanel"[^>]*aria-labelledby="analysis-detail-rating-tab"/);
  assert.equal((html.match(/id="analysis-detail-title"/g)||[]).length,1);
  assert(html.indexOf('class="analysis-company-heading"')<html.indexOf('class="global-toolbar"'));
  assert.match(css,/\.content:has\(#analysis\.active #analysis-detail-view:not\(\.hidden\)\) > \.analysis-company-heading\s*\{\s*display: flex;/);
  assert.match(css,/\.analysis-company-heading\s*\{[^}]*justify-content: flex-start/);
  assert.match(css,/\.analysis-company-heading\s*\{[^}]*text-align: left/);
  assert(!source.includes('renderExplanation(analysisSummary'));
  assert(!source.includes('<div class="label">Rating</div><div class="value">${item.rating'));
});
