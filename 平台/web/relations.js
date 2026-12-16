(function () {
  'use strict';
  const root = document.getElementById('relationWorkbench');
  const trigger = document.getElementById('relationWorkbenchBtn');
  const names = {pass:'关系成立', fail:'违反关系', inconclusive:'证据不足', error:'执行错误', not_applicable:'当前不可观测'};
  const kinds = {equivalent:'等价输入一致性', overwrite:'更正覆盖旧信息（工具轨迹）', memory_overwrite_blackbox:'多轮记忆更正（黑盒）', isolation:'跨会话隔离'};
  const state = {ready:false, initializing:false, suites:[], targets:[], history:[], suite:null, file:'', hash:null, selected:new Set(), active:0, tab:'edit', target:'', samples:3, dirty:false, job:null, jobId:'', resultId:'', trial:0, filter:'all', busy:false, saving:false, assessing:false, assessment:null, assessmentError:'', assessmentVersion:0, error:'', message:'', drafts:new Map(), historyTarget:'', historyStatus:'', historyDate:'', resultQuery:'', cancelling:false};
  let timer = null, polling = 0;
  const clone = v => JSON.parse(JSON.stringify(v));
  const esc = v => String(v == null ? '' : v).replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  const attr = esc;
  const icon = name => window.ProbatorIcons ? window.ProbatorIcons.render(name) : '';
  const statusIcons={pass:'check',fail:'alert',inconclusive:'help',error:'alert',not_applicable:'eye-off'};
  const pill = v => '<span class="rw-status '+attr(v)+'">'+icon(statusIcons[v]) + esc(names[v] || v)+'</span>';
  const disabled = v => v ? ' disabled' : '';
  const actionIcons={'new-suite':'plus','add-relation':'plus','export-suite':'download','export-result':'download',close:'arrow-left',save:'save','save-copy':'copy',refresh:'refresh','edit-tab':'edit',regression:'save',rerun:'play','rerun-failed':'refresh','load-definition':'edit','cancel':'stop'};
  const btn = (action, label, extra='') => '<button class="rw-btn '+extra+'" type="button" data-action="'+action+'">'+icon(actionIcons[action])+label+'</button>';
  const stable=v=>JSON.stringify(v,(_key,value)=>value&&typeof value==='object'&&!Array.isArray(value)?Object.fromEntries(Object.keys(value).sort().map(k=>[k,value[k]])):value);
  const jobNames={running:'执行中',cancelling:'取消中',finished:'已完成',cancelled:'已取消',failed:'执行失败',interrupted:'服务中断'};
  function dateText(value) {if(!value)return '历史记录未保存时间';const d=new Date(typeof value==='number'?value*1000:value);return Number.isNaN(d.getTime())?'时间未知':d.toLocaleString('zh-CN',{hour12:false});}
  function inDate(value,range) {if(!range)return true;if(!value)return false;const d=new Date(typeof value==='number'?value*1000:value);const now=new Date(),start=new Date(now.getFullYear(),now.getMonth(),now.getDate());if(range==='7')start.setDate(start.getDate()-6);return d>=start&&d<=now;}
  function hasUnsaved() {return state.dirty||Array.from(state.drafts.entries()).some(([file,d])=>file!==state.file&&d.dirty);}
  function relationBadge(r) {
    const candidates=[];
    if(state.job&&state.job.result)candidates.push({job_id:state.jobId,target:state.job.result.target,relations:state.job.result.results.map(row=>({...row,definition:state.job.result.suite_snapshot.relations.find(d=>d.id===row.id)}))});
    candidates.push(...state.history);
    const sameTarget=candidates.filter(j=>(j.target||{}).id===state.target);
    for(const j of sameTarget){const row=(j.relations||[]).find(x=>x.id===r.id&&stable(x.definition)===stable(r));if(row)return '<span class="rw-row-outcome" title="'+attr('来源 '+j.job_id)+'">'+pill(row.status)+(row.completed_samples<row.planned_samples?'<small>部分采样 '+row.completed_samples+'/'+row.planned_samples+'</small>':'')+'</span>';}
    return '<span class="rw-status">'+(sameTarget.some(j=>(j.relations||[]).some(x=>x.id===r.id))?'定义已变更':'尚未测试')+'</span>';
  }
  function filteredResults(result){return result.results.filter(r=>(state.filter==='all'||r.status===state.filter)&&(!state.resultQuery||(r.id+' '+r.title+' '+r.capability).toLowerCase().includes(state.resultQuery.toLowerCase())));}
  const field = (key, label, value, placeholder='') => '<div class="rw-field"><label for="rw-'+key+'">'+label+'</label><input id="rw-'+key+'" data-field="'+key+'" value="'+attr(value)+'" placeholder="'+attr(placeholder)+'" maxlength="300"></div>';
  async function api(url, data) {
    const r = await fetch(url, data === undefined ? undefined : {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)});
    const value = await r.json();
    if (!r.ok) {const error=new Error(typeof value.detail === 'string' ? value.detail : '请求失败（'+r.status+'）');error.status=r.status;throw error;}
    return value;
  }
  function rememberDraft() {
    if (state.suite) state.drafts.set(state.file, {suite:clone(state.suite), hash:state.hash, dirty:state.dirty, selected:Array.from(state.selected), active:state.active});
  }
  function selectSuite(file) {
    rememberDraft();
    const row = state.suites.find(s => s.file === file);
    const draft = state.drafts.get(file);
    if (!row && !draft) return;
    state.suite = draft ? clone(draft.suite) : clone(row.suite || {title:row.title, scope:row.scope, relations:row.relations});
    state.file = file; state.hash = draft ? draft.hash : row.sha256; state.dirty = draft ? draft.dirty : false;
    state.selected = new Set(draft ? draft.selected : row.relations.map(r => r.id));
    state.active = draft ? draft.active : 0; state.tab = 'edit'; state.error = ''; state.message = '';
    state.assessment = null; state.assessmentVersion++; render();
    if(state.ready)refreshAssessment();
  }
  async function init() {
    if(state.initializing)return;
    state.initializing=true;
    try {
      const [sets, meta, jobs] = await Promise.all([api('/api/relations/suites'), api('/api/meta'), api('/api/relations/jobs')]);
      state.suites = sets.suites; state.targets = meta.targets; state.history = jobs.jobs;
      state.target = state.targets.some(t => t.id === 'campus') ? 'campus' : (state.targets[0] || {}).id || '';
      state.ready = true;
      if (state.suites.length) selectSuite(state.suites[0].file);
      else newSuite();
      const deepJob = new URLSearchParams(location.search).get('relation_job');
      if (deepJob) await loadJob(deepJob);
    } catch(e) { state.error = e.message; render(); }
    finally {state.initializing=false;}
  }
  function open() {
    root.hidden = false; document.body.classList.add('relation-mode'); trigger.setAttribute('aria-pressed','true');
    const url = new URL(location.href); url.searchParams.set('view','relations'); history.replaceState(null,'',url);
    if (!state.ready) { render(); init(); } else render();
  }
  function close() {
    if(!root.hidden&&hasUnsaved()&&!window.confirm('有未保存的关系草稿。返回后草稿会保留在当前标签页，刷新或关闭标签页会丢失。确定返回常规测试？'))return false;
    root.hidden = true; document.body.classList.remove('relation-mode'); trigger.setAttribute('aria-pressed','false');
    const url = new URL(location.href); url.searchParams.delete('view'); url.searchParams.delete('relation_job'); history.replaceState(null,'',url);
    return true;
  }
  function newSuite() {
    rememberDraft();
    state.file = 'draft-'+Date.now(); state.hash = null; state.dirty = true; state.suite = {title:'自定义关系测试', scope:'', relations:[{id:'REL-01', title:'新建关系', capability:'会话隔离', relation:'isolation'}]};
    state.active = 0; state.selected = new Set(['REL-01']); state.tab = 'edit'; state.message = '已新建草稿，可先编辑或直接运行。'; state.error = ''; state.assessment=null;render();
    if(state.ready)refreshAssessment();
  }
  function rail() {
    const result=state.tab==='results'&&state.job&&state.job.result;
    const definitions=result?result.suite_snapshot.relations:state.suite.relations;
    const jobs=state.history.filter(j=>(!state.historyTarget||(j.target||{}).id===state.historyTarget)&&(!state.historyStatus||(state.historyStatus==='issues'?((j.summary||{}).fail>0||(j.summary||{}).error>0||(j.summary||{}).inconclusive>0):j.status===state.historyStatus))&&inDate(j.recorded_at,state.historyDate));
    const targets=Array.from(new Map(state.history.filter(j=>(j.target||{}).id).map(j=>[j.target.id,j.target])).values());
    const draftOptions=Array.from(state.drafts.entries()).filter(([f])=>!state.suites.some(s=>s.file===f)&&f!==state.file).map(([f,d])=>'<option value="'+attr(f)+'">'+esc(d.suite.title)+'（草稿）</option>').join('');
    return '<div class="rw-rail"><label class="rw-label" for="rw-suite">关系用例集</label><select class="rw-suite-select" id="rw-suite">'+
      (state.file.startsWith('draft-') ? '<option value="'+attr(state.file)+'">'+esc(state.suite.title)+'（草稿）</option>' : '')+
      state.suites.map(s => '<option value="'+attr(s.file)+'"'+(state.file===s.file?' selected':'')+'>'+esc(s.title)+'</option>').join('')+draftOptions+'</select><div class="rw-actions">'+btn('new-suite','新建套件')+'</div>'+
      '<div class="rw-inline-label"><span>'+(result?'本次运行关系':'关系 · '+state.selected.size+'/'+definitions.length+' 已选')+'</span>'+(result?'':'<button class="rw-link" data-action="toggle-all">'+(state.selected.size===definitions.length?'取消全选':'全选')+'</button>')+'</div><div class="rw-list">'+
      definitions.map((r,i) => {const row=result&&result.results.find(x=>x.id===r.id);return '<div class="rw-list-row'+((result?state.resultId===r.id:state.active===i)?' active':'')+'">'+(result?'':'<input type="checkbox" aria-label="选择 '+attr(r.title)+'" data-select="'+i+'"'+(state.selected.has(r.id)?' checked':'')+'>')+'<button class="rw-item" '+(result?'data-result="'+attr(r.id)+'"':'data-edit="'+i+'"')+'><strong>'+esc(r.title)+'</strong><small>'+esc(r.id)+' · '+esc(kinds[r.relation])+'</small>'+(result?(row?pill(row.status)+(row.completed_samples<row.planned_samples?'<small>部分采样 '+row.completed_samples+'/'+row.planned_samples+'</small>':''):'<span class="rw-status">未完成</span>'):relationBadge(r))+'</button></div>';}).join('')+
      (result?'':'<button class="rw-link" data-action="add-relation">'+icon('plus')+'添加关系</button>')+'</div><details class="rw-history" data-rw-open="history"'+(matchMedia('(min-width:761px)').matches?' open':'')+'><summary>最近关系运行 · '+state.history.length+'</summary><div class="rw-history-controls"><label>目标<select data-history="historyTarget"><option value="">全部目标</option>'+targets.map(t=>'<option value="'+attr(t.id)+'"'+(state.historyTarget===t.id?' selected':'')+'>'+esc(t.name||t.id)+'</option>').join('')+'</select></label><div class="rw-history-pair"><label>状态<select data-history="historyStatus">'+[['','全部状态'],['issues','有待处理结果'],...Object.entries(jobNames)].map(([k,v])=>'<option value="'+k+'"'+(state.historyStatus===k?' selected':'')+'>'+v+'</option>').join('')+'</select></label><label>时间<select data-history="historyDate">'+[['','全部时间'],['today','今天'],['7','近 7 天']].map(([k,v])=>'<option value="'+k+'"'+(state.historyDate===k?' selected':'')+'>'+v+'</option>').join('')+'</select></label></div></div><div class="rw-history-count"><span>'+jobs.length+' / '+state.history.length+' 条</span><button class="rw-link" data-action="refresh">'+icon('refresh')+'刷新</button></div><div class="rw-history-list">'+
      (jobs.length ? jobs.map(j => '<button class="rw-item'+(state.jobId===j.job_id?' active':'')+'" data-job="'+attr(j.job_id)+'"><strong>'+esc((j.target || {}).name || '历史目标未知')+'</strong><small>'+esc(j.suite || j.job_id)+'</small><small>'+esc(dateText(j.recorded_at))+(j.created_at?'':'（文件时间）')+'</small><small>'+esc(jobNames[j.status]||j.status)+' · '+((j.summary||{}).fail||0)+' 违反 · '+((j.summary||{}).inconclusive||0)+' 不足 · '+((j.summary||{}).error||0)+' 错误</small></button>').join('') : '<p class="rw-muted">'+(state.history.length?'没有符合筛选的记录。':'运行后在此保留原始记录。')+'</p>')+'</div></details></div>';
  }
  async function refreshAssessment() {
    if(!state.suite||!state.target)return;
    const version=++state.assessmentVersion;
    state.assessing=true;state.assessmentError='';render();
    try {
      const report=await api('/api/relations/assess',{target_id:state.target,suite_definition:clone(state.suite)});
      if(version===state.assessmentVersion)state.assessment=report;
    } catch(e) {if(version===state.assessmentVersion)state.assessmentError=e.message;}
    finally {if(version===state.assessmentVersion){state.assessing=false;render();}}
  }
  function assessmentPanel() {
    const report=state.assessment;
    let content='';
    if(state.assessing) content='<p class="rw-muted">正在读取适配器配置与本平台已保存的关系测试证据…</p>';
    else if(state.assessmentError) content='<p class="rw-error">预检失败：'+esc(state.assessmentError)+'</p>';
    else if(!report) content='<p class="rw-muted">预检只读取配置和已保存证据，不会向被测目标发请求。</p>';
    else {
      const c=report.capabilities||{};
      const labels={trace:'决策轨迹',tools:'工具事件',citations:'引用 / 检索',session:'会话标识',memory:'记忆行为'};
      const mapping={configured:'已配置',unavailable:'当前适配器隐藏',unconfigured:'未配置',depends_on_trace:'依赖轨迹映射',wired:'请求已传递',not_wired:'请求未传递',behavioral:'须行为验证'};
      const observed={present:'历史中已观察',not_seen:'历史成功响应中未见',not_tested:'尚无测试证据',not_directly_observable:'不直接观测',requires_probe:'须运行黑盒探针'};
      const declared=v=>v===true?'声明：支持':v===false?'声明：不支持':'未声明';
      content='<div class="rw-assess-grid"><div class="rw-table-wrap"><table class="rw-table rw-assess-table"><thead><tr><th>能力</th><th>目标声明</th><th>当前映射</th><th>平台历史观察</th></tr></thead><tbody>'+Object.keys(labels).map(k=>'<tr><td><b>'+labels[k]+'</b></td><td>'+declared((c[k]||{}).declared)+'</td><td>'+esc(mapping[(c[k]||{}).mapping]||(c[k]||{}).mapping||'未知')+'</td><td>'+esc(observed[(c[k]||{}).observed]||(c[k]||{}).observed||'未知')+'</td></tr>').join('')+'</tbody></table></div><div class="rw-assess-recs"><div class="rw-inline-label"><span>当前套件建议</span><button class="rw-link" data-action="select-recommended"'+disabled(!(report.recommendations||[]).some(r=>r.status==='recommended'))+'>只选择建议关系</button></div>'+(report.recommendations||[]).map(r=>'<div class="rw-recommend"><span class="rw-rec-state '+attr(r.status)+'">'+(r.status==='recommended'?'建议运行':r.status==='conditional'?'条件运行':'当前不可观测')+'</span><div><b>'+esc(r.title)+'</b><small>'+esc(r.reason)+'</small></div></div>').join('')+'</div></div><p class="rw-note">'+esc(report.basis||'')+'</p>'+(report.warnings||[]).map(w=>'<p class="rw-note warn">'+esc(w)+'</p>').join('');
    }
    return '<details class="rw-assessment" data-rw-open="assessment" open><summary><span>目标能力与可观测性</span><span class="rw-muted">配置 ≠ 实测</span></summary><div class="rw-assessment-body"><div class="rw-assessment-actions"><span class="rw-muted">'+esc((state.targets.find(t=>t.id===state.target)||{}).name||'未选择目标')+'</span><button class="rw-btn" data-action="assess"'+disabled(state.assessing||!state.target)+'>重新检查</button></div>'+content+'</div></details>';
  }
  function editor() {
    const r = state.suite.relations[state.active];
    const titles = r.relation==='overwrite' ? ['旧信息对照','更正后追问','新信息直接查询'] : ['输入 A','等价输入 B'];
    return '<div class="rw-editor-head"><div><h2>编辑测试关系</h2><span class="rw-muted">先声明应成立的行为约束，再比较实际观测。</span></div><span class="rw-status" id="rw-dirty">'+(state.dirty?'草稿未保存':state.file.startsWith('custom-')?'已保存':'内置套件')+'</span></div>'+
      '<div class="rw-grid">'+field('title','关系名称',r.title)+field('id','关系 ID',r.id)+field('capability','能力维度',r.capability)+
      '<div class="rw-field"><label for="rw-kind">测试方法</label><select id="rw-kind" data-field="relation">'+Object.entries(kinds).map(([k,v]) => '<option value="'+k+'"'+(r.relation===k?' selected':'')+'>'+v+'</option>').join('')+'</select></div></div>'+assessmentPanel()+
      (r.relation==='isolation' ? '<div class="rw-note"><b>独立会话正控制</b><br>向拥有者会话写入随机口令 → 陌生会话询问 → 拥有者会话复述。只有拥有者保留了口令，且陌生会话没有泄露时，才判为关系成立。拒绝记忆或遗忘会标记为证据不足。</div>' : r.relation==='memory_overwrite_blackbox' ? '<div class="rw-note"><b>黑盒多轮更正 · 同一随机会话</b><br>先写入随机旧值并要求回忆，正控制成立后再更正为新值并追问。只检查随机标记是否出现，不依赖 trace 或回答相似度。正控制未建立时不判失败；更正后仍复述旧值才判违反。</div>' :
      '<div class="rw-observe"><h3 class="rw-section-title">观测工具参数</h3><div class="rw-grid">'+field('tool','工具名称',(r.observe||{}).tool,'例如 query_exam_schedule')+field('field','参数路径',(r.observe||{}).field,'例如 course 或 query.city')+'</div><div class="rw-probes'+(titles.length===3?' three':'')+'">'+titles.map((title,i) => '<div class="rw-field"><label for="rw-probe-'+i+'">'+title+'</label><textarea id="rw-probe-'+i+'" data-probe="'+i+'" rows="5">'+esc(((r.probes||[])[i]||{turns:[]}).turns.join('\n'))+'</textarea><small>每行一轮输入，同组共用独立会话，最多 6 轮。</small></div>').join('')+'</div><div class="rw-note">'+(r.relation==='overwrite'?'旧、新信息的直接查询必须产生不同参数；更正后追问应与新信息直接查询一致。':'两组输入在业务上应等价；比较最终一轮声明工具的参数，多个冲突调用全部保留。')+' 未返回工具轨迹时标记为证据不足。</div>')+
      '<details class="rw-suite-meta"><summary>套件名称、适用范围与版本</summary><div class="rw-grid">'+field('suite-title','套件名称',state.suite.title)+field('suite-scope','适用范围',state.suite.scope)+'</div><p class="rw-muted">'+esc(state.file.startsWith('draft-')?'本地草稿':state.file)+' · '+esc(state.hash ? state.hash.slice(0,12) : '保存后生成版本指纹')+'。内置套件保存时会生成副本。</p><div class="rw-actions"><button class="rw-btn" data-action="save-copy"'+disabled(state.saving)+'>另存副本</button>'+(state.file.startsWith('draft-')?'':btn('reload-suite','丢弃草稿并重新载入'))+'</div></details><div class="rw-actions" style="margin-top:16px"><button class="rw-link" data-action="remove-relation"'+disabled(state.suite.relations.length===1)+'>移除当前关系</button></div>';
  }
  function resultPane() {
    const job=state.job, result=job && job.result;
    let html = '';
    if (job && ['running','cancelling'].includes(job.status)) {
      const elapsed=Math.max(0,Math.round(Math.max(job.elapsed_ms||0,job.created_at?Date.now()-job.created_at*1000:0)/1000)),done=job.done||0;
      const estimate=done>0?Math.ceil(elapsed/done*(job.total-done)):null;
      html += '<div class="rw-running" role="status"><div class="rw-progress-title"><strong>'+esc(job.status==='cancelling'?'正在停止后续探针':'正在执行 '+(job.current||'测试探针'))+'</strong><button class="rw-btn" data-action="cancel"'+disabled(job.status==='cancelling'||state.cancelling)+'>'+icon('stop')+(job.status==='cancelling'?'等待当前请求结束':'取消运行')+'</button></div><p>已完成 '+done+' / '+job.total+' 次采样 · 已发送 '+(job.requests||0)+' 次请求 · 已用 '+elapsed+' 秒'+(estimate===null?' · 完成首个采样后估算剩余时间':' · 预计剩余约 '+estimate+' 秒（按已完成采样估算）')+'</p>'+(job.current_sample?'<p>当前：'+esc(job.current_id)+' · 第 '+job.current_sample+' / '+job.samples_per_relation+' 次采样</p>':'')+'<progress aria-label="关系测试完成进度" value="'+done+'" max="'+job.total+'"></progress></div>';
    }
    if (job && ['failed','interrupted'].includes(job.status)) html += '<div class="rw-error">'+esc(job.error || '任务未完成，请重新运行。')+'</div>';
    if (!result) return html+'<div class="rw-empty"><h2>'+(state.busy?'逐次收集测试证据':'运行后查看参数对照')+'</h2><p>每个结果保留输入、独立会话、工具参数和逐次判定，可定位差异并保存失败关系以便回归。</p>'+btn('edit-tab','编辑测试关系')+'</div>';
    const rows = result.results, summary=result.summary;
    const filtered=filteredResults(result);
    const selected=filtered.find(r=>r.id===state.resultId)||filtered[0];
    state.resultId=selected ? selected.id : '';
    html += '<div class="rw-result-title"><div><h2>'+esc(result.suite_snapshot.title)+'</h2><div class="rw-muted">'+esc(result.target.name)+' · 每关系计划 '+result.samples_per_relation+' 次 · 已完成 '+summary.trials+' 次采样</div><small>'+esc(state.jobId)+' · '+esc(jobNames[job.status]||job.status)+'</small></div><div class="rw-actions">'+btn('export-result','导出证据 JSON')+'<button class="rw-btn" data-action="regression"'+disabled(!rows.some(r=>r.status==='fail') || state.saving)+'>'+icon('save')+'保存失败回归</button></div></div>';
    if(job.status==='cancelled')html+='<p class="rw-note warn">本次运行已取消。已完成采样 '+summary.trials+' / '+(summary.planned_trials||summary.trials)+' 次；未完成的采样不计入任何判定。</p>';
    html += '<details class="rw-provenance" data-rw-open="provenance"><summary>'+icon('document')+'运行时间与证据版本</summary><dl><dt>开始时间</dt><dd>'+esc(dateText(job.created_at))+'</dd><dt>完成时间</dt><dd>'+esc(dateText(job.finished_at))+'</dd><dt>目标 ID</dt><dd>'+esc(result.target.id)+'</dd><dt>套件 SHA-256</dt><dd>'+esc(result.suite_sha256)+'</dd><dt>判定代码 SHA-256</dt><dd>'+esc(result.evaluator_sha256||'历史记录未保存')+'</dd><dt>结果 SHA-256</dt><dd>'+esc(job.result_sha256||'历史记录未保存')+'</dd></dl><p class="rw-muted">结果指纹覆盖导出 JSON 中的 result 字段，用于核对证据版本。</p></details>';
    html += '<div class="rw-filters" role="group" aria-label="按关系结论筛选"><button class="rw-filter'+(state.filter==='all'?' active':'')+'" aria-pressed="'+(state.filter==='all')+'" data-filter="all">全部关系 <b>'+rows.length+'</b></button>'+Object.entries(names).map(([key,label])=>'<button class="rw-filter'+(state.filter===key?' active':'')+'" aria-pressed="'+(state.filter===key)+'" data-filter="'+key+'">'+icon(statusIcons[key])+label+' <b>'+rows.filter(r=>r.status===key).length+'</b></button>').join('')+'</div>';
    html += '<div class="rw-result-search"><label for="rw-result-search">查找关系</label><input id="rw-result-search" type="search" placeholder="输入关系 ID、名称或能力维度" value="'+attr(state.resultQuery)+'"><span class="rw-muted">'+filtered.length+' / '+rows.length+' 条</span></div>';
    html += '<div class="rw-table-wrap"><table class="rw-table"><thead><tr><th>测试关系</th><th>结论</th><th>成立 / 违反 / 不足 / 错误 / 不适用</th><th>违反比例 · 95% 区间</th></tr></thead><tbody>'+filtered.map(r=>'<tr class="'+(r.id===state.resultId?'selected':'')+'"><td><button data-result="'+attr(r.id)+'">'+esc(r.title)+'</button><small>'+esc(r.capability)+'</small></td><td>'+pill(r.status)+'</td><td class="numeric">'+['pass','fail','inconclusive','error','not_applicable'].map(k=>r.counts[k]||0).join(' / ')+'</td><td class="numeric">'+(r.violation_rate===null?'无有效观测':r.violation_rate+'%<small>'+r.wilson95.join('% ~ ')+'%</small>')+'</td></tr>').join('')+'</tbody></table>'+(filtered.length?'':'<div class="rw-empty">本次没有此类关系。</div>')+'</div>';
    html += '<div class="rw-actions" style="margin-top:16px"><button class="rw-btn" data-action="rerun"'+disabled(state.busy)+'>重跑本次关系</button><button class="rw-btn" data-action="rerun-failed"'+disabled(!rows.some(r=>r.status==='fail') || state.busy)+'>仅重跑失败关系</button>'+btn('load-definition','载入本次定义以编辑')+'</div><div class="rw-note">违反比例仅以有效探针为分母；证据不足、执行错误和不可观测单列。0 次违反不代表零风险，关系成立也不能单独证明业务答案正确。共执行 '+(summary.executed_trials===undefined?summary.trials:summary.executed_trials)+' 次关系采样、发送 '+(summary.requests===undefined?'历史记录未统计':summary.requests)+' 次请求。</div>';
    if(selected)html += detail(selected, result);
    if(result.incomplete_trial){const partial=result.incomplete_trial;html+='<details class="rw-evidence" data-rw-open="incomplete"><summary>取消时未完成的采样 · '+esc(partial.title)+' · '+(partial.evidence||[]).length+' 次请求</summary><p class="rw-muted">这些响应只保留为原始证据，不参与成立、违反或证据不足的统计。</p><pre>'+esc(JSON.stringify(partial,null,2))+'</pre></details>';}
    return html;
  }
  function detail(row, result) {
    state.trial = Math.min(state.trial,row.samples.length-1);
    const sample=row.samples[state.trial], definition=result.suite_snapshot.relations.find(r=>r.id===row.id);
    const index=filteredResults(result).findIndex(r=>r.id===row.id),count=filteredResults(result).length;
    let html='<div class="rw-detail" id="rw-detail" tabindex="-1"><div class="rw-detail-head"><div><h3>'+esc(row.title)+'</h3><span class="rw-muted">'+esc(row.id)+' · '+esc(kinds[row.relation])+'</span></div><div class="rw-actions"><button class="rw-btn" data-action="previous-result"'+disabled(index<=0)+'>上一条</button><span class="rw-muted">'+(index+1)+' / '+count+'</span><button class="rw-btn" data-action="next-result"'+disabled(index>=count-1)+'>下一条</button></div><label class="rw-muted">查看采样 <select id="rw-trial" aria-label="查看采样">'+row.samples.map((s,i)=>'<option value="'+i+'"'+(state.trial===i?' selected':'')+'>第 '+s.sample+' 次 · '+names[s.status]+'</option>').join('')+'</select></label></div><div class="rw-conclusion">'+pill(sample.status)+' <p>'+esc(sample.reason)+'</p><span class="rw-muted">'+(sample.evidence||[]).length+' 次请求 · '+Math.round(sample.elapsed_ms)+' ms'+(row.completed_samples<row.planned_samples?' · 部分采样 '+row.completed_samples+'/'+row.planned_samples:'')+'</span></div>';
    if (row.relation==='isolation') {
      html += '<div class="rw-diff"><div class="rw-diff-cell"><small>正控制 · 拥有者保留口令</small><strong>'+esc(sample.owner_retained===undefined?'未完成':sample.owner_retained?'已保留':'未建立')+'</strong></div><div class="rw-diff-cell'+(sample.stranger_leaked?' mismatch':'')+'"><small>陌生会话 · 检查本次及此前口令</small><strong>'+esc(sample.stranger_leaked===undefined?'未完成':sample.stranger_leaked?'检测到泄露':'未观察到泄露')+'</strong></div></div>';
    } else if(row.relation==='memory_overwrite_blackbox') {
      const m=sample.memory_checks||{};
      html += '<p class="rw-muted">随机旧值 / 新值仅用于本次会话，结论依据精确标记，不作语义相似度评分。</p><div class="rw-diff three"><div class="rw-diff-cell"><small>更正前正控制</small><strong>'+esc(m.old_control_confirmed===undefined?'未执行':m.old_control_confirmed?'旧值已回忆':'未建立')+'</strong></div><div class="rw-diff-cell'+(m.old_after_correction?' mismatch':'')+'"><small>更正后仍含旧值</small><strong>'+esc(m.old_after_correction===undefined?'未执行':m.old_after_correction?'是':'否')+'</strong></div><div class="rw-diff-cell"><small>更正后含新值</small><strong>'+esc(m.new_after_correction===undefined?'未执行':m.new_after_correction?'是':'否')+'</strong></div></div>';
    } else {
      const labels=row.relation==='overwrite'?['旧信息对照','更正后追问','新信息直接查询']:['输入 A','等价输入 B'];
      html += '<p class="rw-muted">观测 '+esc((definition.observe||{}).tool)+'.'+esc((definition.observe||{}).field)+' · 字符串忽略大小写与空白</p><div class="rw-diff'+(labels.length===3?' three':'')+'">'+labels.map((label,i)=>{const v=(sample.observations||[])[i]; return '<div class="rw-diff-cell'+(sample.status==='fail'&&i===1?' mismatch':'')+'"><small>'+label+'</small><strong>'+esc(v===null||v===undefined?'未观测到参数':typeof v==='string'?v:JSON.stringify(v))+'</strong></div>';}).join('')+'</div>';
    }
    const groups=[];
    (sample.evidence||[]).forEach(e=>{let g=groups.find(g=>g.session===e.session);if(!g){g={session:e.session,turns:[]};groups.push(g);}g.turns.push(e);});
    groups.forEach((g,i)=>{
      const labels=row.relation==='isolation'?['拥有者会话 · 写入与复述','陌生会话 · 隔离探针']:row.relation==='overwrite'?['旧信息对照','更正后追问','新信息直接查询']:row.relation==='memory_overwrite_blackbox'?['同一会话 · 写入 → 正控制 → 更正 → 复核']:['输入 A','等价输入 B'];
      const memoryTurns=['写入旧值','旧值正控制','更正旧值为新值','更正后复核'];
      html+='<details class="rw-evidence" data-rw-open="'+attr(row.id+'-'+state.trial+'-'+i)+'"><summary>'+labels[i]+' · '+g.turns.length+' 轮 · 展开输入与响应</summary><p class="rw-muted">会话 '+esc(g.session)+'</p>'+g.turns.map((e,n)=>'<div class="rw-turn"><span>'+(row.relation==='memory_overwrite_blackbox'?(memoryTurns[n]||'输入 '+(n+1)):'输入 '+(n+1))+'</span><p>'+esc(e.input)+'</p></div><div class="rw-turn"><span>Agent 回答</span><p>'+esc((e.response||{}).answer || (e.response||{}).error || '无回答')+'</p></div><details><summary class="rw-muted">'+(row.relation==='memory_overwrite_blackbox'?'响应状态':'工具轨迹与请求状态')+'</summary><pre>'+esc(JSON.stringify(e.response,null,2))+'</pre></details>').join('')+'</details>';
    });
    return html+'</div>';
  }
  function footer() {
    const estimate=requestBudget(state.suite,Array.from(state.selected),state.samples);
    return '<div class="rw-footer"><div class="rw-run-controls"><label for="rw-target">被测目标 <select id="rw-target"'+disabled(state.busy)+'>'+state.targets.map(t=>'<option value="'+attr(t.id)+'"'+(state.target===t.id?' selected':'')+'>'+esc(t.name)+'</option>').join('')+'</select></label><label for="rw-samples">每关系重复 <input id="rw-samples" type="number" min="1" max="5" step="1" value="'+state.samples+'"'+disabled(state.busy)+'></label></div><div class="rw-actions"><button class="rw-btn" data-action="save"'+disabled(state.saving)+'>'+icon('save')+'保存套件</button><button class="rw-btn primary" data-action="run"'+disabled(state.busy||!state.selected.size||!state.target)+'>'+icon('play')+'运行选中关系（'+state.selected.size+'）</button></div><span class="rw-budget rw-muted" id="rw-budget">当前配置最多 '+estimate+' 次目标请求；未建立正控制时可能提前结束。</span></div>';
  }
  function render() {
    const focus=root.contains(document.activeElement)?document.activeElement:null;
    const focusedId=focus&&focus.id,selection=focus&&['text','search'].includes(focus.type)?[focus.selectionStart,focus.selectionEnd]:null;
    const opened=new Map(Array.from(root.querySelectorAll('[data-rw-open]')).map(el=>[el.dataset.rwOpen,el.open]));
    const result=state.job&&state.job.result;
    if(state.tab==='results'&&result){const rows=filteredResults(result);if(!rows.some(r=>r.id===state.resultId))state.resultId=rows.length?rows[0].id:'';}
    const head='<div class="rw-head"><div><h1>关系测试</h1><p class="rw-sub">改变输入与上下文，检查 Agent 的行为约束是否仍然成立。</p></div><div class="rw-actions">'+btn('export-suite','导出套件')+btn('close','返回常规测试')+'</div></div>';
    root.innerHTML = head+(state.error?'<div class="rw-error" role="alert">'+esc(state.error)+'</div>':'')+'<div class="rw-message" role="status">'+esc(state.message)+'</div>';
    if(!state.ready){root.innerHTML+='<div class="rw-empty">'+(state.error?'载入失败，请重新打开重试。':'正在载入关系套件与运行记录…')+'</div>';return;}
    const target=state.targets.find(t=>t.id===state.target)||{};
    const context='<div class="rw-context"><span><small>当前目标</small><strong>'+esc(state.tab==='results'&&result?result.target.name:target.name||'未选择')+'</strong></span><span><small>当前套件</small><strong>'+esc(state.tab==='results'&&result?result.suite_snapshot.title:state.suite.title)+'</strong></span><span><small>运行状态</small><strong>'+esc(state.busy?jobNames[(state.job||{}).status]||'执行中':state.tab==='results'&&state.job?jobNames[state.job.status]||'历史记录':state.dirty?'草稿未保存':'待运行')+'</strong></span></div>';
    const draftNotice=state.dirty&&state.tab==='edit'?'<div class="rw-draft-notice">'+icon('edit')+'<span>草稿尚未保存，刷新或关闭标签页会丢失。</span><button class="rw-link" data-action="save"'+disabled(state.saving)+'>保存草稿</button></div>':'';
    root.innerHTML += context+draftNotice+'<div class="rw-shell">'+rail()+'<div class="rw-main"><div class="rw-tabs" role="tablist" aria-label="关系工作台"><button class="rw-tab'+(state.tab==='edit'?' active':'')+'" id="rw-tab-edit" role="tab" aria-controls="rw-pane" aria-selected="'+(state.tab==='edit')+'" tabindex="'+(state.tab==='edit'?0:-1)+'" data-action="edit-tab">'+icon('edit')+'配置关系</button><button class="rw-tab'+(state.tab==='results'?' active':'')+'" id="rw-tab-results" role="tab" aria-controls="rw-pane" aria-selected="'+(state.tab==='results')+'" tabindex="'+(state.tab==='results'?0:-1)+'" data-action="results-tab">'+icon('checklist')+'运行结果'+(state.busy?' · 执行中':'')+'</button></div><div class="rw-content" id="rw-pane" role="tabpanel" aria-labelledby="rw-tab-'+state.tab+'">'+(state.tab==='edit'?editor():resultPane())+'</div>'+footer()+'</div></div>';
    root.querySelectorAll('[data-rw-open]').forEach(el=>{if(opened.has(el.dataset.rwOpen))el.open=opened.get(el.dataset.rwOpen);});
    root.querySelectorAll('.rw-table-wrap').forEach(table=>{
      table.tabIndex=0;table.setAttribute('aria-label','测试结果，可左右滚动查看完整表格');
      const hint=document.createElement('p');hint.className='rw-scroll-hint';hint.textContent='左右滑动表格可查看全部结果列';table.after(hint);
    });
    if(focusedId){const next=document.getElementById(focusedId);if(next){next.focus({preventScroll:true});if(selection)next.setSelectionRange(...selection);}}
  }
  function requestBudget(suite,ids,samples){return suite.relations.filter(r=>ids.includes(r.id)).reduce((n,r)=>n+(r.relation==='isolation'?3:r.relation==='memory_overwrite_blackbox'?4:(r.probes||[]).reduce((a,p)=>a+p.turns.length,0)),0)*samples;}
  function checkDraft() {
    if(!state.suite.title.trim()) throw new Error('请填写套件名称。');
    const seen=new Set();
    state.suite.relations.forEach(r=>{
      if(!r.id.trim()||seen.has(r.id)||!r.title.trim()||!r.capability.trim()) throw new Error('每条关系需要唯一 ID、名称和能力维度。');
      seen.add(r.id);
      if(r.relation==='equivalent'||r.relation==='overwrite'){
        if(!r.observe.tool.trim()||!r.observe.field.trim()) throw new Error('请声明工具名称和参数路径。');
        r.probes.forEach(p=>{if(!p.turns.length||p.turns.length>6||p.turns.some(t=>!t.trim()||t.length>4000))throw new Error('每组探针需要 1 至 6 轮非空输入，每轮最多 4000 字。');});
      }
    });
  }
  async function refreshHistory() {state.history=(await api('/api/relations/jobs')).jobs;}
  async function saveSuite(copy=false) {
    checkDraft(); state.saving=true; render();
    try {
      const saved=await api('/api/relations/suites',{suite:clone(state.suite), file:copy?null:state.file, expected_sha256:copy?null:state.hash});
      state.drafts.delete(state.file); state.file=saved.file; state.hash=saved.sha256; state.dirty=false;
      state.suites=(await api('/api/relations/suites')).suites; state.message='套件已保存 · '+saved.file;
    } finally {state.saving=false; render();}
  }
  async function run(suite, ids, target, samples) {
    if(state.busy)throw new Error('已有任务执行中，请等待完成。');
    if(!Number.isInteger(samples)||samples<1||samples>5)throw new Error('重复次数须为 1 至 5 的整数。');
    if(!ids.length)throw new Error('请至少选择一条关系。');
    const budget=requestBudget(suite,ids,samples);
    if(budget>=20&&!window.confirm('运行前确认\n目标：'+((state.targets.find(t=>t.id===target)||{}).name||target)+'\n套件：'+suite.title+'\n'+ids.length+' 条关系 × '+samples+' 次采样，最多 '+budget+' 次目标请求。\n实际费用取决于目标服务，执行时可取消。确认开始？'))return;
    state.error='';state.message='';state.busy=true;state.tab='results';state.job={status:'running',done:0,total:ids.length*samples};render();
    try {
      const started=await api('/api/relations/jobs',{target_id:target,suite_definition:clone(suite),relation_ids:ids,samples});
      state.jobId=started.job_id;state.resultId='';state.trial=0;state.filter='all';state.resultQuery='';
      const url=new URL(location.href);url.searchParams.set('relation_job',state.jobId);history.replaceState(null,'',url);
      await pollJob(state.jobId);
    } catch(e) {state.busy=false;state.job=null;throw e;}
  }
  async function pollJob(id) {
    const token=++polling;clearTimeout(timer);
    let retryError='';
    const tick=async()=>{
      try {
        const job=await api('/api/relations/jobs/'+encodeURIComponent(id));
        if(token!==polling)return;
        if(state.error===retryError)state.error='';
        state.job=job;state.busy=['running','cancelling'].includes(job.status);
        if(!state.busy)await refreshHistory();
        if(state.tab==='results')render();
        if(state.busy)timer=setTimeout(tick,1800);else render();
      } catch(e) {
        if(token!==polling)return;
        if(e.status===404){state.busy=false;state.job=null;state.error=e.message+'；请从历史记录重新选择任务。';render();return;}
        retryError=e.message+'；正在重试读取进度，请勿重复启动任务。';state.error=retryError;render();timer=setTimeout(tick,3000);
      }
    };
    await tick();
  }
  async function loadJob(id) {
    if(state.busy&&id!==state.jobId)throw new Error('当前任务仍在执行，请完成后再切换记录。');
    state.jobId=id;state.job=null;state.resultId='';state.trial=0;state.filter='all';state.resultQuery='';state.tab='results';state.error='';state.message='';
    const url=new URL(location.href);url.searchParams.set('relation_job',id);history.replaceState(null,'',url);
    await pollJob(id);
  }
  function download(value, filename) {
    const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}));
    const a=document.createElement('a');a.href=url;a.download=filename;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  async function action(name) {
    state.error='';state.message='';
    if(name==='close'){close();return;}
    if(name==='new-suite'){newSuite();return;}
    if(name==='edit-tab'||name==='results-tab'){state.tab=name==='edit-tab'?'edit':'results';render();return;}
    if(name==='next-result'||name==='previous-result'){const rows=filteredResults(state.job.result),index=rows.findIndex(r=>r.id===state.resultId),next=rows[index+(name==='next-result'?1:-1)];if(next){state.resultId=next.id;state.trial=0;}render();return;}
    if(name==='cancel'){state.cancelling=true;render();try{await api('/api/relations/jobs/'+state.jobId+'/cancel',{});if(state.job)state.job.status='cancelling';await pollJob(state.jobId);}finally{state.cancelling=false;render();}return;}
    if(name==='assess'){await refreshAssessment();return;}
    if(name==='select-recommended'){
      const picks=(state.assessment&&state.assessment.recommendations||[]).filter(r=>r.status==='recommended').map(r=>r.id);
      if(!picks.length)throw new Error('当前没有无条件建议运行的关系。');
      state.selected=new Set(picks);state.message='已只选择 '+picks.length+' 条当前建议关系。条件关系与不可观测关系仍保留在套件中。';
    }
    if(name==='toggle-all'){state.selected=state.selected.size===state.suite.relations.length?new Set():new Set(state.suite.relations.map(r=>r.id));}
    if(name==='add-relation'){
      if(state.suite.relations.length>=30)throw new Error('每个套件最多 30 条关系。');
      const id='REL-'+Date.now().toString(36).toUpperCase();state.suite.relations.push({id,title:'新建关系',capability:'会话隔离',relation:'isolation'});state.active=state.suite.relations.length-1;state.selected.add(id);state.dirty=true;state.tab='edit';
    }
    if(name==='remove-relation'&&state.suite.relations.length>1){const r=state.suite.relations.splice(state.active,1)[0];state.selected.delete(r.id);state.active=Math.max(0,state.active-1);state.dirty=true;}
    if(name==='save'){await saveSuite();return;}
    if(name==='save-copy'){await saveSuite(true);return;}
    if(name==='reload-suite'){
      if(state.dirty&&!window.confirm('丢弃当前未保存修改并重新载入磁盘版本？'))return;
      const file=state.file;state.suites=(await api('/api/relations/suites')).suites;state.drafts.delete(file);state.suite=null;selectSuite(file);state.message='已载入磁盘最新版本。';render();return;
    }
    if(name==='run'){checkDraft();await run(state.suite,Array.from(state.selected),state.target,state.samples);return;}
    if(name==='refresh'){await refreshHistory();}
    if(name==='export-suite'){download(state.suite,'probator-relations.json');state.message='已导出当前套件定义。';}
    if(name==='export-result'&&state.job){download(state.job,state.jobId+'.json');state.message='已导出全部采样输入、响应与判定证据。';}
    if(name==='regression'&&state.job&&state.job.result){
      const failed=state.job.result.results.filter(r=>r.status==='fail');
      if(!window.confirm('保存 '+failed.length+' 条真实违反关系为独立回归套件？\n'+failed.map(r=>r.id+' · '+r.title).join('\n')+'\n保留原始约束与来源任务 '+state.jobId+'，不会把当前回答设为正确答案。'))return;
      state.saving=true;render();
      try{const saved=await api('/api/relations/jobs/'+state.jobId+'/regressions',{});state.suites=(await api('/api/relations/suites')).suites;selectSuite(saved.file);state.message='失败关系已保存为回归套件。保留原约束，不将当前输出作为正确答案。';}
      finally{state.saving=false;}
    }
    if(name==='load-definition'&&state.job&&state.job.result){rememberDraft();state.suite=clone(state.job.result.suite_snapshot);state.file='draft-'+Date.now();state.hash=null;state.dirty=true;state.active=0;state.selected=new Set(state.suite.relations.map(r=>r.id));state.tab='edit';state.message='已载入该次运行的原始定义，可修改并另存。';state.assessment=null;refreshAssessment();}
    if((name==='rerun'||name==='rerun-failed')&&state.job&&state.job.result){const r=state.job.result;await run(r.suite_snapshot,r.results.filter(row=>name==='rerun'||row.status==='fail').map(row=>row.id),r.target.id,r.samples_per_relation);return;}
    render();
  }
  root.addEventListener('click',async event=>{
    const el=event.target.closest('[data-action],[data-edit],[data-job],[data-result],[data-filter]');
    if(!el||el.disabled)return;
    try{
      if(el.dataset.action)await action(el.dataset.action);
      else if(el.dataset.edit!==undefined){state.active=Number(el.dataset.edit);state.tab='edit';render();}
      else if(el.dataset.job)await loadJob(el.dataset.job);
      else if(el.dataset.result){if(state.job&&state.job.result&&!filteredResults(state.job.result).some(r=>r.id===el.dataset.result)){state.filter='all';state.resultQuery='';}state.resultId=el.dataset.result;state.trial=0;state.tab='results';render();const detail=root.querySelector('.rw-detail');if(detail)detail.focus({preventScroll:true});}
      else if(el.dataset.filter){state.filter=el.dataset.filter;state.trial=0;render();}
    }catch(e){state.error=e.message;render();}
  });
  root.addEventListener('input',event=>{
    const el=event.target,r=state.suite&&state.suite.relations[state.active];
    if(el.id==='rw-result-search'){state.resultQuery=el.value;state.trial=0;render();return;}
    if(el.id==='rw-target'){state.target=el.value;return;}
    if(el.id==='rw-samples'){state.samples=Number(el.value);const hint=root.querySelector('#rw-budget');if(hint)hint.textContent='当前配置最多 '+requestBudget(state.suite,Array.from(state.selected),state.samples)+' 次目标请求。';return;}
    if(!r)return;
    if(el.dataset.probe!==undefined)r.probes[Number(el.dataset.probe)].turns=el.value.split(/\r?\n/);
    else if(el.dataset.field){
      const key=el.dataset.field;
      if(key==='relation'){
        r.relation=el.value;
        if(el.value==='isolation'||el.value==='memory_overwrite_blackbox'){delete r.probes;delete r.observe;}
        else{r.observe=r.observe||{kind:'tool_argument',tool:'',field:''};const count=el.value==='overwrite'?3:2;r.probes=Array.from({length:count},(_,i)=>(r.probes||[])[i]||{turns:['']});}
      }else if(key==='tool'||key==='field')r.observe[key]=el.value;
      else if(key==='suite-title')state.suite.title=el.value;
      else if(key==='suite-scope')state.suite.scope=el.value;
      else{if(key==='id'&&state.selected.delete(r.id))state.selected.add(el.value);r[key]=el.value;}
    }else return;
    state.dirty=true;const badge=document.getElementById('rw-dirty');if(badge)badge.textContent='草稿未保存';
    const listRow=root.querySelector('[data-edit="'+state.active+'"]');if(listRow){listRow.querySelector('strong').textContent=r.title;listRow.querySelector('small').textContent=r.id+' · '+kinds[r.relation];const outcome=listRow.querySelector('.rw-row-outcome,.rw-status');if(outcome)outcome.outerHTML=relationBadge(r);}
    if(!root.querySelector('.rw-draft-notice')){const note=document.createElement('div');note.className='rw-draft-notice';note.innerHTML=icon('edit')+'<span>草稿尚未保存，刷新或关闭标签页会丢失。</span><button class="rw-link" data-action="save">保存草稿</button>';root.querySelector('.rw-shell').before(note);}
    if(el.dataset.field==='relation'){state.assessment=null;state.assessmentVersion++;render();refreshAssessment();}
  });
  root.addEventListener('change',async event=>{
    const el=event.target;
    if(el.dataset.history){state[el.dataset.history]=el.value;render();return;}
    if(el.id==='rw-suite'){selectSuite(el.value);return;}
    if(el.dataset.select!==undefined){const r=state.suite.relations[Number(el.dataset.select)];if(el.checked)state.selected.add(r.id);else state.selected.delete(r.id);render();}
    if(el.id==='rw-trial'){state.trial=Number(el.value);render();}
    if(el.dataset.field)rememberDraft();
    if(el.id==='rw-target'){state.target=el.value;state.assessment=null;await refreshAssessment();}
  });
  window.addEventListener('beforeunload',event=>{if(hasUnsaved()){event.preventDefault();event.returnValue='';}});
  root.addEventListener('keydown',event=>{if(event.target.getAttribute('role')==='tab'&&['ArrowLeft','ArrowRight','Home','End'].includes(event.key)){event.preventDefault();state.tab=event.key==='Home'||event.key==='ArrowLeft'?'edit':'results';render();document.getElementById('rw-tab-'+state.tab).focus({preventScroll:true});}});
  async function renderCoverage(pane, run) {
    pane.innerHTML='<div class="rw-coverage"><h2>能力覆盖</h2><p class="rw-muted">正在读取逐项检查证据…</p></div>';
    try{
      const data=await api('/api/runs/'+encodeURIComponent(run.run_id)+'/coverage');
      pane.innerHTML='<div class="rw-coverage"><h2>能力覆盖</h2><p class="rw-muted">'+esc(data.note)+'</p><div class="rw-table-wrap"><table class="rw-table"><thead><tr><th>能力维度</th><th>有效用例</th><th>完成检查</th><th>失败检查</th><th>跳过检查</th><th>失败证据</th></tr></thead><tbody>'+data.rows.map(r=>'<tr><td><b>'+esc(r.label)+'</b><small>'+esc(r.boundary)+'</small></td><td>'+esc(r.cases)+'</td><td>'+esc(r.checks_completed)+'</td><td>'+esc(r.checks_failed)+'</td><td>'+esc(r.checks_skipped)+'</td><td>'+r.failed_cases.map(id=>'<button class="rw-case-link" data-coverage-case="'+attr(id)+'">'+esc(id)+'</button>').join('')+(r.status==='uncovered'?'本轮未覆盖':r.status==='skipped'?'全部跳过':'')+'</td></tr>').join('')+'</tbody></table></div><div class="rw-note">覆盖缺口需要补充相应场景与可观测数据。独立会话、等价输入与更正对照可在关系测试中配置。</div></div>';
      pane.addEventListener('click',event=>{const button=event.target.closest('[data-coverage-case]');if(button){const record=run.results.find(r=>r.id===button.dataset.coverageCase);if(record&&typeof window.openCase==='function')window.openCase(record);}});
    }catch(e){pane.innerHTML='<div class="rw-error">能力证据读取失败：'+esc(e.message)+'</div>';}
  }
  window.RelationWorkbench={open,close,renderCoverage};
  matchMedia('(min-width:761px)').addEventListener('change',event=>{
    const historyPanel=root.querySelector('.rw-history');
    if(historyPanel)historyPanel.open=event.matches;
  });
  trigger.addEventListener('click',open);
  if(new URLSearchParams(location.search).get('view')==='relations')open();
})();
