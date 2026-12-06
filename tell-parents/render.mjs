#!/usr/bin/env node
// tell-parents 渲染器：读 design.json + 模型，按内容生成可选页面与 pages/manifest.json。
// 用法：node render.mjs --project projects/camper --out pages [--check]

import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL, fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { isoSVG } from './lib/iso.mjs';
import { baseCSS } from './lib/theme.mjs';
import { clientJS } from './lib/client.mjs';
import { packPanels, cutlistSVG, cutlistConclusion } from './lib/cutlist.mjs';
import { fitCamera } from './lib/fit.mjs';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2);
function arg(name, fallback) {
  const i = args.indexOf('--' + name);
  return i >= 0 && args[i + 1] && !args[i + 1].startsWith('--') ? args[i + 1] : fallback;
}
const projectDir = path.resolve(arg('project', 'projects/camper'));
const outDir = path.resolve(arg('out', 'pages'));
const doCheck = args.includes('--check');

const esc = (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

// 标题分段拼接：空段省略，分隔符不留下悬空的 "· "（#110 评审 N1）。
function joinTitle(...parts) {
  return parts.map((p) => (p == null ? '' : String(p).trim())).filter(Boolean).join(' · ');
}

function readJSON(p) {
  return JSON.parse(fs.readFileSync(p, 'utf8'));
}

// 本次渲染实际生成的页面清单：main 里按内容规则计算，页内 nav chips 与 manifest 共用同一份，
// 缺页不会出现在导航里（#111）。
let navPages = [];

async function loadScene(design) {
  const index = readJSON(path.join(ROOT, 'models/index.json'));
  const entry = index.models.find((m) => m.id === design.scene.id);
  if (!entry) throw new Error('模型未注册: ' + design.scene.id);
  const mod = await import(pathToFileURL(path.join(ROOT, 'models', entry.module)).href);
  return { entry, meta: mod.meta, scene: mod.build(design.scene.params || {}) };
}

function pageShell({ title, design, body, extraCSS = '', scene = null, active = '' }) {
  const nav = navPages
    .map((p) => '<a class="chip' + (active === p.file ? ' chip--ver' : '') + '" href="' + p.file + '">' + p.label + '</a>')
    .join('');

  const sceneScript = scene
    ? '<script>window.__SCENE__=' +
      JSON.stringify({
        nodes: scene.nodes,
        anchors: scene.anchors,
        camera: scene.camera,
        mode: scene.mode || 'overview',
        maxStep: Math.max(...scene.nodes.map((n) => n.step || 1)),
        steps: design.steps || [],
        doneText: design.doneText || '',
      }).replace(/</g, '\\u003c') +
      ';</script><script>' + clientJS() + '</script>'
    : '';

  return (
    '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">' +
    '<meta name="viewport" content="width=device-width, initial-scale=1">' +
    '<meta name="generator" content="tell-parents">' +
    '<title>' + esc(title) + '</title><style>' + baseCSS() + extraCSS + '</style></head><body><div class="wrap">' +
    '<header class="top"><div><div class="eyebrow">' + esc(design.project) + '</div><h1>' + esc(design.subtitle) + '</h1></div>' +
    '<div class="meta"><span class="chip chip--ver">' + esc(design.version) + '</span><span class="chip">' + esc(design.updated) + '</span>' + nav + '</div></header>' +
    body +
    '<footer class="foot"><span>tell-parents · 页面只做展示，数值来自豆包的计算与设计记录</span><span>' + esc(design.version) + ' · ' + esc(design.updated) + '</span></footer>' +
    '</div>' + sceneScript + fullscreenJS() + '</body></html>'
  );
}

function legendHTML(scene) {
  return (
    '<div class="legend"><h2>图例</h2><ol>' +
    scene.anchors
      .map(
        (a) =>
          '<li data-part="' + a.node + '"><span class="num">' + a.num + '</span><span><span class="t">' +
          esc(a.text) + '</span><span class="s">' + esc(a.sub || '') + '</span></span></li>'
      )
      .join('') +
    '</ol></div>'
  );
}

function statsHTML(design) {
  return (
    '<div class="stats">' +
    design.keyNumbers
      .map(
        (k) =>
          '<div class="stat"><span class="v">' + esc(k.value) + '<small>' + esc(k.unit) + '</small></span>' +
          '<span class="k">' + esc(k.label) + '<span class="n">' + esc(k.note || '') + '</span></span></div>'
      )
      .join('') +
    '</div>'
  );
}

function checksHTML(design) {
  return (
    '<div class="checks">' +
    design.checks
      .map(
        (c) =>
          '<div class="check ' + c.status + '"><span class="dot"></span><span><span class="h">' + esc(c.name) + '</span>' +
          '<span class="x">' + esc(c.text) + '</span></span></div>'
      )
      .join('') +
    '</div>'
  );
}

function basisHTML(design) {
  return (
    '<div class="basis"><b>依据与假设</b>' +
    design.assumptions.map((a) => '· ' + esc(a)).join('<br>') +
    '</div>'
  );
}

function ctaHTML() {
  return (
    '<div class="cta">' +
    '<button class="btn" id="fsBtn" onclick="tpFull()">全屏看</button>' +
    '<button class="btn ghost" onclick="window.print()">打印这一页</button>' +
    '</div>'
  );
}

function fullscreenJS() {
  return (
    '<script>' +
    'window.tpFull=function(){' +
    'if(document.fullscreenElement){if(document.exitFullscreen)document.exitFullscreen().catch(function(){});return;}' +
    'if(document.documentElement.requestFullscreen){document.documentElement.requestFullscreen().catch(function(){window.open(location.href,"_blank");});}' +
    'else{window.open(location.href,"_blank");}' +
    '};' +
    'document.addEventListener("fullscreenchange",function(){var b=document.getElementById("fsBtn");if(b)b.textContent=document.fullscreenElement?"退出全屏":"全屏看";});' +
    '</script>'
  );
}

function stageHTML(scene, design, mode) {
  return (
    '<div class="stage card" id="stage">' + isoSVG(scene.nodes, scene.anchors, { width: 1120, height: 640 }) +
    '<div class="anchors" id="anchors"></div><div class="hint" id="hint">静态图：按编号顺序看零件</div></div>'
  );
}

function stepsHTML(design) {
  const btns = (design.steps || [])
    .map(
      (s, i) =>
        '<button class="stepbtn" data-step="' + (i + 1) + '" disabled aria-disabled="true">' + (i + 1) + '</button>'
    )
    .join('');
  return (
    '<div class="steps"><h2>装配步骤</h2><div class="bar">' + btns +
    '</div><div class="steplabel" id="step-label">静态图：按编号顺序装</div>' +
    '<div class="stepnote" id="step-note">3D 没起来时按编号顺序看零件</div></div>'
  );
}

const extraCSS = `
.steps{margin:0 0 16px;padding:0 0 14px;border-bottom:1px solid var(--line)}
.steps h2{font-size:14px;font-family:var(--mono);letter-spacing:.12em;text-transform:uppercase;color:var(--ink3);margin:0 0 10px}
.bar{display:flex;gap:6px;flex-wrap:wrap}
.stepbtn{appearance:none;border:1px solid var(--line2);background:#fff;border-radius:10px;width:40px;height:40px;font-size:16px;font-family:var(--mono);cursor:pointer;color:var(--ink2)}
.stepbtn:hover{border-color:var(--ink)}
.stepbtn:disabled,.stepbtn[aria-disabled="true"]{cursor:not-allowed;opacity:.5}
.stepbtn.on{background:var(--ink);border-color:var(--ink);color:#fff}
.steplabel{margin-top:10px;font-size:16px;font-weight:600;color:var(--ink);line-height:1.5}
.stepnote{margin-top:6px;font-size:13px;color:var(--ink3);line-height:1.5}
.sheets{display:flex;gap:16px;overflow-x:auto;padding:2px 2px 12px;scrollbar-width:thin}
.sheet{flex:0 0 320px;margin:0;background:var(--card);border:1px solid var(--line);border-radius:var(--r);padding:12px 14px;box-shadow:var(--shadow)}
.sheet figcaption{display:flex;justify-content:space-between;gap:8px;font-size:13.5px;color:var(--ink2);margin-bottom:8px;font-family:var(--mono)}
.sheet figcaption b{color:var(--ink);font-family:var(--sans);font-size:15px}
.diffgrid{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:8px}
@media (max-width:900px){.diffgrid{grid-template-columns:1fr}.bar{gap:6px}.stepbtn{width:36px;height:36px;font-size:15px}.sheets{gap:12px}.sheet{flex:0 0 280px}}
@media print{.sheets{display:block;overflow:visible;padding:0}.sheet{flex:none;width:100%;border:none;box-shadow:none;padding:0;margin:0 0 10mm;break-after:page}}
`;
function overviewPage(design, scene) {
  const body =
    '<div class="conclusion">' + esc(design.conclusion) + '<small>' + esc(design.conclusionNote || '') + '</small></div>' +
    '<div class="layout">' + stageHTML(scene, design, 'overview') +
    '<aside class="side card">' + statsHTML(design) + legendHTML(scene) + checksHTML(design) + '</aside></div>' +
    basisHTML(design) + ctaHTML();
  return pageShell({ title: joinTitle(design.project, design.subtitle), design, body, extraCSS, scene: { ...scene, mode: 'overview' }, active: 'overview.html' });
}

function assemblyPage(design, scene) {
  const fit = fitCamera(scene.nodes, scene.anchors, { theta: scene.camera.theta ?? 38, phi: 55 });
  const sceneA = { ...scene, camera: { ...scene.camera, target: fit.target, distance: fit.distance, phi: 55 } };
  const body =
    '<div class="conclusion">' + esc(design.assemblyNote || '按编号顺序装，先立主体，再装横梁，最后装面层。') + '</div>' +
    '<div class="layout">' + stageHTML(sceneA, design, 'assembly') +
    '<aside class="side card">' + stepsHTML(design) + legendHTML(scene) + '</aside></div>' +
    basisHTML(design) + ctaHTML();
  return pageShell({ title: joinTitle(design.project, '装配顺序'), design, body, extraCSS, scene: { ...sceneA, mode: 'assembly' }, active: 'assembly.html' });
}

function cutlistPage(design) {
  const packed = packPanels(design.panels || []);
  const concl = cutlistConclusion(packed);
  const rows = (design.panels || [])
    .map(
      (p) =>
        '<tr><td>' + esc(p.id) + '</td><td>' + esc(p.name) + '</td><td class="num">' + p.w + '×' + p.h + '</td>' +
        '<td class="num">' + p.qty + '</td><td>' + esc(p.material || '') + '</td></tr>'
    )
    .join('');
  const body =
    '<div class="conclusion">' + esc(concl.text) + '<small>' + esc(concl.note) + '</small></div>' +
    '<div class="card" style="padding:18px"><h2 style="margin:0 0 12px;font-size:17px">下料图</h2><div class="sheets">' +
    cutlistSVG(packed, { width: 320 }) + '</div>' +
    '<p style="margin:4px 2px 0;font-size:13.5px;color:var(--ink3)">图上编号对应下方零件表；↻ 表示这块料转 90° 下料。左右滑动看每张板。</p></div>' +
    '<div class="card" style="padding:18px;margin-top:16px"><h2 style="margin:0 0 8px;font-size:17px">零件表</h2>' +
    '<table><thead><tr><th>编号</th><th>名称</th><th class="num">尺寸 mm</th><th class="num">数量</th><th>材料</th></tr></thead><tbody>' +
    rows + '</tbody></table></div>' +
    basisHTML(design) + ctaHTML();
  return pageShell({ title: joinTitle(design.project, '下料单'), design, body, extraCSS, active: 'cutlist.html' });
}

function diffPage(design, oldDesign) {
  const changes = [];
  const oldParams = new Map((oldDesign.params || []).map((p) => [p.key, p]));
  (design.params || []).forEach((p) => {
    const o = oldParams.get(p.key);
    const from = o ? o.value : '—';
    const to = p.value;
    const delta = typeof from === 'number' && typeof to === 'number' ? (to - from) : null;
    if (from === to) return;
    changes.push({ label: p.label, unit: p.unit || '', from, to, delta });
  });

  const oldBom = new Map((oldDesign.bom || []).map((b) => [b.name + '|' + (b.spec || ''), b]));
  const bomRows = [];
  (design.bom || []).forEach((b) => {
    const key = b.name + '|' + (b.spec || '');
    const o = oldBom.get(key);
    const was = o ? o.qty : 0;
    if (was !== b.qty) bomRows.push({ name: b.name, spec: b.spec, unit: b.unit, from: was, to: b.qty, kind: was === 0 ? 'new' : b.qty === 0 ? 'gone' : 'delta' });
    oldBom.delete(key);
  });
  oldBom.forEach((o) => bomRows.push({ name: o.name, spec: o.spec, unit: o.unit, from: o.qty, to: 0, kind: 'gone' }));

  const paramRows = changes
    .map(
      (c) =>
        '<tr><td>' + esc(c.label) + '</td><td class="num">' + esc(c.from) + ' ' + esc(c.unit) + '</td>' +
        '<td class="num">' + esc(c.to) + ' ' + esc(c.unit) + '</td>' +
        '<td class="num">' + (c.delta === null ? '—' : (c.delta > 0 ? '+' : '') + c.delta + ' ' + esc(c.unit)) + '</td></tr>'
    )
    .join('');

  const bomList = bomRows
    .map((b) => {
      const chip = b.kind === 'new' ? '<span class="tag" style="color:var(--ok);border-color:var(--ok)">新增</span>'
        : b.kind === 'gone' ? '<span class="tag" style="color:var(--bad);border-color:var(--bad)">移除</span>'
        : '<span class="tag">' + (b.to > b.from ? '+' : '') + (b.to - b.from) + '</span>';
      return '<li><div><b>' + esc(b.name) + '</b> <span class="s" style="color:var(--ink3);font-family:var(--mono);font-size:13.5px">' +
        esc(b.spec || '') + '</span></div><div>' + chip + ' <span style="font-size:13.5px;color:var(--ink3)">' + b.from + ' → ' + b.to + ' ' + esc(b.unit || '') + '</span></div></li>';
    })
    .join('');

  const body =
    '<div class="conclusion">' + esc(design.changeNote || design.conclusion) + '</div>' +
    '<div class="diffgrid">' +
    '<div class="card" style="padding:18px"><h2 style="margin:0 0 10px;font-size:17px">参数变化 · ' + esc(oldDesign.version) + ' → ' + esc(design.version) + '</h2>' +
    '<table><thead><tr><th>参数</th><th class="num">原来</th><th class="num">现在</th><th class="num">变化</th></tr></thead><tbody>' + paramRows + '</tbody></table></div>' +
    '<div class="card" style="padding:18px"><h2 style="margin:0 0 10px;font-size:17px">材料增减</h2><ul class="bomlist">' + bomList + '</ul></div>' +
    '</div>' + basisHTML(design) + ctaHTML();
  return pageShell({
    title: joinTitle(design.project, '变更'),
    design,
    body,
    extraCSS: extraCSS + '.bomlist{list-style:none;margin:0;padding:0;display:grid;gap:10px}.bomlist li{display:flex;justify-content:space-between;gap:12px;border-bottom:1px solid var(--line);padding-bottom:9px}.bomlist b{font-size:16px}',
    active: 'diff.html',
  });
}

function writePage(name, html) {
  const p = path.join(outDir, name);
  fs.writeFileSync(p, html);
  console.log('✓ ' + path.relative(projectDir, p));
  return p;
}

function chromeBin() {
  if (process.platform === 'win32') {
    const cands = [
      process.env.CHROME_PATH,
      'C:/Program Files/Google/Chrome/Application/chrome.exe',
      'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
      'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
      'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
    ].filter(Boolean);
    for (const p of cands) if (fs.existsSync(p)) return p;
    return 'chrome';
  }
  return 'chromium';
}

function checkPage(p) {
  const chrome = chromeBin();
  const base = path.join(ROOT, 'shots', path.basename(p, '.html'));
  fs.mkdirSync(path.dirname(base), { recursive: true });
  const variants = [
    { suffix: '', w: 1440, h: 1000, s: 1 },
    { suffix: '-m', w: 780, h: 1688, s: 2 },
  ];
  const timeoutMs = 25000;
  const url = pathToFileURL(p).href;
  let failures = 0;

  for (const v of variants) {
    const shot = base + v.suffix + '.png';
    // 每次截图用独立临时 profile，避免复用固定目录被 SingletonLock 挂住；结束即清理。
    const udd = fs.mkdtempSync(path.join(os.tmpdir(), 'tp-check-'));
    const args = [
      '--headless=new', '--no-sandbox', '--disable-gpu',
      '--no-first-run', '--no-default-browser-check',
      '--user-data-dir=' + udd, '--hide-scrollbars',
      '--force-device-scale-factor=' + v.s,
      '--enable-unsafe-swiftshader', '--use-angle=swiftshader',
      '--window-size=' + v.w + ',' + v.h, '--virtual-time-budget=5000',
      '--screenshot=' + shot, url,
    ];
    try {
      let r = spawnSync(chrome, args, { encoding: 'utf8', timeout: timeoutMs });
      if (r.status !== 0 || r.error) {
        const why = r.error ? r.error.message : 'exit=' + r.status;
        console.log('  ✗ 首次截图失败 ' + path.basename(shot) + '（' + why + '），重试一次…');
        r = spawnSync(chrome, args, { encoding: 'utf8', timeout: timeoutMs });
      }
      if (r.status !== 0 || r.error) {
        const why = r.error ? r.error.message : 'exit=' + r.status;
        console.log('  ✗ 重试仍失败 ' + path.basename(shot) + '（' + why + '），已跳过');
        failures++;
        continue;
      }
      const size = fs.statSync(shot).size;
      console.log('  shot ' + path.relative(ROOT, shot) + ' · ' + Math.round(size / 1024) + ' KB');
    } finally {
      fs.rmSync(udd, { recursive: true, force: true });
    }
  }
  return failures;
}

(async () => {
  fs.mkdirSync(outDir, { recursive: true });
  const design = readJSON(path.join(projectDir, 'design.json'));
  const { scene } = await loadScene(design);

  // 页面集合由内容决定，而不是固定四页（#111）：
  // 总览恒有；steps 非空才出装配；panels 非空才出下料；design-v1.json 存在才出变更。
  const hasSteps = Array.isArray(design.steps) && design.steps.length > 0;
  const hasPanels = Array.isArray(design.panels) && design.panels.length > 0;
  const v1p = path.join(projectDir, 'design-v1.json');
  const hasV1 = fs.existsSync(v1p);

  navPages = [
    { file: 'overview.html', label: '总览' },
    ...(hasSteps ? [{ file: 'assembly.html', label: '装配' }] : []),
    ...(hasPanels ? [{ file: 'cutlist.html', label: '下料' }] : []),
    ...(hasV1 ? [{ file: 'diff.html', label: '变更' }] : []),
  ];

  const pages = [];
  pages.push(writePage('overview.html', overviewPage(design, scene)));
  if (hasSteps) pages.push(writePage('assembly.html', assemblyPage(design, scene)));
  if (hasPanels) pages.push(writePage('cutlist.html', cutlistPage(design)));
  if (hasV1) pages.push(writePage('diff.html', diffPage(design, readJSON(v1p))));

  const manifest = {
    title: joinTitle(design.project, design.subtitle),
    version: design.version,
    updated: design.updated,
    pages: navPages,
  };
  fs.writeFileSync(path.join(outDir, 'manifest.json'), JSON.stringify(manifest, null, 2) + '\n');
  console.log('✓ manifest.json · ' + navPages.length + ' 页');

  if (doCheck) {
    const failures = pages.reduce((n, p) => n + checkPage(p), 0);
    if (failures) {
      process.exitCode = 1;
      console.log('✗ ' + failures + ' 张截图失败');
    }
  }
  if (args.includes('--open') && pages.length) {
    const first = pages[0];
    if (process.platform === 'win32') spawnSync('cmd', ['/c', 'start', '', first], { stdio: 'ignore' });
    else spawnSync('xdg-open', [first], { stdio: 'ignore' });
    console.log('→ 已请求浏览器打开 ' + path.basename(first));
  }
})();
