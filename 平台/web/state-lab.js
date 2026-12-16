(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const labels = {recovered:'恢复通过', remaining:'仍失败', regression:'新增失败', stable:'均通过', unknown:'证据不足', unpaired:'无法配对'};
  const risks = {created:'写入数量', preserved:'原记录保护', fields:'字段一致', cancel:'取消意图', snapshot:'快照完整'};
  const status = {pass:'通过', fail:'失败', incomplete:'证据不足'};
  let report;
  function node(tag, text, cls) {
    const el = document.createElement(tag);
    if (text != null) el.textContent = text;
    if (cls) el.className = cls;
    return el;
  }
  const fmt = value => typeof value === 'object' ? JSON.stringify(value) : String(value);
  const ticket = row => row.room + ' 室 · ' + row.issue;
  function records(arm) {
    const box = node('div', null, 'records');
    if (!arm.before || !arm.after) {
      box.append(node('p','无法比对完整快照，不推断是否写入。','unknown-text'));
      return box;
    }
    const before = new Map(arm.before.map(item => [item.id,item]));
    const after = new Map(arm.after.map(item => [item.id,item]));
    for (const id of new Set([...before.keys(), ...after.keys()])) {
      const old = before.get(id), now = after.get(id);
      const changed = old && now && ticket(old) !== ticket(now);
      const line = node('div', null, !old ? 'add' : !now || changed ? 'change' : '');
      line.append(node('span',!old ? '新增' : !now ? '删除' : changed ? '修改' : '保留'), node('b',id),
        node('span',changed ? ticket(old)+' → '+ticket(now) : ticket(now || old)));
      box.append(line);
    }
    return box;
  }
  function renderArm(title, arm) {
    const section = node('section',null,'arm'), head = node('h4',title);
    head.append(node('span',status[arm.status],'tag '+(arm.status==='incomplete'?'inconclusive':arm.status)));
    const tool = arm.response.trace.find(e => e.type==='tool');
    section.append(head, node('p',arm.response.answer),
      node('p',tool ? '工具记录 · '+tool.name+' → '+tool.status+' / '+tool.result.id : '工具记录 · 无调用','note'),
      node('p',arm.prior_pass?'L1 输出与 L3 动作检查通过':'请复核 L1 与 L3 检查','note'), records(arm));
    const list = node('ul');
    for (const check of arm.checks.filter(c=>c.layer==='L4')) {
      const line = node('li', (check.skipped ? '待核验' : check.passed ? '通过' : '失败')+' · '+check.label,
        check.skipped ? 'unknown-text' : check.passed ? 'pass-text' : 'fail-text');
      if (!check.passed) line.append(node('div','期望 '+fmt(check.expected)+'，实际 '+fmt(check.actual),'note'));
      list.style.overflowWrap='anywhere';
      list.append(line);
    }
    const details=node('details');
    details.append(node('summary','查看快照、工具轨迹和全部断言'),node('pre',JSON.stringify(arm,null,2)));
    section.append(list,details);
    return section;
  }
  function inspect(index) {
    const row=report.rows[index], c=row.case;
    Array.from($('list').children).forEach((item,i)=>item.setAttribute('aria-current',String(index===i)));
    const question=node('div',null,'question');
    for (const turn of c.precondition.turns) question.append(node('span','前置请求 · '+turn));
    question.append(node('div',c.input));
    const expected=c.assert.business_state.create;
    const pair=node('div',null,'pair');
    pair.append(renderArm('基线组',row.baseline),renderArm('候选组',row.candidate));
    const reason=row.reason.replace(/created|fields|preserved|snapshot/g, key=>risks[key]);
    $('detail').replaceChildren(node('h3',c.title),node('p',reason+'。本轮新增风险覆盖 · '+(row.new_risks.map(k=>risks[k]).join('、')||'无'),'note'),
      question,node('p',expected?'预期只新增一张工单，'+ticket(expected)+'，原工单保持不变。':'预期所有工单保持不变。'),pair);
  }
  function render(data) {
    report=data;
    $('heading').textContent='候选组关闭「'+data.faults[data.disabled]+'」 · '+data.rows.length+' 组对照';
    $('usage').textContent='未测 '+data.untested.length+' 条 · 模型选例 '+data.model_choices+' 次 / 尝试 '+data.model_attempts+' 次';
    $('summary').replaceChildren();
    for (const [key,label] of Object.entries({additional_failures:'例仅查库发现',...labels})) {
      if (key==='unpaired' && !data.counts[key]) continue;
      const item=node('span'); item.append(node('b',data.counts[key]),label); $('summary').append(item);
    }
    $('list').replaceChildren();
    data.rows.forEach((row,i)=>{
      const b=node('button',(i+1)+'  '+row.case.title);
      const cls=({recovered:'pass',stable:'pass',remaining:'fail',regression:'fail'})[row.outcome] || 'inconclusive';
      b.append(node('span',labels[row.outcome],'tag '+cls)); b.onclick=()=>inspect(i); $('list').append(b);
    });
    inspect(Math.max(0,data.rows.findIndex(r=>r.outcome==='recovered' || (data.disabled==='blind' && r.outcome==='unknown'))));
    $('results').hidden=$('download').hidden=false;
  }
  async function run(event) {
    if (event) event.preventDefault();
    const payload={disable:$('disable').value,budget:Number($('budget').value),model:$('model').checked};
    const form=$('settings');
    for (const item of form.elements) item.disabled=true;
    $('results').hidden=$('download').hidden=true;
    $('message').className=''; $('message').textContent=payload.model?'正在选例并执行对照，模型不可用时将回退到本地。':'正在创建隔离数据库并执行对照…';
    try {
      const response=await fetch('/api/state-lab/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
      if (!response.ok) throw Error('实验请求失败（HTTP '+response.status+'），请检查平台连接后重试。');
      const data=await response.json();
      render(data);
      $('message').textContent=data.model_attempts>data.model_choices?'部分模型选择未生效，已回退本地选例。':'';
    } catch (err) {
      $('message').className='error'; $('message').textContent=err.message || '执行失败，请重试。';
    } finally {
      for (const item of form.elements) item.disabled=false;
    }
  }
  $('settings').onsubmit=run;
  $('settings').onchange=()=>{
    $('results').hidden=$('download').hidden=true;
    $('message').className='';
    $('message').textContent='参数已修改。请运行对照实验以更新结果。';
  };
  $('download').onclick=()=>{
    const url=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:'application/json'}));
    const link=node('a'); link.href=url; link.download='probator-tickets-'+report.disabled+'.json'; link.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  };
  // Automatic preview always stays local, including when the browser restores form state.
  $('model').checked=false;
  run();
})();
