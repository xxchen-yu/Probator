(function () {
  'use strict';
  const paths = {
    plus:'<path d="M12 5v14M5 12h14"/>',
    close:'<path d="m6 6 12 12M18 6 6 18"/>',
    check:'<path d="m5 12 4 4L19 6"/>',
    alert:'<path d="m12 3 10 18H2L12 3Z"/><path d="M12 9v4M12 17h.01"/>',
    help:'<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 0 1 5 0c0 2-2.5 2-2.5 4M12 17h.01"/>',
    'eye-off':'<path d="m3 3 18 18M10.6 10.6a2 2 0 0 0 2.8 2.8M6.6 6.6A18 18 0 0 0 2 12s4 7 10 7a11 11 0 0 0 5.4-1.6M10 5.2c.7-.1 1.3-.2 2-.2 6 0 10 7 10 7a20 20 0 0 1-2.5 3.2"/>',
    download:'<path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5"/>',
    save:'<path d="M4 3h13l4 4v14H3V3h1ZM7 3v6h10V3M7 21v-8h10v8"/>',
    copy:'<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M16 4V3H3v13h1"/>',
    refresh:'<path d="M20 7v5h-5M4 17v-5h5M6 7a7 7 0 0 1 12-2l2 2M4 17l2 2a7 7 0 0 0 12-2"/>',
    edit:'<path d="m15 4 5 5M4 20l5-1L21 7l-5-5L4 14v6Z"/>',
    play:'<path d="m8 4 13 8-13 8V4Z"/>',
    stop:'<rect x="5" y="5" width="14" height="14" rx="2"/>',
    'arrow-left':'<path d="M20 12H4m7-7-7 7 7 7"/>',
    search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
    settings:'<path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="2.5" fill="white"/><circle cx="15" cy="17" r="2.5" fill="white"/>',
    trash:'<path d="M4 7h16M10 11v6M14 11v6M6 7l1 14h10l1-14M9 7V4h6v3"/>',
    sparkles:'<path d="m13 3-2 6-6 2 6 2 2 6 2-6 6-2-6-2-2-6ZM4 3v4M2 5h4"/>',
    cube:'<path d="M12 3 4 7.5v9L12 21l8-4.5v-9L12 3Zm-8 4.5 8 4.5 8-4.5M12 12v9"/>',
    minimize:'<path d="M4 4h5v5H4zM15 15h5v5h-5zM9 7h6a2 2 0 0 1 2 2v6M14 12l3 3 3-3"/>',
    pulse:'<path d="M2 12h5l3-8 4 16 3-8h5"/>',
    checklist:'<rect x="4" y="3" width="16" height="18" rx="2"/><path d="m8 8 1 1 2-2M14 8h3m-9 6 1 1 2-2M14 14h3"/>',
    compare:'<path d="M4 8h12m-4-4 4 4-4 4M20 16H8m4-4-4 4 4 4"/>',
    document:'<path d="M14 3H5v18h14V8l-5-5Zm0 0v5h5M8 12h8M8 16h6"/>',
    relation:'<circle cx="5" cy="6" r="2"/><circle cx="19" cy="6" r="2"/><circle cx="12" cy="19" r="2"/><path d="M7 6h10M6 8l5 9M18 8l-5 9"/>'
  };
  function render(name) {return paths[name]?'<svg class="ui-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">'+paths[name]+'</svg>':'';}
  window.ProbatorIcons={render};
  const staticIcons={llmBtn:['settings','AI 模型设置'],newRunBtn:['plus'],genBtn:['sparkles','根据工具与知识库生成待审核用例'],calibBtn:['cube','用已知故障验证缺陷检出能力'],minBtn:['minimize','缩减仍能复现问题的失败输入'],stabBtn:['pulse','重复判定同一响应，检查结论翻转'],auditBtn:['checklist','静态检查用例覆盖与质量'],cmpBtn:['compare','对比多个目标或版本的运行'],clearRunsBtn:['trash','清空历史运行'],relationWorkbenchBtn:['relation','打开关系测试工作台']};
  function mount(){
    Object.entries(staticIcons).forEach(([id,[name,title]])=>{const el=document.getElementById(id);if(!el)return;const holder=el.querySelector('.icon-wrap,.ic');if(holder)holder.outerHTML=render(name);else el.insertAdjacentHTML('afterbegin',render(name));if(title)el.title=title;});
    document.querySelectorAll('.xbtn').forEach(el=>{if(el.id==='llmBtn')return;const title=(el.closest('.setup-card,.drawer')?.querySelector('h3')?.textContent||'面板').trim();el.innerHTML=render('close');el.setAttribute('aria-label','关闭'+title);el.title='关闭'+title;});
    const search=document.querySelector('.gsearch .ic');if(search)search.innerHTML=render('search');
    const evidence=document.querySelector('a.tool-card[href="/evidence"]');if(evidence)evidence.insertAdjacentHTML('afterbegin',render('document'));
  }
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',mount,{once:true});else mount();
})();
