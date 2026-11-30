const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('static/app.js', 'utf8');
const start = source.indexOf('function chooseRerunDestination()');
const end = source.indexOf('async function rerunScenarios()', start);
assert.ok(start >= 0 && end > start, 'Re-run destination selector exists');
const helper = source.slice(start, end);

function select(answers) {
  const queue = [...answers];
  const context = { window: { prompt: () => queue.shift() }, Date };
  vm.createContext(context);
  vm.runInContext(helper, context);
  return context.chooseRerunDestination();
}

test('Re-run destination preserves new version and cancellation', () => {
  assert.equal(select(['1']).destination, 'new_version');
  assert.equal(select([null]), null);
});

test('External weight converts 1 percent to a fraction', () => {
  const selection = select(['2', '1']);
  assert.equal(selection.destination, 'add_to_existing');
  assert.equal(selection.external_weight, .01);
});
