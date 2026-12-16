/* Real asynchronous polling behavior with deterministic network/timer fixtures. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const app = fs.readFileSync(path.join(__dirname, '../web/workbench.js'), 'utf8');
const source = app.slice(app.indexOf('async function resumePendingRun('), app.indexOf('async function checkHealth('))
  + app.slice(app.indexOf('function resetBtn('), app.indexOf('/* ---------------- 结果页组件'))
  + app.slice(app.indexOf('async function loadRunById('), app.indexOf('/* 右栏：同目标最近运行 */'));
const flush = () => new Promise(setImmediate);
function harness(id='R1'){
  const nodes = Object.fromEntries(['#runBtn','#runstate'].map(key=>[key,{disabled:false,textContent:'',style:{}}]));
  const saved = new Map([['probator_active_run', id]]), timers = new Map(), requests = [], rendered = [], notices = [], updates = [];
  let serial = 0;
  const ctx = vm.createContext({
    $:key=>nodes[key], POLL:null, POLL_VERSION:0, RUNVIEW:'', VIEW_VERSION:0, RUNCTX:null, RUNSTART:0, RUNREF:null, CURRENT:null,
    Date, AbortController, window:{},
    setTimeout:(fn,ms)=>{const key=++serial;timers.set(key,{fn,ms});return key;},
    clearTimeout:key=>timers.delete(key),
    fetch:(url,options={})=>new Promise((resolve,reject)=>{
      requests.push({url,resolve,reject});
      if(options.signal)options.signal.addEventListener('abort',()=>reject(new Error('request timeout')));
    }),
    localStorage:{getItem:key=>saved.get(key)||null,setItem:(key,value)=>saved.set(key,value),removeItem:key=>saved.delete(key)},
    openRunProgress:(runId)=>{ctx.RUNVIEW=runId;ctx.VIEW_VERSION++;},
    updateRunning:progress=>updates.push(progress), runningNotice:(...args)=>notices.push(args),
    swapView:fn=>fn(), render:run=>{rendered.push(run);ctx.RUNVIEW='';}, loadHistory:()=>{}, toast:()=>{}
  });
  vm.runInContext(source,ctx);
  return {ctx,nodes,saved,timers,requests,rendered,notices,updates,
    reply:(i,value,status=200)=>requests[i].resolve({ok:status>=200&&status<300,status,json:async()=>value}),
    async next(ms){const entry=[...timers].find(([,timer])=>timer.ms===ms);assert(entry, 'Missing timer '+ms);timers.delete(entry[0]);entry[1].fn();await flush();}
  };
}
(async()=>{
  const h=harness();
  await h.ctx.resumePendingRun('R1');
  assert.equal(h.nodes['#runBtn'].disabled,true);
  assert.equal(h.requests.length,1);
  assert.equal([...h.timers.values()].some(timer=>timer.ms===600),false); // No overlap while a request is pending.
  h.requests[0].reject(new Error('offline'));await flush();
  assert.equal(h.saved.get('probator_active_run'),'R1');
  assert.equal(h.nodes['#runBtn'].disabled,true);
  assert.match(h.notices.at(-1)[0],/等待恢复连接/);
  assert.equal(h.notices.at(-1)[2],false);
  await h.next(1200);
  h.reply(1,{status:'running',done:2,total:5,dim_totals:{functional:5}});await flush();
  assert.equal(h.updates.at(-1).done,2);
  assert.equal(h.ctx.RUNCTX.dimTotals.functional,5);
  assert.equal(h.nodes['#runBtn'].disabled,true);
  await h.next(600);
  h.reply(2,{status:'running',done:3,total:5},503);await flush();
  assert.equal(h.updates.at(-1).done,2); // An HTTP error body is never treated as progress.
  await h.next(1200);
  h.reply(3,{status:'finished',done:5,total:5});await flush();
  assert.equal(h.requests[4].url,'/api/runs/R1');
  h.reply(4,{detail:'result temporarily unavailable'},503);await flush();
  assert.equal(h.saved.get('probator_active_run'),'R1');
  assert.equal(h.nodes['#runBtn'].disabled,true);
  await h.next(2400);
  h.reply(5,{status:'finished',done:5,total:5});await flush();
  h.reply(6,{run_id:'R1',summary:{total:5}});await flush();
  assert.equal(h.rendered.length,1);
  assert.equal(h.nodes['#runBtn'].disabled,false);
  assert.equal(h.saved.has('probator_active_run'),false);
  assert.equal(h.timers.size,0);

  for(const status of ['interrupted','failed']){
    const stopped=harness();await stopped.ctx.resumePendingRun('R1');
    stopped.reply(0,{status,done:2,total:5,error:'service stopped'});await flush();
    assert.match(stopped.notices.at(-1)[1],/不能作为完整测试结论/);
    assert.equal(stopped.notices.at(-1)[2],false);
    assert.equal(stopped.updates.at(-1).done,2);
    assert.equal(stopped.rendered.length,0);
    assert.equal(stopped.nodes['#runBtn'].disabled,false);
    assert.equal(stopped.saved.get('probator_active_run'),'R1'); // A second refresh retains the interrupted record.
    assert.equal(stopped.timers.size,0);
  }
  const missing=harness();await missing.ctx.resumePendingRun('R1');
  missing.reply(0,{detail:'not found'},404);await flush();
  assert.equal(missing.saved.has('probator_active_run'),false);
  assert.equal(missing.timers.size,0);
  assert.match(missing.notices.at(-1)[0],/记录不存在/);

  const timeout=harness();await timeout.ctx.resumePendingRun('R1');
  await timeout.next(15000);
  assert.equal(timeout.nodes['#runBtn'].disabled,true);
  assert.equal(timeout.saved.get('probator_active_run'),'R1');
  await timeout.next(1200);assert.equal(timeout.requests.length,2);

  const stale=harness();await stale.ctx.resumePendingRun('R1');
  const newPoll=stale.ctx.poll('R2',3);stale.ctx.RUNVIEW='R2';
  stale.saved.set('probator_active_run','R2');
  stale.reply(1,{status:'running',done:1,total:3});await newPoll;
  stale.reply(0,{status:'interrupted',done:2,total:5});await flush();
  assert.equal(stale.updates.length,1);
  assert.equal(stale.nodes['#runBtn'].disabled,true);
  assert.equal(stale.saved.get('probator_active_run'),'R2');

  const navigation=harness();await navigation.ctx.resumePendingRun('R1');
  navigation.reply(0,{status:'finished',done:5,total:5});await flush();
  const history=navigation.ctx.loadRunById('H1');
  navigation.reply(2,{run_id:'H1',summary:{total:1}});await history;
  navigation.reply(1,{run_id:'R1',summary:{total:5}});await flush();
  assert.deepEqual(navigation.rendered.map(run=>run.run_id),['H1']); // Completion cannot replace a chosen history report.

  const historyRace=harness();
  const a=historyRace.ctx.loadRunById('H1'),b=historyRace.ctx.loadRunById('H2');
  historyRace.reply(1,{run_id:'H2',summary:{total:1}});await b;
  historyRace.reply(0,{run_id:'H1',summary:{total:1}});await a;
  assert.deepEqual(historyRace.rendered.map(run=>run.run_id),['H2']);
  console.log('Progress UI: reconnect, HTTP failures, timeouts, partial stops, missing jobs and stale responses passed.');
})().catch(error=>{console.error(error);process.exitCode=1;});
