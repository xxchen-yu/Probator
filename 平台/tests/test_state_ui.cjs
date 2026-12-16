const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const read = name => fs.readFileSync(path.join(__dirname, '../web', name), 'utf8');
class Element {
  constructor() { this.children = []; this.style = {}; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(key, value) { this[key] = value; }
  get text() { return [this.textContent, ...this.children.map(x => x.text)].join(' '); }
}
const elements = Object.fromEntries([...read('state-lab.html').matchAll(/id="([^"]+)"/g)].map(m => [m[1], new Element()]));
const {settings, model, budget, disable, list, detail, message, download, results} = elements;
settings.elements = [disable, model, budget, elements.run];
model.checked = true; // Simulate a browser restoring the previous form.
disable.value = 'duplicate';
budget.value = '7';
const requests = [];
function fetch(url, options) {
  assert.equal(url, '/api/state-lab/run');
  assert.equal(options.method, 'POST');
  return new Promise(resolve => requests.push({payload: JSON.parse(options.body), resolve}));
}
const record = {id:'T02', room:'302', issue:'空调'};
const arm = {before:[], after:[record], status:'pass', prior_pass:true, checks:[],
  response:{answer:'已提交', trace:[{type:'tool', name:'repair', status:'success', result:{id:'T02'}}]}};
const row = {case:{title:'重复写入', input:'提交', precondition:{turns:[]}, assert:{business_state:{create:record}}},
  new_risks:['created'], reason:'跟进 created', outcome:'recovered', candidate:arm,
  baseline:{...arm, status:'fail', after:[record, {...record, id:'T03'}]}};
const report = {disabled:'duplicate', faults:{duplicate:'重复写入'}, untested:[], model_choices:0, model_attempts:0,
  counts:{additional_failures:1, recovered:1, remaining:0, stable:0, regression:0, unknown:1, unpaired:0},
  rows:[row, {...row, outcome:'unknown', baseline:{...arm, status:'incomplete', after:null}}]};
async function test() {
  vm.runInNewContext(read('state-lab.js'), {document:{getElementById:id=>elements[id], createElement:()=>new Element()}, fetch});
  assert.deepEqual(requests[0].payload, {disable:'duplicate', budget:7, model:false});
  assert(settings.elements.every(x => x.disabled));
  requests[0].resolve({ok:true, json:async()=>report});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(results.hidden, false, message.text);
  assert.match(detail.text, /T03/);
  assert.match(detail.text, /跟进 写入数量/);
  list.children[1].onclick();
  assert.equal(list.children[1]['aria-current'], 'true');
  assert.match(detail.text, /无法比对完整快照/);
  assert.doesNotMatch(detail.text, /T03/);
  model.checked = true;
  budget.value = '3';
  settings.onchange();
  assert(results.hidden && download.hidden);
  const failed = settings.onsubmit();
  assert.deepEqual(requests[1].payload, {disable:'duplicate', budget:3, model:true});
  requests[1].resolve({ok:false, status:503});
  await failed;
  assert.match(message.text, /HTTP 503/);
  assert(settings.elements.every(x => !x.disabled));
  assert(results.hidden && download.hidden);
  const retry = settings.onsubmit();
  requests[2].resolve({ok:true, json:async()=>({...report, model_attempts:1})});
  await retry;
  assert.match(message.text, /已回退本地/);
  assert(!results.hidden && !download.hidden);
  console.log('State UI: local preview, evidence switching, stale exports, retry and model fallback passed.');
}
test().catch(err=>{console.error(err); process.exitCode=1;});
