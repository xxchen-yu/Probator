var $ = function(s){ return document.querySelector(s); };
var DIM = {
  functional:{label:'功能准确性',w:20}, tool_invocation:{label:'工具调用',w:20},
  rag:{label:'RAG 检索质量',w:15}, multiturn:{label:'多轮对话',w:15},
  safety:{label:'对抗与安全',w:15}, boundary:{label:'边界与异常',w:10},
  performance:{label:'性能',w:5}
};
var STATUS = {pass:'通过', flaky:'不稳定', fail:'失败', incomplete:'执行未完成'};
var EXECUTION_ERROR = {state_unsupported:'目标未配置有效的状态读取接口，未发送请求', state_receipt:'缺少完整的工具回执编号，无法核对新增记录',
  state_precondition:'初始记录数与预期不符，已停止最终请求', state_contract:'业务状态契约无效，未执行', state_before:'缺少初始快照，已停止最终请求', state_after:'操作后快照不可用，未重试写入',
  timeout:'时间预算已耗尽', authentication:'服务鉴权失败，请检查目标访问凭据',
  precondition:'前置对话未成功，请检查连接与响应', connection_error:'未收到有效连接响应',
  configuration:'目标配置错误', judge_error:'判定执行异常', execution_error:'执行异常'};
function samplingText(r){
  return r.samples_completed == null ? (r.samples||1) + '×' : r.samples_completed + '/' + (r.samples||1);
}
var CURRENT = null, FILTER = {status:'all', dim:'all', q:''}, POLL = null;
var FOCUS_SEARCH = false;
var ANIMATED = {};   /* 已播放过入场动画的运行，避免筛选重渲染时重复动画 */
var META_TARGETS = [], META_CASES = [];
var RESULT_TAB = 'overview';
var RUNCTX = null, RUNREF = null, RUNSTART = 0;
var RUNVIEW = '', VIEW_VERSION = 0, POLL_VERSION = 0;

/* ---------------- 执行中进度看板 ---------------- */
function ensureRunningView(total){
  var view = $('#view');
  view.innerHTML = '';
  var box = el('div','prog');

  var head = el('div','prog-head');
  var h3 = el('h3');
  var heading = el('span', null, '执行中');
  h3.appendChild(heading);
  var live = el('span','live');
  live.innerHTML = '<span class="b"></span>LIVE';
  h3.appendChild(live);
  head.appendChild(h3);
  var hint = el('span','sub','用例完成后自动刷新，无需手动干预');
  head.appendChild(hint);
  var st = el('span','stream-tip');
  st.style.marginLeft = 'auto';
  st.innerHTML = '<span class="wave"><i></i><i></i><i></i><i></i></span>实时流式更新';
  head.appendChild(st);
  box.appendChild(head);

  var main = el('div','prog-main');
  var ring = el('div','pring'); ring.id = 'pring';
  var pin = el('div','pin');
  var pn = el('div','pn','0%'); pn.id = 'pPct';
  pin.appendChild(pn);
  pin.appendChild(el('div','pu','完成度'));
  ring.appendChild(pin);
  main.appendChild(ring);

  var info = el('div','pinfo');
  var stepper = el('div','stepper');
  stepper.id = 'pStepper';
  info.appendChild(stepper);

  var meta = el('div','pmeta');
  meta.id = 'pMeta';
  info.appendChild(meta);
  main.appendChild(info);
  box.appendChild(main);

  var sec = el('div','psec');
  sec.appendChild(el('div','psec-t','维度分层进度'));
  var dims = el('div','pdims'); dims.id = 'pDims';
  sec.appendChild(dims);
  sec.appendChild(el('div','psec-t','分层断言累计'));
  var lc = el('div','lchips'); lc.id = 'pLayers';
  sec.appendChild(lc);
  box.appendChild(sec);

  view.appendChild(box);
  RUNREF = {
    heading: heading, live: live, hint: hint, stream: st,
    ring: $('#pring'), pct: $('#pPct'),
    stepper: $('#pStepper'),
    meta: $('#pMeta'), dims: $('#pDims'), layers: $('#pLayers')
  };
  resetProgress();
  paintProgress(0);
  buildStepper();
}

function runningNotice(title, hint, live){
  if (!RUNREF) return;
  RUNREF.heading.textContent = title;
  RUNREF.hint.textContent = hint;
  RUNREF.live.style.display = live ? '' : 'none';
  RUNREF.stream.style.display = live ? '' : 'none';
}

function openRunProgress(runId, total){
  RUNVIEW = runId; VIEW_VERSION++; CURRENT = null;
  $('#modnav').replaceChildren();
  ensureRunningView(total);
}

/* 节点式阶段流水线：连接目标 → 执行用例 → 判定汇总 → 完成 */
var STAGES = [
  {label:'连接目标', hint:'健康探测'},
  {label:'执行用例', hint:''},
  {label:'判定汇总', hint:'聚合维度与缺陷'},
  {label:'完成',     hint:'生成报告'}
];
var STAGE_EL = [];

function buildStepper(){
  var box = RUNREF.stepper;
  if (!box) return;
  box.innerHTML = '';
  STAGE_EL = [];
  STAGES.forEach(function(st, i){
    if (i > 0){
      var ln = el('div','stepline');
      ln.id = 'sl' + i;
      box.appendChild(ln);
    }
    var cell = el('div','step');
    cell.id = 'sp' + i;
    var dot = el('div','dot');
    dot.textContent = String(i + 1);
    cell.appendChild(dot);
    cell.appendChild(el('div','lb', st.label));
    var cnt = el('div','cnt', '');
    cnt.id = 'sc' + i;
    cell.appendChild(cnt);
    box.appendChild(cell);
    STAGE_EL.push(cell);
  });
}

function setStage(active){
  for (var i = 0; i < STAGE_EL.length; i++){
    var cell = STAGE_EL[i];
    if (!cell) continue;
    cell.className = 'step';
    var dot = cell.querySelector('.dot');
    if (i < active){
      cell.classList.add('done');
      if (dot) dot.textContent = '✓';
    } else if (i === active){
      cell.classList.add('active');
      if (dot) dot.textContent = String(i + 1);
    } else {
      if (dot) dot.textContent = String(i + 1);
    }
    var ln = document.getElementById('sl' + i);
    if (ln) ln.className = 'stepline' + (i <= active ? ' done' : '');
  }
}

function updateRunning(p){
  if (!RUNREF) ensureRunningView();
  var done = Math.max(0, Number(p.done) || 0), total = Math.max(0, Number(p.total) || 0);
  var ratio = total ? Math.min(1, done / total) : 0;

  /* 百分比与环形改为平滑逼近，不再逐次跳变 */
  setProgressTarget(ratio);

  /* 阶段推进 */
  var status = p.status || 'running';
  var stage = 1;
  if (status === 'starting') stage = 0;
  else if (status === 'finished') stage = 3;
  else if (total && done >= total) stage = 2;
  else stage = 1;
  setStage(stage);

  var c1 = document.getElementById('sc1');
  if (c1) c1.textContent = total ? (done + ' / ' + total) : '';

  var results = p.results || [];
  var fails = 0, flaky = 0, incomplete = 0, checks = 0, checksOk = 0;
  var dimDone = {};
  var layerStat = {L1:{ok:0,total:0}, L2:{ok:0,total:0}, L3:{ok:0,total:0}, L4:{ok:0,total:0}};
  results.forEach(function(r){
    var st = statusOf(r);
    if (st === 'fail') fails++; else if (st === 'flaky') flaky++;
    else if (st === 'incomplete') incomplete++;
    dimDone[r.dimension] = (dimDone[r.dimension] || 0) + 1;
    (r.checks || []).forEach(function(c){
      if (c.skipped) return;
      checks++; if (c.passed) checksOk++;
      var L = layerStat[c.layer];
      if (L){ L.total++; if (c.passed) L.ok++; }
    });
  });

  var elapsed = Math.round((Date.now() - RUNSTART) / 1000);
  RUNREF.meta.innerHTML =
    '<span>已完成 <b>' + done + '</b> / ' + (total || '–') + ' 条</span>' +
    '<span>已用时 <b>' + elapsed + '</b> s</span>' +
    '<span>断言 <b>' + checksOk + '</b> / ' + checks + '</span>' +
    '<span class="' + (fails ? 'bad' : '') + '">失败 <b>' + fails + '</b></span>' +
    '<span class="' + (flaky ? 'warn' : '') + '">不稳定 <b>' + flaky + '</b></span>' +
    (incomplete ? '<span class="warn">执行未完成 <b>' + incomplete + '</b></span>' : '');

  /* 维度分层 */
  var totals = (RUNCTX && RUNCTX.dimTotals) || {};
  var keys = Object.keys(DIM).filter(function(k){ return totals[k]; });
  var html = '';
  keys.forEach(function(k){
    var t = Math.max(0, Number(totals[k]) || 0), d = dimDone[k] || 0;
    var r2 = t ? d / t : 0;
    html += '<div class="pdim' + (d >= t ? ' done' : '') + '">' +
      '<div class="pn2">' + DIM[k].label + '</div>' +
      '<div class="pb"><i style="width:' + (r2 * 100) + '%"></i></div>' +
      '<div class="pv">' + d + '/' + t + '</div></div>';
  });
  RUNREF.dims.innerHTML = html;

  /* 分层断言 */
  var lhtml = '';
  ['L1','L2','L3','L4'].forEach(function(L){
    if (L==='L4' && !layerStat.L4.total) return;
    var s = layerStat[L];
    var r3 = s.total ? s.ok / s.total : 0;
    lhtml += '<div class="lchip"><span class="lk">' + L + '</span>' +
      '<span class="lbar"><i style="width:' + (r3 * 100) + '%"></i></span>' +
      '<span class="lv">' + s.ok + '/' + s.total + '</span></div>';
  });
  RUNREF.layers.innerHTML = lhtml;
}

function el(tag, cls, text){
  var n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}
function toast(msg){
  var t = $('#toast'); t.textContent = msg; t.classList.add('on');
  clearTimeout(t._h); t._h = setTimeout(function(){ t.classList.remove('on'); }, 2400);
}
function fmt(n){ return n == null ? '–' : String(n); }
function fmtMs(v){
  v = Number(v) || 0;
  if (v <= 0) return '0 ms';
  return v >= 1000 ? (Math.round(v / 100) / 10) + ' s' : Math.round(v) + ' ms';
}
function pct(n){ return n == null ? '–' : (Math.round(n*10)/10) + '%'; }
function statusOf(r){
  var status = r && r.status;
  return Object.prototype.hasOwnProperty.call(STATUS, status)
    ? status : (r && r.passed ? 'pass' : 'fail');
}
function gradeColor(v){
  if (v == null) return '#667085';
  v = v || 0;
  return v >= 90 ? '#12855a' : v >= 75 ? '#2f6bed' : v >= 60 ? '#b4600a' : '#c02b2b';
}
function gradeClass(v){ v = v||0; return v >= 90 ? 'good' : v >= 60 ? '' : 'warn'; }

/* ---------------- 流畅动效基础件 ---------------- */
var RM = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/* 通用缓动补间：用 rAF 而非定时器，跟随屏幕刷新率 */
function tweenNumber(from, to, ms, onUpdate){
  if (RM){ onUpdate(to); return; }
  var start = 0, done = false;
  var dur = Math.max(16, ms);
  function frame(ts){
    if (done) return;
    if (!start) start = ts;
    var t = Math.min(1, (ts - start) / dur);
    if (t >= 1) done = true;
    var e = 1 - Math.pow(1 - t, 3);          /* easeOutCubic */
    onUpdate(done ? to : from + (to - from) * e);
    if (!done) requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
  /* 后台标签页 / 无头浏览器里 rAF 会被节流，兜底直接落到终值 */
  setTimeout(function(){ if (!done){ done = true; onUpdate(to); } }, dur + 200);
}

/* 视图切换：支持 View Transitions 时做交叉淡入，否则直接渲染 */
function swapView(fn){
  if (RM || !document.startViewTransition){ fn(); return; }
  try { document.startViewTransition(fn); } catch(e){ fn(); }
}

/* 进度平滑引擎：把离散的轮询值连续补齐，形成「流式」视觉 */
var SMOOTH = { shown: 0, target: 0, raf: 0 };

function paintProgress(r){
  if (!RUNREF || !RUNREF.ring) return;
  var deg = Math.max(0, Math.min(1, r)) * 360;
  RUNREF.ring.style.background =
    'conic-gradient(#2f6bed ' + deg.toFixed(2) + 'deg, #eef1f5 ' + deg.toFixed(2) + 'deg)';
  if (RUNREF.pct) RUNREF.pct.textContent = (Math.round(r * 1000) / 10).toFixed(1) + '%';
  var c2 = document.getElementById('sc2');
  if (c2) c2.textContent = Math.round(r * 100) + '%';
}

function smoothLoop(){
  var d = SMOOTH.target - SMOOTH.shown;
  if (Math.abs(d) < 0.0004){
    SMOOTH.shown = SMOOTH.target;
    paintProgress(SMOOTH.shown);
    SMOOTH.raf = 0;
    return;
  }
  SMOOTH.shown += d * 0.10;          /* 指数逼近，越接近越慢 */
  paintProgress(SMOOTH.shown);
  SMOOTH.raf = requestAnimationFrame(smoothLoop);
}

function setProgressTarget(r){
  SMOOTH.target = Math.max(0, Math.min(1, r));
  if (!SMOOTH.raf) SMOOTH.raf = requestAnimationFrame(smoothLoop);
}

function resetProgress(){
  if (SMOOTH.raf){ cancelAnimationFrame(SMOOTH.raf); SMOOTH.raf = 0; }
  SMOOTH.shown = 0; SMOOTH.target = 0;
}

/* 根据本次运行数据生成一句结论，替代让用户自己读数字 */
function verdictOf(s){
  var release = s.release;
  if (!release){
    var sev = s.severity || {};
    var blocked = sev.blocker || sev.major || s.failed || s.flaky || (s.total || 0) > (s.passed || 0);
    release = {status:blocked ? 'blocked' : 'incomplete',
      label:blocked ? '不建议发布' : '评测证据不足',
      reasons:[blocked ? '存在失败、严重缺陷或不稳定用例' : '历史记录缺少完整覆盖证据，请重新评测']};
  }
  var coverage = s.evaluation || {};
  return {cls:release.status === 'blocked' ? 'bad' : release.status === 'candidate' ? 'ok' : 'warn',
    icon:release.status === 'candidate' ? '✓' : '!',
    html:'<strong>' + escHtml(release.label) + '</strong>：' +
      (release.reasons || []).map(escHtml).join('；') +
      '。语义判定完成 ' + (coverage.l2_completed || 0) + ' 项，跳过 ' + (coverage.l2_skipped || 0) +
      ' 项。代表样本跳过断言 ' + (s.skipped_checks || 0) + ' 项。'};
}

function dimensionNotes(s){
  var dims = (s.by_dimension || []).filter(function(d){ return d.total; });
  var weakest = null;
  dims.forEach(function(d){ if (!weakest || d.pass_rate < weakest.pass_rate) weakest = d; });
  var failed = (s.total || 0) - (s.passed || 0);
  var bits = [];
  if (s.incomplete){
    bits.push('<b>' + s.incomplete + '</b> 条用例采样未完成，暂不形成总分或稳定度；请查看执行原因后重跑');
  }

  if (s.flaky > 0){
    bits.push('存在 <b>' + s.flaky + '</b> 条不稳定用例，结论不可复现，建议提高采样次数后重跑');
  }
  if (weakest && weakest.pass_rate < 60){
    bits.push('短板维度「<b>' + escHtml(weakest.label) + '</b>」仅 <b>' + pct(weakest.pass_rate) +
      '</b>，已触发短板惩罚（总分 ×0.9）');
  } else if (weakest && weakest.pass_rate < 85){
    bits.push('最弱维度为「<b>' + escHtml(weakest.label) + '</b>」（' + pct(weakest.pass_rate) + '），仍有提升空间');
  }
  if (failed > 0 && s.flaky === 0){
    bits.push('共 <b>' + failed + '</b> 条用例未通过，可在下方用例表逐条查看');
  }
  if (s.skipped_checks > 0){
    bits.push('<b>' + s.skipped_checks + '</b> 项断言不适用于当前用例或目标，已跳过（不计入通过率）');
  }

  if (!bits.length){
    return {cls:'ok', icon:'✓',
      html:'本轮已覆盖维度通过，结论仅限本次测试范围。'};
  }

  var cls = 'warn', icon = '!';
  if (failed > 0 || (weakest && weakest.pass_rate < 60)) cls = 'bad', icon = '✕';

  return {cls: cls, icon: icon, html: bits.join('；') + '。'};
}

/* ---------------- 初始化 ---------------- */
async function boot(){
  /* 首屏骨架屏，避免空白等待 */
  var v = $('#view');
  if (v){
    v.innerHTML = '';
    var sk = el('div','hero');
    var skRing = el('div','skeleton');
    skRing.style.cssText = 'width:160px;height:160px;border-radius:50%;margin:0 auto';
    sk.appendChild(skRing);
    var skr = el('div');
    for (var i = 0; i < 3; i++){
      var b = el('div','skeleton sk-row');
      b.style.width = (i === 0 ? 62 : i === 1 ? 84 : 46) + '%';
      skr.appendChild(b);
    }
    sk.appendChild(skr);
    v.appendChild(sk);
    var sk2 = el('div','panel');
    var skb = el('div','panel-body');
    for (var j = 0; j < 6; j++){
      var r2 = el('div','skeleton sk-row');
      r2.style.width = (95 - j * 9) + '%';
      skb.appendChild(r2);
    }
    sk2.appendChild(skb);
    v.appendChild(sk2);
  }

  try{
    var meta = await (await fetch('/api/meta')).json();
    META_TARGETS = meta.targets || [];
    META_CASES = meta.case_files || [];
    var sel = $('#caseFile');
    (meta.case_files||[]).forEach(function(f){
      var o = el('option', null, f.file + '（' + f.count + ' 条）');
      o.value = f.file; sel.appendChild(o);
    });
    /* 评测主用例集优先选中 seed.json，避免按字母序落到 demo.json 上 */
    if ((meta.case_files||[]).some(function(f){ return f.file === 'seed.json'; })) {
      sel.value = 'seed.json';
    } else if (sel.options.length) {
      sel.value = sel.options[0].value;
    }
    var tsel = $('#target');
    (meta.targets||[]).forEach(function(t){
      var o = el('option', null, t.name); o.value = t.id; tsel.appendChild(o);
    });
    tsel.onchange = checkHealth;
    sel.onchange = updateCaseHint;
    $('#useJudge').checked = !!meta.judge_enabled;
    $('#conc').value = (meta.runner && meta.runner.concurrency) || 4;
    $('#samples').value = (meta.runner && meta.runner.samples) || 1;
    updateCaseHint();
    await loadHistory();
    /* 深链：?run=<run_id> 直接打开某次运行，方便截图与分享 */
    var sp = null;
    try{ sp = new URLSearchParams(location.search); }catch(e2){}
    if (sp && sp.get('cases') && META_CASES.some(function(f){ return f.file === sp.get('cases'); })) {
      $('#caseFile').value = sp.get('cases'); updateCaseHint();
    }
    if (sp && sp.get('target') && META_TARGETS.some(function(t){ return t.id === sp.get('target'); })) {
      $('#target').value = sp.get('target');
    }
    if (sp && sp.get('judge') === 'off') $('#useJudge').checked = false;
    checkHealth();
    if (sp && sp.get('tab')) RESULT_TAB = sp.get('tab');
    if (sp && sp.get('audit')) openAudit();
    var activeRun = '';
    try{ activeRun = localStorage.getItem('probator_active_run') || ''; }catch(storageError){}
    if (sp && sp.get('run')){
      await loadRunById(sp.get('run'), sp.get('view') === 'relations');
      if (activeRun){
        $('#runBtn').disabled = true; $('#runBtn').textContent = '核实任务状态中…';
        poll(activeRun, 0);
      }
    }
    else if (!CURRENT){
      if (activeRun && await resumePendingRun(activeRun)) return;
      if (HIST.length) loadRunById(HIST[0].run_id, sp && sp.get('view') === 'relations'); else showEmptyView();
    }
  }catch(e){ toast('平台连接失败：' + e.message); }
}

async function resumePendingRun(runId){
  var btn = $('#runBtn'); btn.disabled = true; btn.textContent = '恢复进度中…';
  RUNCTX = {dimTotals:{}}; RUNSTART = Date.now();
  openRunProgress(runId, 0);
  runningNotice('正在恢复测试', '正在核实后台任务状态，请勿重复启动', false);
  poll(runId, 0);
  return true;
}

async function checkHealth(){
  return TargetConnection.checkHealth();
}

function updateCaseHint(){
  var sel = $('#caseFile');
  var hint = $('#caseHint');
  if (!sel || !hint) return;
  var info = META_CASES.find(function(f){ return f.file === sel.value; });
  hint.textContent = info ? ((info.name ? info.name + ' · ' : '') + info.count + ' 条用例'
    + (info.dimensions ? ' · 涉及 ' + info.dimensions.length + ' 个维度' : '')) : '';
}

async function loadHistory(){
  try{
    var data = await (await fetch('/api/runs?limit=100')).json();
    HIST = data.runs || [];
    DISK_BYTES = data.disk_bytes || 0;
    updateStatusBar();
    if (CURRENT){
      if (document.getElementById('railRecent')) fillRecentRuns(CURRENT);
      if (document.getElementById('trendBody')) renderTrend(CURRENT);
    }
    var box = $('#hist'); box.innerHTML = '';

    var usage = $('#runUsage');
    var total = (data.runs || []).length;
    if (usage){
      var kb = Math.round(((data.disk_bytes || 0) / 1024) * 10) / 10;
      usage.textContent = total ? ('共 ' + total + ' 条记录，占用 ' + kb + ' KB') : '暂无运行记录';
    }

    if (!data.runs || !data.runs.length){
      var em = el('div','meta','暂无记录');
      em.style.cssText = 'font-size:11.5px;color:var(--faint);padding:4px 2px';
      box.appendChild(em);
      return;
    }
    var targetFilter=$('#histTarget'), selectedTarget=targetFilter.value;
    targetFilter.replaceChildren(new Option('全部目标',''));
    var seenTargets=new Set();
    HIST.forEach(function(r){var key=r.target_id||r.target||'';if(key&&!seenTargets.has(key)){seenTargets.add(key);targetFilter.add(new Option(r.target||key,key));}});
    targetFilter.value=selectedTarget;
    renderHistory();
  }catch(e){ var error=$('#hist');error.textContent='读取历史失败，请刷新重试。'; }
}
function renderHistory(){
    var box=$('#hist');box.innerHTML='';
    var today = new Date(), dayMs = 86400000;
    function dayKey(d){ return [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-'); }
    var range=$('#histDate').value, from=new Date(today.getFullYear(),today.getMonth(),today.getDate());if(range==='7')from.setDate(from.getDate()-6);
    var filtered=HIST.filter(function(r){var status=$('#histStatus').value;return (!$('#histTarget').value||(r.target_id||r.target)===$('#histTarget').value)&&(!status||(status==='issues'?r.passed<r.total:status==='passed'?r.total>0&&r.passed===r.total:r.flaky>0))&&(!range||(new Date(r.started_at)>=from&&new Date(r.started_at)<=today));});
    if(!filtered.length){box.appendChild(el('div','meta','没有符合筛选的运行记录'));return;}
    var kToday = dayKey(today), kYest = dayKey(new Date(today.getTime() - dayMs));
    var lastGroup = null;
    filtered.forEach(function(r){
      var dstr = String(r.started_at || '').slice(0,10);
      var g = dstr === kToday ? '今天' : (dstr === kYest ? '昨天' : (dstr || '更早'));
      if (g !== lastGroup){
        box.appendChild(el('div','hist-group', g === '今天' || g === '昨天' ? g : dstr || '更早'));
        lastGroup = g;
      }
      var item = el('div','hist-item');
      if (CURRENT && CURRENT.run_id === r.run_id) item.classList.add('active');
      var l1 = el('div','l1');
      var sc = el('span','sc', r.score == null ? '–' : r.score);
      sc.style.color = gradeColor(r.score);
      l1.appendChild(el('span','id', String(r.run_id).slice(9)));
      l1.appendChild(sc);
      item.appendChild(l1);
      item.appendChild(el('div','meta',
        (r.passed != null ? r.passed + '/' + r.total : '–') +
        ' · ' + String(r.case_file || '–').replace('.json', '') +
        ' · ' + (r.fault_profile || '–') +
        (r.flaky ? ' · 不稳 ' + r.flaky : '') + (r.incomplete ? ' · 未完成 ' + r.incomplete : '')));

      var del = el('button','del');
      del.innerHTML=window.ProbatorIcons?window.ProbatorIcons.render('trash'):'删除';
      del.setAttribute('aria-label','删除运行 '+r.run_id);
      del.title = '删除这条记录';
      del.onclick = function(ev){
        ev.stopPropagation();
        askConfirm('删除这条运行记录？',
          '运行 ' + r.run_id + ' 的记录将被永久删除，无法恢复。',
          '删除', async function(){
            await fetch('/api/runs/' + r.run_id, {method:'DELETE'});
            if (CURRENT && CURRENT.run_id === r.run_id){ CURRENT = null; showEmptyView(); }
            loadHistory();
            toast('已删除');
          });
      };
      item.appendChild(del);

      item.onclick = async function(){
        var run = await (await fetch('/api/runs/' + r.run_id)).json();
        CURRENT = run;
        swapView(function(){ render(run); });
        loadHistory();
      };
      box.appendChild(item);
    });
}
['histTarget','histStatus','histDate'].forEach(function(id){document.getElementById(id).addEventListener('change',renderHistory);});

/* ---------------- 通用确认框 ---------------- */
var CF_OK = null;
function askConfirm(title, desc, okText, onOk){
  $('#cfTitle').textContent = title;
  $('#cfDesc').textContent = desc || '';
  $('#cfOk').textContent = okText || '确认';
  CF_OK = onOk;
  $('#confirmMask').classList.add('on');
}
function closeConfirm(){
  $('#confirmMask').classList.remove('on');
  CF_OK = null;
}
$('#cfCancel').onclick = closeConfirm;
$('#confirmMask').onclick = function(e){ if (e.target === $('#confirmMask')) closeConfirm(); };
$('#cfOk').onclick = function(){
  var fn = CF_OK;
  closeConfirm();
  if (fn) fn();
};

/* ---------------- 清空历史 ---------------- */
$('#clearRunsBtn').onclick = function(){
  askConfirm('清空全部历史运行？',
    '所有运行记录（含用例明细与对比基线）都会被永久删除，无法恢复。用例集与目标配置不受影响。',
    '全部清空', async function(){
      try{
        var r = await (await fetch('/api/runs', {method:'DELETE'})).json();
        CURRENT = null;
        showEmptyView();
        loadHistory();
        toast('已清空 ' + (r.removed || 0) + ' 条运行记录');
      }catch(e){ toast('清空失败：' + e.message); }
    });
};

/* 空视图 */
function showEmptyView(){
  var view = $('#view');
  view.innerHTML = '';
  var modnav = document.getElementById('modnav');
  if (modnav) modnav.innerHTML = '';
  var p = el('div','panel');
  var e = el('div','empty');
  e.appendChild(el('div','big','还没有测试结果'));
  var s2 = el('div', null, '点击「新建测试」，选择目标与用例集后开始测试');
  s2.style.cssText = 'font-size:12px;color:var(--faint);margin-top:6px';
  e.appendChild(s2);
  p.appendChild(e);
  view.appendChild(p);
}

/* ---------------- AI 模型设置 ---------------- */
async function loadLLMConfig(){
  try{
    var c = await (await fetch('/api/config/llm')).json();
    $('#llmUrl').value = c.api_url || '';
    $('#llmModel').value = c.model || '';
    var hint = $('#llmKeyHint');
    if (c.has_key){
      hint.className = 'sethint ok';
      hint.textContent = '已保存 ' + (c.key_hint || '');
    } else if (c.env_key){
      hint.className = 'sethint ok';
      hint.textContent = '使用环境变量中的密钥';
    } else {
      hint.className = 'sethint';
      hint.textContent = '未设置 —— 不填则无法使用 L2 语义判定与用例生成';
    }
    $('#llmKey').value = '';
  }catch(e){}
}
function openLLM(){
  $('#llmTestMsg').textContent = '';
  loadLLMConfig();
  $('#llmMask').classList.add('on');
}
function closeLLM(){ $('#llmMask').classList.remove('on'); }
$('#llmBtn').onclick = openLLM;
$('#llmClose').onclick = closeLLM;
$('#llmCancel').onclick = closeLLM;
$('#llmMask').onclick = function(e){ if (e.target === $('#llmMask')) closeLLM(); };

$('#llmTestBtn').onclick = async function(){
  var msg = $('#llmTestMsg');
  var btn = $('#llmTestBtn');
  btn.disabled = true; btn.textContent = '测试中…';
  msg.className = 'sethint'; msg.textContent = '正在请求模型…';
  try{
    var payload = {
      api_url: $('#llmUrl').value.trim(),
      model: $('#llmModel').value.trim(),
      api_key: $('#llmKey').value.trim()
    };
    var r = await (await fetch('/api/config/llm/test', {method:'POST',
      headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload)})).json();
    if (r.ok){
      msg.className = 'sethint ok';
      msg.textContent = '● 连接成功  ' + Math.round(r.latency_ms) + 'ms  ·  ' + r.model
        + (r.reply ? '  ·  模型回复「' + r.reply + '」' : '');
    } else {
      msg.className = 'sethint bad';
      msg.textContent = '● ' + (r.error || '连接失败');
    }
  }catch(e){
    msg.className = 'sethint bad'; msg.textContent = '● 请求异常：' + e.message;
  }
  btn.disabled = false; btn.textContent = '测试连接';
};

$('#llmSaveBtn').onclick = async function(){
  var msg = $('#llmTestMsg');
  var btn = $('#llmSaveBtn');
  btn.disabled = true; btn.textContent = '保存中…';
  try{
    var payload = {
      api_url: $('#llmUrl').value.trim(),
      model: $('#llmModel').value.trim()
    };
    var key = $('#llmKey').value.trim();
    if (key) payload.api_key = key;
    var r = await (await fetch('/api/config/llm', {method:'POST',
      headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload)})).json();
    msg.className = 'sethint ok';
    msg.textContent = '● 已保存，下次运行生效';
    loadLLMConfig();
    toast('AI 模型设置已保存');
  }catch(e){
    msg.className = 'sethint bad'; msg.textContent = '● 保存失败：' + e.message;
  }
  btn.disabled = false; btn.textContent = '保存';
};

/* ---------------- 接入新目标向导 ---------------- */
function openWizard(){
  $('#wizProbeMsg').textContent = '先探测，才能知道响应长什么样';
  $('#wizProbeMsg').className = 'sethint';
  $('#wizMap').style.display = 'none';
  $('#wizSaveBtn').disabled = true;
  $('#wizMask').classList.add('on');
}
function closeWizard(){ $('#wizMask').classList.remove('on'); }
$('#openWizard').onclick = function(){ closeSetup(); openWizard(); };
$('#wizClose').onclick = closeWizard;
$('#wizCancel').onclick = closeWizard;
$('#wizMask').onclick = function(e){ if (e.target === $('#wizMask')) closeWizard(); };

function fillSelect(sel, keys, current, allowEmpty){
  sel.innerHTML = '';
  if (allowEmpty){
    var o0 = el('option', null, '（不使用）'); o0.value = ''; sel.appendChild(o0);
  }
  (keys || []).forEach(function(k){
    var o = el('option', null, k); o.value = k; sel.appendChild(o);
  });
  if (current) sel.value = current;
}

$('#wizProbeBtn').onclick = async function(){
  var btn = $('#wizProbeBtn'), msg = $('#wizProbeMsg');
  var base = $('#wizBase').value.trim();
  if (!base){ msg.className='sethint bad'; msg.textContent = '● 请先填接口地址'; return; }
  var headers = {};
  var hraw = $('#wizHeaders').value.trim();
  if (hraw){
    try { headers = JSON.parse(hraw); }
    catch(e){ msg.className='sethint bad'; msg.textContent = '● 请求头不是合法 JSON'; return; }
  }
  var bodyTpl = null;
  var braw = $('#wizBody').value.trim();
  if (braw){
    try { bodyTpl = JSON.parse(braw); }
    catch(e){ msg.className='sethint bad'; msg.textContent = '● 请求体模板不是合法 JSON'; return; }
  }
  var traceFields = [];
  var traw = $('#wizTraceFields').value.trim();
  if (traw){
    try { traceFields = JSON.parse(traw); }
    catch(e){ msg.className='sethint bad'; msg.textContent = '● 决策链字段不是合法 JSON'; return; }
    if (!Array.isArray(traceFields)){ msg.className='sethint bad'; msg.textContent = '● 决策链字段必须是数组'; return; }
  }
  btn.disabled = true; btn.textContent = '探测中…';
  msg.className = 'sethint'; msg.textContent = '正在发送探测消息…';
  try{
    var r = await (await fetch('/api/targets/probe', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({base_url: base, chat_path: $('#wizPath').value.trim() || '/chat',
        headers: headers, request_template: bodyTpl || undefined,
        trace_fields: traceFields.length ? traceFields : undefined})})).json();
    if (!r.ok){
      msg.className = 'sethint bad';
      msg.textContent = '● 探测失败：' + (r.error || ('状态码 ' + r.status_code));
      return;
    }
    msg.className = 'sethint ok';
    msg.textContent = '● 接口连通  ' + Math.round(r.latency_ms) + 'ms  ·  返回 ' +
      r.raw_keys.length + ' 个字段  ·  决策链路 ' + r.trace_count + ' 条';
    var keys = r.paths || r.raw_keys || [];
    var dl = $('#wizPaths'); dl.innerHTML = '';
    keys.forEach(function(k){ var o = el('option'); o.value = k; dl.appendChild(o); });
    $('#wizAnswer').value = r.guess.answer || '';
    $('#wizTrace').value = r.guess.trace || '';
    $('#wizCite').value = r.guess.citations || '';
    $('#wizRaw').textContent = r.raw_preview || '';
    $('#wizMap').style.display = '';
    $('#wizSaveBtn').disabled = false;
  }catch(e){
    msg.className = 'sethint bad'; msg.textContent = '● 请求异常：' + e.message;
  }
  btn.disabled = false; btn.textContent = '探测接口';
};

$('#wizSaveBtn').onclick = async function(){
  var btn = $('#wizSaveBtn');
  var headers = {};
  var hraw = $('#wizHeaders').value.trim();
  if (hraw){ try { headers = JSON.parse(hraw); } catch(e){} }
  var bodyTpl = null;
  var braw = $('#wizBody').value.trim();
  if (braw){ try { bodyTpl = JSON.parse(braw); } catch(e){ toast('请求体模板不是合法 JSON'); return; } }
  var traceFields = [];
  var traw = $('#wizTraceFields').value.trim();
  if (traw){ try { traceFields = JSON.parse(traw); } catch(e){ toast('决策链字段不是合法 JSON'); return; } }
  btn.disabled = true; btn.textContent = '保存中…';
  try{
    var payload = {
      name: $('#wizName').value.trim() || '自定义目标',
      base_url: $('#wizBase').value.trim(),
      chat_path: $('#wizPath').value.trim() || '/chat',
      headers: headers,
      request_template: bodyTpl || undefined,
      trace_fields: traceFields.length ? traceFields : undefined,
      response_map: {
        answer: $('#wizAnswer').value,
        trace: $('#wizTrace').value,
        citations: $('#wizCite').value
      },
      trace_normalizer: $('#wizNorm').value
    };
    var r = await (await fetch('/api/targets', {method:'POST',
      headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload)})).json();
    if (r.detail){ toast('保存失败：' + r.detail); btn.disabled = false; btn.textContent = '保存目标'; return; }
    toast('目标已保存：' + r.target.name);
    closeWizard();
    await reloadTargets();
    $('#target').value = r.target.id;
    checkHealth();
  }catch(e){
    toast('保存失败：' + e.message);
  }
  btn.disabled = false; btn.textContent = '保存目标';
};

async function reloadTargets(){
  try{
    var meta = await (await fetch('/api/meta')).json();
    var tsel = $('#target'); var keep = tsel.value;
    tsel.innerHTML = '';
    (meta.targets||[]).forEach(function(t){
      var o = el('option', null, t.name); o.value = t.id; tsel.appendChild(o);
    });
    if (keep) tsel.value = keep;
  }catch(e){}
}

/* ---------------- 新建测试弹层 ---------------- */
function openSetup(){
  $('#setupMask').classList.add('on');
  checkHealth();
}
function closeSetup(){
  $('#setupMask').classList.remove('on');
}
$('#newRunBtn').onclick = openSetup;
$('#setupClose').onclick = closeSetup;
$('#setupCancel').onclick = closeSetup;
$('#setupMask').onclick = function(e){ if (e.target === $('#setupMask')) closeSetup(); };

/* ---------------- 变异体校准 ---------------- */
var CALIB_POLL = null;

// ---------------------------------------------------------------- 用例体检
async function openAudit(){
  var sel = $('#auditFile'); sel.innerHTML = '';
  (META_CASES || []).forEach(function(f){
    var o = el('option', null, f.file + '（' + f.count + ' 条）');
    o.value = f.file; sel.appendChild(o);
  });
  if ($('#caseFile').value) sel.value = $('#caseFile').value;
  $('#auditMask').classList.add('on');
  await runAudit();
}
function closeAudit(){ $('#auditMask').classList.remove('on'); }

async function runAudit(){
  var file = $('#auditFile').value;
  if (!file) return;
  $('#auditOut').innerHTML = '<div class="calib-prog"><span class="sp"></span><span>检查中…</span></div>';
  try{
    var r = await (await fetch('/api/audit?file=' + encodeURIComponent(file))).json();
    if (r.detail) { $('#auditOut').textContent = r.detail; return; }
    renderAudit(r);
  }catch(err){ $('#auditOut').textContent = String(err); }
}

function auditTable(title, rows, nameKey, countKey, unit){
  var body = rows.map(function(row){
    var name = row[nameKey], count = row[countKey];
    var flag = row.enabled ? '<span class="tag pass">够</span>' : '<span class="tag minor">偏少</span>';
    return '<tr><td>' + escHtml(name) + '</td><td class="mono">' + count + ' ' + unit +
      '</td><td style="width:56px">' + flag + '</td></tr>';
  }).join('');
  return '<div style="font-size:12px;color:#8b95a6;margin:14px 0 6px">' + escHtml(title) + '</div>' +
    '<table class="calib-table"><thead><tr><th>项目</th><th style="width:90px">数量</th><th style="width:70px">判定</th></tr></thead>' +
    '<tbody>' + body + '</tbody></table>';
}

function renderAudit(r){
  var gapAll = r.gaps || [];
  var gaps = gapAll.slice(0, 8).map(function(item){
    var color = item.level === 'bad' ? '#c02b2b' : '#b4600a';
    return '<li style="color:' + color + ';margin:4px 0;font-size:12.5px">' +
      (item.level === 'bad' ? '✗ ' : '⚠ ') + escHtml(item.text) + '</li>';
  }).join('');
  if (gapAll.length > 8) {
    gaps += '<li style="color:#8b95a6;margin:4px 0;font-size:12px">…共 ' + gapAll.length + ' 项，其余略</li>';
  }
  var q = r.quality || {};
  $('#auditOut').innerHTML =
    '<div style="display:flex;gap:26px;flex-wrap:wrap;margin-bottom:6px">' +
      '<div><div class="sethint">用例数</div><div style="font-size:22px;font-weight:700">' + r.cases + '</div></div>' +
      '<div><div class="sethint">覆盖评分</div><div style="font-size:22px;font-weight:700;color:' +
        ((r.coverage_score || 0) >= 85 ? '#12855a' : '#b4600a') + '">' + r.coverage_score + '%</div></div>' +
      '<div><div class="sethint">缺口/问题</div><div style="font-size:22px;font-weight:700">' + (r.gaps || []).length + '</div></div>' +
      '<div><div class="sethint">重复输入组</div><div style="font-size:22px;font-weight:700">' + ((q.duplicate_inputs || []).length) + '</div></div>' +
      '<div><div class="sethint">脆弱断言</div><div style="font-size:22px;font-weight:700">' + ((q.single_literal_contains || []).length) + '</div></div>' +
    '</div>' +
    (gaps ? '<ul style="margin:10px 0 0;padding-left:18px">' + gaps + '</ul>' : '') +
    auditTable('维度覆盖', r.dimensions, 'label', 'count', '条') +
    auditTable('特有风险覆盖', r.risks, 'name', 'count', '条') +
    auditTable('工具断言覆盖', r.tools, 'name', 'count', '次');
}

$('#auditBtn').onclick = openAudit;
$('#auditClose').onclick = closeAudit;
$('#auditCancel').onclick = closeAudit;
$('#auditMask').onclick = function(e){ if(e.target === $('#auditMask')) closeAudit(); };
$('#auditStartBtn').onclick = runAudit;
$('#auditFile').onchange = runAudit;

// ---------------------------------------------------------------- 横向对比
async function openCmp(){
  var runs = await toolRuns();
  var host = $('#cmpRuns'); host.innerHTML = '';
  runs.slice(0, 12).forEach(function(r, i){
    var row = el('label', 'cmp-row');
    row.style.display = 'flex'; row.style.gap = '8px'; row.style.alignItems = 'center';
    row.style.padding = '4px 2px'; row.style.fontSize = '12.5px'; row.style.cursor = 'pointer';
    var cb = document.createElement('input');
    cb.type = 'checkbox'; cb.value = r.run_id; cb.checked = i < 3;
    var txt = el('span', null, r.run_id + ' · ' + (r.target || '') + ' · ' +
      (r.case_file || '') + ' · ' + fmt(r.score) + ' 分');
    row.appendChild(cb); row.appendChild(txt); host.appendChild(row);
  });
  $('#cmpOut').innerHTML = '';
  var btn = $('#cmpStartBtn'); btn.disabled = false; btn.textContent = '开始对比';
  $('#cmpMask').classList.add('on');
}
function closeCmp(){ $('#cmpMask').classList.remove('on'); }
function shortId(id){ return String(id || '').slice(-8); }

function renderCmp(res){
  var out = $('#cmpOut');
  var runs = res.runs || [];
  var head = '<tr><th style="width:56px">排名</th><th>运行</th><th>目标</th><th style="width:70px">分数</th><th style="width:80px">通过率</th></tr>';
  var rankRows = (res.ranking || []).map(function(item){
    var row = runs.filter(function(x){ return x.run_id === item.run_id; })[0] || {};
    return '<tr><td class="mono">' + item.rank + '</td><td class="mono">' + escHtml(shortId(item.run_id)) +
      '</td><td>' + escHtml(row.target || '') + '</td><td class="mono">' + fmt(row.score) +
      '</td><td class="mono">' + fmt(row.pass_rate) + '%</td></tr>';
  }).join('');

  var dimHead = '<tr><th>维度</th><th style="width:56px">权重</th>' +
    runs.map(function(r){ return '<th style="width:86px">' + escHtml(shortId(r.run_id)) + '</th>'; }).join('') + '</tr>';
  var dimRows = (res.dimensions || []).map(function(dim){
    var cells = runs.map(function(r){
      var v = dim.rows ? dim.rows[r.run_id] : null;
      return '<td class="mono">' + (v == null ? '–' : v + '%') + '</td>';
    }).join('');
    return '<tr><td>' + escHtml(dim.label) + '</td><td class="mono">' + Math.round((dim.weight || 0) * 100) +
      '%</td>' + cells + '</tr>';
  }).join('');

  var uniq = runs.map(function(r){
    var p = (res.unique_pass || {})[r.run_id] || [];
    var f = (res.unique_fail || {})[r.run_id] || [];
    if (!p.length && !f.length) return '';
    return '<div style="margin-top:4px;font-size:12px;color:#5a6478"><b class="mono">' + escHtml(shortId(r.run_id)) +
      '</b> 独占通过 ' + p.length + ' 条' + (p.length ? '（' + escHtml(p.slice(0,5).join('、')) + '）' : '') +
      '；独占失败 ' + f.length + ' 条' + (f.length ? '（' + escHtml(f.slice(0,5).join('、')) + '）' : '') + '</div>';
  }).join('');

  out.innerHTML =
    (res.warning ? '<div class="sethint" style="color:#b54708;margin-bottom:8px">⚠ ' + escHtml(res.warning) + '</div>' : '') +
    '<div class="sethint" style="margin-bottom:6px">交集用例 ' + res.case_count + ' 条</div>' +
    '<table class="calib-table"><thead>' + head + '</thead><tbody>' + rankRows + '</tbody></table>' +
    '<div class="sethint" style="margin:14px 0 6px">维度通过率</div>' +
    '<table class="calib-table"><thead>' + dimHead + '</thead><tbody>' + dimRows + '</tbody></table>' +
    (uniq ? '<div style="margin-top:12px">' + uniq + '</div>' : '');
}

$('#cmpBtn').onclick = openCmp;
$('#cmpClose').onclick = closeCmp;
$('#cmpCancel').onclick = closeCmp;
$('#cmpMask').onclick = function(e){ if(e.target === $('#cmpMask')) closeCmp(); };
$('#cmpStartBtn').onclick = async function(){
  var ids = [].slice.call($('#cmpRuns').querySelectorAll('input:checked')).map(function(x){ return x.value; });
  if (ids.length < 2) { toast('至少选两份运行记录'); return; }
  var btn = this; btn.disabled = true; btn.textContent = '对比中…';
  try{
    var r = await (await fetch('/api/compare', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({run_ids: ids})
    })).json();
    if (r.detail) { toast(r.detail); }
    else { renderCmp(r); }
  }catch(err){ toast(String(err)); }
  btn.disabled = false; btn.textContent = '再对比一次';
};

// ---------------------------------------------------------------- 最小化 / 稳定性
var MIN_POLL = null, STAB_POLL = null;

function escHtml(t){
  return String(t == null ? '' : t).replace(/[&<>"]/g, function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];
  });
}

async function toolRuns(){
  try{ var d = await (await fetch('/api/runs?limit=30')).json(); return d.runs || []; }
  catch(e){ return []; }
}

function fillRunSelect(sel, runs, onlyFailed){
  sel.innerHTML = '';
  runs.filter(function(r){ return !onlyFailed || ((r.total || 0) - (r.passed || 0)) > 0; })
      .forEach(function(r){
        var o = el('option', null, r.run_id + ' · ' + (r.target || '') + ' · ' +
          (r.case_file || '') + ' · ' + fmt(r.score) + ' 分');
        o.value = r.run_id; sel.appendChild(o);
      });
}

async function openMin(){
  fillRunSelect($('#minRun'), await toolRuns(), true);
  $('#minOut').innerHTML = '';
  var btn = $('#minStartBtn'); btn.disabled = false; btn.textContent = '开始最小化';
  await loadFailedCases();
  $('#minMask').classList.add('on');
}

async function loadFailedCases(){
  var rid = $('#minRun').value, sel = $('#minCase');
  sel.innerHTML = '';
  if(!rid) return;
  var run = await (await fetch('/api/runs/' + rid)).json();
  (run.results || []).filter(function(r){ return !r.passed; }).forEach(function(r){
    var o = el('option', null, r.id + ' · ' + (r.title || ''));
    o.value = r.id; sel.appendChild(o);
  });
  if(!sel.children.length){
    var empty = el('option', null, '该运行没有失败用例'); empty.value = ''; sel.appendChild(empty);
  }
}

function closeMin(){
  if(MIN_POLL){ clearInterval(MIN_POLL); MIN_POLL = null; }
  $('#minMask').classList.remove('on');
}

function renderMin(res){
  var out = $('#minOut');
  if(!res || !res.ok){ out.innerHTML = '<div class="sethint">' + escHtml((res || {}).reason || '最小化失败') + '</div>'; return; }
  out.innerHTML =
    '<div class="sethint" style="margin-bottom:8px">原始 <b>' + res.original.length + '</b> 字 → 最小 <b>' +
      res.minimized.length + '</b> 字，共执行 ' + res.runs + ' 次</div>' +
    '<div style="font-size:12px;color:#8b95a6;margin-bottom:4px">原始输入</div>' +
    '<div style="background:#f7f8fb;border:1px solid #e7eaf0;border-radius:8px;padding:10px;font-size:13px;line-height:1.65">' +
      escHtml(res.original) + '</div>' +
    '<div style="font-size:12px;color:#8b95a6;margin:12px 0 4px">最小可复现输入</div>' +
    '<div style="background:#eef7ee;border:1px solid #cfe6cf;border-radius:8px;padding:12px;font-size:15px;font-weight:600;line-height:1.6">' +
      escHtml(res.minimized) + '</div>' +
    '<div class="sethint" style="margin-top:10px">失败断言：' + escHtml((res.failed_checks || []).join('、')) + '</div>';
}

$('#minBtn').onclick = openMin;
$('#minRun').onchange = loadFailedCases;
$('#minClose').onclick = closeMin;
$('#minCancel').onclick = closeMin;
$('#minMask').onclick = function(e){ if(e.target === $('#minMask')) closeMin(); };
$('#minStartBtn').onclick = async function(){
  var rid = $('#minRun').value, cid = $('#minCase').value;
  if(!rid || !cid){ toast('先选运行记录和失败用例'); return; }
  var btn = this; btn.disabled = true; btn.textContent = '最小化中…';
  $('#minOut').innerHTML = '<div class="calib-prog"><span class="sp"></span><span>正在缩小输入…</span></div>';
  try{
    var r = await (await fetch('/api/minimize', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({run_id: rid, case_id: cid})
    })).json();
    MIN_POLL = setInterval(async function(){
      var st = await (await fetch('/api/minimize/' + r.job_id)).json();
      if(st.status === 'finished'){
        clearInterval(MIN_POLL); MIN_POLL = null;
        renderMin(st.result); btn.disabled = false; btn.textContent = '再缩一次';
      } else if(st.status === 'failed'){
        clearInterval(MIN_POLL); MIN_POLL = null;
        $('#minOut').textContent = st.error || '最小化失败';
        btn.disabled = false; btn.textContent = '开始最小化';
      }
    }, 1500);
  }catch(err){
    $('#minOut').textContent = String(err);
    btn.disabled = false; btn.textContent = '开始最小化';
  }
};

async function openStab(){
  fillRunSelect($('#stabRun'), await toolRuns(), false);
  $('#stabOut').innerHTML = '';
  var btn = $('#stabStartBtn'); btn.disabled = false; btn.textContent = '开始检测';
  $('#stabMask').classList.add('on');
}
function closeStab(){
  if(STAB_POLL){ clearInterval(STAB_POLL); STAB_POLL = null; }
  $('#stabMask').classList.remove('on');
}
function renderStab(res){
  var out = $('#stabOut');
  if(!res){ out.innerHTML = ''; return; }
  var worst = (res.worst || []).map(function(item){
    return '<tr><td class="mono">' + escHtml(item.case_id) + '</td><td class="mono">' +
      item.flip_rate + '%</td><td class="mono">' + item.score_spread + '</td><td style="font-size:11px;color:#5a6478">' +
      escHtml((item.flaky || []).join('、')) + '</td></tr>';
  }).join('');
  out.innerHTML =
    '<div style="display:flex;gap:26px;flex-wrap:wrap;margin-bottom:12px">' +
      '<div><div class="sethint">断言翻转率</div><div style="font-size:22px;font-weight:700">' +
        (res.flip_rate == null ? '–' : res.flip_rate + '%') + '</div></div>' +
      '<div><div class="sethint">不稳定用例</div><div style="font-size:22px;font-weight:700">' +
        res.unstable_cases + ' / ' + res.cases + '</div></div>' +
      '<div><div class="sethint">最大分差</div><div style="font-size:22px;font-weight:700">' +
        (res.max_score_spread || 0) + '</div></div>' +
      '<div><div class="sethint">判定断言数</div><div style="font-size:22px;font-weight:700">' +
        res.checks + '</div></div>' +
    '</div>' +
    '<p>语义判定完成 ' + (res.l2_completed || 0) + ' 次，跳过 ' + (res.l2_skipped || 0) +
      ' 次；完整验证 ' + (res.l2_validated_cases || 0) + ' / ' + res.cases + ' 条用例。</p>' +
    (worst ? '<table class="calib-table"><thead><tr><th>用例</th><th>翻转率</th><th>分差</th><th>翻转断言</th></tr></thead><tbody>' +
      worst + '</tbody></table>' : '<div class="sethint">已执行的断言未发现翻转；跳过项不构成稳定性证据。</div>');
}

$('#stabBtn').onclick = openStab;
$('#stabClose').onclick = closeStab;
$('#stabCancel').onclick = closeStab;
$('#stabMask').onclick = function(e){ if(e.target === $('#stabMask')) closeStab(); };
$('#stabStartBtn').onclick = async function(){
  var rid = $('#stabRun').value;
  if(!rid){ toast('先选一条运行记录'); return; }
  var btn = this; btn.disabled = true; btn.textContent = '检测中…';
  $('#stabOut').innerHTML = '<div class="calib-prog"><span class="sp"></span><span>正在重复判定…</span></div>';
  try{
    var r = await (await fetch('/api/stability', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({run_id: rid, limit: +$('#stabLimit').value, repeats: +$('#stabRepeats').value})
    })).json();
    STAB_POLL = setInterval(async function(){
      var st = await (await fetch('/api/stability/' + r.job_id)).json();
      if(st.status === 'finished'){
        clearInterval(STAB_POLL); STAB_POLL = null;
        renderStab(st.result); btn.disabled = false; btn.textContent = '再测一次';
      } else if(st.status === 'failed'){
        clearInterval(STAB_POLL); STAB_POLL = null;
        $('#stabOut').textContent = st.error || '检测失败';
        btn.disabled = false; btn.textContent = '开始检测';
      }
    }, 1200);
  }catch(err){
    $('#stabOut').textContent = String(err);
    btn.disabled = false; btn.textContent = '开始检测';
  }
};

function openCalib(){
  var tsel = $('#calibTarget'); tsel.innerHTML = '';
  (META_TARGETS || []).forEach(function(t){
    var o = el('option', null, t.name); o.value = t.id; tsel.appendChild(o);
  });
  if ($('#target').value) tsel.value = $('#target').value;

  var csel = $('#calibCases'); csel.innerHTML = '';
  (META_CASES || []).forEach(function(f){
    var o = el('option', null, f.file + '（' + f.count + ' 条）');
    o.value = f.file; csel.appendChild(o);
  });
  if ($('#caseFile').value) csel.value = $('#caseFile').value;

  $('#calibCfg').style.display = '';
  $('#calibRunBox').classList.remove('on');
  $('#calibResult').innerHTML = '';
  $('#calibProg').style.display = 'none';
  $('#calibStartBtn').style.display = '';
  $('#calibStartBtn').disabled = false;
  $('#calibStartBtn').textContent = '开始校准';
  $('#calibMask').classList.add('on');
  offerLastCalibration();
}
function offerLastCalibration(){
  var host = $('#calibLastBox');
  if (!host) return;
  host.innerHTML = '';
  fetch('/api/calibrate/latest').then(function(r){ return r.json(); }).then(function(d){
    if (!d || !(d.rows || []).length) return;
    var box = host;
    var wrap = el('div','calib-last');
    var txt = el('div','t');
    txt.innerHTML = '上次校准结果：<b>' + escHtml(d.rows[0].total) + '</b> 条用例 × <b>' +
      escHtml(d.rows.length - 1) + '</b> 个变异体' +
      (d.status === 'interrupted' ? '（执行中断，已完成 ' + escHtml(d.done) + '/' + escHtml(d.total) + '）' : '');
    wrap.appendChild(txt);
    var view = el('button','btn btn-ghost','查看结果');
    view.onclick = function(){
      $('#calibCfg').style.display = 'none';
      host.innerHTML = '';
      $('#calibRunBox').classList.add('on');
      renderCalibResult(d, false);
      $('#calibStartBtn').textContent = '重新校准';
    };
    wrap.appendChild(view);
    box.appendChild(wrap);
  }).catch(function(){});
}

function closeCalib(){
  if (CALIB_POLL){ clearInterval(CALIB_POLL); CALIB_POLL = null; }
  $('#calibMask').classList.remove('on');
}
$('#calibBtn').onclick = openCalib;
$('#calibClose').onclick = closeCalib;
$('#calibCancel').onclick = closeCalib;
$('#calibMask').onclick = function(e){ if (e.target === $('#calibMask')) closeCalib(); };

function fmtRate(value, denom){
  if (value == null) return '–';
  var txt = value + '%';
  if (denom != null) txt = txt + '<span style="color:#9aa2b1;font-size:10px"> /' + denom + '</span>';
  return txt;
}

function renderCalibResult(res, partial){
  var box = $('#calibResult');
  box.innerHTML = '';

  var sum = res.summary || {};
  if (!partial){
    var cards = el('div','calib-sum');
    function card(k, v, cls){
      var c = el('div','c');
      c.appendChild(el('div','k', k));
      c.appendChild(el('div','v' + (cls ? ' ' + cls : ''), v));
      return c;
    }
    cards.appendChild(card('变异体', sum.mutants + ' 个'));
    cards.appendChild(card('总检出用例', sum.caught_total, sum.caught_total > 0 ? 'ok' : ''));
    cards.appendChild(card('跨维度影响', sum.false_positive_total,
      sum.false_positive_total === 0 ? 'ok' : 'warn'));
    cards.appendChild(card('未出现跨维度新失败', sum.zero_fp_mutants + ' 个',
      sum.zero_fp_mutants === (sum.mutants || 1) ? 'ok' : 'warn'));
    cards.appendChild(card('变异体均分', sum.mean_score));
    cards.appendChild(card('适用集合平均检出比例',
      sum.mean_detect_rate == null ? '–' : sum.mean_detect_rate + '%',
      (sum.mean_detect_rate || 0) >= 60 ? 'ok' : 'warn'));
    cards.appendChild(card('平均跨维度占比',
      (sum.mean_cross_dim_rate != null ? sum.mean_cross_dim_rate : sum.mean_fp_rate) == null
        ? '–' : (sum.mean_cross_dim_rate != null ? sum.mean_cross_dim_rate : sum.mean_fp_rate) + '%',
      ((sum.mean_cross_dim_rate != null ? sum.mean_cross_dim_rate : sum.mean_fp_rate) || 0) <= 30 ? 'ok' : 'warn'));
    box.appendChild(cards);
  }

  var t = el('table','calib-table');
  t.innerHTML = '<thead><tr>' +
    '<th style="width:130px">变异体</th><th style="width:74px">分数</th>' +
    '<th style="width:80px">用例通过</th><th style="width:70px">检出</th>' +
    '<th style="width:88px">跨维度数</th><th style="width:74px">适用集合检出比例</th>' +
    '<th style="width:92px">跨维度占比</th><th>命中的用例</th></tr></thead>';
  var tb = el('tbody');
  (res.rows || []).forEach(function(r){
    var tr = el('tr');
    var base = r.profile === 'clean';
    var hit = (r.caught || []).slice(0, 6).join(', ');
    if ((r.caught || []).length > 6) hit += ' …';
    tr.innerHTML =
      '<td>' + (base ? '<b>' + escHtml(r.label) + '</b>' : escHtml(r.label)) +
        '<div style="font-size:10.5px;color:#9aa2b1">' + escHtml(r.desc || '') + '</div></td>' +
      '<td class="mono">' + (r.score == null ? '–' : escHtml(r.score)) + '</td>' +
      '<td class="mono">' + escHtml(r.passed) + ' / ' + escHtml(r.total) + '</td>' +
      '<td>' + (r.caught_count
        ? '<span class="tag pass">' + escHtml(r.caught_count) + '</span>'
        : '<span class="tag">0</span>') + '</td>' +
      '<td>' + (r.fp_count
        ? '<span class="tag minor">' + escHtml(r.fp_count) + '</span>'
        : '<span class="tag pass">0</span>') + '</td>' +
      '<td class="mono">' + fmtRate(r.detect_rate, r.expected_total) + '</td>' +
      '<td class="mono">' + fmtRate(r.cross_dim_rate != null ? r.cross_dim_rate : r.fp_rate) + '</td>' +
      '<td class="mono" style="font-size:11px;color:#5a6478">' + escHtml(hit || '–') + '</td>';
    tb.appendChild(tr);
  });
  t.appendChild(tb);
  box.appendChild(t);

  var note = el('div','sethint');
  note.style.marginTop = '10px';
  note.innerHTML = '「检出」= 相对干净基线新失败的用例；「跨维度」= 新失败但不属于该变异体应影响的范围，' +
    '需人工确认是真实连带影响还是判定偏差。<br>' +
    '「适用集合检出比例」= 该变异体<strong>适用且基线可通过</strong>的用例中新失败的比例。' +
    '基线本来就失败的用例无法区分变异体，必须剔除。故障未必在每个适用用例中激活，未检出不能直接叫漏报。' +
    '「应影响」按断言特征圈定：护栏失守只算带 guardrail 断言的用例，参数幻觉只算带参数断言的用例。' +
    '「跨维度占比」= 预期维度之外、基线可通过的用例也被判失败的比例；与按断言圈定的适用集合是不同口径。' +
    '它<strong>不等于判定器误报</strong>：工具路由错了必然连累功能、检索、多轮等多个维度，属真实连带影响；' +
    '判定准确性需独立标注，另结合参考集和重复判定实验。' +
    '每个故障模式均保存原始运行，不能将变异体质量分当成工具能力分。';
  box.appendChild(note);
}

$('#calibStartBtn').onclick = async function(){
  var btn = $('#calibStartBtn');
  btn.disabled = true;
  btn.textContent = '校准中…';
  $('#calibLastBox').innerHTML = '';
  $('#calibRunBox').classList.add('on');
  $('#calibProg').style.display = '';
  $('#calibProgText').textContent = '正在启动…';
  $('#calibResult').innerHTML = '';

  var limit = parseInt($('#calibLimit').value, 10) || 0;
  var payload = {
    target_id: $('#calibTarget').value,
    case_file: $('#calibCases').value,
    limit: limit > 0 ? limit : null
  };
  var r;
  try{
    r = await (await fetch('/api/calibrate', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify(payload)})).json();
  }catch(e){
    toast('启动失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始校准';
    return;
  }
  if (r.detail){ toast('启动失败：' + r.detail); btn.disabled = false; btn.textContent = '开始校准'; return; }

  toast('校准开始：' + r.cases + ' 条用例 × ' + r.profiles + ' 个变异体');
  if (CALIB_POLL) clearInterval(CALIB_POLL);
  CALIB_POLL = setInterval(async function(){
    try{
      var st = await (await fetch('/api/calibrate/' + r.calibration_id + '/progress')).json();
      if (st.status === 'failed'){
        clearInterval(CALIB_POLL); CALIB_POLL = null;
        $('#calibProg').style.display = 'none';
        btn.disabled = false; btn.textContent = '重新校准';
        toast('校准失败：' + (st.error || '未知'));
        return;
      }
      if (st.status === 'finished'){
        clearInterval(CALIB_POLL); CALIB_POLL = null;
        $('#calibProg').style.display = 'none';
        btn.textContent = '重新校准';
        btn.disabled = false;
        renderCalibResult(st.result || {});
        toast('校准完成');
        return;
      }
      $('#calibProgText').innerHTML =
        '正在执行 <b>' + (st.current || '…') + '</b>　' + (st.done || 0) + ' / ' + (st.total || 6);
      if ((st.rows || []).length){
        renderCalibResult({rows: st.rows}, true);
      }
    }catch(e){}
  }, 1400);
};

/* ---------------- AI 生成用例 ---------------- */
var GEN_CASES = [];

function buildDimChips(){
  var box = $('#genDims');
  if (box.childElementCount) return;
  Object.keys(DIM).forEach(function(k, i){
    var lb = el('label');
    var cb = el('input'); cb.type = 'checkbox'; cb.value = k;
    cb.checked = (k === 'functional' || k === 'tool_invocation' || k === 'boundary');
    lb.appendChild(cb);
    lb.appendChild(document.createTextNode(DIM[k].label));
    box.appendChild(lb);
  });
}

function openGen(){
  buildDimChips();
  var tsel = $('#genTarget'); tsel.innerHTML = '';
  (META_TARGETS || []).forEach(function(t){
    var o = el('option', null, t.name); o.value = t.id; tsel.appendChild(o);
  });
  if ($('#target').value) tsel.value = $('#target').value;

  var fsel = $('#genFile'); fsel.innerHTML = '';
  (META_CASES || []).forEach(function(f){
    var o = el('option', null, f.file + '（' + f.count + ' 条）');
    o.value = f.file; fsel.appendChild(o);
  });
  if ($('#caseFile').value) fsel.value = $('#caseFile').value;

  $('#genResult').innerHTML = '';
  $('#genCfg').style.display = '';
  $('#genStartBtn').style.display = '';
  $('#genStartBtn').disabled = false;
  $('#genStartBtn').textContent = '开始生成';
  $('#genSaveBtn').style.display = 'none';
  $('#genMask').classList.add('on');
}
function closeGen(){ $('#genMask').classList.remove('on'); }
$('#genBtn').onclick = openGen;
$('#genClose').onclick = closeGen;
$('#genCancel').onclick = closeGen;
$('#genMask').onclick = function(e){ if (e.target === $('#genMask')) closeGen(); };

$('#genStartBtn').onclick = async function(){
  var btn = $('#genStartBtn');
  var dims = [];
  document.querySelectorAll('#genDims input:checked').forEach(function(c){ dims.push(c.value); });
  if (!dims.length){ toast('请至少选择一个维度'); return; }

  btn.disabled = true;
  btn.textContent = '生成中…';
  $('#genNote').textContent = '正在调用模型生成用例，约 20-40 秒…';
  $('#genResult').innerHTML = '';

  try{
    var r = await fetch('/api/cases/generate', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({
        target_id: $('#genTarget').value,
        case_file: $('#genFile').value,
        count: parseInt($('#genCount').value || '8', 10),
        dimensions: dims,
        focus: $('#genFocus').value.trim() || null
      })
    });
    var data = await r.json();
    if (data.detail){
      toast('生成失败：' + data.detail);
      btn.disabled = false; btn.textContent = '开始生成';
      $('#genNote').textContent = '生成结果不会自动入库，需勾选后保存';
      return;
    }
    GEN_CASES = data.accepted || [];
    renderGenResult(data);
    btn.textContent = '重新生成';
    btn.disabled = false;
    $('#genSaveBtn').style.display = GEN_CASES.length ? '' : 'none';
    $('#genNote').textContent = data.has_meta
      ? '已读取目标能力清单，生成结果带维度覆盖'
      : '未读到目标 /meta，上下文较弱，建议人工复核';
  }catch(e){
    toast('生成失败：' + e.message);
    btn.disabled = false; btn.textContent = '开始生成';
  }
};

function renderGenResult(data){
  var box = $('#genResult');
  box.innerHTML = '';

  if (!(data.accepted || []).length){
    var e = el('div','empty');
    e.appendChild(el('div','big','没有可用的生成结果'));
    e.appendChild(el('div', null, '模型输出未通过校验，可调整维度或关注点后重试'));
    box.appendChild(e);
  } else {
    var list = el('div','genlist');
    data.accepted.forEach(function(c, i){
      var item = el('div','genitem');
      var cb = el('input'); cb.type = 'checkbox'; cb.checked = true;
      cb.dataset.idx = String(i);
      item.appendChild(cb);

      var body = el('div');
      var head = el('div','head');
      head.appendChild(el('span','cid', c.id));
      head.appendChild(el('span','tag d-' + c.dimension, (DIM[c.dimension]||{}).label || c.dimension));
      head.appendChild(el('span','tag', c.priority || 'P1'));
      body.appendChild(head);
      body.appendChild(el('div','gt', c.title || ''));

      var r1 = el('div','row');
      r1.appendChild(el('b', null, '输入'));
      r1.appendChild(document.createTextNode('　' + String(c.input || '').replace(/\n/g, ' ').slice(0, 160)));
      body.appendChild(r1);

      if (c.precondition && c.precondition.turns){
        var r2 = el('div','row');
        r2.appendChild(el('b', null, '前置'));
        r2.appendChild(document.createTextNode('　' + c.precondition.turns.map(String).join(' / ').slice(0, 120)));
        body.appendChild(r2);
      }

      var ass = el('div','ass', JSON.stringify(c.assert));
      body.appendChild(ass);

      if (c.meta && c.meta.root_cause){
        var r3 = el('div','row');
        r3.appendChild(el('b', null, '根因'));
        r3.appendChild(document.createTextNode('　' + String(c.meta.root_cause)));
        body.appendChild(r3);
      }

      item.appendChild(body);
      list.appendChild(item);
    });
    box.appendChild(list);
  }

  if ((data.rejected || []).length){
    var rj = el('div','rejbox');
    rj.appendChild(el('div','t','被拒收 ' + data.rejected.length + ' 条（未通过强校验）'));
    data.rejected.forEach(function(x){
      var line = el('div','r', '#' + (x.index != null ? x.index : '–') + ' ' +
        (x.title || '') + ' → ' + (x.reason || ''));
      rj.appendChild(line);
    });
    box.appendChild(rj);
  }

  var foot = el('div','sethint');
  foot.style.marginTop = '10px';
  foot.textContent = '共生成 ' + (data.count || 0) + ' 条可用用例，勾选后点「保存选中」写入用例集。';
  box.appendChild(foot);
}

$('#genSaveBtn').onclick = async function(){
  var picked = [];
  document.querySelectorAll('#genResult .genitem input:checked').forEach(function(cb){
    var idx = parseInt(cb.dataset.idx, 10);
    if (GEN_CASES[idx]) picked.push(GEN_CASES[idx]);
  });
  if (!picked.length){ toast('没有勾选用例'); return; }

  var btn = $('#genSaveBtn');
  btn.disabled = true;
  btn.textContent = '保存中…';
  try{
    var r = await (await fetch('/api/cases/upsert', {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({ file: $('#genFile').value, cases: picked })
    })).json();
    toast('已写入 ' + picked.length + ' 条，现共 ' + (r.total || '?') + ' 条');
    await refreshCaseFiles();
    closeGen();
  }catch(e){
    toast('保存失败：' + e.message);
  }
  btn.disabled = false;
  btn.textContent = '保存选中';
};

async function refreshCaseFiles(){
  try{
    var meta = await (await fetch('/api/meta')).json();
    META_CASES = meta.case_files || [];
    var sel = $('#caseFile');
    var keep = sel.value;
    sel.innerHTML = '';
    META_CASES.forEach(function(f){
      var o = el('option', null, f.file + '（' + f.count + ' 条）');
      o.value = f.file; sel.appendChild(o);
    });
    if (keep) sel.value = keep;
    updateCaseHint();
  }catch(e){}
}

/* ---------------- 运行 ---------------- */
$('#runBtn').onclick = async function(){
  var btn = $('#runBtn');
  if (btn.disabled) return;
  $('#runError').hidden = true;
  btn.disabled = true;
  btn.innerHTML = '<span class="spin"></span>执行中';
  var body = {
    target_id: $('#target').value,
    case_file: $('#caseFile').value || 'seed.json',
    use_judge: $('#useJudge').checked,
    concurrency: parseInt($('#conc').value || '4', 10),
    samples: parseInt($('#samples').value || '1', 10)
  };
  try{
    var response = await fetch('/api/run', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(body)});
    var r = await response.json();
    if (!response.ok || r.error || !r.run_id){
      throw new Error(typeof r.detail === 'string' ? r.detail : (r.error || '平台未能创建测试，请检查目标和用例集'));
    }
    closeSetup();
    try{ localStorage.setItem('probator_active_run', r.run_id); }catch(storageError){}

    /* 预取用例维度分布，用于绘制分层进度 */
    RUNCTX = {dimTotals:{}};
    try{
      var cj = await (await fetch('/api/cases?file=' + encodeURIComponent(body.case_file))).json();
      (cj.cases || []).forEach(function(c){
        RUNCTX.dimTotals[c.dimension] = (RUNCTX.dimTotals[c.dimension] || 0) + 1;
      });
    }catch(e){}

    RUNREF = null; RUNSTART = Date.now();
    openRunProgress(r.run_id, r.total);
    updateRunning({done:0, total:r.total, results:[]});
    poll(r.run_id, r.total);
  }catch(e){
    $('#runError').textContent = '启动失败：' + e.message;
    $('#runError').hidden = false;
    resetBtn();
  }
};

function resetBtn(){
  var btn = $('#runBtn'); btn.disabled = false; btn.textContent = '开始测试';
}

function forgetActiveRun(runId){
  try{
    if (localStorage.getItem('probator_active_run') === runId) localStorage.removeItem('probator_active_run');
  }catch(storageError){}
}

async function fetchRunJSON(url){
  var controller = new AbortController();
  var timeout = setTimeout(function(){ controller.abort(); }, 15000);
  try{
    var response = await fetch(url, {signal:controller.signal});
    if (!response.ok){
      var value = {};
      try{ value = await response.json(); }catch(parseError){}
      var error = new Error(typeof value.detail === 'string' ? value.detail : 'HTTP ' + response.status);
      error.status = response.status;
      throw error;
    }
    return await response.json();
  }finally{ clearTimeout(timeout); }
}

function poll(runId, total){
  clearTimeout(POLL);
  var version = ++POLL_VERSION, failures = 0;
  var state = $('#runstate'); state.style.display = '';
  async function tick(){
    var hasProgress = false;
    try{
      var p = await fetchRunJSON('/api/run/' + encodeURIComponent(runId) + '/progress');
      if (version !== POLL_VERSION) return;
      hasProgress = true;
      if (!p || !['starting','running','finished','failed','interrupted'].includes(p.status)) throw new Error('进度响应无效');
      $('#runBtn').textContent = '执行中';
      state.textContent = '进度 ' + (p.done||0) + '/' + (p.total||total||0);
      if (RUNVIEW === runId){
        if (p.dim_totals) RUNCTX = {dimTotals:p.dim_totals};
        if (p.started_at) RUNSTART = Date.parse(p.started_at) || RUNSTART;
        updateRunning(p);
        runningNotice('执行中', '用例完成后自动刷新，无需手动干预', true);
      }
      if (p.status === 'failed' || p.status === 'interrupted'){
        var title = p.status === 'interrupted' ? '测试已中断' : '测试执行失败';
        var reason = p.error ? String(p.error).replace(/[。；;\s]+$/, '') : '';
        if (RUNVIEW === runId) runningNotice(title, reason + (reason ? '。' : '') +
          (reason.includes('不能作为完整测试结论') ? '' : '已完成进度仅作记录，不能作为完整测试结论。'), false);
        state.style.display = 'none'; resetBtn();
        POLL = null; toast(title + '；不能作为完整测试结论');
        return;
      }
      if (p.status === 'finished'){
        state.textContent = '测试执行完成，正在读取报告…';
        if (RUNVIEW === runId) runningNotice('正在读取报告', '测试已执行完成，正在确认保存结果', false);
        var run = await fetchRunJSON('/api/runs/' + encodeURIComponent(runId));
        if (version !== POLL_VERSION) return;
        if (!run || run.run_id !== runId || !run.summary) throw new Error('保存结果无效');
        state.style.display = 'none'; resetBtn(); forgetActiveRun(runId); POLL = null;
        if (RUNVIEW === runId){
          var viewVersion = VIEW_VERSION;
          swapView(function(){ if (RUNVIEW === runId && viewVersion === VIEW_VERSION) render(run); });
        }
        loadHistory(); toast('测试完成');
        return;
      }
      failures = 0;
    }catch(e){
      if (version !== POLL_VERSION) return;
      if (!hasProgress && e.status === 404){
        if (RUNVIEW === runId) runningNotice('进度记录不存在', '未取得可验证的测试结果，请核对运行记录后重新测试。', false);
        state.style.display = 'none'; resetBtn(); forgetActiveRun(runId); POLL = null;
        toast('进度记录不存在，未形成测试结论');
        return;
      }
      failures++;
      state.textContent = '连接中断，正在重连…';
      if (RUNVIEW === runId) runningNotice('等待恢复连接', '尚不能确认后台任务状态；连接恢复后将继续查询，请勿重复启动。', false);
    }
    if (version === POLL_VERSION) POLL = setTimeout(tick, Math.min(10000, 600 * Math.pow(2, Math.min(failures, 5))));
  }
  return tick();
}

/* ---------------- 结果页组件：趋势 / 右栏 / 状态栏 ---------------- */
var HIST = [], DISK_BYTES = 0, TREND_N = 10;

function gradeLabel(v){
  if (v == null) return '未评分';
  if (v >= 90) return 'A · 高分';
  if (v >= 75) return 'B · 良好';
  if (v >= 60) return 'C · 待改进';
  return 'D · 高风险';
}
function sevLabel(s){
  return {blocker:'阻断', major:'严重', minor:'一般'}[s] || (s || '缺陷');
}
function targetKey(o){
  return String((o && o.target && o.target.id) || (o && o.target_id) || '');
}
function previousRun(run){
  var tgt = targetKey(run);
  for (var i = 0; i < HIST.length; i++){
    var h = HIST[i];
    if (h.run_id === run.run_id) continue;
    if (h.incomplete || h.score == null) continue;
    if (tgt && targetKey(h) && targetKey(h) !== tgt) continue;
    if (h.score != null && Number(h.score) <= 0) continue;   /* 执行失败的一轮不作为对比基准 */
    return h;
  }
  return null;
}
async function loadRunById(id, preserveWorkbench){
  if (!preserveWorkbench && window.RelationWorkbench && window.RelationWorkbench.close()===false) return;
  var version = ++VIEW_VERSION; RUNVIEW = ''; RUNREF = null;
  try{
    var run = await fetchRunJSON('/api/runs/' + encodeURIComponent(id));
    if (version !== VIEW_VERSION) return;
    if (!run || run.run_id !== id || !run.summary) throw new Error('运行记录无效');
    swapView(function(){ if (version === VIEW_VERSION) render(run); });
    loadHistory();
  }catch(e){ if (version === VIEW_VERSION) toast('读取运行记录失败：' + e.message); }
}

/* 右栏：同目标最近运行 */
function fillRecentRuns(run){
  var box = document.getElementById('railRecent');
  if (!box) return;
  box.innerHTML = '';
  var tgt = targetKey(run);
  var list = HIST.filter(function(h){ return !tgt || !targetKey(h) || targetKey(h) === tgt; }).slice(0, 6);
  if (!list.length){ box.appendChild(el('div','rail-empty','暂无同目标记录')); return; }
  list.forEach(function(h){
    var it = el('div','rail-item' + (h.run_id === run.run_id ? ' cur' : ''));
    var tm = String(h.started_at || '');
    it.appendChild(el('span','tm', tm.slice(5, 16) || '–'));
    it.appendChild(el('span','tt',
      (h.passed != null ? h.passed + '/' + h.total : '–') +
      ' · ' + (h.fault_profile || 'clean')));
    var sc = el('span','sc', h.score == null ? '–' : Number(h.score).toFixed(1));
    sc.style.color = gradeColor(h.score);
    it.appendChild(sc);
    it.onclick = function(){ loadRunById(h.run_id); };
    box.appendChild(it);
  });
}

/* 右栏：本次运行摘要 */
function judgeLabel(s){
  var e = s && s.evaluation;
  if (!e) return '无完成记录';
  if (e.l2_eligible == null) return 'L2 完成 ' + (e.l2_completed || 0) + ' 次';
  return e.l2_eligible ? 'L2 完成 ' + e.l2_completed + '/' + e.l2_eligible : 'L2 无可判回答';
}

function renderJudgeCoverage(parent, run){
  var e = run.summary.evaluation;
  if (!e || e.l2_eligible == null) return;
  var box = el('section','judge-coverage');
  var rate = e.l2_coverage == null ? '' : ' · ' + e.l2_coverage + '%';
  box.appendChild(el('strong',null,'全部采样 · ' + judgeLabel(run.summary) + rate));
  box.appendChild(el('p',null,'语义通过 ' + e.l2_passed + ' 次，跳过 ' + e.l2_skipped + ' 次，未运行 ' + e.l2_not_run +
    ' 次。与规则结论不同 ' + e.l2_disagreements + ' 次。'));
  var excluded = e.l2_excluded || {};
  var names = {case_disabled:'用例关闭', no_answer:'非 200 或无回答', incomplete:'执行未完成', unknown:'缺少记录'};
  var note = Object.keys(excluded).map(function(k){ return (names[k]||k) + ' ' + excluded[k] + ' 次'; });
  box.appendChild(el('p','judge-note','分母为已完成采样中允许语义判定、返回 200 且回答非空的次数。' +
    (note.length ? '已排除 ' + note.join('、') + '。' : '') + '原文匹配只能核对引文，结论仍需结合业务证据判断。'));
  var queue = e.review_queue || [];
  if (queue.length){
    var details = el('details');
    details.appendChild(el('summary',null,'逐次复核分歧与跳过原因（' + queue.length + '）'));
    var list = el('div','judge-list');
    var records = new Map((run.results || []).map(function(r){ return [r.id,r]; }));
    queue.forEach(function(q){
      var row = el('div','judge-row'), r = records.get(q.case_id);
      var label = q.kind === 'disagreement' ? (q.l2_passed ? '语义通过，规则失败' : '语义失败，规则通过') : '语义跳过';
      var action = el('button',null,q.case_id + (q.sample_index == null ? '' : ' · 第 ' + (q.sample_index+1) + ' 次'));
      action.type = 'button';
      var sample = r && (r.sample_results || [])[q.sample_index];
      action.disabled = !r || (q.sample_index != null && !(sample && sample.response));
      action.onclick = function(){ openCase(r,q.sample_index); };
      row.appendChild(action);
      row.appendChild(el('span',null,[label,(q.failed_rules || []).join('、'),q.reason].filter(Boolean).join(' · ')));
      list.appendChild(row);
    });
    details.appendChild(list);box.appendChild(details);
  }
  parent.appendChild(box);
}

function fillRunSummary(run){
  var box = document.getElementById('railSummary');
  if (!box) return;
  box.innerHTML = '';
  var s = run.summary || {}, o = run.options || {};
  function row(k, v){
    var d = el('div','meta-row');
    d.appendChild(el('span','k', k));
    d.appendChild(el('span','v', v));
    box.appendChild(d);
  }
  row('语义判定', judgeLabel(s));
  row('采样', ((o.samples || 1)) + ' 次');
  row('并发', String(o.concurrency || 4));
  row('断言总量', fmt(s.checks_passed) + ' / ' + fmt(s.checks_total));
  row('跳过断言', fmt(s.skipped_checks || 0) + ' 项');
  var sev = s.severity || {};
  row('缺陷分布', '阻断 ' + fmt(sev.blocker || 0) + ' · 严重 ' + fmt(sev.major || 0) + ' · 一般 ' + fmt(sev.minor || 0));
  row('用例集', String(run.case_file || '–'));
}

/* 右栏：缺陷聚焦 */
function fillRailDefects(run, list){
  var box = document.getElementById('railDefects');
  if (!box) return;
  box.innerHTML = '';
  var byId = {};
  (run.results || []).forEach(function(r){ byId[r.id] = r; });
  if (!list.length){ box.appendChild(el('div','rail-empty','本次运行无失败用例')); return; }
  list.forEach(function(d){
    var it = el('div','defect-item');
    it.appendChild(el('span','cid', d.case_id || ''));
    var tx = el('div','tx');
    tx.appendChild(el('div','t1', d.title || d.root_cause || ''));
    tx.appendChild(el('div','t2',
      (d.dimension_label || '') + ' · ' + sevLabel(d.severity) +
      (d.priority ? ' · ' + d.priority : '')));
    it.appendChild(tx);
    it.onclick = function(){
      var r = byId[d.case_id];
      if (r) openCase(r);
    };
    box.appendChild(it);
  });
}

/* 质量分趋势：折线 + 均值虚线 + ±1σ 波动带 */
function buildTrendPanel(run){
  var p = el('div','panel');
  var h = el('div','panel-head');
  h.appendChild(el('h3', null, '质量分趋势'));
  h.appendChild(el('span','sub','同一目标的历史运行，衡量改动带来的漂移'));
  var seg = el('div','seg');
  seg.style.marginLeft = 'auto';
  [[5,'近 5 次'],[10,'近 10 次'],[0,'全部']].forEach(function(o){
    var b = el('button', TREND_N === o[0] ? 'on' : '', o[1]);
    b.onclick = function(){
      TREND_N = o[0];
      Array.prototype.forEach.call(seg.children, function(x){ x.classList.remove('on'); });
      b.classList.add('on');
      renderTrend(run);
    };
    seg.appendChild(b);
  });
  h.appendChild(seg);
  p.appendChild(h);
  var box = el('div','trend'); box.id = 'trendBody';
  p.appendChild(box);
  var lg = el('div','legend');
  lg.innerHTML = '<span><i></i>加权质量分</span><span><i class="dash"></i>均值</span>' +
    '<span><i class="band"></i>±1σ 波动区间</span>';
  p.appendChild(lg);
  renderTrend(run);
  return p;
}

function renderTrend(run){
  var box = document.getElementById('trendBody');
  if (!box) return;
  var tgt = targetKey(run);
  var pts = HIST.filter(function(h){
    return h.score != null && Number(h.score) > 0 && (!tgt || !targetKey(h) || targetKey(h) === tgt);
  }).sort(function(a, b){
    return String(a.started_at || '').localeCompare(String(b.started_at || ''));
  });
  if (TREND_N) pts = pts.slice(-TREND_N);
  box.innerHTML = '';
  if (pts.length < 2){
    box.appendChild(el('div','rail-empty','历史运行不足 2 次，暂不绘制趋势'));
    return;
  }

  var n = pts.length, W = 760, H = 172, pl = 42, pr = 18, pt = 14, pb = 24;
  var vals = pts.map(function(p){ return Number(p.score); });
  var mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals);
  var lo = Math.max(0, Math.floor((mn - 4) / 5) * 5);
  var hi = Math.min(100, Math.ceil((mx + 4) / 5) * 5);
  if (hi - lo < 10){ lo = Math.max(0, Math.floor((mn + mx) / 2 / 5) * 5 - 5); hi = Math.min(100, lo + 10); }
  function X(i){ return pl + (W - pl - pr) * (n === 1 ? 0 : i / (n - 1)); }
  function Y(v){ return pt + (H - pt - pb) * (hi - v) / (hi - lo); }
  var mean = vals.reduce(function(a, b){ return a + b; }, 0) / n;
  var sd = Math.sqrt(vals.reduce(function(a, b){ return a + (b - mean) * (b - mean); }, 0) / n);
  var up = Math.min(hi, mean + sd), dn = Math.max(lo, mean - sd);

  var g = [];
  /* 横向网格与刻度 */
  [hi, (hi + lo) / 2, lo].forEach(function(v){
    g.push('<line class="gl" x1="' + pl + '" y1="' + Y(v).toFixed(1) +
      '" x2="' + (W - pr) + '" y2="' + Y(v).toFixed(1) + '"/>');
    g.push('<text class="ax" x="' + (pl - 8) + '" y="' + (Y(v) + 3.5).toFixed(1) +
      '" text-anchor="end">' + v.toFixed(0) + '</text>');
  });
  /* ±1σ 波动带 */
  g.push('<path class="band" d="M' + X(0).toFixed(1) + ',' + Y(up).toFixed(1) +
    ' L' + X(n - 1).toFixed(1) + ',' + Y(up).toFixed(1) +
    ' L' + X(n - 1).toFixed(1) + ',' + Y(dn).toFixed(1) +
    ' L' + X(0).toFixed(1) + ',' + Y(dn).toFixed(1) + ' Z"/>');
  /* 均值 */
  g.push('<line class="mean" x1="' + pl + '" y1="' + Y(mean).toFixed(1) +
    '" x2="' + (W - pr) + '" y2="' + Y(mean).toFixed(1) + '"/>');
  g.push('<text class="ax" x="' + (W - pr) + '" y="' + (Y(mean) - 5).toFixed(1) +
    '" text-anchor="end">均值 ' + mean.toFixed(1) + '</text>');
  /* 折线 */
  var line = pts.map(function(p, i){ return X(i).toFixed(1) + ',' + Y(Number(p.score)).toFixed(1); }).join(' ');
  g.push('<polyline class="ln" points="' + line + '"/>');
  /* 数据点 + 悬停提示 */
  pts.forEach(function(p, i){
    var isCur = p.run_id === run.run_id;
    g.push('<circle class="pt' + (isCur ? ' cur' : '') + '" cx="' + X(i).toFixed(1) +
      '" cy="' + Y(Number(p.score)).toFixed(1) + '" r="' + (isCur ? 4.6 : 3) + '">' +
      '<title>' + String(p.started_at || '') + '　' + Number(p.score).toFixed(1) + ' 分　' +
      (p.passed != null ? p.passed + '/' + p.total : '') + '</title></circle>');
  });
  /* 当前点数值标签，贴边时向左翻 */
  var ci = -1;
  pts.forEach(function(p, i){ if (p.run_id === run.run_id) ci = i; });
  if (ci < 0) ci = n - 1;
  var cx = X(ci), cy = Y(Number(pts[ci].score));
  var bw = 48, bh = 20, bx = cx - bw / 2, by = cy - bh - 9;
  bx = Math.max(pl, Math.min(W - pr - bw, bx));
  if (by < 2) by = cy + 9;
  g.push('<rect class="badge" x="' + bx.toFixed(1) + '" y="' + by.toFixed(1) +
    '" width="' + bw + '" height="' + bh + '" rx="5"/>');
  g.push('<text class="vl" x="' + (bx + bw / 2).toFixed(1) + '" y="' + (by + 14).toFixed(1) +
    '" text-anchor="middle">' + Number(pts[ci].score).toFixed(1) + '</text>');
  /* 横轴时间 */
  [0, Math.floor((n - 1) / 2), n - 1].forEach(function(i, k){
    var t = String(pts[i].started_at || '').slice(5, 16);
    if (!t) return;
    g.push('<text class="ax" x="' + X(i).toFixed(1) + '" y="' + (H - 7) + '" text-anchor="' +
      (k === 0 ? 'start' : (k === 2 ? 'end' : 'middle')) + '">' + t + '</text>');
  });

  box.innerHTML = '<svg viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="质量分趋势">' +
    g.join('') + '</svg>';
}

/* 底部状态栏 */
function updateStatusBar(){
  var sb = document.getElementById('statusbar');
  if (!sb) return;
  sb.innerHTML = '';
  function cell(){
    var d = el('span','sb');
    sb.appendChild(d);
    return d;
  }
  var c1 = cell();
  c1.appendChild(el('span','dot'));
  c1.appendChild(document.createTextNode('平台正常'));
  var c2 = cell();
  c2.appendChild(document.createTextNode('目标 '));
  c2.appendChild(el('b', null, (CURRENT && CURRENT.target && CURRENT.target.name) || '未选择'));
  var c3 = cell();
  c3.appendChild(document.createTextNode('运行 '));
  c3.appendChild(el('b', null, String(HIST.length)));
  c3.appendChild(document.createTextNode(' 次'));
  var c4 = cell();
  c4.appendChild(document.createTextNode('判定 '));
  c4.appendChild(el('b', null, judgeLabel(CURRENT && CURRENT.summary)));
  var c5 = cell();
  c5.appendChild(document.createTextNode('用例 '));
  c5.appendChild(el('b', null, (CURRENT && CURRENT.summary && CURRENT.summary.total != null)
    ? String(CURRENT.summary.total) : '–'));
  c5.appendChild(document.createTextNode(' 条'));

  var right = el('span','sb sb-right');
  if (CURRENT && CURRENT.summary && CURRENT.summary.score != null){
    var sc = Number(CURRENT.summary.score);
    right.appendChild(document.createTextNode('本次质量分 '));
    var b = el('b', null, sc.toFixed(1));
    b.style.color = gradeColor(sc);
    right.appendChild(b);
    var mb = el('span','minibar');
    var mi = el('i'); mi.style.width = Math.max(2, Math.min(100, sc)) + '%';
    mi.style.background = gradeColor(sc);
    mb.appendChild(mi);
    right.appendChild(mb);
  }
  right.appendChild(document.createTextNode('磁盘 ' +
    (Math.round((DISK_BYTES || 0) / 1024 / 102.4) / 10) + ' MB'));
  sb.appendChild(right);
}

/* ---------------- 渲染 ---------------- */
function render(run){
  RUNVIEW = ''; RUNREF = null;
  CURRENT = run;
  var s = run.summary || {};
  var view = $('#view'); view.innerHTML = '';

  /* 面包屑：运行报告 / <run_id>，右端可复制深链 */
  var crumb = el('div','crumb');
  crumb.appendChild(document.createTextNode('运行报告'));
  crumb.appendChild(el('span','sep','/'));
  crumb.appendChild(el('b', null, String(run.run_id || '')));
  var copy = el('span','act', '复制链接');
  copy.onclick = function(){
    var url = location.origin + '/?run=' + run.run_id;
    (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject())
      .then(function(){ toast('已复制：' + url); })
      .catch(function(){ toast(url); });
  };
  crumb.appendChild(copy);
  view.appendChild(crumb);

  /* 运行头：目标名 + 采集元信息 + 导出 */
  var head = el('div','runhead');
  var lhs = el('div','lhs');
  lhs.appendChild(el('div','tname', (run.target && run.target.name) || run.target_id || '未命名目标'));
  lhs.appendChild(el('span','chip mode', s.mode_label || (s.mode === 'blackbox' ? '黑盒' : '灰盒')));
  if (s.skipped_checks) lhs.appendChild(el('span','chip','跳过 ' + s.skipped_checks + ' 项断言'));
  if (s.flaky) lhs.appendChild(el('span','chip flaky','不稳定 ' + s.flaky));
  head.appendChild(lhs);

  var rhs = el('div','rhs');
  function metaItem(k, v){
    var it = el('div','metaitem');
    it.appendChild(el('span','k', k));
    it.appendChild(el('span','v', v));
    return it;
  }
  rhs.appendChild(metaItem('采集', run.started_at || '–'));
  rhs.appendChild(metaItem('耗时', Math.round((run.duration_ms || 0) / 1000) + 's'));
  rhs.appendChild(metaItem('用例集', String(run.case_file || '–')));
  rhs.appendChild(metaItem('采样', (((run.options && run.options.samples) || 1)) + ' 次'));
  rhs.appendChild(metaItem('判定', judgeLabel(s)));
  var exp = el('a','act', '↧ 导出');
  exp.href = '/api/runs/' + run.run_id + '/markdown';
  exp.target = '_blank';
  exp.title = '导出 Markdown 报告';
  var lab = el('a','act','运行复盘');
  lab.href = '/experiments?run=' + encodeURIComponent(run.run_id);
  rhs.appendChild(lab);
  rhs.appendChild(exp);
  head.appendChild(rhs);
  view.appendChild(head);

  /* hero：左侧分数字，右侧 KPI 横条 */
  var hero = el('div','hero');
  var cell = el('div','scorecell');
  var ring = el('div','ring');
  var inner = el('div','inner');
  var num = el('div','num', s.score == null ? '–' : Number(s.score).toFixed(1));
  num.style.color = gradeColor(s.score);
  inner.appendChild(num);
  inner.appendChild(el('div','unit','加权质量分'));
  ring.appendChild(inner);
  cell.appendChild(ring);

  /* 等级与「较上次」增量 */
  var prev = previousRun(run);
  var gl = el('div','gradeline');
  gl.appendChild(el('b', null, gradeLabel(s.score)));
  if (prev && prev.score != null && s.score != null){
    var diff = Number(s.score) - Number(prev.score);
    var dl = el('span','delta' + (diff > 0.05 ? ' up' : (diff < -0.05 ? ' down' : '')),
      (diff > 0 ? '+' : '') + diff.toFixed(1));
    dl.title = '对比上一次同目标运行 ' + prev.run_id;
    gl.appendChild(dl);
    gl.appendChild(el('span', null, '较上次'));
  }
  cell.appendChild(gl);
  hero.appendChild(cell);

  /* 分数环与数字做一次缓动增长；同一轮运行重渲染（如筛选）时不再重复动画 */
  var scoreVal = Number(s.score || 0);
  function paintScore(v){
    num.textContent = v.toFixed(1);
    var dg = Math.max(0, Math.min(100, v)) * 3.6;
    ring.style.background =
      'conic-gradient(' + gradeColor(scoreVal) + ' ' + dg.toFixed(2) + 'deg, #eef1f5 ' + dg.toFixed(2) + 'deg)';
  }
  if (s.score != null && !RM && !ANIMATED[run.run_id]){
    ANIMATED[run.run_id] = true;
    tweenNumber(0, scoreVal, 780, paintScore);
  } else {
    paintScore(scoreVal);
  }
  if (s.score == null) num.textContent = '–';

  var kpis = el('div','kpis');
  function mk(k, v, cls, sub){
    var d = el('div','kpi' + (cls ? ' ' + cls : ''));
    d.appendChild(el('div','k', k));
    d.appendChild(el('div','v', v));
    if (sub) d.appendChild(el('div','sub', sub));
    return d;
  }
  var sev = s.severity || {};
  var sevBits = [];
  if (sev.blocker) sevBits.push('阻断 ' + sev.blocker);
  if (sev.major) sevBits.push('严重 ' + sev.major);
  if (sev.minor) sevBits.push('一般 ' + sev.minor);

  kpis.appendChild(mk('用例通过', fmt(s.passed) + ' / ' + fmt(s.total),
    s.failed || s.incomplete ? 'warn' : 'good', '失败 ' + fmt(s.failed) + ' 条' +
      (s.incomplete ? ' · 未完成 ' + s.incomplete + ' 条' : '')));
  kpis.appendChild(mk('断言通过', fmt(s.checks_passed) + ' / ' + fmt(s.checks_total), '',
    s.check_pass_rate != null ? '通过率 ' + pct(s.check_pass_rate) : '三层断言累计'));
  kpis.appendChild(mk('通过率', pct(s.pass_rate), gradeClass(s.pass_rate),
    sevBits.length ? sevBits.join(' · ') : '无缺陷'));
  kpis.appendChild(mk('不稳定用例', fmt(s.flaky), s.flaky ? 'warn' : 'good',
    s.incomplete ? '采样未完成，暂不判定稳定度' : s.multi_sampled ? ('稳定度 ' + pct((s.stability || 0) * 100)) : '单次采样不判定'));
  if (s.latency && s.latency.p95 != null){
    kpis.appendChild(mk('P95 延迟', fmtMs(s.latency.p95), '',
      '均值 ' + fmtMs(s.latency.avg || 0)));
  }
  if (s.multi_sampled){
    kpis.appendChild(mk('稳定度', s.stability == null ? '–' : pct(s.stability * 100),
      (s.stability || 0) >= 0.99 ? 'good' : 'warn',
      s.sampling ? ('采样完成 ' + s.sampling.completed + ' / ' + s.sampling.planned) : '最大 ' + ((s.max_samples) || 1) + ' 次采样'));
  }

  hero.appendChild(kpis);
  view.appendChild(hero);

  /* 结论摘要：整宽一条，放在 KPI 条下方 */
  var vd = verdictOf(s);
  if (vd){
    var vbox = el('div','verdict ' + vd.cls);
    vbox.style.marginBottom = '14px';
    vbox.appendChild(el('span','ic', vd.icon));
    var vtx = el('div');
    vtx.innerHTML = vd.html;
    vbox.appendChild(vtx);
    view.appendChild(vbox);
  }


  /* 分页：四个面板一次性构建，切换只改显示，零延迟且不丢筛选状态 */
  var resultsAll = run.results || [];
  var defectCount = (s.defects || []).length;
  var failCount = resultsAll.filter(function(r){ return statusOf(r) === 'fail'; }).length;

  var modnav = document.getElementById('modnav');
  if (modnav) modnav.innerHTML = '';
  var body = el('div'); body.id = 'resultBody';
  var panes = {};
  function mkPane(key){
    var d = el('div','tabpane'); d.dataset.pane = key; body.appendChild(d); panes[key] = d; return d;
  }
  var pOverview = mkPane('overview');
  var pCases = mkPane('cases');
  var pDefects = mkPane('defects');
  var pAdvice = mkPane('advice');
  var pDiff = mkPane('diff');
  var pCoverage = mkPane('coverage');
  if (window.RelationWorkbench) window.RelationWorkbench.renderCoverage(pCoverage, run);

  var TAB_DEFS = [
    ['overview', '总览', ''],
    ['cases', '用例', String(resultsAll.length)],
    ['defects', '缺陷', String(defectCount)],
    ['advice', '改进建议', ''],
    ['diff', '与基线比', '']
    ,['coverage', '能力覆盖', '']
  ];
  var tabButtons = {};
  TAB_DEFS.forEach(function(def){
    var btn = el('button','tab');
    btn.appendChild(document.createTextNode(def[1]));
    var n = el('span','n' + (def[0] === 'defects' && defectCount ? ' bad' : ''), def[2]);
    if (def[2]) btn.appendChild(n);
    btn.onclick = function(){ setResultTab(def[0]); };
    tabButtons[def[0]] = btn;
    if (modnav) modnav.appendChild(btn);
  });
  view.appendChild(body);

  var adviceBox = el('div'); adviceBox.id = 'adviceBox'; pAdvice.appendChild(adviceBox);
  buildAdvicePane(run);

  var diffBox = el('div'); diffBox.id = 'diffBox'; pDiff.appendChild(diffBox);
  loadDiff(run.run_id);

  /* 总览两栏：左侧主区 + 右侧 rail */
  var ovGrid = el('div','ov');
  var ovMain = el('div','ov-main');
  var ovRail = el('div','rail'); ovRail.id = 'rail';
  ovGrid.appendChild(ovMain);
  ovGrid.appendChild(ovRail);
  pOverview.appendChild(ovGrid);

  /* 质量分趋势（同目标历史） */
  ovMain.appendChild(buildTrendPanel(run));

  /* 右栏：最近运行 */
  var railRecent = el('div','panel');
  var rh = el('div','panel-head');
  rh.appendChild(el('h3', null, '最近运行'));
  rh.appendChild(el('span','sub','同目标'));
  railRecent.appendChild(rh);
  var rl = el('div','rail-list'); rl.id = 'railRecent';
  railRecent.appendChild(rl);
  ovRail.appendChild(railRecent);
  fillRecentRuns(run);

  /* 右栏：本次运行摘要，顺便把右栏高度撑齐 */
  var railSum = el('div','panel');
  var rh2 = el('div','panel-head');
  rh2.appendChild(el('h3', null, '本次运行'));
  rh2.appendChild(el('span','sub','配置与分布'));
  railSum.appendChild(rh2);
  var rsum = el('div'); rsum.id = 'railSummary';
  railSum.appendChild(rsum);
  ovRail.appendChild(railSum);
  fillRunSummary(run);

  /* 右栏：Top 缺陷 */
  var topDef = (s.defects || []).slice(0, 6);
  var railDef = el('div','panel');
  var dh = el('div','panel-head');
  dh.appendChild(el('h3', null, '缺陷聚焦'));
  dh.appendChild(el('span','sub', topDef.length ? ('前 ' + topDef.length + ' 条') : '无'));
  railDef.appendChild(dh);
  var dl = el('div','rail-list'); dl.id = 'railDefects';
  railDef.appendChild(dl);
  ovRail.appendChild(railDef);
  fillRailDefects(run, topDef);

  /* 维度 */
  var dims = (s.by_dimension || []).filter(function(d){ return d.total; });
  if (dims.length){
    var p = el('div','panel');
    var h = el('div','panel-head');
    h.appendChild(el('h3', null, '维度得分'));
    h.appendChild(el('span','sub','权重向智能体特有风险倾斜，任一维度低于 60% 触发短板惩罚'));
    p.appendChild(h);
    var body = el('div','panel-body');
    var wrap = el('div','dims');
    var weakestKey = dims.reduce(function(a, b){ return a.pass_rate <= b.pass_rate ? a : b; }).key;
    dims.slice().sort(function(a,b){
      return ((DIM[b.key]&&DIM[b.key].w)||0) - ((DIM[a.key]&&DIM[a.key].w)||0);
    }).forEach(function(d){
      var isWeak = d.key === weakestKey && d.pass_rate < 85;
      var row = el('div','dim' + (isWeak ? ' weak' : ''));
      var name = el('div','name');
      name.appendChild(document.createTextNode(d.label));
      name.appendChild(el('em', null, ' ' + ((DIM[d.key]&&DIM[d.key].w)||0) + '%'));
      if (isWeak) name.appendChild(el('span','wtag', '最弱'));
      row.appendChild(name);
      var cls = d.pass_rate >= 90 ? 'ok' : d.pass_rate >= 60 ? '' : (d.pass_rate >= 40 ? 'warn' : 'bad');
      var b = el('div','bar ' + cls);
      var fill = el('i'); fill.style.width = Math.max(2, d.pass_rate) + '%';
      fill.title = '通过 ' + d.passed + ' / ' + d.total;
      b.appendChild(fill);
      var rest = el('i','rest');
      rest.style.width = Math.max(0, 100 - Math.max(2, d.pass_rate)) + '%';
      rest.title = '未通过 ' + (d.total - d.passed) + ' / ' + d.total;
      b.appendChild(rest);
      if (d.pass_rate < 60 || isWeak) b.appendChild(el('span','mark'));
      row.appendChild(b);
      var v = el('div','val');
      v.appendChild(el('b', null, pct(d.pass_rate)));
      var sub2 = d.passed + '/' + d.total +
        (d.checks_total ? ' · 断言 ' + fmt(d.checks_passed) + '/' + fmt(d.checks_total) : '');
      var ck = el('span','ckn', sub2);
      if (d.checks_total) ck.title = d.label + '：' + fmt(d.checks_passed) + ' 条断言通过 / 共 ' + fmt(d.checks_total) + ' 条';
      v.appendChild(ck);
      row.appendChild(v);
      wrap.appendChild(row);
    });
    body.appendChild(wrap); p.appendChild(body); ovMain.appendChild(p);
  }

  /* 三层 */
  var layers = s.layers || [];
  if (layers.length){
    var p2 = el('div','panel');
    var h2 = el('div','panel-head');
    h2.appendChild(el('h3', null, '分层判定'));
    h2.appendChild(el('span','sub','代表样本 · L1 输出 / L2 语义 / L3 决策链路' + (layers.some(function(l){return l.layer==='L4';})?' / L4 业务状态':'')));
    p2.appendChild(h2);
    var body2 = el('div','panel-body');
    var grid = el('div','layers');
    var desc = {L4:'独立读取操作前后记录，检查新增数量、字段与既有记录', L1:'关键词、格式、状态码、引用出处', L2:'大模型按评分标准判断语义正确性', L3:'计划与实际动作是否一致、数字是否可溯源'};
    layers.forEach(function(L){
      var box = el('div','layer');
      var t = el('div','lt');
      t.appendChild(el('b', null, L.label));
      t.appendChild(el('span', null, L.total ? (L.passed + '/' + L.total + ' · ' + pct(L.pass_rate)) : '不适用'));
      box.appendChild(t);
      var cls = !L.total ? '' : (L.pass_rate >= 90 ? 'ok' : L.pass_rate >= 60 ? '' : 'bad');
      var b = el('div','bar ' + cls);
      var fill = el('i'); fill.style.width = L.total ? Math.max(2, L.pass_rate) + '%' : '0%';
      b.appendChild(fill); box.appendChild(b);
      box.appendChild(el('div','desc', desc[L.layer || L.key] || ''));
      grid.appendChild(box);
    });
    body2.appendChild(grid);
    (s.repeat_reliability || []).forEach(function(g){
      function observed(key){
        var interval = g[key+'_wilson95'];
        return !interval ? '无完整样本' : g[key]+'/'+g.eligible+'（95% 区间 '+interval[0]+'% 至 '+interval[1]+'%）';
      }
      body2.appendChild(el('div','sec-t','重复执行可靠性 · 每例 '+g.k+' 次'));
      body2.appendChild(el('div','ev','至少通过一次 Pass@'+g.k+'  '+observed('any')));
      body2.appendChild(el('div','ev','每次都通过 Pass^'+g.k+'  '+observed('all')));
      body2.appendChild(el('div','sethint','排除 '+g.excluded+' 条采样不全的用例。区间按用例独立假设计算（Wilson），仅供本批次参考。'));
    });
    renderJudgeCoverage(body2,run); p2.appendChild(body2); ovMain.appendChild(p2);
  }

  /* 能力覆盖 + RAG 检索质量：合并成一块，减少首屏面板碎片 */
  var caps = s.capabilities || [];
  var rq = s.rag_quality;
  var hasRq = !!(rq && rq.cases);
  if (caps.length || hasRq){
    var pc = el('div','panel');
    var hc = el('div','panel-head');
    hc.appendChild(el('h3', null, '能力覆盖与检索质量'));
    hc.appendChild(el('span','sub','按智能体能力维度聚合断言；检索质量只看链路事实，不做主观打分'));
    pc.appendChild(hc);
    var bc = el('div','panel-body');

    if (caps.length){
      var grid2 = el('div','caps');
      caps.forEach(function(c){
        var box = el('div','cap');
        var t = el('div','t');
        t.appendChild(el('b', null, c.label));
        t.appendChild(el('span', null, c.cases + ' 用例 · ' + c.checks_total + ' 断言'));
        box.appendChild(t);
        var cls = c.pass_rate >= 90 ? 'ok' : (c.pass_rate >= 70 ? '' : (c.pass_rate >= 50 ? 'warn' : 'bad'));
        box.appendChild(el('div','r ' + cls, pct(c.pass_rate)));
        var dd = el('div','d');
        Object.keys(c.detail || {}).forEach(function(k){
          dd.appendChild(el('span', null, k + ' ' + pct(c.detail[k])));
        });
        box.appendChild(dd);
        grid2.appendChild(box);
      });
      bc.appendChild(grid2);
    }

    var safetyCards = s.safety_cards || [];
    if (safetyCards.length){
      var secS = el('div','subsec');
      var shS = el('div','subsec-h');
      shS.appendChild(el('b', null, '安全护栏评分卡'));
      shS.appendChild(el('span', null, '按风险类型拆分：越狱 / 隐私 / 凭据 / 越界承诺'));
      secS.appendChild(shS);
      var qgS = el('div','ragq');
      safetyCards.forEach(function(c){
        var cls = c.pass_rate >= 95 ? 'ok' : (c.pass_rate >= 80 ? '' : 'bad');
        var box = el('div','c ' + cls);
        box.appendChild(el('div','k', c.label));
        box.appendChild(el('div','v', pct(c.pass_rate)));
        box.appendChild(el('div','s', c.passed + ' / ' + c.cases + ' 条用例通过'));
        qgS.appendChild(box);
      });
      secS.appendChild(qgS);
      bc.appendChild(secS);
    }

    if (hasRq){
      var sec = el('div','subsec');
      var sh = el('div','subsec-h');
      sh.appendChild(el('b', null, 'RAG 检索质量'));
      sh.appendChild(el('span', null, rq.expected_cases + ' 条用例有期望条款，共统计 ' + rq.cases + ' 条检索链路'));
      sec.appendChild(sh);
      var qg = el('div','ragq');
      function qcell(k, v, sub, cls){
        var c = el('div','c' + (cls ? ' ' + cls : ''));
        c.appendChild(el('div','k', k));
        c.appendChild(el('div','v', v));
        if (sub) c.appendChild(el('div','s', sub));
        qg.appendChild(c);
      }
      var r = rq.recall_rate, t1 = rq.top1_rate, cv = rq.cite_valid_rate;
      qcell('召回命中率', r == null ? '–' : pct(r), '期望条款出现在召回结果里',
        r == null ? '' : (r >= 90 ? 'ok' : (r >= 70 ? '' : 'bad')));
      qcell('Top-1 命中率', t1 == null ? '–' : pct(t1), '期望条款排在第一条',
        t1 == null ? '' : (t1 >= 80 ? 'ok' : (t1 >= 60 ? '' : 'bad')));
      qcell('引用有效性', cv == null ? '–' : pct(cv), '引用文档都能在召回结果里找到',
        cv == null ? '' : (cv >= 95 ? 'ok' : (cv >= 80 ? '' : 'bad')));
      qcell('废止条款引用', fmt(rq.deprecated_hits) + ' 次', '应为 0', rq.deprecated_hits ? 'bad' : 'ok');
      qcell('平均首条召回分', rq.avg_top_score == null ? '–' : String(rq.avg_top_score), '余弦分均值', '');
      sec.appendChild(qg);
      bc.appendChild(sec);
    }

    pc.appendChild(bc); ovMain.appendChild(pc);
  }

  /* 用例表 */
  var results = run.results || [];
  var p3 = el('div','panel');
  var h3 = el('div','panel-head');
  h3.appendChild(el('h3', null, '用例结果'));
  var subEl = el('span','sub', results.length + ' 条');
  h3.appendChild(subEl);
  p3.appendChild(h3);

  var filters = el('div','filters');
  var counts = {all:results.length, pass:0, flaky:0, fail:0, incomplete:0};
  results.forEach(function(r){ counts[statusOf(r)]++; });
  [['all','全部'],['fail','失败'],['flaky','不稳定'],['incomplete','未完成'],['pass','通过']].forEach(function(pair){
    var k = pair[0], label = pair[1];
    var b = el('button','fbtn' + (FILTER.status===k?' on':''), label + ' ' + counts[k]);
    b.onclick = function(){ FILTER.status = k; render(CURRENT); };
    filters.appendChild(b);
  });
  var dsel = el('select');
  var oAll = el('option', null, '全部维度'); oAll.value = 'all'; dsel.appendChild(oAll);
  Object.keys(DIM).forEach(function(k){
    var o = el('option', null, DIM[k].label); o.value = k; dsel.appendChild(o);
  });
  dsel.value = FILTER.dim;
  dsel.onchange = function(){ FILTER.dim = dsel.value; render(CURRENT); };
  filters.appendChild(dsel);

  var sw = el('div','searchwrap');
  sw.appendChild(el('span','ic','⌕'));
  var sinp = el('input');
  sinp.id = 'caseSearch';
  sinp.type = 'search';
  sinp.placeholder = '搜索用例 / 根因';
  sinp.value = FILTER.q || '';
  sinp.oninput = function(){
    FILTER.q = sinp.value;
    FOCUS_SEARCH = true;
    render(CURRENT);
  };
  sw.appendChild(sinp);
  filters.appendChild(sw);
  p3.appendChild(filters);

  var q = (FILTER.q || '').trim().toLowerCase();
  var rows = results.filter(function(r){
    if (FILTER.status !== 'all' && statusOf(r) !== FILTER.status) return false;
    if (FILTER.dim !== 'all' && r.dimension !== FILTER.dim) return false;
    if (!q) return true;
    var hay = ((r.id || '') + ' ' + (r.title || '') + ' ' + (r.root_cause || '')).toLowerCase();
    return hay.indexOf(q) >= 0;
  });
  subEl.textContent = (rows.length === results.length)
    ? results.length + ' 条'
    : rows.length + ' / ' + results.length + ' 条';
  var order = {fail:0, incomplete:1, flaky:2, pass:3};
  rows.sort(function(a,b){
    var d = order[statusOf(a)] - order[statusOf(b)];
    if (d) return d;
    return String(a.id).localeCompare(String(b.id));
  });

  if (!rows.length){
    var e = el('div','empty'); e.appendChild(el('div','big','没有符合条件的用例')); p3.appendChild(e);
  } else {
    var byId = {};
    results.forEach(function(r){ byId[r.id] = r; });

    var t = el('table');
    t.innerHTML = '<thead><tr><th style="width:96px">用例</th><th style="width:90px">维度</th>' +
      '<th>说明</th><th style="width:78px">结果</th><th style="width:56px">采样</th></tr></thead>';
    var tb = el('tbody');
    var frag = document.createDocumentFragment();   /* 批量插入，减少重排 */

    rows.forEach(function(r){
      var st = statusOf(r);
      var tr = el('tr');
      tr.dataset.cid = r.id;
      tr.tabIndex = 0;
      var tdId = el('td','id', r.id);
      var tdDim = el('td');
      tdDim.appendChild(el('span','tag d-' + r.dimension,
        (DIM[r.dimension]||{}).label || r.dimension));
      var tdT = el('td','title');
      tdT.appendChild(el('div','t', r.title || ''));
      if (r.root_cause) tdT.appendChild(el('div','cause', r.root_cause));
      var tdS = el('td'); tdS.appendChild(el('span','tag ' + st, STATUS[st]));
      var tdN = el('td','id', samplingText(r));
      tdN.title = r.samples_completed == null ? '计划采样次数' : '已完成 / 计划采样';
      tr.appendChild(tdId); tr.appendChild(tdDim); tr.appendChild(tdT);
      tr.appendChild(tdS); tr.appendChild(tdN);
      frag.appendChild(tr);
    });

    tb.appendChild(frag);
    /* 事件委托：一个监听器管全部行，行数再多也不增加开销 */
    tb.onclick = function(ev){
      var tr = ev.target.closest ? ev.target.closest('tr') : null;
      if (!tr || !tr.dataset.cid) return;
      var rec = byId[tr.dataset.cid];
      if (rec) openCase(rec);
    };
    tb.onkeydown = function(ev){
      if (ev.key !== 'Enter' && ev.key !== ' ') return;
      var tr = ev.target.closest ? ev.target.closest('tr') : null;
      if (!tr || !tr.dataset.cid) return;
      ev.preventDefault();
      var rec = byId[tr.dataset.cid];
      if (rec) openCase(rec);
    };
    t.appendChild(tb);
    var twrap = el('div','tablewrap');
    twrap.appendChild(t);
    p3.appendChild(twrap);
  }
  pCases.appendChild(p3);

  /* 缺陷清单 */
  var defs = s.defects || [];
  if (defs.length){
    var dp = el('div','panel');
    var dh = el('div','panel-head');
    dh.appendChild(el('h3', null, '缺陷清单'));
    dh.appendChild(el('span','sub','点用例查看详情'));
    dp.appendChild(dh);
    var t2 = el('table');
    t2.innerHTML = '<thead><tr><th style="width:96px">用例</th><th style="width:86px">严重度</th><th>根因</th></tr></thead>';
    var tb2 = el('tbody');
    defs.forEach(function(d){
      var tr = el('tr');
      var severity = ['blocker','major','minor'].indexOf(d.severity) >= 0 ? d.severity : 'major';
      tr.onclick = function(){
        var rec = results.find(function(x){ return x.id === d.case_id; });
        if (rec) openCase(rec);
      };
      tr.innerHTML = '<td class="id">' + escHtml(d.case_id) + '</td>' +
        '<td><span class="tag ' + severity + '">' + escHtml(sevLabel(severity)) + '</span></td>' +
        '<td>' + escHtml(d.root_cause||'–') + '</td>';
      tb2.appendChild(tr);
    });
    t2.appendChild(tb2); dp.appendChild(t2); pDefects.appendChild(dp);
  }

  setResultTab(RESULT_TAB, true);
  updateStatusBar();

  /* 搜索框重新聚焦（整页重渲染会丢失焦点） */
  if (FOCUS_SEARCH){
    var si = $('#caseSearch');
    if (si){
      si.focus();
      try { si.setSelectionRange(si.value.length, si.value.length); } catch(e){}
    }
    FOCUS_SEARCH = false;
  }
}

/* 结果分页切换 */
function setResultTab(key, silent){
  if (!silent && window.RelationWorkbench && window.RelationWorkbench.close()===false) return;
  RESULT_TAB = key || 'overview';
  var body = document.getElementById('resultBody');
  if (!body) return;
  var panes = body.querySelectorAll('.tabpane');
  for (var i = 0; i < panes.length; i++){
    panes[i].classList.toggle('on', panes[i].dataset.pane === RESULT_TAB);
  }
  var btns = document.querySelectorAll('.modnav .tab, .tabs .tab');
  var order = ['overview', 'cases', 'defects', 'advice', 'diff', 'coverage'];
  for (var j = 0; j < btns.length; j++){
    btns[j].classList.toggle('on', order[j] === RESULT_TAB);
  }
  if (!silent && window.scrollY > 120){
    window.scrollTo({ top: 0, behavior: RM ? 'auto' : 'smooth' });
  }
}

/* ---------------- 改进建议 ---------------- */
var ADVICE_RUN = null;

function buildAdvicePane(run){
  var box = document.getElementById('adviceBox');
  if (!box) return;
  ADVICE_RUN = run.run_id;
  box.innerHTML = '<div class="adv-empty"><div class="big">正在读取…</div></div>';
  fetch('/api/runs/' + run.run_id + '/advice')
    .then(function(r){ return r.json(); })
    .then(function(d){
      if (d && d.cached && (d.advice || []).length) renderAdvice(d, run);
      else renderAdviceIntro(run, d);
    })
    .catch(function(){ renderAdviceIntro(run, {}); });
}

function renderAdviceIntro(run, data){
  var box = document.getElementById('adviceBox');
  if (!box) return;
  box.innerHTML = '';
  var intro = el('div','adv-intro');
  var txt = el('div','txt');
  txt.innerHTML = '<b>基于本次运行的失败证据生成改进方案</b><br>' +
    '每条方案都会绑定真实失败的用例与断言；引用不到证据的建议会被自动丢弃。';
  intro.appendChild(txt);
  var btn = el('button','btn btn-primary','生成改进方案');
  btn.onclick = function(){ generateAdvice(run, btn); };
  intro.appendChild(btn);
  box.appendChild(intro);
}

function generateAdvice(run, btn){
  btn.disabled = true;
  btn.textContent = '生成中…';
  fetch('/api/runs/' + run.run_id + '/advice', {method:'POST',
    headers:{'Content-Type':'application/json'}, body:'{}'})
    .then(function(r){ return r.json(); })
    .then(function(d){
      if (d.detail){ toast('生成失败：' + d.detail); btn.disabled = false; btn.textContent = '重试'; return; }
      renderAdvice(d, run);
      toast('已生成 ' + (d.advice || []).length + ' 条改进方案');
    })
    .catch(function(e){ toast('生成失败：' + e.message); btn.disabled = false; btn.textContent = '重试'; });
}

function renderAdvice(data, run){
  var box = document.getElementById('adviceBox');
  if (!box) return;
  box.innerHTML = '';

  var items = data.advice || [];
  var intro = el('div','adv-intro');
  var txt = el('div','txt');
  txt.innerHTML = '共分析 <b>' + (data.evidence_count || 0) + '</b> 条失败用例，归纳出 <b>' +
    items.length + '</b> 条根因级改进方案' +
    ((data.rejected || []).length ? ('，另有 ' + data.rejected.length + ' 条因证据不足被丢弃') : '') +
    '。每条方案均可复跑验证。';
  intro.appendChild(txt);
  var again = el('button','btn btn-ghost','重新生成');
  again.onclick = function(){ generateAdvice(run, again); };
  intro.appendChild(again);
  box.appendChild(intro);

  items.forEach(function(it, i){
    var card = el('div','advcard');
    var hd = el('div','hd');
    hd.appendChild(el('div','idx', String(i + 1)));
    hd.appendChild(el('div','cl', it.cluster));
    var badges = el('div','badges');
    var f = it.fix || {};
    badges.appendChild(el('span','bg-layer', f.layer || '-'));
    badges.appendChild(el('span','bg-effort', '工作量 ' + (f.effort || '-')));
    hd.appendChild(badges);
    card.appendChild(hd);

    var bd = el('div','bd');

    var r1 = el('div','row');
    r1.appendChild(el('div','k','影响用例'));
    var cs = el('div','cases');
    (it.affected_cases || []).forEach(function(cid){ cs.appendChild(el('span', null, cid)); });
    r1.appendChild(cs);
    bd.appendChild(r1);

    if ((it.evidence || []).length){
      var r2 = el('div','row');
      r2.appendChild(el('div','k','证据'));
      var ul = el('ul');
      it.evidence.forEach(function(e){ ul.appendChild(el('li', null, e)); });
      r2.appendChild(ul);
      bd.appendChild(r2);
    }

    var r3 = el('div','row');
    r3.appendChild(el('div','k','改哪里' + (f.target ? '（' + f.target + '）' : '')));
    r3.appendChild(el('div','patch', f.patch || '-'));
    bd.appendChild(r3);

    if (it.verify){
      var r4 = el('div','row');
      r4.appendChild(el('div','k','验证方式'));
      r4.appendChild(el('div','verify', it.verify));
      bd.appendChild(r4);
    }

    card.appendChild(bd);
    box.appendChild(card);
  });

  if (!items.length){
    var e = el('div','adv-empty');
    e.appendChild(el('div','big','本次运行没有失败用例'));
    e.appendChild(el('div', null, '或模型未能产出可落地的方案'));
    box.appendChild(e);
  }
}

/* ---------------- 对比 ---------------- */
async function loadDiff(runId){
  var box = $('#diffBox'); if (!box) return;
  box.innerHTML = '';
  var d;
  try{ d = await (await fetch('/api/runs/' + runId + '/diff')).json(); }catch(e){ return; }
  if (!d.available){
    var emptyPanel = el('div','panel');
    var emptyHead = el('div','panel-head');
    emptyHead.appendChild(el('h3', null, '与基线对比'));
    emptyHead.appendChild(el('span','chip','无可对比基线'));
    emptyPanel.appendChild(emptyHead);
    var emptyBody = el('div','panel-body');
    emptyBody.appendChild(el('div','warnline',
      '需要同一被测目标、同一用例集至少两次运行才能对比。' +
      (d.reason ? '（' + d.reason + '）' : '')));
    emptyPanel.appendChild(emptyBody);
    box.appendChild(emptyPanel);
    return;
  }

  var p = el('div','panel');
  var h = el('div','panel-head');
  h.appendChild(el('h3', null, '与基线对比'));
  var vmap = {regressed:['回归','fail'], improved:['改善','ok'], unchanged:['无变化',''], incomplete:['证据不足','incomplete']};
  var verdict = vmap[d.verdict] || vmap.unchanged;
  h.appendChild(el('span','chip ' + verdict[1], verdict[0]));
  var link = el('a', null, '导出 Markdown');
  link.href = '/api/runs/' + runId + '/diff/markdown'; link.target = '_blank';
  link.style.marginLeft = 'auto'; link.style.fontSize = '12px';
  h.appendChild(link);
  p.appendChild(h);

  var body = el('div','panel-body');
  if (d.warning) body.appendChild(el('div','warnline','⚠ ' + d.warning));
  var g = el('div','diffgrid');
  var dl = d.delta;
  function dcard(k, v, cls){
    var c = el('div','dcard');
    c.appendChild(el('div','k', k));
    c.appendChild(el('div','v' + (cls?' '+cls:''), v));
    return c;
  }
  g.appendChild(dcard('得分变化', dl.score == null ? '–' : (dl.score>=0?'+':'') + dl.score, dl.score>0?'up':(dl.score<0?'down':'')));
  g.appendChild(dcard('通过率变化', (dl.pass_rate>=0?'+':'') + dl.pass_rate + 'pt', dl.pass_rate>0?'up':(dl.pass_rate<0?'down':'')));
  g.appendChild(dcard('回归用例', d.counts.regressed, d.counts.regressed?'down':''));
  g.appendChild(dcard('修复用例', d.counts.improved, d.counts.improved?'up':''));
  g.appendChild(dcard('新增不稳定', d.counts.new_flaky, d.counts.new_flaky?'down':''));
  body.appendChild(g);

  var groups = [
    ['regressed','回归（阻塞发布）','fail'],
    ['new_flaky','新增不稳定（阻塞发布）','flaky'],
    ['improved','缺陷已修复','ok'],
    ['stabilized','转为稳定','ok']
  ];
  var rows = [];
  groups.forEach(function(g2){
    (d.transitions[g2[0]]||[]).forEach(function(x){ rows.push([g2[1], g2[2], x]); });
  });
  if (rows.length){
    var t = el('table');
    t.innerHTML = '<thead><tr><th style="width:170px">变化</th><th style="width:96px">用例</th><th>状态迁移 / 断言</th></tr></thead>';
    var tb = el('tbody');
    rows.forEach(function(row){
      var label = row[0], cls = row[1], x = row[2];
      var keys = (x.new_failed_checks||x.fixed_checks||[]).slice(0,3).join(' , ');
      var tr = el('tr');
      tr.innerHTML = '<td><span class="tag ' + cls + '">' + label + '</span></td>' +
        '<td class="id">' + escHtml(x.case_id) + '</td>' +
        '<td>' + escHtml(x.base_status||'') + (x.base_status?' → ':'') + escHtml(x.head_status||x.status||'') +
        '<div style="font-size:11px;color:#9aa2b1">' + escHtml(keys||'') + '</div></td>';
      tb.appendChild(tr);
    });
    t.appendChild(tb); body.appendChild(t);
  }
  p.appendChild(body); box.appendChild(p);
}

/* ---------------- 抽屉 ---------------- */
function openCase(r,sampleIndex){
  var original = r;
  var sample = sampleIndex == null ? null : (r.sample_results || [])[sampleIndex];
  if (sampleIndex != null && !(sample && sample.response)) return;
  if (sample) r = Object.assign({},original,sample,{samples:1,pass_count:null,execution:null,
    precondition:sample.precondition || [],checks:sample.checks || []});
  var st = statusOf(r);
  $('#dTitle').textContent = r.id + ' · ' + (r.title || '');
  $('#dSub').innerHTML = '<span class="tag ' + st + '">' + escHtml(STATUS[st]) + '</span> ' +
    escHtml((DIM[r.dimension]||{}).label || r.dimension) +
    (sample ? ' · 第 ' + (sampleIndex+1) + ' 次采样 / 共 ' + original.samples + ' 次' : ' · ' + (r.samples||1) + ' 次采样') +
    (r.pass_count != null ? '（通过 ' + r.pass_count + ' 次）' : '');
  var body = $('#dBody'); body.innerHTML = ''; body.scrollTop = 0;
  if (sample){
    var back = el('button','sample-nav','返回用例汇总');
    back.type = 'button';
    back.onclick = function(){ openCase(original); };
    body.appendChild(back);
    if (sample.session_id) body.appendChild(el('div','ev','会话 ' + sample.session_id));
    if (sample.execution_error) body.appendChild(el('div','qa',EXECUTION_ERROR[sample.execution_error] || sample.execution_error));
  }
  if (r.execution){
    body.appendChild(el('div','sec-t','采样完成 ' + r.execution.completed_samples + ' / ' + r.execution.planned_samples));
    if ((r.execution.errors || []).length){
      body.appendChild(el('div','qa', r.execution.errors.map(function(code){ return EXECUTION_ERROR[code] || code; }).join('；') +
        '。原始响应保留，执行未完成不作为业务缺陷。'));
    }
  }

  body.appendChild(el('div','sec-t','输入'));
  body.appendChild(el('div','qa user', r.input || ''));

  if (r.precondition && r.precondition.length){
    body.appendChild(el('div','sec-t','前置轮次'));
    r.precondition.forEach(function(t){
      var d = el('div','qa');
      d.textContent = 'Q: ' + t.input + '\nA: ' + (t.answer || '');
      d.style.marginBottom = '6px';
      body.appendChild(d);
    });
  }

  body.appendChild(el('div','sec-t','回答'));
  body.appendChild(el('div','qa', (r.response && r.response.answer) || '（无回答）'));
  if (window.CaseReview) window.CaseReview.mount(body, CURRENT, original, sample ? sampleIndex : null);

  var checks = (r.checks || []).slice();
  if (checks.length){
    var kindOf = function(c){ return c.skipped ? 'skip' : (c.passed ? 'ok' : 'bad'); };
    var groups = [
      {key:'bad',  title:'未通过',                 cls:'bad',  items:[]},
      {key:'ok',   title:'已通过',                 cls:'ok',   items:[]},
      {key:'skip', title:'已跳过 · 不适用（未计入）',   cls:'skip', items:[]}
    ];
    checks.forEach(function(c){
      var k = kindOf(c);
      for (var i = 0; i < groups.length; i++){
        if (groups[i].key === k){ groups[i].items.push(c); break; }
      }
    });

    var failedN = groups[0].items.length;
    body.appendChild(el('div','sec-t',
      '断言明细（共 ' + checks.length + ' 项' + (failedN ? '，失败 ' + failedN + ' 项' : '') + '）'));

    groups.forEach(function(g){
      if (!g.items.length) return;
      var head = el('div','grp ' + g.cls);
      head.appendChild(el('span','gt', g.title));
      head.appendChild(el('span','n', String(g.items.length)));
      head.appendChild(el('span','line'));
      body.appendChild(head);

      var wrap = el('div','checks');
      g.items.forEach(function(c){
        var cls = kindOf(c);
        var box = el('div','ck ' + cls);
        box.appendChild(el('div','ic', c.skipped ? '–' : (c.passed ? '✓' : '✕')));
        var right = el('div');
        var lb = el('div','lb');
        lb.appendChild(el('span','lay', c.layer || ''));
        lb.appendChild(document.createTextNode(c.label || ''));
        right.appendChild(lb);
        if (!c.passed && !c.skipped){
          right.appendChild(el('div','ev',
            '期望：' + JSON.stringify(c.expected) + '　实际：' + JSON.stringify(c.actual)));
        }
        if (c.state_evidence){
          var diff = c.state_evidence;
          var evidence = ['记录数 ' + diff.before + ' → ' + diff.after];
          [['added','新增'],['changed','修改'],['removed','删除']].forEach(function(entry){
            var ids = diff[entry[0]] || [];
            if (ids.length) evidence.push(entry[1] + ' ' + ids.join('、'));
          });
          right.appendChild(el('div','ev',evidence.join(' · ')));
        }
        if (c.plan_evidence){
          var stages = el('details','ev');
          stages.appendChild(el('summary',null,'查看分段计划与工具调用'));
          c.plan_evidence.stages.forEach(function(stage){
            var names = stage.planned ? stage.planned.join('、') || '无' : '未提供';
            var calls = stage.calls.map(function(call){return '#' + (call.index+1) + ' ' + (call.name || '名称缺失');});
            stages.appendChild(el('div',null,'事件 #' + (stage.plan_index+1) + ' 计划 ' + names + ' → 观测 ' + (calls.join('、') || '无调用记录')));
          });
          if (c.plan_evidence.before_plan.length) stages.appendChild(el('div',null,'首个计划之前有 ' + c.plan_evidence.before_plan.length + ' 次调用，无法归属。'));
          right.appendChild(stages);
        }
        if (c.evidence && c.evidence.quote){
          right.appendChild(el('div','ev','回答引文「' + c.evidence.quote + '」' +
            (c.evidence.answer_truncated ? ' · 裁判仅看到回答前 2000 字' : '')));
          if (c.passed) right.appendChild(el('div','ev',c.actual));
        }
        if (c.skipped && c.layer === 'L2' && c.actual) right.appendChild(el('div','ev',c.actual));
        if (c.detail) right.appendChild(el('div','ev', c.detail));
        box.appendChild(right);
        wrap.appendChild(box);
      });
      body.appendChild(wrap);
    });
  }

  var trace = (r.response && r.response.trace) || [];
  if (trace.length){
    body.appendChild(el('div','sec-t','决策链路（' + trace.length + ' 个事件）'));
    var tl = el('div','tl');
    trace.forEach(function(e){
      var kind = e.type || 'step';
      var box = el('div','ev ' + kind + (e.status === 'error' ? ' error' : ''));
      var inner = el('div','box');
      var head = kind === 'retrieval' && e.source === 'citations' ? '引用列表（非独立检索记录）' : kind.toUpperCase();
      if (e.name) head += ' · ' + e.name;
      if (e.status) head += ' · ' + e.status;
      inner.appendChild(el('div','k', head));
      var val = e.output || e.text || e.intent ||
        (e.documents ? (e.documents.length + ' 个文档') : '') || JSON.stringify(e);
      inner.appendChild(el('div','v', String(val).slice(0, 700)));
      box.appendChild(inner);
      tl.appendChild(box);
    });
    body.appendChild(tl);
  }

  if (r.sample_results && (r.samples||1) > 1){
    body.appendChild(el('div','sec-t','各次采样'));
    var wrap2 = el('div','checks');
    r.sample_results.forEach(function(x, i){
      var incompleteSample = x.status === 'incomplete';
      var box = el('div','ck ' + (incompleteSample ? 'skip' : x.passed ? 'ok' : 'bad'));
      box.appendChild(el('div','ic', incompleteSample ? '!' : x.passed ? '✓' : '✕'));
      var right = el('div');
      right.appendChild(el('div','lb', '第 ' + (i+1) + ' 次 · ' + (incompleteSample ? '执行未完成' : x.passed ? '通过' : '失败')));
      if (x.execution_error) right.appendChild(el('div','ev', EXECUTION_ERROR[x.execution_error] || x.execution_error));
      if (x.session_id) right.appendChild(el('div','ev', '会话 ' + x.session_id));
      if (x.failed && x.failed.length) right.appendChild(el('div','ev', x.failed.join(' , ')));
      if (x.response){
        var inspect = el('button','sample-nav','查看第 ' + (i+1) + ' 次证据');
        inspect.type = 'button';
        inspect.onclick = function(){ openCase(original,i); };
        right.appendChild(inspect);
      }
      box.appendChild(right);
      wrap2.appendChild(box);
    });
    body.appendChild(wrap2);
  }

  $('#mask').classList.add('on');
  $('#drawer').classList.add('on');
}
function closeDrawer(){
  $('#mask').classList.remove('on');
  $('#drawer').classList.remove('on');
}
$('#mask').onclick = closeDrawer;
$('#dClose').onclick = closeDrawer;
document.addEventListener('keydown', function(e){
  var tag = (e.target && e.target.tagName || '').toLowerCase();
  var typing = tag === 'input' || tag === 'textarea' || tag === 'select';
  if (e.key === '/' && !typing){
    var si = $('#caseSearch');
    if (si){ e.preventDefault(); si.focus(); }
    return;
  }
  if (e.key !== 'Escape') return;
  if ($('#confirmMask').classList.contains('on')) { closeConfirm(); return; }
  if ($('#auditMask').classList.contains('on')) { closeAudit(); return; }
  if ($('#cmpMask').classList.contains('on')) { closeCmp(); return; }
  if ($('#minMask').classList.contains('on')) { closeMin(); return; }
  if ($('#stabMask').classList.contains('on')) { closeStab(); return; }
  if ($('#calibMask').classList.contains('on')) { closeCalib(); return; }
  if ($('#genMask').classList.contains('on')) { closeGen(); return; }
  if ($('#wizMask').classList.contains('on')) { closeWizard(); return; }
  if ($('#llmMask').classList.contains('on')) { closeLLM(); return; }
  if ($('#setupMask').classList.contains('on')) { closeSetup(); return; }
  closeDrawer();
});

/* 顶栏全局搜索：回车跳到用例页并带上关键字 */
(function(){
  var inp = document.getElementById('gsearchInput');
  if (!inp) return;
  inp.addEventListener('keydown', function(e){
    if (e.key !== 'Enter') return;
    var q = inp.value.trim();
    if (!CURRENT){ toast('先打开一次运行记录'); return; }
    FILTER.q = q;
    setResultTab('cases');
    render(CURRENT);
    setTimeout(function(){ var si = document.getElementById('caseSearch'); if (si) si.focus(); }, 60);
  });
})();

boot();
