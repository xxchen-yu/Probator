const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const html = fs.readFileSync(path.join(__dirname, '../web/index.html'), 'utf8');
let scripts = 0;
for (const match of html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)) {
  new vm.Script(match[1]);
  scripts++;
}
assert(scripts > 0);
new vm.Script(fs.readFileSync(path.join(__dirname, '../web/relations.js'), 'utf8'));
const source = html.slice(html.indexOf('function verdictOf(s){'), html.indexOf('function dimensionNotes(s){'));
const context = vm.createContext({escHtml: value => String(value).replaceAll('<', '&lt;')});
vm.runInContext(source, context);
assert.equal(context.verdictOf({score:99, total:100, passed:99, severity:{blocker:1}}).cls, 'bad');
assert.equal(context.verdictOf({score:100, total:1, passed:1}).cls, 'warn');
assert.equal(context.verdictOf({release:{status:'incomplete', label:'证据不足', reasons:['缺少L2']}}).cls, 'warn');
assert.equal(context.verdictOf({release:{status:'candidate', label:'本轮用例通过', reasons:['当前范围']}}).cls, 'ok');
assert(!html.includes('A · 可发布'));
console.log('Inline JavaScript syntax and 5 release UI checks passed.');
