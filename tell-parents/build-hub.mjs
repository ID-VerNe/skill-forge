// 生成一个可直接发布的单文件入口：顶部切换实际存在的页面，页面内容以 srcdoc 内嵌。
// 优先读 render 产出的 manifest.json 决定标题、tab 顺序与内嵌列表；
// 没有 manifest 时回退扫描 pages/*.html + 固定中文标签表；缺页跳过，不抛 ENOENT、不生成死链。
// 用法：node build-hub.mjs [--pages pages] [--out pages/hub.html]

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(fileURLToPath(import.meta.url));

function arg(name, fallback) {
  const i = process.argv.indexOf('--' + name);
  return i >= 0 && process.argv[i + 1] && !process.argv[i + 1].startsWith('--') ? process.argv[i + 1] : fallback;
}
const pagesDir = path.resolve(ROOT, arg('pages', 'pages'));
const out = path.resolve(ROOT, arg('out', 'pages/hub.html'));

const LABELS = { overview: '总览', assembly: '装配', cutlist: '下料', diff: '变更' };
const FALLBACK_ORDER = ['overview', 'assembly', 'cutlist', 'diff'];

const esc = (s) =>
  String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');

function loadManifest() {
  const mp = path.join(pagesDir, 'manifest.json');
  if (!fs.existsSync(mp)) return null;
  try {
    return JSON.parse(fs.readFileSync(mp, 'utf8'));
  } catch {
    return null; // manifest 损坏时走扫描回退
  }
}

// 无 manifest 时的回退：扫描目录里的 html，按固定顺序排，标签用固定中文表。
function scanPages() {
  const files = fs.readdirSync(pagesDir).filter((f) => f.endsWith('.html') && f !== 'hub.html');
  const byStem = new Map(files.map((f) => [f.replace(/\.html$/, ''), f]));
  const list = [];
  for (const stem of FALLBACK_ORDER) {
    if (byStem.has(stem)) list.push({ file: byStem.get(stem), label: LABELS[stem] || stem });
  }
  for (const f of files) {
    const stem = f.replace(/\.html$/, '');
    if (!FALLBACK_ORDER.includes(stem)) list.push({ file: f, label: LABELS[stem] || stem });
  }
  return list;
}

// 目录不存在时给可读中文报错，而不是抛原始 ENOENT 栈（#110 评审 N2）。
if (!fs.existsSync(pagesDir) || !fs.statSync(pagesDir).isDirectory()) {
  throw new Error('pages 目录不存在或不是目录: ' + pagesDir);
}

const manifest = loadManifest();
let title = '';
let pageList;
if (manifest && Array.isArray(manifest.pages) && manifest.pages.length) {
  title = manifest.title || '';
  pageList = manifest.pages.map((p) => ({ file: p.file, label: p.label || p.file }));
} else {
  pageList = scanPages();
}

// 标题兜底：无 manifest 时从首页 HTML 抽 <title>，再不行用通用名。
if (!title) {
  const first = pageList.find((p) => p.file === 'overview.html') || pageList[0];
  if (first) {
    const html = fs.readFileSync(path.join(pagesDir, first.file), 'utf8');
    const m = html.match(/<title>([\s\S]*?)<\/title>/i);
    if (m) title = m[1].replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').trim();
  }
  title = title || '图解页';
}

// 内嵌页面：磁盘上不存在的条目直接跳过，不 readFileSync、不造死链。
const pages = {};
const tabs = [];
for (const entry of pageList) {
  const fp = path.join(pagesDir, entry.file);
  if (!fs.existsSync(fp)) continue;
  let html = fs.readFileSync(fp, 'utf8');
  // 内嵌时隐藏页内跨页导航，切换交给顶部
  html = html.replace('</head>', '<style>.meta a{display:none!important}.cta{display:none!important}</style></head>');
  const key = entry.file.replace(/\.html$/, '');
  pages[key] = Buffer.from(html, 'utf8').toString('base64');
  tabs.push(`<button class="tab${tabs.length === 0 ? ' on' : ''}" data-page="${key}">${esc(entry.label)}</button>`);
}

if (!tabs.length) throw new Error('pages 目录下没有可打包的 HTML 页面: ' + pagesDir);

const tabButtons = tabs.join('');
const hub = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(title)}</title>
<style>
:root{--paper:#f3efe6;--ink:#1a1d23;--ink2:#5b6472;--line:#e0d9cb;--accent:#1d4ed8;
--sans:"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",system-ui,sans-serif;--mono:"SFMono-Regular",Consolas,monospace}
*{box-sizing:border-box}html,body{margin:0;height:100%;background:var(--paper);color:var(--ink);font-family:var(--sans)}
.bar{height:58px;display:flex;align-items:center;gap:10px;padding:0 14px;border-bottom:1px solid var(--line);background:rgba(255,253,247,.92);position:sticky;top:0;z-index:10}
.brand{font-size:14px;font-family:var(--mono);letter-spacing:.1em;color:var(--ink2);white-space:nowrap}
.tabs{display:flex;gap:6px;overflow-x:auto;scrollbar-width:none;flex:1;min-width:0}
.tabs::-webkit-scrollbar{display:none}
.tab{appearance:none;border:1px solid var(--line);background:#fff;border-radius:999px;padding:8px 16px;font-size:15px;color:var(--ink2);cursor:pointer;white-space:nowrap;font-family:var(--sans)}
.tab.on{background:var(--ink);border-color:var(--ink);color:#fff}
.act{appearance:none;border:1px solid var(--line);background:#fff;border-radius:10px;padding:8px 12px;font-size:14px;color:var(--ink2);cursor:pointer;white-space:nowrap}
.frame{display:block;width:100%;height:calc(100vh - 58px);border:0;background:var(--paper)}
.loading{position:fixed;right:16px;bottom:14px;font-size:12px;font-family:var(--mono);color:var(--ink2);background:#fff;border:1px solid var(--line);border-radius:999px;padding:4px 10px}
#exit{position:fixed;right:14px;top:12px;z-index:99;display:none;appearance:none;border:0;border-radius:999px;padding:9px 15px;font-size:15px;font-family:var(--sans);color:#fff;background:rgba(26,29,35,.92);cursor:pointer;box-shadow:0 4px 14px rgba(0,0,0,.18)}
body.immersive .bar{display:none}
body.immersive .frame{height:100vh}
@media (max-width:600px){.brand{display:none}.bar{height:54px;padding:0 10px}.frame{height:calc(100vh - 54px)}}
@media print{.bar,.loading{display:none}.frame{height:auto}}
</style></head><body>
<div class="bar">
  <span class="brand">tell-parents</span>
  <div class="tabs">${tabButtons}</div>
  <button class="act" id="print">打印</button>
  <button class="act" id="full">全屏</button>
</div>
<button id="exit">退出全屏</button>
<iframe class="frame" id="view" title="图解页"></iframe>
<div class="loading" id="loading" style="display:none">加载中…</div>
<script>
var PAGES=${JSON.stringify(pages)};
var frame=document.getElementById('view');
var loading=document.getElementById('loading');
function decode(b64){
  var bin=atob(b64);
  var bytes=new Uint8Array(bin.length);
  for(var i=0;i<bin.length;i++)bytes[i]=bin.charCodeAt(i);
  return new TextDecoder('utf-8').decode(bytes);
}
function show(name){
  if(!PAGES[name])return;
  loading.style.display='';
  frame.srcdoc=decode(PAGES[name]);
  document.querySelectorAll('.tab').forEach(function(t){t.classList.toggle('on',t.getAttribute('data-page')===name);});
  if(history.replaceState)history.replaceState(null,'','#'+name);
  else location.hash=name;
}
document.querySelectorAll('.tab').forEach(function(t){
  t.addEventListener('click',function(){show(t.getAttribute('data-page'));});
});
frame.addEventListener('load',function(){loading.style.display='none';});
document.getElementById('print').addEventListener('click',function(){
  try{frame.contentWindow.focus();frame.contentWindow.print();}catch(e){}
});
var fullBtn=document.getElementById('full');
var exitBtn=document.getElementById('exit');
function immersive(){return document.body.classList.contains('immersive');}
function syncFull(){
  var on=!!document.fullscreenElement||immersive();
  fullBtn.textContent=on?'退出全屏':'全屏';
  exitBtn.style.display=immersive()?'block':'none';
}
function leaveFull(){
  if(document.fullscreenElement&&document.exitFullscreen)document.exitFullscreen().catch(function(){});
  document.body.classList.remove('immersive');
  syncFull();
}
fullBtn.addEventListener('click',function(){
  if(document.fullscreenElement||immersive()){leaveFull();return;}
  if(document.documentElement.requestFullscreen){
    document.documentElement.requestFullscreen().catch(function(){document.body.classList.add('immersive');syncFull();});
  }else{document.body.classList.add('immersive');syncFull();}
});
exitBtn.addEventListener('click',leaveFull);
document.addEventListener('fullscreenchange',syncFull);
document.addEventListener('keydown',function(e){if(e.key==='Escape'&&immersive()&&!document.fullscreenElement)leaveFull();});
syncFull();
var start=(location.hash||'').slice(1);
show(PAGES[start]?start:Object.keys(PAGES)[0]);
</script></body></html>`;

fs.mkdirSync(path.dirname(out), { recursive: true });
fs.writeFileSync(out, hub);
console.log('✓ ' + path.relative(ROOT, out) + ' · ' + tabs.length + ' 页 · ' + Math.round(hub.length / 1024) + ' KB');
