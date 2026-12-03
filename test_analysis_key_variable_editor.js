const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');

const appJs = fs.readFileSync('static/app.js', 'utf8').replace(/\r\n/g, '\n');
const stylesCss = fs.readFileSync('static/styles.css', 'utf8').replace(/\r\n/g, '\n');

function functionSource(name) {
  const start = appJs.indexOf(`function ${name}(`);
  assert.notEqual(start, -1, `Expected ${name} to exist`);
  const bodyStart = appJs.indexOf('{', start);
  let depth = 0;
  for (let index = bodyStart; index < appJs.length; index += 1) {
    if (appJs[index] === '{') depth += 1;
    if (appJs[index] === '}') depth -= 1;
    if (depth === 0) return appJs.slice(start, index + 1);
  }
  throw new Error(`Could not parse ${name}`);
}

function cssBlock(selector) {
  const escapedSelector = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const match = stylesCss.match(new RegExp(`(^|\\n)${escapedSelector}\\s*\\{([\\s\\S]*?)\\}`));
  assert.ok(match, `Expected ${selector} CSS rule to exist`);
  return match[2];
}

test('Key Variable edit rows use a multiline textarea while preserving the text value selector', () => {
  const renderer = functionSource('renderVariablesTable');
  assert.match(renderer, /<textarea class="var-text var-text-input" rows="1">\$\{escapeHtml\(variable\.variable_text \|\| ''\)\}<\/textarea>/);
  assert.doesNotMatch(renderer, /<input class="var-text var-text-input" type="text"/);
  assert.match(functionSource('syncActiveAnalysisVariableRowsFromDom'), /row\.querySelector\('\.var-text'\)\?\.value/);
});

test('Key Variable editor autosizes existing and edited textareas from content height', () => {
  const autosize = functionSource('autoSizeAnalysisVariableTextarea');
  assert.match(autosize, /textarea\.style\.height\s*=\s*['"]auto['"]/);
  assert.match(autosize, /textarea\.scrollHeight/);
  assert.match(autosize, /textarea\.offsetHeight\s*-\s*textarea\.clientHeight/);
  assert.match(autosize, /textarea\.style\.height\s*=\s*`\$\{textarea\.scrollHeight\s*\+\s*borderHeight\}px`/);

  const renderer = functionSource('renderVariablesTable');
  assert.match(renderer, /querySelectorAll\('\.var-text-input'\)[\s\S]*autoSizeAnalysisVariableTextarea/);
  assert.match(renderer, /textarea\.addEventListener\('input',[\s\S]*autoSizeAnalysisVariableTextarea/);
});

test('Key Variable autosizing includes textarea borders when using border-box sizing', () => {
  const autoSize = vm.runInNewContext(`
    ${functionSource('autoSizeAnalysisVariableTextarea')}
    autoSizeAnalysisVariableTextarea;
  `);
  const textarea = {
    style: {},
    scrollHeight: 100,
    offsetHeight: 106,
    clientHeight: 100,
  };

  autoSize(textarea);

  assert.equal(textarea.style.height, '106px');
});

test('Key Variable textarea styles wrap and shrink within the existing Variable column', () => {
  const textarea = cssBlock('#analysis-variables-table .var-text-input');
  assert.match(textarea, /width:\s*100%/);
  assert.match(textarea, /min-width:\s*0/);
  assert.match(textarea, /box-sizing:\s*border-box/);
  assert.match(textarea, /line-height:\s*1\.35/);
  assert.match(textarea, /overflow-y:\s*hidden/);
  assert.match(textarea, /white-space:\s*pre-wrap/);
  assert.match(textarea, /overflow-wrap:\s*anywhere/);
  assert.match(textarea, /resize:\s*none/);

  const firstColumn = cssBlock('#analysis-variables-table th:nth-child(1),\n#analysis-variables-table td:nth-child(1)');
  assert.match(firstColumn, /width:\s*40%/);
});

test('Key Variable review shows the field changes before the rationale', () => {
  const content = { textContent: '' };
  const review = vm.runInNewContext(`
    ${functionSource('showVariableReview')}
    showVariableReview;
  `, {
    document: { getElementById: () => ({ textContent: '' }) },
    analysisVariableReviewContent: content,
    analysisVariableReviewDialog: { showModal() {} },
  });
  review('Key variable review', 'Latest filing weakened conviction.', 'Confidence: 6 → 5');
  assert.equal(content.textContent, 'Confidence: 6 → 5\n\nJustification: Latest filing weakened conviction.');
  review('Key variable review', '', 'Prior change details unavailable');
  assert.equal(content.textContent, 'Prior change details unavailable');
  assert.match(appJs, /function normalizeAnalysisVariableForUi[\s\S]*?change_summary: variable\.change_summary/);
  assert.match(functionSource('renderVariablesTable'), /variable\.justification \|\| variable\.change_summary/);
});

test('Removed-variable review shows prior type and scores without a stale change', () => {
  const format = vm.runInNewContext(`
    ${functionSource('formatRemovedVariableReview')}
    formatRemovedVariableReview;
  `);
  const result = format({ variable_text: 'Old risk', variable_type: 'Bearish',
    driver_category: 'Potential Driver', confidence: 4, importance: 7,
    change_summary: '', justification: 'No longer material.' });
  assert.match(result, /Removed: "Old risk"\nType: Bearish → N\/A; Category: Potential Driver → N\/A; Confidence: 4 → N\/A; Importance: 7 → N\/A\nJustification: No longer material\./);
  assert.match(functionSource('removeAnalysisVariableFromDraft'), /change_summary: '', justification: reason/);
});

test('Deleting one split child retains its predecessor and only deleting the last child asks for a reason', () => {
  const remove = vm.runInNewContext(`${functionSource('removeAnalysisVariableFromDraft')}\nremoveAnalysisVariableFromDraft;`);
  const previous = [{ id: 7, variable_text: 'Original' }];
  const children = [{ variable_text: 'First', source_variable_ids: [7] },
    { variable_text: 'Second', source_variable_ids: [7] }];
  const first = remove(children, [], 0, previous, () => { throw new Error('No removal reason needed'); });
  assert.equal(first.variables.length, 1);
  assert.equal(first.removedVariables.length, 0);
  const cancelled = remove(first.variables, [], 0, previous, () => null);
  assert.equal(cancelled, null);
  const last = remove(first.variables, [], 0, previous, () => 'No longer material.');
  assert.equal(last.variables.length, 0);
  assert.equal(last.removedVariables.length, 1);
  assert.equal(last.removedVariables[0].source_variable_id, 7);
  assert.equal(last.removedVariables[0].justification, 'No longer material.');
});

test('Deleting a merged row only removes orphaned predecessors and clears stale removals', () => {
  const remove = vm.runInNewContext(`${functionSource('removeAnalysisVariableFromDraft')}\nremoveAnalysisVariableFromDraft;`);
  const previous = [{ id: 7, variable_text: 'A' }, { id: 8, variable_text: 'B' }];
  const variables = [{ variable_text: 'Merged', source_variable_ids: [7, 8] },
    { variable_text: 'Retained', source_variable_ids: [7] }];
  const result = remove(variables, [{ source_variable_id: 7, justification: 'Stale' }],
    0, previous, () => 'B is obsolete.');
  assert.equal(result.removedVariables.length, 1);
  assert.equal(result.removedVariables[0].source_variable_id, 8);
});

test('Editing a new version does not carry removed rows from the previous review', () => {
  const state = { version: { id: 19, removed_variables: [{ source_variable_id: 4 }] },
    saved_key_variable_edits: null };
  const draftRemoved = vm.runInNewContext(`${functionSource('getDraftRemovedVariables')}\ngetDraftRemovedVariables;`,
    { analysisDetailState: state });
  assert.equal(draftRemoved().length, 0);
  state.saved_key_variable_edits = { based_on_version_id: 19,
    removed_variables: [{ source_variable_id: 5 }] };
  assert.equal(draftRemoved()[0].source_variable_id, 5);
});

test('Key variable import accepts confidence tenths and rejects finer precision', () => {
  const input = { value: '' };
  const parse = vm.runInNewContext(`${functionSource('validateEditedVariableScore')}\n${functionSource('parseKeyVariableImportPayload')}\nparseKeyVariableImportPayload;`,
    { analysisKeyVariableImportJsonEl: input });
  const payload = { symbol: 'TEST', key_variables: [{ variable: 'Material outcome', type: 'Bullish',
    driver_category: 'Core Driver', confidence: 5.3, importance: 8.5, source_variable_ids: [],
    justification: 'Evidence supports the outcome.' }], removed_variables: [] };
  input.value = JSON.stringify(payload);
  assert.equal(parse().key_variables[0].confidence, 5.3);
  assert.equal(parse().key_variables[0].importance, 8.5);
  payload.key_variables[0].confidence = 5.35;
  input.value = JSON.stringify(payload);
  assert.throws(() => parse(), /0\.1 increments/);
  payload.key_variables[0].confidence = 5.3;
  payload.key_variables[0].importance = 8.55;
  input.value = JSON.stringify(payload);
  assert.throws(() => parse(), /importance must use 0\.1 increments/);
  payload.key_variables[0].importance = null;
  input.value = JSON.stringify(payload);
  assert.throws(() => parse(), /importance must use 0\.1 increments/);
  for (const invalid of ['', '   ', []]) {
    payload.key_variables[0].importance = invalid;
    input.value = JSON.stringify(payload);
    assert.throws(() => parse(), /importance must use 0\.1 increments/);
  }
});

test('Cleared editor scores stay blank and fail validation before saving', () => {
  const helpers = vm.runInNewContext(`
    ${functionSource('readEditedVariableScore')}
    ${functionSource('validateEditedVariableScore')}
    ({ readEditedVariableScore, validateEditedVariableScore });
  `);
  const blank = helpers.readEditedVariableScore({ value: '' });
  assert.equal(blank, null);
  assert.match(appJs, /confidence: scoreForUi\(variable\.confidence\)/);
  assert.throws(() => helpers.validateEditedVariableScore(blank, 'Row 1: confidence'), /0\.1 increments/);
  assert.throws(() => helpers.validateEditedVariableScore(5.30000000001, 'Row 1: confidence'), /0\.1 increments/);
  assert.match(functionSource('collectEditedVariables'), /validateEditedVariableScore\(variable\.confidence/);
  assert.match(functionSource('collectEditedAlertDetailVariables'), /readEditedVariableScore/);
});
