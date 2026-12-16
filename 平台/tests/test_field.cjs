const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync('web/field.html','utf8');
const script = html.match(/<script>([\s\S]+?)<\/script>/)[1];
assert.ok(html.includes('Calculator') && html.includes('JoshuaC215/agent-service-toolkit'));
assert.equal((html.match(/<details>/g)||[]).length,6);
assert.doesNotMatch(html, /<script src|<link rel="stylesheet"|api_key/i);
const paths = Array.from(html.matchAll(/<a hidden class="local-record" href="([^"]+)"/g), m => m[1]);
assert.equal(paths.length, 19);
const run = paths.find(p => p.startsWith('/experiments?run='));
const review = paths.find(p => p.startsWith('/validation?set='));
assert.ok(run && review);
async function checkPage(protocol, available, withData = false) {
  const elements = {}, requests = [];
  const getElementById = id => elements[id] ??= {};
  const links = paths.map(path => ({hidden:true, getAttribute: name => name === 'href' ? path : null}));
  const document = {getElementById,body:{classList:{toggle(){}}},querySelectorAll: () => links};
  const fetch = async (url,opts) => {
    requests.push([url,opts.method]);
    if (!available) throw Error('offline');
    if (url === '/api/experiments/catalog?index_only=true') {
      return {ok:true, json:async () => withData
        ? {run_ids:[run.split('=')[1]], captures:[review.split('=')[1]]}
        : {run_ids:[], captures:[]}};
    }
    const id = url.split('=')[1];
    const data = url==='/health' ? {service:'probator',status:'ok'} : id ? {id,reachable:id!=='external-real-estate'} : {has_key:true,ok:false};
    return {ok:true,json:async()=>data};
  };
  vm.runInNewContext(script,{document,location:{protocol},fetch,AbortController,setTimeout,clearTimeout});
  await new Promise(resolve=>setImmediate(resolve));
  assert.ok(requests.every(x=>x[1]!=='POST'));
  links.forEach((link, i) => assert.equal(link.hidden, !(withData && [run, review].includes(paths[i]))));
  if (protocol==='file:') return assert.equal(requests.length,0);
  if (!available) return assert.match(elements.status.textContent,/平台不可达/);
  assert.match(elements['external-real-estate'].textContent,/不可用/);
  assert.match(elements['astk-research'].textContent,/可达/);
  if (withData) {
    withData = false;
    await elements.refresh.onclick();
    assert.ok(links.every(link => link.hidden));
  }
  await elements.probe.onclick();
  assert.equal(requests.filter(x=>x[1]==='POST').length,1);
  assert.match(elements.config.textContent,/可继续回放/);
}
Promise.all([checkPage('file:',true),checkPage('http:',true),checkPage('http:',true,true),checkPage('http:',false)])
  .catch(err=>{console.error(err);process.exitCode=1});
