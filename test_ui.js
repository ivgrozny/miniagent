const fs = require('fs'), vm = require('vm');
function mkEl(tag){
  const el = {
    tagName: tag, children: [], textContent: '', innerHTML: '', value: '', checked: false,
    style: {}, title: '', className: '', onclick: null, files: [],
    classList: {add(){}, remove(){}, toggle(){}, contains(){return false;}},
    appendChild(c){ this.children.push(c); return c; },
    remove(){}, addEventListener(){}, select(){}, focus(){},
    querySelector(){ return mkEl('div'); }, querySelectorAll(){ return []; },
  };
  return el;
}
const ids = {};
global.document = {
  createElement: mkEl,
  getElementById: id => ids[id] || (ids[id] = mkEl('div')),
  querySelectorAll: () => [], body: mkEl('body'),
};
global.window = {scrollTo(){}, open(){ return {document:{open(){},write(){},close(){}}}; },
  addEventListener(){}};
global.localStorage = {getItem:()=>null, setItem(){}};
global.navigator = {clipboard:{writeText:()=>Promise.resolve()}};
const resp = o => Promise.resolve({ok:true, status:200, json:()=>Promise.resolve(o)});
global.fetch = (url, opts) => {
  if(String(url).includes('/api/session')) return resp({messages:[]});
  if(String(url).includes('/api/config')) return resp({model:'m', auto_actions:true});
  if(String(url).includes('/api/usage')) return resp({used:10, window:8192});
  return resp({ok:true});
};
global.EventSource = function(u){ this.url=u; this.close=()=>{}; global.__es=this; };
global.alert = ()=>{};
global.confirm = ()=>true;

const path = require('path');
const root = __dirname;
const html = fs.readFileSync(path.join(root, 'ui.html'), 'utf8');
const m = html.match(/<script>([\s\S]*)<\/script>/);
if(!m){ console.error('не нашёл <script> в ui.html'); process.exit(1); }
const code = m[1];
vm.runInThisContext(code);

setTimeout(() => {
  const feed = ids['feed'];
  // 1) ответ с кодом
  renderEntry({k:'bot', t:'Вот скрипт:\n```python\nprint(2+2)\n```'});
  let el = feed.children[feed.children.length-1];
  let acts = el.children.find(c => c.className === 'acts');
  const labels = acts ? acts.children.map(b => b.textContent) : [];
  console.log('с кодом -> кнопки:', labels.join(' '));

  // 2) обычный текст
  renderEntry({k:'bot', t:'Просто текст без кода'});
  el = feed.children[feed.children.length-1];
  acts = el.children.find(c => c.className === 'acts');
  console.log('текст -> кнопки:', acts.children.map(b => b.textContent).join(' '));

  // 3) html
  renderEntry({k:'bot', t:'```html\n<!DOCTYPE html><html></html>\n```'});
  el = feed.children[feed.children.length-1];
  acts = el.children.find(c => c.className === 'acts');
  console.log('html -> кнопки:', acts.children.map(b => b.textContent).join(' '));

  // 4) имя файла в диалоге сохранения
  openSave(parseBlocks('md текст'), 'md текст');
  console.log('имя по умолчанию:', ids['sb_name'].value);

  console.log('parseBlocks langs:', parseBlocks('```bash\nls\n```\n```py\nx=1\n```').map(b=>b.lang).join(','));
  // 5) продолжение склеивается в тот же ответ
  vm.runInThisContext("history.length=0; history.push({k:'bot', t:'начало'}); start({cont:true});");
  const es = global.__es;
  es.onmessage({data: JSON.stringify({type:'answer_start', label:'продолжение'})});
  es.onmessage({data: JSON.stringify({type:'delta', text:' и конец'})});
  es.onmessage({data: JSON.stringify({type:'answer_end'})});
  vm.runInThisContext("console.log('склейка:', JSON.stringify(history));");
  process.exit(0);
}, 200);
