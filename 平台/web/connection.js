/* Connection checks are explicit, unscored, and never infer missing capabilities. */
var TargetConnection = (function(){
  'use strict';
  var $ = function(id){ return document.getElementById(id); };
  var healthVersion = 0, pending = null, lastReport = null;
  var messages = {
    ready: ['对话接口已响应', '本次只验证接入，不代表业务能力通过。未出现的事件仍属未观测。'],
    authentication: ['对话接口鉴权失败', '检查被测服务要求的 API Key 或访问权限。健康接口可达也不代表对话已授权。'],
    endpoint: ['对话接口路径不可用', '检查目标配置中的对话路径、请求方法和服务版本。'],
    rate_limited: ['对话接口触发限流', '稍后重试，批量测试时可降低并发数。'],
    quota: ['对话接口额度不足', '检查被测服务或模型账户的可用额度。'],
    connection_error: ['未能连接对话接口', '确认被测服务已启动、地址与端口正确；请求超时也会出现此状态。'],
    upstream: ['被测服务返回异常', '检查被测服务与模型依赖的运行日志，再重新检查接入。'],
    configuration: ['目标配置不可用', '检查适配器类型、接口地址与超时参数。'],
    no_answer: ['请求成功，但未提取到回答', '检查回答字段映射或流式事件配置；也可能是服务本次未生成回答。'],
    response_error: ['对话响应异常', '检查请求模板、响应格式和被测服务日志。']
  };
  function line(tag, text, parent){
    var node = document.createElement(tag);
    node.textContent = text; parent.appendChild(node);
    return node;
  }
  function pill(text, state){
    var box = $('health'), dot = document.createElement('span');
    box.className = 'pill' + (state ? ' ' + state : '');
    dot.className = 'dot';
    box.replaceChildren(dot, document.createTextNode(text));
  }
  function render(){
    var tid = $('target').value, box = $('targetCheckResult'), btn = $('targetCheckBtn');
    btn.disabled = !!pending || !tid;
    btn.textContent = pending && pending.target === tid ? '检查中…' : '检查接入';
    box.replaceChildren();
    box.hidden = true;
    if (pending && pending.target === tid){
      box.hidden = false; box.className = 'connection-result';
      line('p', '正在检查对话接口，不会运行用例或调用判定模型…', box);
      return;
    }
    if (!lastReport || lastReport.target_id !== tid) return;
    var r = lastReport, text = messages[r.code] || messages.response_error;
    box.hidden = false; box.className = 'connection-result ' + (r.ok ? 'ok' : 'bad');
    line('strong', text[0] + (r.status_code ? ' · HTTP ' + r.status_code : ''), box);
    line('p', text[1], box);
    var declared = r.declared || {}, observed = r.observed || {};
    var names = ['trace', 'tools', 'citations'].filter(function(k){ return declared[k]; })
      .map(function(k){ return {trace:'链路', tools:'工具', citations:'引用'}[k]; });
    if (r.ok){
      line('small', '配置声明：' + (names.join('、') || '仅回答'), box);
      line('small', '本次观测：收到回答 · 链路事件 ' + (observed.trace_events || 0)
        + ' · 工具事件 ' + (observed.tool_events || 0) + ' · 引用条目 ' + (observed.citations || 0), box);
    } else {
      line('small', '本次接入失败，尚不能据此评价 Agent 能力。', box);
    }
    var time = r.checked_at ? new Date(r.checked_at).toLocaleTimeString('zh-CN', {hour12:false}) : '';
    line('small', '检查时间' + (time ? ' · ' + time : ''), box);
  }
  async function checkHealth(){
    var version = ++healthVersion, tid = $('target').value, hint = $('targetHint');
    render();
    if (!tid){ pill('未选择目标'); hint.textContent = '请先接入被测目标'; return; }
    pill('检查健康接口…'); hint.className = 'sethint'; hint.textContent = '检查健康接口…';
    try{
      var response = await fetch('/api/targets/health?target_id=' + encodeURIComponent(tid));
      var r = await response.json();
      if (version !== healthVersion || $('target').value !== tid) return;
      if (!response.ok) throw new Error('health');
      if (r.reachable === null){
        pill('未做健康检查');
        hint.textContent = '未配置健康检查，可单独检查对话接口。';
      } else if (r.reachable){
        pill('健康接口可达' + (r.latency_ms != null ? ' · ' + Math.round(r.latency_ms) + 'ms' : ''), 'ok');
        hint.textContent = '健康接口可达，对话接入需单独检查。';
      } else {
        pill('健康检查未通过', 'bad');
        hint.className = 'sethint bad';
        hint.textContent = '健康检查未通过' + (r.status_code ? '（HTTP ' + r.status_code + '）' : '')
          + '。确认服务已启动，也可单独检查对话接口。';
      }
    }catch(e){
      if (version !== healthVersion || $('target').value !== tid) return;
      pill('健康状态未知');
      hint.className = 'sethint'; hint.textContent = '未取得健康状态，请检查平台连接后重试。';
    }
  }
  async function runCheck(){
    var tid = $('target').value;
    if (!tid || pending) return;
    if (lastReport && lastReport.target_id === tid) lastReport = null;
    pending = {target:tid}; render();
    try{
      var response = await fetch('/api/targets/' + encodeURIComponent(tid) + '/check', {method:'POST'});
      var r = await response.json();
      if (!response.ok || r.target_id !== tid) throw new Error('check');
      lastReport = r;
    }catch(e){
      // Platform failures must not be labelled as target connection failures.
      if ($('target').value === tid){
        var box = $('targetCheckResult');
        box.replaceChildren(); box.hidden = false; box.className = 'connection-result bad';
        line('strong', '未取得接入检查结果', box);
        line('p', '请检查平台连接后重试，本次没有形成 Agent 测试结论。', box);
      }
      pending = null;
      $('targetCheckBtn').disabled = !$('target').value;
      $('targetCheckBtn').textContent = '检查接入';
      return;
    }
    pending = null; render();
  }
  $('targetCheckBtn').onclick = runCheck;
  return {checkHealth:checkHealth};
})();
