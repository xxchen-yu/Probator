(function () {
  'use strict';
  const drafts = new Map();
  let active = null, generation = 0;
  const labels = {review:'复核意见', revision:'断言修订', replay:'固定响应回放'};
  const node = (tag, cls, text) => {const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n;};
  const button = (text, action, cls='') => {const n=node('button','rv-btn '+cls,text);n.type='button';n.onclick=action;return n;};
  const pretty = value => JSON.stringify(value, null, 2);
  const sampleName = i => i == null ? '代表样本' : '第 '+(i+1)+' 次采样';
  const statusName = c => !c ? '无此断言' : (c.skipped ? '已跳过' : c.passed ? '通过' : '未通过');
  const time = v => new Date(v).toLocaleString('zh-CN',{hour12:false});
  function field(parent, label, control) {
    const wrap=node('label','rv-field');wrap.append(node('span','rv-label',label),control);parent.append(wrap);return control;
  }
  function input(value, limit=4000, multiline=false) {const n=node(multiline?'textarea':'input');n.value=value||'';n.maxLength=limit;if(multiline)n.rows=4;return n;}
  function select(options,value) {const n=node('select');options.forEach(([v,t])=>{const o=node('option','',t);o.value=v;n.append(o);});n.value=value==null?'':String(value);return n;}
  function details(parent, title, value, open=false) {
    const d=node('details','rv-details');d.open=open;d.append(node('summary','',title),node('pre','rv-json',typeof value==='string'?value:pretty(value)));parent.append(d);return d;
  }
  async function api(url, payload) {
    const response=await fetch(url,payload===undefined?undefined:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    let value;try{value=await response.json();}catch(_){throw new Error('服务返回异常，请确认平台仍在运行。');}
    if(!response.ok){const e=new Error(typeof value.detail==='string'?value.detail:'请求失败（'+response.status+'）');e.status=response.status;throw e;}
    return value;
  }
  function download(value,name) {const url=URL.createObjectURL(new Blob([pretty(value)],{type:'application/json'}));const a=node('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
  function identity(s) {return s.base+'?'+(s.sample==null?'representative':s.sample);}
  function draft(s) {const key=identity(s);if(!drafts.has(key))drafts.set(key,{kind:'human',name:'',category:'insufficient_evidence',check:'',basis:'',next:'',refs:[],assertions:'',reason:'',review:'',revision:'',dirty:false});return drafts.get(key);}
  function mark(s) {draft(s).dirty=true;}
  function bind(n,s,key) {const update=()=>{draft(s)[key]=n.value;mark(s);};n.addEventListener('input',update);if(n.tagName==='SELECT')n.addEventListener('change',update);return n;}
  function setMessage(s,text,error=false) {s.message.textContent=text;s.message.classList.toggle('error',error);s.message.setAttribute('role',error?'alert':'status');}
  function payload(s) {return {source_sha256:s.data.source.sha256,expected_version:s.data.version,sample_index:s.sample,reviewer:{kind:draft(s).kind,name:draft(s).name}};}
  async function load(s,success) {
    const serial=++s.serial;
    try {
      const value=await api(s.base+(s.sample==null?'':'?sample_index='+s.sample));
      if(active!==s||serial!==s.serial)return;
      s.data=value;render(s);if(success)setMessage(s,success);
    } catch(e) {if(active!==s||serial!==s.serial)return;s.content.replaceChildren(node('p','rv-note',e.message),button('重新加载',()=>load(s)));}
  }
  async function mutate(s,path,data,success,after) {
    if(s.busy)return;s.busy=true;setMessage(s,'正在保存…');s.content.querySelectorAll('button').forEach(n=>n.disabled=true);
    try {const saved=await api(s.base+path,{...payload(s),...data});if(after)after(saved);await load(s,success);}
    catch(e) {
      if(active!==s)return;setMessage(s,e.message,true);
      if(e.status===409){const refresh=button('刷新记录并保留草稿',()=>load(s,'已刷新，请核对新记录后重新提交。'));s.message.append(document.createTextNode(' '),refresh);}
    }finally{s.busy=false;if(active===s)s.content.querySelectorAll('button').forEach(n=>n.disabled=false);}
  }
  function render(s) {
    const data=s.data,d=draft(s);s.content.replaceChildren();
    const toolbar=node('div','rv-toolbar');
    const samples=[['','代表样本']];for(let i=0;i<data.sample_count;i++)samples.push([i,'第 '+(i+1)+' 次采样']);
    const chooser=select(samples,s.sample);chooser.disabled=s.fixed;chooser.setAttribute('aria-label','复核采样');chooser.onchange=()=>{s.sample=chooser.value===''?null:Number(chooser.value);load(s);};toolbar.append(chooser);
    toolbar.append(button('导出证据与历史',async()=>{try{download(await api(s.base+'/export'+(s.sample==null?'':'?sample_index='+s.sample)),s.run+'-'+s.caseId+'-review.json');setMessage(s,'已导出当前证据、全部复核与回放历史。');}catch(e){setMessage(s,e.message,true);}}));
    s.content.append(toolbar);
    const latest=data.events.filter(e=>e.type==='review'&&e.source.sha256===data.source.sha256).slice(-1)[0];
    s.content.append(node('p','rv-summary',latest ? '最近意见：'+data.categories[latest.data.category]+' · '+(latest.data.reviewer.kind==='agent'?'Agent 辅助 · 待复核':'人工填写 · 身份自声明') : '尚无正式复核记录'));
    const evidence= node('details','rv-details');evidence.append(node('summary','','核对完整证据与原始断言'));
    const source=data.source;
    evidence.append(node('p','rv-note','证据 SHA-256：'+source.sha256+' · 原报告状态：'+data.original_status+' · '+sampleName(s.sample)));
    details(evidence,'当前采样回答',data.response||{});details(evidence,'前置轮次',data.precondition);details(evidence,'完整工具与检索轨迹',(data.response||{}).trace||[]);
    details(evidence,'引用',(data.response||{}).citations||[]);details(evidence,'原始用例快照',data.case_snapshot);details(evidence,'原始断言结果',data.checks);s.content.append(evidence);
    if(data.suggestion) {
      const suggestion=node('details','rv-details rv-suggestion');suggestion.open=!latest;
      suggestion.append(node('summary','','Agent 辅助审查建议 · 待业务确认'));
      suggestion.append(node('p','rv-label',data.categories[data.suggestion.category]),node('p','rv-prose',data.suggestion.basis),node('p','rv-note','建议动作：'+data.suggestion.next_action));
      suggestion.append(button('将建议填入复核草稿',()=>{Object.assign(d,{kind:'agent',name:'Codex 辅助审查',category:data.suggestion.category,basis:data.suggestion.basis,next:data.suggestion.next_action,refs:data.suggestion.evidence_refs,dirty:true});render(s);s.content.querySelector('[data-review-basis]').focus();}));
      s.content.append(suggestion);
    }
    const form=node('form','rv-form');form.append(node('h4','','提交复核意见'));
    const row=node('div','rv-grid');
    field(row,'意见来源',bind(select([['human','人工复核（身份自声明）'],['agent','Agent 辅助复核（待复核）']],d.kind),s,'kind'));
    field(row,'复核者',bind(input(d.name,80),s,'name'));form.append(row);
    const row2=node('div','rv-grid');field(row2,'问题归类',bind(select(Object.entries(data.categories),d.category),s,'category'));
    const scopes=[['','整个当前采样']].concat(data.checks.map((c,i)=>[i,(c.passed?'通过 · ':'未通过 · ')+c.id]));
    field(row2,'复核范围',bind(select(scopes,d.check),s,'check'));form.append(row2);
    const basis=field(form,'判断依据（至少 10 字，说明期望与实际证据）',bind(input(d.basis,4000,true),s,'basis'));basis.required=true;basis.minLength=10;basis.dataset.reviewBasis='';
    const next=field(form,'后续动作 / 仍需确认的业务条件',bind(input(d.next,2000,true),s,'next'));next.required=true;next.rows=2;
    const refs=node('fieldset','rv-refs');refs.append(node('legend','','引用的证据（至少一项）'));
    const choices=[['response.answer','回答'],['precondition','前置轮次'],['response.trace','工具 / 检索轨迹'],['response.citations','引用'],['case.assert','原始用例契约']];
    data.checks.forEach((c,i)=>{if(!c.passed&&!c.skipped)choices.push(['checks.'+i,c.id]);});
    d.refs.forEach(r=>{if(!choices.some(c=>c[0]===r)&&/^checks\.\d+$/.test(r)&&data.checks[Number(r.slice(7))])choices.push([r,data.checks[Number(r.slice(7))].id]);});
    choices.forEach(([value,title])=>{const label=node('label');const c=node('input');c.type='checkbox';c.value=value;c.checked=d.refs.includes(value);c.onchange=()=>{d.refs=Array.from(refs.querySelectorAll('input:checked'),n=>n.value);mark(s);};label.append(c,document.createTextNode(title));refs.append(label);});form.append(refs);
    form.append(node('p','rv-note',data.reviewer_notice));
    const submit=node('button','rv-btn primary','保存复核意见');submit.type='submit';form.append(submit);
    form.onsubmit=e=>{e.preventDefault();if(!d.refs.length){setMessage(s,'请选择至少一项证据。',true);return;}mutate(s,'',{category:d.category,check_index:d.check===''?null:Number(d.check),basis:d.basis,next_action:d.next,evidence_refs:d.refs},'复核已保存；原始判定与分数保持原样。',saved=>{d.review=saved.event.id;d.basis='';d.next='';d.refs=[];d.dirty=false;});};s.content.append(form);
    revisionForm(s);history(s);
  }
  function revisionForm(s) {
    const data=s.data,d=draft(s),section=node('details','rv-details');
    section.append(node('summary','','修订断言与离线回放'));
    section.append(node('p','rv-note','修订只保存为独立草稿。固定响应回放仅重判 L1 / L3，不调用 Agent 或 L2，不改变历史报告。'));
    const matching=data.events.filter(e=>e.source.sha256===data.source.sha256);
    const reviews=matching.filter(e=>e.type==='review');
    const revisions=matching.filter(e=>e.type==='revision');
    if(data.case_snapshot&&reviews.length) {
      const form=node('form','rv-form');
      field(form,'关联复核意见',bind(select(reviews.map(e=>[e.id,'#'+e.sequence+' '+data.categories[e.data.category]+' · '+e.data.reviewer.name]),d.review||reviews[reviews.length-1].id),s,'review'));
      if(!d.review)d.review=reviews[reviews.length-1].id;
      const editor=field(form,'完整 assert JSON（保留 input、前置条件及其他用例字段）',bind(input(d.assertions||pretty(data.case_snapshot.assert),24000,true),s,'assertions'));editor.rows=12;editor.classList.add('rv-code');
      const reason=field(form,'修订理由（至少 10 字，说明契约依据）',bind(input(d.reason,4000,true),s,'reason'));reason.required=true;reason.minLength=10;reason.rows=2;
      const save=node('button','rv-btn','另存断言修订');save.type='submit';form.append(save);
      form.onsubmit=e=>{e.preventDefault();let assertions;try{assertions=JSON.parse(editor.value);}catch(_){setMessage(s,'断言 JSON 格式不正确，请检查引号与逗号。',true);editor.focus();return;}mutate(s,'/revisions',{assertions,reason:d.reason,review_id:d.review},'修订已单独保存，可选择此版本回放。',saved=>{d.revision=saved.event.id;d.assertions='';d.reason='';d.dirty=false;});};section.append(form);
    } else section.append(node('p','rv-note',data.case_snapshot?'先提交复核意见，即可关联保存断言修订。':'缺少唯一用例快照，此记录只支持复核与证据导出。'));
    const actions=node('div','rv-replay-actions');
    const options=[['','原始断言 · 当前判定引擎']].concat(revisions.map(e=>[e.id,'修订 #'+e.sequence+' · '+e.data.reason.slice(0,45)]));
    const version=select(options,d.revision);version.setAttribute('aria-label','回放规则版本');version.onchange=()=>{d.revision=version.value;};actions.append(version);
    const run=button('回放固定响应',()=>mutate(s,'/replays',{revision_id:version.value||null},'回放完成，结果已追加到下方历史。'));run.disabled=!data.can_replay;actions.append(run);section.append(actions);
    if(!data.can_replay)section.append(node('p','rv-note','缺少必要快照，无法安全重判。'));s.content.append(section);
  }
  function history(s) {
    const box=node('section','rv-history');box.append(node('h4','','复核历史 · '+s.data.events.length+' 条'));
    if(!s.data.events.length)box.append(node('p','rv-note','保存的意见、修订与回放会按时间保留在这里。'));
    s.data.events.slice().reverse().forEach(event=>{
      const e=event.data,item=node('details','rv-details');
      const same=event.source.sha256===s.data.source.sha256;
      item.append(node('summary','','#'+event.sequence+' '+labels[event.type]+' · '+time(event.recorded_at)+(same?'':' · 其他采样 / 证据版本')));
      item.append(node('p','rv-note',sampleName(event.source.sample_index)+' · 记录 '+event.id));
      if(event.type==='review') {
        item.append(node('p','rv-label',s.data.categories[e.category]+' · '+(e.reviewer.kind==='agent'?'Agent 辅助 · 待复核':'人工填写 · 身份自声明')+' · '+e.reviewer.name));
        item.append(node('p','rv-prose',e.basis),node('p','rv-note','后续动作：'+e.next_action),node('p','rv-note','证据位置：'+e.evidence_refs.join('、')));
      } else if(event.type==='revision') {
        item.append(node('p','rv-prose',e.reason));details(item,'断言修改明细（删除项也完整保留）',e.assertion_diff);
        item.append(button('导出独立用例',()=>download({name:s.caseId+' · 复核修订',cases:[e.case_snapshot],review_provenance:{event_id:event.id,source:event.source,case_sha256:e.case_sha256,notice:'复核修订草稿，未替换原套件。'}},s.caseId+'-'+event.id+'.json')));
      } else {
        const outcome=node('div','rv-replay-result');
        [['历史 L1 / L3',e.original],['当前引擎 · 原断言',e.current_original_rules],['当前引擎 · 所选断言',e.revised_rules]].forEach(([label,value])=>{outcome.append(node('span',value.scoped_passed?'rv-ok':'rv-bad',label+'：'+(value.scoped_passed?'范围内未见阻断':'范围内仍有失败')));});item.append(outcome);
        e.limitations.forEach(t=>item.append(node('p','rv-note',t)));
        diffTable(item,'判定引擎变化',e.engine_changes);diffTable(item,'断言修订影响',e.rule_changes);
        details(item,'历史 L2（未重新判定）',e.historical_l2);details(item,'完整回放数据',e);item.open=s.data.events[s.data.events.length-1]===event;
      }box.append(item);
    });s.content.append(box);
  }
  function diffTable(parent,title,changes) {
    const d=node('details','rv-details');d.append(node('summary','',title+' · '+changes.length+' 项'));
    if(!changes.length)d.append(node('p','rv-note','没有变化。'));
    changes.forEach(c=>{const row=node('div','rv-diff');row.append(node('strong','',c.id),node('span','',statusName(c.before)+' → '+statusName(c.after)));details(row,'查看期望、实际与解释',{before:c.before,after:c.after});d.append(row);});parent.append(d);
  }
  function mount(body,run,record,sampleIndex=null) {
    if(!run||!run.run_id)return;
    const root=node('section','rv-panel');root.append(node('h3','','结果复核'));
    root.append(node('p','rv-note','保留原始失败，记录证据与分歧。复核意见不覆盖机器结论。'));
    const message=node('div','rv-message');message.setAttribute('role','status');message.setAttribute('aria-live','polite');
    const content=node('div','rv-content');content.append(node('p','rv-note','正在读取复核记录…'));root.append(message,content);body.append(root);
    const s={root,message,content,run:run.run_id,caseId:record.id,base:'/api/runs/'+encodeURIComponent(run.run_id)+'/cases/'+encodeURIComponent(record.id)+'/reviews',sample:sampleIndex,fixed:sampleIndex!=null,serial:0,busy:false,id:++generation};active=s;load(s);
  }
  window.addEventListener('beforeunload',e=>{if(Array.from(drafts.values()).some(d=>d.dirty)){e.preventDefault();e.returnValue='';}});
  window.CaseReview={mount};
})();
