#!/usr/bin/env node
// 降级路径常态验收（#107 / #109 / #115）。
//
// 做三件事：
// 1. 渲染两套夹具：camper 默认（未设置 doneText）与注入 doneText 的副本；
//    在生成页 HTML 上核对 doneText 两套断言。
// 2. 离线模式：Chrome 阻断 fastly.jsdelivr.net（--host-resolver-rules 指向
//    127.0.0.1；本机系统代理会远程解析域名，另钉一个死代理 127.0.0.1:9 强制
//    连接失败），打开 assembly.html，断言静态文案、按钮 disabled、无“点数字”，
//    并截图存证。离线用全新 profile，避免磁盘缓存命中 three.module.js 掩盖断网。
// 3. 联网模式：走默认系统代理打开同一页，断言 stage 进入 live、按钮解除禁用，
//    并截图对照。
//
// 用法：node tests/degrade-check.mjs
// 纯 node + Chrome CLI，不做 npm install；截图/中间产物落在 shots/ 与 .tmp/（gitignore）。

import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL, fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const TMP = path.join(ROOT, '.tmp', 'degrade-check');
const SHOTS = path.join(ROOT, 'shots', 'degrade');
const FIX_DIR = path.join(TMP, 'fixtures', 'bed-done');
const OUT_PLAIN = path.join(TMP, 'pages-plain');
const OUT_DONE = path.join(TMP, 'pages-done');

fs.mkdirSync(SHOTS, { recursive: true });
fs.mkdirSync(FIX_DIR, { recursive: true });

const failures = [];
function check(name, cond) {
  console.log((cond ? '  ✓ ' : '  ✗ ') + name);
  if (!cond) failures.push(name);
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
  }
  return process.platform === 'win32' ? 'chrome' : 'chromium';
}

function render(projectDir, outDir) {
  const r = spawnSync(
    process.execPath,
    [path.join(ROOT, 'render.mjs'), '--project', projectDir, '--out', outDir],
    { encoding: 'utf8' }
  );
  if (r.status !== 0) {
    console.error(r.stdout);
    console.error(r.stderr);
    throw new Error('render 失败: ' + outDir);
  }
}

// 1. 造 doneText 夹具：拷贝现有 camper design，注入自定义完成文案。
const srcDesign = JSON.parse(fs.readFileSync(path.join(ROOT, 'projects', 'camper', 'design.json'), 'utf8'));
const doneDesign = { ...srcDesign, doneText: '床架装好了，可以铺板睡觉' };
fs.writeFileSync(path.join(FIX_DIR, 'design.json'), JSON.stringify(doneDesign, null, 2));

console.log('· 渲染夹具页面');
render(path.join(ROOT, 'projects', 'camper'), OUT_PLAIN);
render(FIX_DIR, OUT_DONE);

// 2. doneText 两套 HTML 断言（#109）。
console.log('· doneText 文案断言');
const plainHtml = fs.readFileSync(path.join(OUT_PLAIN, 'assembly.html'), 'utf8');
const doneHtml = fs.readFileSync(path.join(OUT_DONE, 'assembly.html'), 'utf8');

check('未设置 doneText：__SCENE__ 携带空 doneText', /"doneText":""/.test(plainHtml));
check('未设置 doneText：客户端缺省句存在', plainHtml.includes('装配完成，可以进入下一步'));
check('未设置 doneText：无写死的“床架可以铺板了”', !plainHtml.includes('床架可以铺板了'));
check('设置 doneText：页面携带自定义完成文案', doneHtml.includes('床架装好了，可以铺板睡觉'));

// 3. Chrome 联网 / 离线 DOM 断言 + 截图。
const chrome = chromeBin();
const assemblyUrl = pathToFileURL(path.join(OUT_PLAIN, 'assembly.html')).href;
// 阻断 CDN：resolver 规则把域名指到本机；本机系统代理会远程解析，另钉死代理端口强制失败。
const OFFLINE_ARGS = ['--proxy-server=127.0.0.1:9', '--host-resolver-rules=MAP fastly.jsdelivr.net 127.0.0.1'];

function chromeRun(tag, extraArgs) {
  const udd = path.join(TMP, 'profile-' + tag);
  fs.rmSync(udd, { recursive: true, force: true });
  return spawnSync(
    chrome,
    [
      '--headless=new', '--no-sandbox', '--disable-gpu', '--hide-scrollbars',
      '--force-device-scale-factor=1', '--enable-unsafe-swiftshader', '--use-angle=swiftshader',
      '--window-size=1440,1000', '--virtual-time-budget=6000', '--user-data-dir=' + udd,
      ...extraArgs,
    ],
    { encoding: 'utf8', maxBuffer: 16 * 1024 * 1024 }
  );
}

function dumpDom(tag, extraArgs) {
  const r = chromeRun(tag, [...extraArgs, '--dump-dom', assemblyUrl]);
  return r.stdout || '';
}

function stageClass(dom) {
  const m = dom.match(/<div class="stage card([^"]*)" id="stage"/);
  return m ? m[1] : '';
}
function buttonTags(dom) {
  return dom.match(/<button[^>]*data-step="\d+"[^>]*>/g) || [];
}
function elText(dom, id) {
  const m = dom.match(new RegExp('<div[^>]*id="' + id + '">([^<]*)<\\/div>'));
  return m ? m[1] : '';
}

console.log('· 离线模式（阻断 CDN）');
const offlineDom = dumpDom('offline', OFFLINE_ARGS);
check('离线：stage 未加 live class', !/\blive\b/.test(stageClass(offlineDom)));
const offlineBtns = buttonTags(offlineDom);
check('离线：步骤按钮全部 disabled', offlineBtns.length > 0 && offlineBtns.every((b) => /disabled/.test(b)));
check('离线：note 为静态文案', elText(offlineDom, 'step-note') === '3D 没起来时按编号顺序看零件');
check('离线：note 不出现“点数字看每一步”', !elText(offlineDom, 'step-note').includes('点数字看每一步'));
check('离线：hint 写明“3D 未加载，显示静态图”', elText(offlineDom, 'hint') === '3D 未加载，显示静态图，按编号顺序看零件');
check('离线：标签为静态图提示', elText(offlineDom, 'step-label') === '静态图：按编号顺序装');
const offlineShot = path.join(SHOTS, 'assembly-offline.png');
chromeRun('offline-shot', [...OFFLINE_ARGS, '--screenshot=' + offlineShot, assemblyUrl]);
check('离线：截图已生成', fs.existsSync(offlineShot) && fs.statSync(offlineShot).size > 0);

console.log('· 联网模式（对照）');
const onlineDom = dumpDom('online', []);
check('联网：stage 加了 live class', /\blive\b/.test(stageClass(onlineDom)));
const onlineBtns = buttonTags(onlineDom);
check('联网：步骤按钮未禁用', onlineBtns.length > 0 && onlineBtns.every((b) => !/disabled/.test(b)));
check('联网：note 为交互文案', elText(onlineDom, 'step-note').includes('点数字看每一步'));
const onlineShot = path.join(SHOTS, 'assembly-online.png');
chromeRun('online-shot', ['--screenshot=' + onlineShot, assemblyUrl]);
check('联网：截图已生成', fs.existsSync(onlineShot) && fs.statSync(onlineShot).size > 0);

if (failures.length) {
  console.error('\n✗ 验收失败：' + failures.length + ' 项');
  process.exit(1);
}
console.log('\n✓ 降级路径验收通过');
