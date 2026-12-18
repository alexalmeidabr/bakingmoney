const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
test('News is a sibling tab loading its own module', () => {
  const html = fs.readFileSync('static/index.html','utf8');
  assert.match(html,/id="analysis-detail-news-tab"[^>]+aria-controls="analysis-news-panel"/);
  assert.match(html,/id="analysis-news-panel"[^>]+aria-labelledby="analysis-detail-news-tab"/);
  assert.match(html,/src="\/static\/company_news.js"/);
});
test('graph ranks parallel nodes and follows actual input edges only', () => {
  const { graphLevels } = require('./static/company_news');
  assert.deepEqual(graphLevels([
    {id:'decision',inputs:[{agent_id:'b'},{agent_id:'a'}]},
    {id:'a',inputs:[{agent_id:'coverage'}]},
    {id:'coverage'}, {id:'b',inputs:[{agent_id:'coverage'}]},
  ]).map(level=>level.map(n=>n.id)), [['coverage'],['a','b'],['decision']]);
});
