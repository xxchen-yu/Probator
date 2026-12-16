const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const page=fs.readFileSync(path.join(__dirname,'../web/evidence.html'),'utf8');
const script=[...page.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)].map(match=>match[1]).join('\n');
const source=script.slice(0,script.indexOf("$('#startRelation').onclick="));
const nodes=new Map(),requests=[],timers=new Map();
const node=id=>{if(!nodes.has(id))nodes.set(id,{innerHTML:'',textContent:'',disabled:false,querySelectorAll:()=>[]});return nodes.get(id);};
const ctx=vm.createContext({document:{querySelector:node},
  fetch:url=>new Promise(resolve=>requests.push({url,resolve})),
  setTimeout:fn=>{const id=timers.size+1;timers.set(id,fn);return id;},clearTimeout:id=>timers.delete(id)});
vm.runInContext(source,ctx);
const attack='<img src=x onerror=alert(1)>';
const escaped='&lt;img src=x onerror=alert(1)&gt;';
const row={label:attack,cases:attack,checks_completed:attack,checks_failed:attack,checks_skipped:attack,boundary:attack,status:'observed'};
ctx.render({campus:{coverage:{rows:[row]}},
  layers:{rows:[{profile:attack,eligible_clean_passed:attack,detected:{answer:attack,structured:attack,trace:attack}}]},
  reference:{completed:attack,total:attack,unavailable:attack,agreement:attack,
    matrix:{good_accepted:attack,good_rejected:attack,bad_accepted:attack,bad_rejected:attack},results:[]},
  stability:{cases:attack,l2_completed:attack,l2_skipped:attack,unstable_cases:attack},
  generation:{accepted:attack,rejected:attack},relations:[]});
for(const id of ['#coverageData','#layerData','#referenceData','#stabilityData','#generationData']){
  assert(!node(id).innerHTML.includes(attack),id+' must escape imported numeric fields');
  assert(node(id).innerHTML.includes(escaped),id+' must preserve evidence as literal text');
}
const result={summary:{pass:attack,fail:attack,inconclusive:attack,error:attack},samples_per_relation:attack,
  results:[{id:attack,title:attack,status:'fail',valid_samples:attack,violation_rate:attack,wilson95:[attack,attack],
    samples:[{sample:attack,status:'fail',reason:attack}]}],limitations:[]};
ctx.relationResult(result);
assert(!node('#relationResult').innerHTML.includes(attack));
assert(node('#relationResult').innerHTML.includes(escaped));
const relations=fs.readFileSync(path.join(__dirname,'../web/relations.js'),'utf8');
const coverage=relations.slice(relations.indexOf('  async function renderCoverage('),relations.indexOf('  window.RelationWorkbench='));
vm.runInContext('const attr=esc;'+coverage,ctx);
const pane={innerHTML:'',addEventListener:()=>{}};
const flush=()=>new Promise(setImmediate);
const reply=(i,value)=>requests[i].resolve({ok:true,json:async()=>value});
(async()=>{
  const rendering=ctx.renderCoverage(pane,{run_id:'R1',results:[]});
  reply(0,{rows:[{...row,failed_cases:[]}]});await rendering;
  assert(!pane.innerHTML.includes(attack));assert(pane.innerHTML.includes(escaped));
  const first=ctx.poll('A'),second=ctx.poll('B');
  reply(2,{status:'cancelling',done:1,total:3});await second;
  assert(node('#startRelation').disabled);
  assert.match(node('#relationStatus').textContent,/正在取消/);
  reply(1,{status:'finished',done:3,total:3,result});await first;
  assert.match(node('#relationStatus').textContent,/正在取消/);
  assert.equal(timers.size,1); // Switching jobs ignores old results and keeps the current cancellation polling.
  const timer=[...timers.values()][0];timers.clear();timer();await flush();
  reply(3,{status:'cancelled',done:1,total:3});await flush();
  reply(4,{jobs:[]});await flush();
  assert.equal(node('#startRelation').disabled,false);
  console.log('Evidence UI: imported counts, coverage, relation evidence, cancellation and stale history responses passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
