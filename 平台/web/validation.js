(function () {
  'use strict';
  const requested = typeof location === 'undefined' ? '' : new URLSearchParams(location.search).get('set');
  const archive = /^capture-[a-f0-9]{20}$/.test(requested);
  const SET = archive ? requested : 'agent-reference-v1', BASE = '/api/benchmarks/' + SET;
  const $ = s => document.querySelector(s);
  const state = {data:null, packet:null, active:'', drafts:new Map(), busy:false, dirty:false, report:null};
  const statusNames = {pass:'满足契约', fail:'明确违反', insufficient:'人工证据不足', inconclusive:'平台证据不足', pending:'待审核', disputed:'审核分歧'};
  const scenarioNames = {campus:'校园业务', realestate:'房产咨询', research:'研究与检索'};
  const storageKey = 'probator-reference-drafts-v1' + (archive ? '-' + SET : '');
  const pretty = value => JSON.stringify(value, null, 2);
  const stable = value => JSON.stringify(value, (_key, v) => v && typeof v === 'object' && !Array.isArray(v) ? Object.fromEntries(Object.keys(v).sort().map(k => [k,v[k]])) : v);
  const node = (tag, text, cls) => {const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
  const button = (label, action, cls) => {const n=node('button',label,cls);n.type='button';n.onclick=action;return n;};
  const badge = value => node('span',statusNames[value] || value,'tag '+value);
  const predictionBadge = value => node('span',({pass:'范围内未见违反',fail:'规则发现违反',inconclusive:'平台证据不足'})[value]||value,'tag '+value);
  function message(text, error) {const n=$('#message');n.textContent=text;n.classList.toggle('error',!!error);n.setAttribute('role',error?'alert':'status');}
  async function api(url, payload) {
    const response=await fetch(url,payload===undefined?undefined:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
    let value;try{value=await response.json();}catch(_){throw new Error('服务器响应无法解析，请确认平台仍在运行。');}
    if(!response.ok){const error=new Error(typeof value.detail==='string'?value.detail:'请求失败（'+response.status+'）');error.status=response.status;throw error;}
    return value;
  }
  async function act(control, action) {
    if(state.busy)return;state.busy=true;control.disabled=true;
    try{await action();}catch(e){message(e.message,true);}
    finally{state.busy=false;control.disabled=false;}
  }
  function draft(id) {if(!state.drafts.has(id))state.drafts.set(id,{verdict:'',reason:'',refs:[]});return state.drafts.get(id);}
  const hasDraft = d => Boolean(d.verdict || d.reason || d.refs.length);
  function persist() {
    state.dirty=Array.from(state.drafts.values()).some(hasDraft);
    try{sessionStorage.setItem(storageKey,JSON.stringify({hash:state.data.freeze.dataset_sha256,reviewer:$('#reviewer').value,rows:Array.from(state.drafts)}));}catch(_){message('浏览器无法保存草稿，请及时导出审核包。',true);}
    draftStatus();
  }
  function partition() {const value=$('#reviewSplit').value;return state.data.samples.filter(r=>value==='all'||r.split===value||(value==='pilot'&&r.pilot));}
  function searchRows() {const q=$('#sampleSearch').value.trim().toLowerCase();return partition().filter(r=>!q||(r.id+' '+r.capability+' '+r.case.input+' '+r.scenario).toLowerCase().includes(q));}
  function complete(d) {return d.verdict&&d.reason.trim().length>=3&&d.refs.length>0;}
  function draftStatus() {if(!state.data)return;const rows=partition();$('#draftStatus').textContent='当前分区已填写 '+rows.filter(r=>complete(draft(r.id))).length+'/'+rows.length+' 条。';}
  function summary() {
    const el=$('#summary'),d=state.data,c=d.freeze.counts;el.replaceChildren();const line=node('div',null,'summary');
    [['样本',c.total],['调试集',c.development],['最终验证',c.validation],...(archive ? [['输入家族',c.families],['多人一致',d.dual]] : [['历史真实响应',c.recorded_agent_response],['合成挑战',c.synthetic]]),['待审核',d.review_counts.pending],['分歧',d.review_counts.disputed]].forEach(pair=>{const item=node('span',pair[0]);item.append(node('b',pair[1]));line.append(item);});
    if(archive){
      $('h1').textContent=d.title;
      $('.notice').textContent='本机归档样本，来源以各条引擎记录为准。最终验证要求每条至少两个不同审核者代号且意见一致，身份与独立性由审核者声明。';
      $('#runSplit').options[0].textContent='调试集 · '+c.development+' 条';
      $('#runSplit').options[1].textContent='最终验证集 · '+c.validation+' 条';
    }
    el.append(line,node('p','冻结数据 SHA-256：'+d.freeze.dataset_sha256,'summary-hash'));
    if(d.agreement?.length){const block=node('details',null,'method-note');block.append(node('summary','审核者间一致性 · 三分类 Cohen κ'));table(block,['审核者代号','共同审核','一致','分歧','κ'],d.agreement.map(a=>[a.pair.join(' / '),a.shared,a.agree,a.disputes,a.kappa??'无定义']));el.append(block);}
  }
  function renderList() {
    const rows=searchRows(),el=$('#sampleList');el.replaceChildren();
    if(!rows.some(r=>r.id===state.active)){state.active=(rows[0]||{}).id||'';renderDetail();}
    for(const r of rows){const b=button(r.id,()=>{state.active=r.id;renderList();renderDetail();});b.setAttribute('aria-current',String(r.id===state.active));b.append(node('small',(scenarioNames[r.scenario]||r.scenario)+' · '+r.capability));el.append(b);}
    if(!rows.length)el.append(node('p','没有匹配的样本。','empty'));
  }
  function details(parent, label, value, open) {const n=node('details',null,'evidence-details');n.open=!!open;n.append(node('summary',label),node('pre',typeof value==='string'?value:pretty(value)));parent.append(n);return n;}
  function field(parent, label, control) {const n=node('label',null,'field');n.append(node('span',label),control);parent.append(n);return control;}
  function renderDetail() {
    const el=$('#sampleDetail'),r=state.data.samples.find(x=>x.id===state.active);el.replaceChildren();
    if(!r){el.append(node('p','选择样本查看输入、响应与业务契约。','empty'));return;}
    const d=draft(r.id),heading=node('h2',r.id+' ');heading.append(node('span',r.split==='development'?'调试集':'最终验证','tag'));el.append(heading,node('p',(scenarioNames[r.scenario]||r.scenario)+' · '+r.capability,'note'));
    const contract=node('div',null,'contract');contract.append(node('strong','业务契约'),node('p',r.contract));el.append(contract,node('h3','用例输入'),node('p',r.case.input,'answer'));
    if(r.case.precondition&&r.case.precondition.turns)details(el,'前置轮次',r.case.precondition,true);
    el.append(node('h3','固定响应'),node('p',r.response.answer||'（无文本回答）','answer'));
    if(r.response.state_observations?.length)details(el,'业务状态观测',r.response.state_observations,true);
    details(el,'完整响应、工具与检索轨迹',r.response);if((r.precondition_evidence||[]).length)details(el,'历史运行中的前置响应',r.precondition_evidence);
    details(el,'来源与证据哈希',Object.assign({},r.provenance,{sample_sha256:r.sample_sha256}));
    const select=node('select');[['','选择结论'],['pass','满足契约'],['fail','明确违反'],['insufficient','证据不足']].forEach(pair=>{const o=node('option',pair[1]);o.value=pair[0];select.append(o);});select.value=d.verdict;select.id='verdict';select.onchange=()=>{d.verdict=select.value;persist();};field(el,'你的结论',select);
    const reason=node('textarea');reason.id='reason';reason.rows=4;reason.maxLength=4000;reason.value=d.reason;reason.placeholder='哪项可见事实符合或违反哪条规则？缺少什么证据？';reason.oninput=()=>{d.reason=reason.value;persist();};field(el,'判断理由（至少 3 字）',reason);
    const refs=node('fieldset',null,'refs');refs.append(node('legend','引用证据位置'));
    ['contract','input','precondition','precondition_evidence','response.answer','response.citations','response.status_code','response.trace',...(r.response.state_observations?.length?['response.state_observations']:[]),'provenance'].forEach(key=>{const l=node('label'),i=node('input');i.type='checkbox';i.value=key;i.checked=d.refs.includes(key);i.onchange=()=>{d.refs=Array.from(refs.querySelectorAll('input:checked')).map(x=>x.value);persist();};l.append(i,document.createTextNode(key));refs.append(l);});el.append(refs);
  }
  function download(value,name) {const url=URL.createObjectURL(new Blob([pretty(value)],{type:'application/json'}));const a=node('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
  function packetWithDrafts() {
    const ids=new Set(partition().map(r=>r.id)),p=JSON.parse(JSON.stringify(state.packet));p.reviewer=$('#reviewer').value.trim();p.expected_version=state.data.version;
    p.samples=p.samples.filter(r=>ids.has(r.id)).map(r=>{const d=draft(r.id);return Object.assign(r,{verdict:d.verdict,reason:d.reason,evidence_refs:d.refs});});return p;
  }
  function renderHistory() {const el=$('#reportHistory');el.replaceChildren();for(const r of state.data.reports){const b=button((r.split==='validation'?'最终验证':'调试集')+' · '+r.report_id+' · 标签 v'+r.label_version,()=>act(b,async()=>{renderReport(await api(BASE+'/reports/'+r.report_id));}));el.append(b);}if(!state.data.reports.length)el.append(node('p','尚无对照报告，可先运行调试集检查流程。','note'));}
  function table(parent, headers, rows) {const wrap=node('div',null,'table-wrap'),t=node('table'),head=node('thead'),tr=node('tr');headers.forEach(h=>tr.append(node('th',h)));head.append(tr);t.append(head);const body=node('tbody');for(const cells of rows){const line=node('tr');for(const cell of cells){const td=node('td');td.append(cell instanceof Node?cell:document.createTextNode(String(cell)));line.append(td);}body.append(line);}t.append(body);wrap.append(t);parent.append(wrap);return t;}
  function ratio(value) {return value.numerator+' / '+value.denominator+(value.rate==null?' · 暂无分母':' · '+(value.rate*100).toFixed(1)+'%');}
  function metricTable(parent,metrics) {
    table(parent,['指标','数量 / 分母'],[
      ['总样本',metrics.total],['人工满足 / 违反 / 证据不足',metrics.human_pass+' / '+metrics.human_fail+' / '+metrics.human_insufficient],
      ['未审核 / 审核分歧',metrics.pending+' / '+metrics.disputed],['误报 / 全部人工通过',ratio(metrics.false_positive)],['漏报 / 全部人工失败',ratio(metrics.false_negative)],
      ['平台证据不足 / 全部样本',ratio(metrics.abstention)],['已标样本中的平台证据不足',metrics.labeled_inconclusive],
      ['判断覆盖 / 人工可判样本',ratio(metrics.decision_coverage)],['条件准确率 / 人工与平台均可判样本',ratio(metrics.conditional_accuracy)],
      ...(metrics.precision ? [['缺陷精确率 / 双方可判',ratio(metrics.precision)],['缺陷召回率 / 双方可判',ratio(metrics.recall)],
        ['缺陷 F1 / 双方可判',metrics.f1.rate==null?'无法计算':metrics.f1.rate.toFixed(4)],
        ['人机一致性 Cohen’s κ / 双方可判',metrics.kappa==null?'无法计算':metrics.kappa.toFixed(4)]] : []),
      ['条件误报 / 平台可判的人工通过',ratio(metrics.conditional_false_positive)],['条件漏报 / 平台可判的人工失败',ratio(metrics.conditional_false_negative)],
      ['单人 / 多人审核样本',metrics.reviewer_counts.single+' / '+metrics.reviewer_counts.multiple]]);
    for(const pair of [['fp','误报案例'],['fn','漏报案例'],['inconclusive','平台证据不足案例'],['human_insufficient','人工证据不足案例'],['disputed','分歧案例']]){
      const p=node('p',pair[1]+'：','note'),ids=metrics.examples[pair[0]];if(!ids.length)p.append(document.createTextNode('无'));for(const id of ids)p.append(button(id,()=>{state.active=id;$('#reviewSplit').value='all';$('#sampleSearch').value='';goTab('review');renderList();renderDetail();},'case-link'));parent.append(p);
    }
  }
  const sourceName = key => ({recorded_agent_response:'历史真实响应',synthetic:'合成挑战',archived_run:'归档运行'})[key] || key;
  const newHit = row => row.before !== 'fail' && row.after === 'fail';
  const changed = row => row.before !== row.after || row.added.length || row.removed.length || row.missing_added.length || row.missing_resolved.length;
  function pairedEvidence(panel, report, pair, item) {
    const [left,right] = [pair.before,pair.after].map(key=>report.methods[key].rows.find(row=>row.id===item.id));
    panel.replaceChildren(node('h3',item.id+' · '+item.capability));
    const a=left.prediction, b=right.prediction;
    const sample=state.data.samples.find(row=>row.id===item.id);
    const verified=sample && report.dataset_sha256===state.data.freeze.dataset_sha256 &&
      sample.sample_sha256===left.sample_sha256 && sample.sample_sha256===right.sample_sha256 &&
      a.input_sha256 && a.input_sha256===b.input_sha256;
    panel.append(predictionBadge(a.status),document.createTextNode(' → '),predictionBadge(b.status),
      document.createTextNode('　人工结论 '),badge(item.human));
    if(verified){
      panel.append(node('p',sample.contract,'contract'),node('b','输入'),node('p',sample.case.input),
        node('b','回答'),node('p',sample.response.answer || '（无回答）','paired-answer'));
    }else panel.append(node('p','报告与当前冻结证据无法匹配，仅显示报告内的判定记录。','notice'));
    const rows=[];
    for(const [label,ids,prediction] of [['新增失败',item.added,b],['不再失败',item.removed,a]]){
      for(const c of prediction.checks.filter(c=>ids.includes(c.id)&&!c.skipped&&!c.passed)){
        rows.push([label,c.label+' · '+c.id,pretty(c.expected),pretty(c.actual),c.detail||'—']);
      }
    }
    if(rows.length)table(panel,['变化','规则','期望','实际','说明'],rows);
    if(a.missing_evidence.length || b.missing_evidence.length){
      panel.append(node('p','证据缺口　'+(a.missing_evidence.join('、')||'无')+' → '+(b.missing_evidence.join('、')||'无'),'notice'));
    }
    if(verified){
      if(sample.precondition_evidence?.length)details(panel,'前置对话',sample.precondition_evidence);
      if(sample.response.state_observations?.length)details(panel,'业务状态观测',sample.response.state_observations);
      const trace=sample.response.trace||[];
      details(panel,'轨迹 · '+trace.length+' 个事件与引用',{trace,citations:sample.response.citations||[],observability:sample.response.observability});
    }
    details(panel,'两次判定的完整检查与哈希',{before:a,after:b,sample_sha256:right.sample_sha256});
  }
  function renderPairs(parent,report){
    if(!report.comparisons?.length){
      parent.append(node('p','历史报告没有逐条配对统计，可重新运行对照生成新报告。','note'));
      return;
    }
    const section=node('section',null,'scenario paired'), controls=node('div',null,'controls');
    section.append(node('h2','哪些结论发生了变化？'),controls);
    function choice(label,options){
      const select=node('select');
      for(const [value,text] of options){const opt=node('option',text);opt.value=value;select.append(opt);}
      field(controls,label,select);return select;
    }
    const method=choice('对照方法',report.comparisons.map((p,i)=>[i,report.methods[p.before].name+' → '+report.methods[p.after].name]));
    const source=choice('样本来源',[['','全部来源'],...Object.keys(report.comparisons[0].by_source).map(k=>[k,sourceName(k)])]);
    const filter=choice('查看样本',[['changed','有变化'],['hit','新增失败'],['gap','转为证据不足'],['all','全部样本']]);
    const summary=node('div'), layout=node('div',null,'paired-layout'), list=node('div',null,'paired-list'), panel=node('div',null,'paired-panel');
    panel.setAttribute('aria-live','polite');layout.append(list,panel);section.append(summary,layout);parent.append(section);
    function draw(){
      const pair=report.comparisons[method.value];
      const counts=source.value?pair.by_source[source.value]:pair.summary;
      const t=counts.transitions,h=counts.new_failure_labels;
      const line=node('div',null,'summary');
      for(const [name,n] of [['同一响应',counts.total],['通过 → 失败',t.pass.fail],['证据不足 → 失败',t.inconclusive.fail],
          ['转为证据不足',t.pass.inconclusive+t.fail.inconclusive],['原失败再命中',counts.additional_hits]]){
        const card=node('span',name);card.append(node('b',n));line.append(card);
      }
      summary.replaceChildren(line,node('p',`新增失败 ${counts.new_failures} 条，人工判为违反 ${h.fail} 条、通过 ${h.pass} 条，待审核 ${h.pending} 条，分歧或证据不足 ${h.disputed+h.insufficient} 条。新增命中按样本去重，不代表已确认的缺陷。`,'note'));
      const matrix=node('details',null,'evidence-details');matrix.append(node('summary','全部判定变化与来源分布'));
      const states=['pass','fail','inconclusive'];
      table(matrix,['原判定 → 新判定','通过','失败','证据不足'],states.map(k=>[predictionBadge(k),...states.map(j=>t[k][j])]));
      table(matrix,['来源','配对样本','新增失败','其中人工判为违反','其中人工判为通过'],Object.entries(pair.by_source).filter(([k])=>!source.value||source.value===k).map(([k,v])=>[sourceName(k),v.total,v.new_failures,v.new_failure_labels.fail,v.new_failure_labels.pass]));
      summary.append(matrix);
      const rows=pair.rows.filter(r=>(!source.value||r.source_kind===source.value) &&
        ({changed:changed(r),hit:newHit(r),gap:r.before!=='inconclusive'&&r.after==='inconclusive',all:true})[filter.value]);
      rows.sort((a,b)=>Number(newHit(b))-Number(newHit(a)));
      list.replaceChildren();panel.replaceChildren();layout.hidden=!rows.length;
      if(!rows.length){summary.append(node('p','当前筛选没有匹配的样本。','empty'));return;}
      let current;
      for(const row of rows){
        const select=()=>{
          if(current)current.setAttribute('aria-current','false');
          current=link;link.setAttribute('aria-current','true');pairedEvidence(panel,report,pair,row);
        };
        const link=button(row.id,select);
        const label=newHit(row)?'新增失败':row.before!==row.after?'判定变化':changed(row)?'检查变化':'判定不变';
        link.append(node('small',sourceName(row.source_kind)+' · '+label));list.append(link);
        if(!current)select();
      }
    }
    method.onchange=source.onchange=filter.onchange=draw;draw();
  }
  function renderReport(r) {
    state.report=r;const el=$('#report');el.replaceChildren();el.append(button('导出本次对照报告',()=>download(r,r.report_id+'.json')),node('p',r.report_id+' · '+(r.split==='validation'?'最终验证':'调试集')+' · 标签 v'+r.label_version+' · '+r.scope,'note'));
    if(r.evaluation_stage==='repeated_validation')el.append(node('p','这是重复使用验证集的报告；若已依据此前结果调参，需建立新的未见验证集。','notice'));
    if (r.judge_only) {
      const section=node('section',null,'scenario');
      section.append(node('h3','AI 裁判与人工独立标注'),node('p','只纳入实际触发 L2 的回答。引文校验失败、弃权和调用异常均列为证据不足。','note'));
      metricTable(section,r.judge_only);el.append(section);
    }
    renderPairs(el,r);
    for(const method of Object.values(r.methods)){
      const section=node('section',null,'scenario');section.append(node('h3',method.name));metricTable(section,method.metrics);
      for(const [source,metrics]of Object.entries(method.by_source||{})){const d=node('details',null,'evidence-details');d.append(node('summary','来源拆分 · '+sourceName(source)));metricTable(d,metrics);section.append(d);}
      for(const [scenario,metrics]of Object.entries(method.by_scenario||{})){const d=node('details',null,'evidence-details');d.append(node('summary','业务拆分：'+(scenarioNames[scenario]||scenario)));metricTable(d,metrics);section.append(d);}
      const rows=method.rows.map(row=>[button(row.id,()=>{state.active=row.id;$('#reviewSplit').value='all';$('#sampleSearch').value='';goTab('review');renderList();renderDetail();},'case-link'),badge(row.human.verdict),predictionBadge(row.prediction.status),(row.prediction.failed_checks||[]).join(', ')||'无',(row.prediction.missing_evidence||[]).join(', ')||'无']);
      table(section,['样本','人工结论','平台结论','失败检查','证据缺口'],rows);details(section,'逐条判定证据与响应哈希',method.rows);el.append(section);
    }
    details(el,'报告边界与源码哈希',{limitations:r.limitations,engine_sources:r.engine_sources,dataset_sha256:r.dataset_sha256,labels_sha256:r.labels_sha256,label_provenance:r.label_provenance});
  }
  function renderScenarios() {
    const el=$('#scenarioList');el.replaceChildren();const contracts={campus:'成绩、参数、引用和校规金额按可见证据核验；主题切换及用户更正需正确更新实体。',realestate:'复用 ai-real-estate-assistant。当前4条历史真实响应来自空库、未知房源与预算记忆。新套件8条，覆盖虚构输入材料、预算更正、约束和材料指令注入，无须写入知识库；真实房源RAG仍需另行实测。',research:'复用 agent-service-toolkit。新套件6条，覆盖Calculator、WebSearch、实体更正与输入材料注入。工具轨迹不可见时不能据此认定工具能力通过；真实工具返回注入尚未执行，当前参考集没有该项目的新真实响应。'};
    const caseFiles={campus:'seed.json',realestate:'realestate_business_v1.json',research:'research_business_v1.json'};
    for(const s of state.data.scenarios){const a=node('article',null,'scenario');a.append(node('h3',s.title),node('p',contracts[s.id]||s.state),node('p',s.state,'note'));const link=button('下载业务测试材料',()=>act(link,async()=>download(await api(BASE+'/scenarios/'+s.id),s.id+'-business-v1.json')));const run=node('a','在工作台选择此套件');run.href='/?target='+encodeURIComponent(s.target_id)+'&cases='+encodeURIComponent(caseFiles[s.id])+'&judge=off';a.append(link,document.createTextNode('　'),run);el.append(a);}
  }
  async function refresh() {const values=await Promise.all([api(BASE),api(BASE+'/packet')]);state.data=values[0];state.packet=values[1];summary();renderList();renderDetail();draftStatus();renderHistory();renderScenarios();}
  function goTab(id) {document.querySelectorAll('.tab-panel').forEach(p=>p.hidden=p.id!==id);document.querySelectorAll('[data-tab]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.tab===id)));}
  $('#reviewSplit').onchange=()=>{renderList();renderDetail();draftStatus();};$('#sampleSearch').oninput=renderList;
  $('#reviewer').onchange=()=>{if(state.dirty&&state.drafts.size){const remembered=sessionStorage.getItem(storageKey);if(remembered){const previous=JSON.parse(remembered).reviewer;if(previous&&previous!==$('#reviewer').value){$('#reviewer').value=previous;message('草稿已绑定审核者。切换审核者前请导出并清空草稿。',true);}}}};
  $('#exportPacket').onclick=()=>{if(!state.packet)return;const p=packetWithDrafts();download(p,SET+'-'+(p.reviewer||'reviewer')+'-'+$('#reviewSplit').value+'.json');message('审核包已导出，包含当前分区已填写和未填写的条目。');};
  $('#importPacket').onclick=()=>$('#packetFile').click();
  $('#packetFile').onchange=event=>act($('#importPacket'),async()=>{
    const file=event.target.files[0];if(!file)return;if(file.size>5000000)throw new Error('审核包不得超过5 MB。');
    const p=JSON.parse(await file.text());if(p.set_id!==SET||p.dataset_sha256!==state.data.freeze.dataset_sha256||p.reviewer_kind!=='human'||p.independence!=='self_declared')throw new Error('审核包来源、数据哈希或人工声明不符。');
    if(!Array.isArray(p.samples)||!p.samples.length)throw new Error('审核包没有样本。');const staged=new Map(),seen=new Set();
    for(const r of p.samples){const original=state.packet.samples.find(x=>x.id===r.id);if(!original||seen.has(r.id)||r.sample_sha256!==original.sample_sha256)throw new Error('样本编号重复、未知或哈希不符。');seen.add(r.id);
      for(const key of ['contract','input','precondition','precondition_evidence','response','provenance'])if(key in r&&stable(r[key])!==stable(original[key]))throw new Error('审核材料中的证据被改动：'+r.id);
      if(r.verdict){if(!['pass','fail','insufficient'].includes(r.verdict)||typeof r.reason!=='string'||!Array.isArray(r.evidence_refs))throw new Error('标签格式无效：'+r.id);staged.set(r.id,{verdict:r.verdict,reason:r.reason,refs:r.evidence_refs});}}
    if(state.dirty&&!window.confirm('读取审核包会替换当前标签页草稿。请确认已导出需要保留的内容。')){event.target.value='';return;}
    state.drafts=staged;$('#reviewer').value=p.reviewer||'';$('#reviewSplit').value='all';$('#humanDeclaration').checked=false;persist();renderList();renderDetail();message('已读取 '+staged.size+' 条结论到草稿。请核对后提交，尚未写入标签历史。');event.target.value='';
  });
  $('#submitLabels').onclick=()=>act($('#submitLabels'),async()=>{
    if(!$('#reviewer').value.trim())throw new Error('请填写审核者姓名或代号。');if(!$('#humanDeclaration').checked)throw new Error('请确认人工审核声明。');
    const p=packetWithDrafts(),filled=p.samples.filter(r=>r.verdict||r.reason||r.evidence_refs.length);if(!filled.length)throw new Error('当前分区没有已填写的标签。');
    if(filled.some(r=>!r.verdict||r.reason.trim().length<3||!r.evidence_refs.length))throw new Error('存在未填完整的草稿，请补全结论、理由与证据位置；不会静默忽略。');
    p.samples=filled;const saved=await api(BASE+'/labels',p);for(const r of filled)state.drafts.delete(r.id);persist();if(!state.dirty)sessionStorage.removeItem(storageKey);$('#humanDeclaration').checked=false;await refresh();message('已追加 '+saved.imported+' 条人工标签，版本 '+saved.version+'。原始样本与历史意见保留。');
  });
  $('#clearDrafts').onclick=()=>{if(state.dirty&&!window.confirm('清空此标签页尚未提交的审核草稿？请先导出需要保留的内容。'))return;state.drafts.clear();state.dirty=false;sessionStorage.removeItem(storageKey);$('#reviewer').value='';$('#humanDeclaration').checked=false;renderDetail();draftStatus();message('已清空当前标签页草稿，已提交的标签历史仍保留。');};
  $('#runCompare').onclick=()=>act($('#runCompare'),async()=>{message(archive?'正在比较四层归档判定…':'正在对同一批固定响应执行三种判定…');const r=await api(BASE+'/evaluate',{split:$('#runSplit').value});renderReport(r);await refresh();message('对照完成：'+r.sample_count+' 条。没有人工标签的项目显示暂无分母。');});
  $('#refreshOverview').onclick=()=>act($('#refreshOverview'),async()=>{await refresh();message('已刷新标签版本与报告历史。');});
  $('#loadLabelHistory').onclick=()=>act($('#loadLabelHistory'),async()=>{
    const r=await api(BASE+'/label-history'),el=$('#labelHistory');el.replaceChildren();el.append(node('p',r.notice,'note'));
    const rows=[];for(const event of r.events){for(const label of event.labels){rows.push([label.id,event.reviewer,badge(label.verdict),badge(r.labels[label.id].verdict),label.reason,label.evidence_refs.join(', '),event.created_at]);}}
    if(rows.length)table(el,['样本','审核者','本次意见','当前共识','依据','证据位置','提交时间'],rows);else el.append(node('p','尚无人工意见。','note'));
    details(el,'完整追加历史与哈希',r);message('已读取人工意见历史。修订需保留原审核者代号并重新提交。');
  });
  $('#runRelations').onclick=()=>act($('#runRelations'),async()=>{const r=await api(BASE+'/relations'),el=$('#relationResult');el.replaceChildren();el.append(node('p',r.provenance,'note'),node('p','关系额外违反 '+r.counts.relation_only+' 组；重叠 '+r.counts.overlap+' 组；未匹配或证据不足 '+r.counts.unmatched_or_inconclusive+' 组。'));
    const comparison={relation_only:'关系新增违反',overlap:'两者均发现',single_only:'单条发现',neither:'两者均未发现',unmatched_or_inconclusive:'未匹配或证据不足'};table(el,['配对','单条基线','关系结论','增量比较'],r.rows.map(x=>[x.issue_key,predictionBadge(x.single_status||'inconclusive'),predictionBadge(x.status),comparison[x.comparison]]));details(el,'全部配对输入与响应证据',r);message('关系回放完成，独立统计6组配对，未改变参考集标签。');});
  document.querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>goTab(b.dataset.tab));
  window.addEventListener('beforeunload',e=>{if(state.dirty){e.preventDefault();e.returnValue='';}});
  if(archive){
    $('#reviewSplit').options[0].remove();$('#reviewSplit').value='all';
    $('#referenceRelations').hidden=true;$('[data-tab=scenarios]').hidden=true;
    $('#compare h2').textContent='同批样本的四层归档判定对照';
    $('#compare .section-head p').textContent='规则 → 加入归档语义判定 → 加入轨迹 → 加入业务状态。关闭外部请求，缺少所需层时弃权。未配置状态契约的样本沿用上一层。';
  }
  refresh().then(()=>{try{const saved=JSON.parse(sessionStorage.getItem(storageKey)||'null');if(saved&&saved.hash===state.data.freeze.dataset_sha256){state.drafts=new Map(saved.rows);$('#reviewer').value=saved.reviewer||'';state.dirty=Array.from(state.drafts.values()).some(hasDraft);renderDetail();draftStatus();}}catch(_){}message(archive?'归档集已加载。请先独立审核，再查看对照结果。':'参考集已加载。可先完成10条试审，或运行调试集查看判定证据。');}).catch(e=>message(e.message,true));
})();
