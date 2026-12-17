const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('static/app.js', 'utf8');
const html = fs.readFileSync('static/index.html', 'utf8');

function functionSource(name) {
  const start = source.indexOf(`function ${name}(`);
  assert(start >= 0, name);
  const next = source.indexOf('\nfunction ', start + 1);
  const asyncNext = source.indexOf('\nasync function ', start + 1);
  const end = Math.min(...[next, asyncNext, source.length].filter(n => n > start));
  return source.slice(start, end);
}
function helpers(extra = {}) {
  const context = vm.createContext({
    normalizeDriverCategory: value => value === 'Potential Driver' ? value : 'Core Driver',
    escapeHtml: value => String(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
    formatCurrencyValue: value => `$${value.toFixed(2)}`,
    formatPercent: value => `${value.toFixed(2)}%`,
    ...extra,
  });
  vm.runInContext(['normalizeAnalysisVariableForUi', 'selectAnalysisVariableRows', 'scenarioPassPayload',
    'buildScenarioRunTable', 'buildScenarioRunGroup', 'renderScenarioComponents', 'syncActiveAnalysisVariableRowsFromDom',
    'setAnalysisVariableSort', 'updateAnalysisVariableSortHeaders', 'wireAnalysisVariableSortHeaders']
    .map(functionSource).join('\n'), context);
  return context;
}
const variables = [
  {id: 1, variable_text:'First', variable_type:'Bullish', confidence:5.2, importance:9},
  {id: 2, variable_text:'Second', variable_type:'Bearish', confidence:8.1, importance:7},
  {id: 3, variable_text:'Third', variable_type:'Bullish', confidence:5.8, importance:8},
  {id: 4, variable_text:'Fourth', variable_type:'Bullish', confidence:5.8, importance:8},
  {id: 5, variable_text:'Potential', variable_type:'Bearish', driver_category:'Potential Driver', confidence:9.2, importance:9.5},
  {id: 6, variable_text:'Missing', variable_type:'Bullish', confidence:null, importance:''},
];
const ids = rows => Array.from(rows, r => r.variable.id);

function sortHeaders() {
  return ['confidence','importance'].map(field => {
    const indicator={textContent:'↕'};
    const button={attributes:{},handlers:{},setAttribute(name,value){this.attributes[name]=value;},addEventListener(name,fn){this.handlers[name]=fn;}};
    return {dataset:{variableSort:field},attributes:{},indicator,button,
      setAttribute(name,value){this.attributes[name]=value;},
      querySelector:selector=>selector==='button'?button:indicator};
  });
}

test('column label clicks toggle numeric order and update accessible direction indicators', () => {
  const headers=sortHeaders(); const rendered=[];
  const api=helpers({activeAnalysisVariableSort:'saved',isEditingVariables:false,
    document:{querySelectorAll:()=>headers},
    renderVariablesTable(){
      api.updateAnalysisVariableSortHeaders();
      rendered.push(ids(api.selectAnalysisVariableRows(variables,'Core Driver','all',api.activeAnalysisVariableSort)));
    },
  });
  api.wireAnalysisVariableSortHeaders(); api.updateAnalysisVariableSortHeaders();
  assert(headers.every(h=>h.attributes['aria-sort']==='none'));
  headers[0].button.handlers.click();
  assert.equal(api.activeAnalysisVariableSort,'confidence-desc');
  assert.deepEqual(rendered.at(-1),[2,3,4,1,6]);
  assert.equal(headers[0].attributes['aria-sort'],'descending');
  assert.equal(headers[0].indicator.textContent,'▼');
  assert.equal(headers[0].button.attributes['aria-label'],'Confidence: sort low to high');
  headers[0].button.handlers.click();
  assert.deepEqual(rendered.at(-1),[1,3,4,2,6]);
  assert.equal(headers[0].attributes['aria-sort'],'ascending');
  assert.equal(headers[0].indicator.textContent,'▲');
  headers[1].button.handlers.click();
  assert.equal(api.activeAnalysisVariableSort,'importance-desc');
  assert.deepEqual(rendered.at(-1),[1,3,4,2,6]);
  assert.equal(headers[0].attributes['aria-sort'],'none');
  assert.equal(headers[0].indicator.textContent,'↕');
  assert.equal(headers[1].attributes['aria-sort'],'descending');
  headers[1].button.handlers.click();
  assert.deepEqual(rendered.at(-1),[2,3,4,1,6]);
  assert.equal(headers[1].attributes['aria-sort'],'ascending');
  api.setAnalysisVariableSort('unrecognized'); assert.equal(rendered.length,4);
  assert.match(functionSource('loadAnalysisDetail'),/if \(!options\.preserveAnalysisDetail\) \{\s+activeAnalysisVariableCategory = 'Core Driver';\s+activeAnalysisVariableSort = 'saved';/);
});

test('header sorting synchronizes visible draft edits before ordering and retains hidden variables', () => {
  const headers=sortHeaders(); const draft=structuredClone(variables); let visible;
  const fields={'.var-text':{value:'Revised bullish'},'.var-type':{value:'Bullish'},'.var-driver-category':{value:'Core Driver'},
    '.var-confidence':{value:'9.4'},'.var-importance':{value:'8.2'},'.var-justification':{value:'Evidence'}};
  const api=helpers({activeAnalysisVariableSort:'saved',isEditingVariables:true,editableAnalysisVariables:draft,
    document:{querySelectorAll:()=>headers},readEditedVariableScore:input=>Number(input?.value),
    analysisVariablesBody:{querySelectorAll:()=>[{dataset:{variableIndex:'0'},querySelector:selector=>fields[selector]}]},
    renderVariablesTable(){visible=ids(api.selectAnalysisVariableRows(draft,'Core Driver','Bullish',api.activeAnalysisVariableSort));},
  });
  api.wireAnalysisVariableSortHeaders(); headers[0].button.handlers.click();
  assert.deepEqual(visible,[1,3,4,6]); assert.equal(draft[0].confidence,9.4);
  assert.equal(draft[0].variable_text,'Revised bullish');
  assert.equal(draft[1].variable_text,'Second'); assert.equal(draft[4].variable_text,'Potential');
  assert.equal(draft.length,6);
});

test('type filtering combines with category and numeric score sorts without changing saved order', () => {
  const api = helpers(); const original = JSON.stringify(variables);
  assert.deepEqual(ids(api.selectAnalysisVariableRows(variables,'Core Driver','Bullish','confidence-desc')), [3,4,1,6]);
  assert.deepEqual(ids(api.selectAnalysisVariableRows(variables,'Core Driver','all','confidence-asc')), [1,3,4,2,6]);
  assert.deepEqual(ids(api.selectAnalysisVariableRows(variables,'Core Driver','all','importance-desc')), [1,3,4,2,6]);
  assert.deepEqual(ids(api.selectAnalysisVariableRows(variables,'Core Driver','all','importance-asc')), [2,3,4,1,6]);
  assert.deepEqual(ids(api.selectAnalysisVariableRows(variables,'Core Driver','Bearish','saved')), [2]);
  assert.deepEqual(ids(api.selectAnalysisVariableRows(variables,'Potential Driver','Bearish','confidence-desc')), [5]);
  assert.equal(api.selectAnalysisVariableRows(variables,'Potential Driver','Bullish','saved').length, 0);
  assert.deepEqual(ids(api.selectAnalysisVariableRows(variables,'Core Driver','all','saved')), [1,2,3,4,6]);
  assert.equal(JSON.stringify(variables), original);
});

test('editing a filtered sorted row updates its original draft index and preserves hidden rows', () => {
  const draft = structuredClone(variables);
  const fields = {'.var-text':{value:'Revised second'}, '.var-type':{value:'Bearish'},
    '.var-driver-category':{value:'Core Driver'}, '.var-confidence':{value:'8.3'},
    '.var-importance':{value:'7.1'}, '.var-justification':{value:'Updated evidence'}};
  const api = helpers({ isEditingVariables:true, editableAnalysisVariables:draft,
    readEditedVariableScore: input => input?.value === '' ? null : Number(input?.value),
    analysisVariablesBody:{querySelectorAll:()=>[{dataset:{variableIndex:'1'},querySelector:selector=>fields[selector]}]},
  });
  api.syncActiveAnalysisVariableRowsFromDom();
  assert.equal(draft[1].variable_text,'Revised second'); assert.equal(draft[1].confidence,8.3);
  assert.equal(draft[0].variable_text,'First'); assert.equal(draft[4].variable_text,'Potential');
  assert.equal(draft.length,6);
  assert.match(source, /syncActiveAnalysisVariableRowsFromDom\(\);\s+renderVariablesTable\(\);/);
});

const runPayload = (probabilities = [30,47,23]) => ({ assumptions:'Saved thesis <script>alert(1)</script>',
  scenarios:['Bear','Base','Bull'].map((name,i)=>({name, price_low:100+i*100, price_high:150+i*100, probability:probabilities[i]})) });

test('run detail displays all five saved runs and distinguishes excluded and rejected outputs safely', () => {
  const api=helpers();
  const passes = Array.from({length:5}, (_,i)=>({pass_index:i+1,validation_status:'valid',parsed_json:runPayload(),is_outlier:i===4}));
  const output=api.buildScenarioRunGroup(passes,'Saved <title>');
  assert.equal((output.match(/class="scenario-run-card"/g)||[]).length,5);
  assert.equal((output.match(/>Retained<\//g)||[]).length,4);
  assert.match(output,/Excluded: outlier/); assert.match(output,/4 \/ 5 retained/);
  assert.match(output,/30.00%/); assert.match(output,/\$125.00/);
  assert(!output.includes('<script>')); assert(output.includes('&lt;script&gt;'));
  assert.match(api.buildScenarioRunGroup([{validation_status:'rejected',raw_response_text:'malformed <img onerror=bad>',rejection_reason:'Bad <markup>'}],'Rejected'),/0 \/ 1 retained/);
  assert.match(api.buildScenarioRunGroup([],'Historical'),/not available/);
});

test('fractional and percentage probabilities including one percent display identically; missing values stay unavailable', () => {
  const api=helpers();
  assert.equal(api.buildScenarioRunTable(runPayload([1,50,49])),api.buildScenarioRunTable(runPayload([.01,.5,.49])));
  assert.match(api.buildScenarioRunTable(runPayload([1,50,49])),/>1.00%</);
  assert.match(api.buildScenarioRunTable({scenarios:[{name:'Base',price_low:null,price_high:undefined,probability:null}]}),/N\/A/);
  assert.match(api.buildScenarioRunTable({scenarios:null}),/No structured/);
  assert.equal(api.scenarioPassPayload({raw_response_text:'no json'}).scenarios,undefined);
  assert.equal(api.scenarioPassPayload({parsed_json:JSON.stringify(runPayload())}).scenarios.length,3);
});

test('mixed probability units match backend interpretation before normalization', () => {
  const api=helpers();
  const expected=api.buildScenarioRunTable(runPayload([50,40,10]));
  for (const probabilities of [[.5,.4,10],[50,.4,.1],[.5,40,.1],[.5,.4,.1]]) {
    assert.equal(api.buildScenarioRunTable(runPayload(probabilities)),expected);
  }
  assert.match(expected,/>50.00%</);
  assert.match(expected,/>40.00%</);
  assert.match(expected,/>10.00%</);
  assert.equal(api.buildScenarioRunTable(runPayload([1,49,50])),api.buildScenarioRunTable(runPayload([.01,.49,.5])));
  assert.equal(api.buildScenarioRunTable(runPayload([1,0,0])),api.buildScenarioRunTable(runPayload([100,0,0])));
  assert.match(api.buildScenarioRunTable(runPayload([20,30,40])),/>22.22%</);
  for (const probabilities of [[.1,.1,.1],[200,0,0],[-10,60,50],[null,50,50]]) {
    const output=api.buildScenarioRunTable(runPayload(probabilities));
    assert.equal((output.match(/<td>N\/A<\/td>/g)||[]).length,3);
    assert(!/>[\d.]+%<\/td>/.test(output));
  }
});

test('external detail preserves saved rejected status, outliers, and historical status fallback', () => {
  const container={innerHTML:''};
  const passes=Array.from({length:5}, (_,i)=>({pass_index:i+1,validation_status:i===4?'rejected':'valid',
    scenario:i===4?null:runPayload(),is_outlier:false,rejection_reason:i===4?'request_failed:timeout':null}));
  const api=helpers({document:{getElementById:()=>container},analysisDetailState:{version:{scenario_passes:[]}},
    getCurrentExternalScenarios:()=>[{title:'Saved external',agent_runs:passes}]});
  api.renderScenarioComponents();
  assert.match(container.innerHTML,/4 \/ 5 retained/);
  assert.equal((container.innerHTML.match(/>Retained<\//g)||[]).length,4);
  assert.equal((container.innerHTML.match(/>Rejected<\//g)||[]).length,1);
  assert.match(container.innerHTML,/request_failed:timeout/);
  passes[3].is_outlier=true; api.renderScenarioComponents();
  assert.match(container.innerHTML,/3 \/ 5 retained/);
  assert.equal((container.innerHTML.match(/>Excluded: outlier<\//g)||[]).length,1);
  delete passes[0].validation_status; api.renderScenarioComponents();
  assert.match(container.innerHTML,/3 \/ 5 retained/);
  assert.equal((container.innerHTML.match(/>Retained<\//g)||[]).length,3);
});

test('optional detail uses selected version and includes saved external runs without inventing historical runs', () => {
  const container={innerHTML:''}; const state={version:{id:42,scenario_passes:[{pass_index:7,validation_status:'valid',parsed_json:runPayload()}]}};
  const api=helpers({document:{getElementById:()=>container},analysisDetailState:state,
    getCurrentExternalScenarios:()=>[{title:'External',agent_runs:[{pass_index:2,scenario:runPayload(),is_outlier:false}]},{title:'Manual',agent_runs:null}]});
  api.renderScenarioComponents();
  assert.match(container.innerHTML,/<details class="scenario-components">/);
  assert(!/<details[^>]*\bopen\b/.test(container.innerHTML));
  assert.match(container.innerHTML,/Run 7/); assert.match(container.innerHTML,/External set: External/);
  assert.match(container.innerHTML,/Run 2/); assert.match(container.innerHTML,/not available/);
  state.version={id:43,scenario_passes:[]}; api.renderScenarioComponents();
  assert(!container.innerHTML.includes('Run 7'));
});

test('assumptions and work review are native collapsed disclosures and new controls have explicit labels', () => {
  assert.match(source,/<details class="company-text-details analysis-assumptions"><summary>Assumptions<\/summary>/);
  assert.match(html,/<details id="work-review-details"[^>]*hidden>/);
  assert(!/<details id="work-review-details"[^>]*\bopen\b/.test(html));
  assert.match(html,/<label for="analysis-variable-type-filter">/);
  assert(!html.includes('id="analysis-variable-sort"'));
  for (const field of ['confidence','importance']) {
    assert.match(html,new RegExp(`<th scope="col" data-variable-sort="${field}" aria-sort="none"><button type="button"`));
  }
});
