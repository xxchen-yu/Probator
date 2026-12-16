const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const html = fs.readFileSync(path.join(__dirname, '../web/index.html'), 'utf8');
const webDir = path.join(__dirname, '../web');
const app = fs.readFileSync(path.join(webDir, 'workbench.js'), 'utf8');
let scripts = 0;
for (const match of html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)) {
  new vm.Script(match[1]);
  scripts++;
}
assert(scripts > 0);
const files = fs.readdirSync(webDir).filter(name => name.endsWith('.js'));
for (const name of files) new vm.Script(fs.readFileSync(path.join(webDir, name), 'utf8'), {filename:name});
// All pages must reference existing local resources; preserve dependency order.
for (const name of fs.readdirSync(webDir).filter(name => name.endsWith('.html'))) {
  const page = fs.readFileSync(path.join(webDir, name), 'utf8');
  for (const [, asset] of page.matchAll(/(?:src|href)=["'][/]static[/]([^"'?]+)/g)) {
    assert(fs.existsSync(path.join(webDir, asset)), `${name}: missing ${asset}`);
  }
}
const order = [...html.matchAll(/<script[^>]*src=["']([^"']+)/g)].map(match => match[1].split('?')[0]);
assert.deepEqual(order, ['/static/icons.js', '/static/connection.js', '/static/workbench.js', '/static/relations.js', '/static/reviews.js']);
const source = app.slice(app.indexOf('function verdictOf(s){'), app.indexOf('function dimensionNotes(s){'));
const context = vm.createContext({escHtml: value => String(value).replaceAll('<', '&lt;')});
vm.runInContext(source, context);
assert.equal(context.verdictOf({score:99, total:100, passed:99, severity:{blocker:1}}).cls, 'bad');
assert.equal(context.verdictOf({score:100, total:1, passed:1}).cls, 'warn');
assert.equal(context.verdictOf({release:{status:'incomplete', label:'证据不足', reasons:['缺少L2']}}).cls, 'warn');
assert.equal(context.verdictOf({release:{status:'candidate', label:'本轮用例通过', reasons:['当前范围']}}).cls, 'ok');
assert(!(html + app).includes('A · 可发布'));
assert(!app.includes("r1.innerHTML = '<b>输入</b>"));
assert(!app.includes("r2.innerHTML = '<b>前置</b>"));
assert(!app.includes("r3.innerHTML = '<b>根因</b>"));
assert.match(app, /escHtml\(d\.root_cause/);
assert.match(app, /function resumePendingRun\(runId\)/);
assert.match(app, /probator_active_run/);
assert.match(app, /p\.status === 'interrupted'/);
console.log(`${files.length} JavaScript files parsed; page assets, script order and security UI checks passed.`);
