const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const read = file => fs.readFileSync(path.join(__dirname, '../web', file), 'utf8');
const source = read('workbench.js');
function section(from, to) {
  const start = source.indexOf('function ' + from + '(');
  const end = source.indexOf('function ' + to + '(', start);
  assert(start >= 0 && end > start);
  return source.slice(start, end);
}
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.style = {}; this.classList = {add() {}}; }
  append(...children) { this.children.push(...children); }
  appendChild(child) { this.append(child); return child; }
  setAttribute() {}
  set innerHTML(value) { this.html = value; this.children = []; }
  get text() { return [this.textContent, ...this.children.map(n => n.text)].join(' '); }
  find(tag) { return [this, ...this.children.flatMap(n => n.find(tag))].filter(n => n.tag === tag); }
}
const nodes = new Map(), urls = [];
const $ = id => { if (!nodes.has(id)) nodes.set(id, new Element('div')); return nodes.get(id); };
const ctx = vm.createContext({$, window:{addEventListener() {}},
  document:{createElement:t => new Element(t), createTextNode:t => ({text:t, find:()=>[]})},
  STATUS:{pass:'通过', fail:'失败'}, DIM:{}, statusOf:r=>r.status, escHtml:String,
  fetch:url=>{urls.push(url); return new Promise(()=>{});}
});
vm.runInContext(read('reviews.js'), ctx);
vm.runInContext([section('el','toast'),section('judgeLabel','fillRunSummary'),section('openCase','closeDrawer')].join('\n'), ctx);
const record = {id:'ETA', samples:2, response:{answer:'代表回答'}, status:'pass',
  precondition:[{input:'代表前置'}], sample_results:[
    {session_id:'s1', status:'pass', passed:true, response:{answer:'第一次回答'},
      checks:[{layer:'L2', passed:true, skipped:true, actual:'跳过：引文不符'}]},
    {session_id:'s2', status:'fail', passed:false, response:{answer:'第二次回答'},
      checks:[{layer:'L2', passed:false, evidence:{quote:'第二次回答'},detail:'时间不符'},
      {layer:'L4', passed:true, state_evidence:{before:1,after:2,added:['BX03'],changed:[],removed:[]}}]}
  ]};
const evaluation = {l2_completed:1,l2_eligible:2,l2_coverage:50,l2_passed:0,l2_skipped:1,l2_not_run:0,l2_disagreements:1,
  review_queue:[{case_id:'ETA',sample_index:1,kind:'disagreement',l2_passed:false},
                {case_id:'ETA',sample_index:0,kind:'invalid_quote'}, {case_id:'ETA',sample_index:2}]};
ctx.CURRENT = {run_id:'offline', results:[record], summary:{evaluation}};
const panel = $('panel'), body = $('#dBody');
ctx.renderJudgeCoverage(panel, ctx.CURRENT);
assert.match(panel.text,/L2 完成 1\/2 · 50%/);
const [second, first, missing] = panel.find('button');
assert(missing.disabled);
second.onclick();
assert.match(body.text,/回答引文「第二次回答」/);
assert.match(body.text,/会话 s2/);
assert.match(body.text,/记录数 1 → 2 · 新增 BX03/);
assert.doesNotMatch(body.text,/代表回答|代表前置|第一次回答/);
assert.equal(urls.at(-1),'/api/runs/offline/cases/ETA/reviews?sample_index=1');
first.onclick();
assert.match(body.text,/跳过：引文不符/);
assert.doesNotMatch(body.text,/第二次回答|BX03/);
assert.match(urls.at(-1),/sample_index=0$/);
body.find('button')[0].onclick();
assert.match(body.text,/代表回答/);
assert.match(urls.at(-1),/reviews$/);
body.find('button')[1].onclick();
assert.match(urls.at(-1),/sample_index=1$/);
assert.equal(ctx.judgeLabel({}),'无完成记录');
assert.equal(ctx.judgeLabel({evaluation:{l2_completed:2}}),'L2 完成 2 次');
const empty = $('empty');
ctx.renderJudgeCoverage(empty, {summary:{evaluation:{...evaluation,l2_completed:0,l2_eligible:0,l2_coverage:null,review_queue:[]}}});
assert.match(empty.text,/无可判回答/);
assert.doesNotMatch(empty.text,/%|逐次复核/);
console.log('Decision UI: sample evidence, review URLs, missing samples and legacy coverage passed.');
