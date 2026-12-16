/* Exercise asynchronous target changes without sending any Agent requests. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
function node(){
  return {value:'', textContent:'', children:[], hidden:false,
    appendChild(child){ this.children.push(child); },
    replaceChildren(...children){ this.children = children; }};
}
const nodes = Object.fromEntries(['target','health','targetHint','targetCheckBtn','targetCheckResult'].map(k => [k,node()]));
nodes.target.value = 'A';
const requests = [];
const ctx = vm.createContext({document:{getElementById:id=>nodes[id], createElement:node,
  createTextNode:text=>({textContent:text})}, fetch:(url,options)=>new Promise((resolve,reject)=>requests.push({url,options,resolve,reject}))});
vm.runInContext(fs.readFileSync(require('node:path').join(__dirname,'../web/connection.js'),'utf8'),ctx);
const content = element => [element.textContent,...(element.children || []).map(content)].join(' ');
const reply = (request, data, ok=true) => request.resolve({ok,json:async()=>data});
(async()=>{
  const first = ctx.TargetConnection.checkHealth();
  nodes.target.value = 'B';
  const second = ctx.TargetConnection.checkHealth();
  reply(requests[1],{reachable:true,latency_ms:4}); await second;
  reply(requests[0],{reachable:false}); await first;
  assert.match(content(nodes.health),/健康接口可达/); // Stale A must not overwrite B.
  assert.match(nodes.targetHint.textContent,/对话接入需单独检查/);
  assert.equal(requests.length,2); // Health checks never send a chat message.
  const probe = nodes.targetCheckBtn.onclick();
  assert.equal(requests[2].options.method,'POST');
  assert.equal(nodes.targetCheckBtn.disabled,true);
  await nodes.targetCheckBtn.onclick();
  assert.equal(requests.length,3); // Double clicks never duplicate the request.
  nodes.target.value = 'A';
  const switched = ctx.TargetConnection.checkHealth();
  reply(requests[3],{reachable:null}); await switched;
  reply(requests[2],{target_id:'B',code:'authentication',ok:false,status_code:403}); await probe;
  assert.equal(nodes.targetCheckResult.hidden,true);
  assert.equal(nodes.targetCheckBtn.disabled,false);
  nodes.target.value = 'B';
  const back = ctx.TargetConnection.checkHealth();
  reply(requests[4],{reachable:true}); await back;
  assert.match(content(nodes.targetCheckResult),/鉴权失败/);
  assert.match(content(nodes.targetCheckResult),/不能据此评价 Agent 能力/);
  const retry = nodes.targetCheckBtn.onclick();
  reply(requests[5],{target_id:'B',code:'ready',ok:true,status_code:200,
    declared:{trace:true,tools:true},observed:{answer:true,trace_events:0,tool_events:0,citations:0}}); await retry;
  assert.match(content(nodes.targetCheckResult),/未观测/);
  assert.match(content(nodes.targetCheckResult),/配置声明：链路、工具/);
  const broken = nodes.targetCheckBtn.onclick();
  requests[6].reject(new Error('platform offline')); await broken;
  assert.match(content(nodes.targetCheckResult),/未取得接入检查结果/);
  assert.doesNotMatch(content(nodes.targetCheckResult),/对话接口已响应/);
  const refreshed = ctx.TargetConnection.checkHealth();
  reply(requests[7],{reachable:true}); await refreshed;
  assert.equal(nodes.targetCheckResult.hidden,true); // Previous success must not reappear.
  const app = fs.readFileSync(require('node:path').join(__dirname,'../web/workbench.js'),'utf8');
  const handlerStart = app.indexOf("$('#runBtn').onclick = async function(){");
  const handlerSource = app.slice(handlerStart,app.indexOf('function resetBtn()',handlerStart));
  const form = Object.fromEntries(['runBtn','runError','target','caseFile','useJudge','conc','samples'].map(k=>['#'+k,node()]));
  form['#target'].value='test';
  let resetCount=0;
  const runCtx = vm.createContext({$:id=>form[id],fetch:async()=>({ok:false,json:async()=>({detail:'目标不存在，请重新选择'})}),
    closeSetup:()=>assert.fail('Rejected starts must leave setup open'),resetBtn:()=>{resetCount++;form['#runBtn'].disabled=false;}});
  vm.runInContext(handlerSource,runCtx);
  await form['#runBtn'].onclick();
  assert.equal(form['#runError'].hidden,false);
  assert.match(form['#runError'].textContent,/目标不存在/);
  assert.equal(resetCount,1);
  runCtx.fetch=async()=>({ok:true,json:async()=>({})});
  await form['#runBtn'].onclick();
  assert.match(form['#runError'].textContent,/未能创建测试/);
  assert.equal(resetCount,2);
  console.log('Connection UI: stale health, target changes, duplicate clicks, 403, observation limits and platform failure passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
