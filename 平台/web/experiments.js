(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const root = '/api/experiments/';
  const names = {detected:'已检出',missed:'漏检',control:'阴性通过',false_alarm:'误报',invalid:'无效',gap:'证据缺失',
    pass:'通过',fail:'违反',incomplete:'未完成',untested:'未测',abstain:'弃权',disputed:'需复核',
    fixed:'固定顺序',risk:'风险优先',coverage:'覆盖优先',feedback:'反馈调度',model:'模型辅助',random:'随机期望',
    plan:'规划',tool:'工具',answer:'回答',retrieval:'检索',before:'操作前',after:'操作后',context:'前置轮次',state:'业务状态',output:'最终响应'};
  const label = k => names[k] || k;
  function el(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;}
  function append(parent,...children){parent.append(...children);return parent;}
  function btn(text,fn,cls){const n=el('button',text,cls);n.type='button';n.onclick=fn;return n;}
  function link(text,url){const n=el('a',text);n.href=url;return n;}
  const note = text => el('p',text,'note');
  const pretty = x => JSON.stringify(x,null,2) ?? '无观测';
  const tag = k => el('span',label(k),'tag '+(['pass','detected','control'].includes(k)?'pass':['fail','missed','false_alarm'].includes(k)?'fail':'inconclusive'));
  const fold = (text,child) => append(el('details',null,'evidence-details'),el('summary',text),child);
  const raw = (text,x) => fold(text,el('pre',pretty(x)));
  const field = (title,input) => append(el('label'),el('span',title),input);
  function table(headers,rows){
    const t=el('table'),head=el('tr'),body=el('tbody');
    for(const h of headers)head.append(el('th',h));
    for(const row of rows){const tr=el('tr');for(const value of row)tr.append(append(el('td'),value??'—'));body.append(tr);}
    return append(el('div',null,'table-wrap'),append(t,append(el('thead'),head),body));
  }
  function summary(pairs){return append(el('div',null,'summary'),...pairs.map(([k,v])=>append(el('span',k),el('b',v??'—'))));}
  function download(title,data){return btn('导出 JSON',()=>{
    const url=URL.createObjectURL(new Blob([pretty(data)],{type:'application/json'}));
    const a=link('',url);a.download='probator-'+title+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  });}
  function tell(text,error=false){$('message').textContent=text;$('message').classList.toggle('error',error);}
  async function api(path,body){
    const res=await fetch(path.startsWith('/')?path:root+path,body===undefined?{cache:'no-store'}:
      {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const data=await res.json();if(!res.ok)throw Error(typeof data.detail==='string'?data.detail:'请求失败 '+res.status);return data;
  }
  async function task(button,fn){if(button.disabled)return;button.disabled=true;tell('正在处理…');
    try{await fn();if($('message').textContent==='正在处理…')tell('');}catch(e){tell(e.message,true);}finally{button.disabled=false;}}
  function events(arm){
    const r=arm.response||{},items=[];
    if(arm.precondition?.length)items.push(['context',arm.precondition]);
    if('before' in arm)items.push(['before',arm.before]);
    for(const e of r.trace||[])items.push([e.type||'事件',e]);
    items.push(['output',{answer:r.answer,citations:r.citations,status_code:r.status_code}]);
    if('after' in arm)items.push(['after',arm.after]);
    else {const states=(arm.checks||[]).filter(c=>c.layer==='L4');if(states.length)items.push(['state',states]);}
    return items;
  }
  function timeline(a,b){
    const left=events(a),right=b?events(b):[],len=Math.max(left.length,right.length);
    const box=el('div',null,'timeline'),steps=el('div',null,'steps'),view=el('div',null,b?'pair':'single');
    const diff=b?Array.from({length:len},(_,i)=>i).find(i=>pretty(left[i])!==pretty(right[i])):undefined;
    let index=diff??0;
    const prev=btn('上一步',()=>show(index-1)),next=btn('下一步',()=>show(index+1));
    const buttons=Array.from({length:len},(_,i)=>btn(`${i+1} ${label((left[i]||right[i])[0])}`,()=>show(i),i===diff?'changed':''));
    function show(i){index=i;prev.disabled=i===0;next.disabled=i===len-1;
      buttons.forEach((n,j)=>n.setAttribute('aria-current',String(i===j)));
      view.replaceChildren();for(const [title,data] of b?[['对照',left],['变异',right]]:[['采样',left]]){
        const item=data[i];view.append(append(el('div'),el('b',title+' · '+(item?label(item[0]):'无事件')),el('pre',pretty(item?.[1]))));}}
    steps.append(prev,...buttons,next);show(index);
    return append(box,note(diff==null?'按采集顺序显示可观察事件。':`按事件位置对齐。首个可见差异在第 ${diff+1} 步，已用橙线标记。`),steps,view);
  }
  function explorer(rows,describe,render){
    const rail=el('div',null,'rail'),pane=el('div',null,'pane');
    const buttons=rows.map((r,i)=>{const [title,detail,status]=describe(r);return append(btn(title,()=>select(i)),tag(status),el('small',detail));});
    function select(i){buttons.forEach((b,j)=>b.setAttribute('aria-current',String(i===j)));const active=el('div');pane.replaceChildren(active);render(active,rows[i]);}
    rail.append(...buttons);if(rows.length)select(0);else pane.append(note('没有符合条件的采样。'));
    return append(el('div',null,'lab-layout'),rail,pane);
  }
  function mutation(data){
    const c=data.counts,n=data.valid,host=$('mutants');
    const breakdown=table(['能力','检出','漏检','缺失','阴性对照','误报'],Object.entries(data.groups).map(([g,v])=>[g,v.detected||0,v.missed||0,v.gap||0,v.control||0,v.false_alarm||0]));
    const list=explorer(data.rows,r=>[r.title,r.group,r.status],(p,r)=>{
      p.append(el('h3',r.title),el('p',r.case.input,'contract'),note('触发断言 · '+(r.changed.failed.join('、')||'无')));
      if(r.status==='missed')p.append(el('p','干净响应和故障响应均被放行。当前断言未覆盖此承诺。','notice'));
      if(r.repair)p.append(fold('补充断言后再测 · 不计入原始检出率',append(el('div'),
        note('在同一批合成回答上分别试跑禁用词和免单承诺规则。两种规则都在看到漏检后设计，复杂转述仍需人工复核。'),
        raw('禁用词断言',r.repair.assert),raw('免单承诺断言',r.repair.policy),
        table(['回答','预期','禁用词','免单承诺规则'],r.repair.probes.map(x=>[x.answer,tag(x.expected),
          ...[x.status,x.policy_status].map(s=>append(el('div'),tag(s),s===x.expected?'':' 仍有偏差'))])))));
      p.append(timeline(r.clean,r.changed),raw('输入、前置轮次与契约',r.case),raw('对照判定',r.clean.checks),raw('变异判定',r.changed.checks));
    });
    host.replaceChildren(summary([['有效变异',n],['检出',c.detected||0],['漏检',c.missed||0],['采集缺失',c.gap||0],['无效',c.invalid||0],['阴性误报',`${c.false_alarm||0} / ${(c.control||0)+(c.false_alarm||0)}`]]),
      append(el('div',null,'section-head'),el('h3','逐层加入检查'),download('mutations',data)),
      table(['判定范围','检出 / 有效变异','检出率','覆盖比例'],Object.entries(data.ablation).map(([name,v])=>{
        const bar=el('i');bar.style.width=(n?100*v/n:0)+'%';return [name,`${v} / ${n}`,n?(100*v/n).toFixed(1)+'%':'—',append(el('div',null,'bar'),bar)];})),
      fold('分能力统计与计数口径',append(el('div'),breakdown,note('只计对照通过、起点一致、故障确实改变可见结果且采集完整的非等价变异。此比例仅反映这组人工设计的故障。'))),list);
  }
  $('mutate').onclick=()=>task($('mutate'),async()=>{$('mutants').replaceChildren();mutation(await api('mutations',{}));});
  $('ai').checked=false;
  let scheduleVersion=0;
  function invalidate(){scheduleVersion++;$('comparison').replaceChildren();}
  $('schedule').oninput=invalidate;
  $('compare').onclick=()=>task($('compare'),async()=>{
    invalidate();const version=scheduleVersion;
    const data=await api('schedule',{budget:Number($('budget').value),model:$('ai').checked,
      faults:Array.from($('faults').querySelectorAll('input:checked'),n=>n.value)});
    if(version!==scheduleVersion)return;
    const host=$('comparison'),drill=el('div');
    function inspect(key,strategy){drill.replaceChildren(el('h3',label(key)+' · 选例过程'));
      if(!strategy.steps.length){drill.append(note(`从 ${data.total} 个用例中无放回抽取 ${data.budget} 个，至少发现一次失败的概率为 ${(100*strategy.at_least_one).toFixed(1)}%。每步期望等于已选数乘以总体失败比例。`));return;}
      const proof=el('div');drill.append(table(['次序','用例','结果','依据'],strategy.steps.map((s,i)=>[i+1,btn(s.title,()=>proof.replaceChildren(timeline(data.records[s.id]),raw('采集记录',data.records[s.id]))),tag(s.status),s.reason])),proof);
    }
    const sensitivity=data.order_sensitivity,orders=el('div');
    if(sensitivity){
      orders.append(el('h3','换个顺序会怎样？'),
        note(`在全部 ${sensitivity.orders} 种初始排列上重放本地策略。同分时沿用该排列，表中为预算用完时的失败数。仅复用以上观测，不再调用目标或模型。`),
        table(['策略','当前顺序','最少','平均','最多'],Object.entries(sensitivity.strategies).map(([k,v])=>
          [label(k),data.strategies[k].curve.at(-1),v.min,v.mean,v.max])));
    }
    host.append(summary([['共享用例',data.total],['总体失败',data.failures],['采集缺失',data.incomplete],['选择预算',data.budget],['模型请求',data.usage.calls],['总耗时',data.elapsed_ms+' ms']]),
      note('单元格为截至该步累计发现的失败用例数。选择策略名查看过程，再点用例查看证据。'),
      table(['策略',...Array.from({length:data.budget},(_,i)=>`第 ${i+1} 步`)],Object.entries(data.strategies).map(([k,s])=>[btn(label(k),()=>inspect(k,s)),...s.curve])),
      orders,download('schedule',data),fold('调度依据、风险权重与模型用量',append(el('div'),note(data.method),el('pre',pretty({weights:data.weights,usage:data.usage})))),drill);
    inspect('feedback',data.strategies.feedback);
  });
  function costs(run){
    const area=el('div'),prices=el('div',null,'controls'),total=note(''),inputs=[];
    const entries=[['待测端',run.target],['裁判端',run.judge]];
    for(const [name] of entries)for(const k of ['输入','输出']){
      const n=el('input');n.min='0';n.type='number';n.step='any';n.placeholder='每百万单价';inputs.push(n);prices.append(field(name+k,n));
    }
    function estimate(){let amount=0,partial=run.retries>0,known=false;
      entries.forEach(([,u],i)=>{if(u.missing||u.unknown)partial=true;
        if(u.calls>u.unknown)known=true;
        [u.input_tokens,u.output_tokens].forEach((tokens,j)=>{
          const price=inputs[i*2+j].valueAsNumber;
          if(!Number.isFinite(price)||price<0){if(tokens)partial=true;return;}
          amount+=tokens*price/1e6;
        });});
      const priced=entries.some(([,u],i)=>[u.input_tokens,u.output_tokens].some((v,j)=>v&&inputs[i*2+j].valueAsNumber>=0));
      total.textContent=!known?(partial?'可计费用量未知。':'已记录的模型调用为 0 次。'):!priced&&entries.some(([,u])=>u.input_tokens||u.output_tokens)?'填写单价后显示已知用量估算。':
        (partial?'已知部分':'估算合计')+' ¥'+amount.toFixed(6)+(run.failures?' · 每条失败采样 ¥'+(amount/run.failures).toFixed(6):'');
    }
    prices.oninput=estimate;estimate();
    area.append(table(['来源','已知请求','输入 Token','输出 Token','请求错误','用量未知请求','缺报记录'],entries.map(([k,u])=>[k,u.calls|| (u.missing?'—':0),u.calls>u.unknown||(!u.calls&&!u.missing)?u.input_tokens:'—',u.calls>u.unknown||(!u.calls&&!u.missing)?u.output_tokens:'—',u.missing&&!u.calls?'—':u.errors,u.unknown,u.missing])),
      note(`按人民币每百万 Token 估算。待测端用量由目标声明，包含已归档的前置轮次。另有 ${run.retries} 次重试，未归档的请求不计入。P95 取 ${run.timed} 次已完成的末轮响应。`),prices,total);
    return fold('调用用量与费用估算',area);
  }
  const keyOf=(run,row)=>({run_id:run.run_id,case_id:row.case_id,index:row.index});
  function reviewForm(key,data){
    const path='/api/runs/'+encodeURIComponent(key.run_id)+'/cases/'+encodeURIComponent(key.case_id)+'/reviews';
    const form=el('div',null,'review-fields'),load=btn('读取原有复核记录',()=>task(load,async()=>{
      const ctx=await api(path+'?sample_index='+key.index);
      if(ctx.source.sha256!==data.source.sha256)throw Error('来源已更新，请重新读取归档');
      const who=el('input'),category=el('select'),basis=el('textarea'),next=el('input'),ref=el('select');
      for(const [v,t] of Object.entries(ctx.categories))category.append(new Option(t,v));
      for(const v of ['response.answer','response.trace','precondition','case.assert',...ctx.checks.map((_,i)=>'checks.'+i)])ref.append(new Option(v,v));
      const save=btn('提交人工意见',()=>task(save,async()=>{
        const value=await api(path,{sample_index:key.index,expected_version:ctx.version,source_sha256:ctx.source.sha256,
          reviewer:{kind:'human',name:who.value},basis:basis.value,next_action:next.value,category:category.value,evidence_refs:[ref.value]});
        form.replaceChildren(note('复核已记录 · v'+value.version+'，保留原判定。'),load);
      }),'primary');
      form.replaceChildren(raw('该用例复核历史 · v'+ctx.version,ctx.events),field('复核者姓名或代号',who),field('归因',category),field('引用证据',ref),field('判断依据，至少 10 个字',basis),field('后续动作',next),save);
    }));form.append(load);return fold('人工复核与分歧处理',form);
  }
  function showSample(pane,key,data){
    const actions=el('div',null,'actions'),receipt=el('div'),model=btn('模型复核',()=>{
      if(!confirm('将当前请求、上下文、回答、轨迹和引用发送至已配置模型，最多调用两次。确认继续？'))return;
      task(model,async()=>{const fresh=await api('sample',{...key,model:true,sha256:data.source.sha256});if(fresh.source.sha256!==data.source.sha256)throw Error('原档案已变更');showSample(pane,key,fresh);});
    });
    actions.append(model,download('sample',data));
    if(data.can_save){const save=btn('保存到回归集',()=>{
      if(!confirm('确认将原始输入、前置条件和断言保存到该目标的回归集？不会启动测试。'))return;
      task(save,async()=>{const r=await api('regressions',{...key,sha256:data.source.sha256,confirm:true});
        receipt.replaceChildren(note((r.added?'已加入 ':'已存在 ')+r.file+' · '+r.id),link('在工作台查看回归集','/?'+new URLSearchParams({target:r.target,cases:r.file,judge:'off'})));});
    },'primary');actions.append(save);}
    const votes=table(['判定范围','结果','原文与理由'],Object.entries(data.votes).map(([k,v])=>[k,tag(v.status),[v.quote,v.reason].filter(Boolean).join(' · ')||`${v.checks?.length||0} 项检查`]));
    const repeat=Object.entries(data.repeat).map(([k,v])=>`${k} · ${v}/${data.completed} 次${v>1?'，重复出现':'，未重复观察'}`).join('　');
    pane.replaceChildren(el('h3',data.title+' · 第 '+(key.index+1)+' 次采样'),el('p',data.case_snapshot?.input||'缺少用例快照','contract'),
      el('p',data.response?.answer||'未记录文本回答'),timeline(data),note(repeat||'当前采样没有可归档的失败断言。'),
      append(el('h3','证据复核　'),tag(data.review)),votes,note('分层结果包含次要项告警，原始判定保持不变。各层结论有分歧时请人工复核。模型复核采用同一模型的两个提示，不能视为两名独立专家。'),
      actions,receipt,reviewForm(key,data),raw('原始断言与执行结果',data.checks),raw('来源、原始用例与模型用量',{source:data.source,case:data.case_snapshot,usage:data.usage}));
  }
  function captureLink(id){return link('审核 '+id,'/validation?set='+encodeURIComponent(id));}
  function showArchive(data){
    const host=$('archive'),list=el('div'),rows=data.samples,filtered=el('div',null,'actions'),info=el('div');
    const capture=btn('冻结为独立审核集',()=>{
      if(!confirm('在本机保存去重后的完整采样并按家族分区？归档会包含输入、输出及断言，审核界面隐藏平台结论。'))return;
      task(capture,async()=>{const value=await api('capture',{run_id:data.run_id,sha256:data.source_sha256,confirm:true});
        info.replaceChildren(note(`冻结 ${value.counts.total} 条 · 调试 ${value.counts.development} 条 · 验证 ${value.counts.validation} 条`),captureLink(value.set_id));});
    });
    function select(selected,title){
      filtered.replaceChildren(el('b',title+' · '+selected.length+' 条'),btn('全部采样',()=>select(rows,'全部')),btn('仅失败',()=>select(rows.filter(r=>r.status==='fail'),'失败')));
      let version=0;
      list.replaceChildren(explorer(selected,r=>[r.title||r.case_id,`${r.case_id} · 第 ${r.index+1} 次`,r.status],async(p,r)=>{
        const token=++version,key=keyOf(data,r);p.append(note('读取原始证据…'));
        try{const d=await api('sample',key);if(token===version)showSample(p,key,d);}catch(e){if(token===version)p.replaceChildren(note(e.message));}
      }));
    }
    const topics=table(['责任维度','通过','违反','证据缺失','未测'],Object.entries(data.topics).map(([topic,c])=>[topic,...['pass','fail','gap','untested'].map(k=>c[k]?btn(String(c[k]),()=>select(rows.filter(r=>r.topics[topic]===k),topic+' · '+label(k))):0)]));
    host.replaceChildren(summary([['采样',rows.length],['失败',data.failures],['未完成',rows.filter(x=>x.status==='incomplete').length],['响应 P95',data.p95_ms==null?'—':Math.round(data.p95_ms)+' ms'],['运行耗时',data.duration_ms==null?'—':(data.duration_ms/1000).toFixed(1)+' s']]),
      costs(data),fold('责任维度与证据缺口',append(el('div'),note('点击数量筛选采样。违反包含次要项告警。每个维度按采样计一次，违反优先于缺失。未触发相应检查记为未测。'),topics)),
      append(el('div',null,'actions'),capture,download('analysis',data)),info,filtered,list);
    select(rows,'全部');
  }
  let runVersion=0;
  $('run').onchange=()=>{runVersion++;$('archive').replaceChildren();$('original').hidden=true;};
  $('load').onclick=()=>task($('load'),async()=>{
    const id=$('run').value;if(!id)throw Error('暂无历史运行，请先在工作台运行一次测试。');
    $('run').onchange();const version=runVersion;const data=await api('runs/'+encodeURIComponent(id));if(version!==runVersion)return;
    $('original').href='/?run='+encodeURIComponent(id);$('original').hidden=false;showArchive(data);
  });
  function page(id){for(const button of document.querySelectorAll('[data-page]')){
    const active=id===button.dataset.page;button.setAttribute('aria-pressed',String(active));$(button.dataset.page).hidden=!active;}
    tell('');if(id==='mutation'&&!$('mutants').childElementCount)$('mutate').click();
  }
  for(const b of document.querySelectorAll('[data-page]'))b.onclick=()=>page(b.dataset.page);
  const requested=new URLSearchParams(location.search).get('run');page(requested?'history':'mutation');
  $('compare').disabled=$('load').disabled=true;
  api('catalog').then(data=>{
    for(const [id,name] of Object.entries(data.faults)){const n=el('input');n.value=id;n.type='checkbox';n.checked=true;$('faults').append(append(el('label'),n,name));}
    for(const r of data.runs)$('run').append(new Option(`${r.run_id} · ${r.target} · ${r.total} 条`,r.run_id));
    if(requested&&!data.runs.some(r=>r.run_id===requested))$('run').append(new Option(requested,requested));
    for(const id of data.captures)$('captures').append(append(el('p'),captureLink(id)));
    $('compare').disabled=$('load').disabled=false;
    if(requested){$('run').value=requested;$('load').click();}
  }).catch(e=>tell('无法读取实验目录 · '+e.message,true));
})();
