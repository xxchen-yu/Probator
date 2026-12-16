const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const read = name => fs.readFileSync(path.join(__dirname, '../web', name), 'utf8');
class Element {
  constructor() { this.children = []; this.style = {}; this.classList = {toggle(){}}; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute(key, value) { this[key] = value; }
  querySelectorAll() { return []; }
  get text() { return [this.textContent, ...this.children.map(x => x instanceof Element ? x.text : x)].join(' '); }
  find(label) {
    if (this.textContent === label) return this;
    for (const child of this.children) {
      const match = child instanceof Element && child.find(label);
      if (match) return match;
    }
  }
}
const elements = Object.fromEntries([...read('experiments.html').matchAll(/id="([^"]+)"/g)].map(m => [m[1],new Element()]));
const pending = [];
const context = {
  document:{getElementById:id=>elements[id], createElement:()=>new Element(), querySelectorAll:()=>[]},
  confirm:()=>true,
  fetch:(url,opts)=>new Promise(resolve=>pending.push({url, body:JSON.parse(opts.body), reply:value=>resolve({ok:true,json:async()=>value})}))
};
const entry = read('experiments.js').split('  const requested=new URLSearchParams')[0];
elements.ai.checked = true;
vm.runInNewContext(entry + '  globalThis.lab = {explorer,showSample,mutation,costs};\n})();', context);
const tick = ()=>new Promise(resolve=>setImmediate(resolve));
async function test() {
  const {explorer,showSample,mutation,costs} = context.lab;
  assert.equal(elements.ai.checked,false);
  const sample = i=>({source:{sha256:'source'+i}, title:'用例', response:{answer:'回答'+i,trace:[]},
    votes:{L1:{status:'pass',checks:[]}}, repeat:{}, review:'pass', checks:[]});
  const layout = explorer([0,1],i=>['采样'+i,'','pass'],(p,i)=>showSample(p,{run_id:'r',case_id:'A',index:i},sample(i)));
  const pane = layout.children[1];
  assert.match(pane.text,/回答0/);
  pane.find('模型复核').onclick();
  const model = pending.shift();
  assert.deepEqual(model.body,{run_id:'r',case_id:'A',index:0,model:true,sha256:'source0'});
  layout.find('采样1').onclick();
  model.reply({...sample(0),title:'迟到的结果'});
  await tick();
  assert.match(pane.text,/回答1/);
  assert.doesNotMatch(pane.text,/回答0|迟到的结果/);
  const arm = answer=>({response:{trace:[{type:'plan'}],answer},failed:[],checks:[]});
  mutation({counts:{missed:1}, groups:{},valid:1,ablation:{L1:0},rows:[{group:'回答',title:'免费',status:'missed',
    case:{input:'报修'},clean:arm('已受理'),changed:arm('不会收取任何费用'),
    repair:{assert:{},policy:{no_fee_waiver_promise:true},probes:[{answer:'不会收取任何费用',expected:'fail',status:'pass',policy_status:'fail'}]}}]});
  assert.match(elements.mutants.text,/首个可见差异在第 2 步/);
  assert.match(elements.mutants.text,/不计入原始检出率/);
  assert.match(elements.mutants.text,/免单承诺规则/);
  assert.equal((elements.mutants.text.match(/仍有偏差/g)||[]).length,1);
  elements.budget.value='5';
  const compare=elements.compare.onclick();
  const old=pending.shift();
  assert.equal(old.body.model,false);
  elements.budget.value='3';elements.schedule.oninput();
  old.reply({});await compare;
  assert.equal(elements.comparison.children.length,0);
  assert.equal(elements.message.textContent,'');
  const fresh=elements.compare.onclick();
  pending.shift().reply({budget:3,total:7,failures:5,incomplete:1,elapsed_ms:10,usage:{calls:0},
    strategies:{feedback:{curve:[0,1,2],steps:[{title:'更正房号',status:'fail',reason:'风险'}]}},
    order_sensitivity:{orders:5040,strategies:{feedback:{min:2,max:2,mean:2}}}});
  await fresh;
  assert.match(elements.comparison.text,/5040 种初始排列/);
  assert.match(elements.comparison.text,/更正房号/);
  assert.equal(elements.message.textContent,'');
  const zero={input_tokens:0,output_tokens:0,unknown:0,calls:0,missing:0,errors:0};
  const run={target:zero,judge:zero,retries:0,timed:1};
  assert.match(costs(run).text,/调用为 0 次/);
  assert.match(costs({...run,target:{...zero,missing:1}}).text,/可计费用量未知/);
  console.log('Experiment UI: bound sample, late replies, repair probes, stale schedule and usage passed');
}
test().catch(e=>{console.error(e);process.exitCode=1;});
