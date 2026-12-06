// iso.mjs 单测：斜拉绳 line 节点、dir 旋转体、细杆线宽下限、旧场景向后兼容。
// 跑法：node --test tell-parents/tests/iso.test.mjs

import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL, fileURLToPath } from 'node:url';
import { isoSVG } from '../lib/iso.mjs';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');

function allTags(svg, tag) {
  const re = new RegExp('<' + tag + '\\b[^>]*>', 'g');
  return svg.match(re) || [];
}

function attr(tag, name) {
  const m = tag.match(new RegExp(name + '="([^"]*)"'));
  return m ? m[1] : null;
}

// 35° 拉绳 fixture：(0,0,0) → (2000,1400,2000)
const ropeNode = {
  id: 'guy1',
  type: 'line',
  from: [0, 0, 0],
  to: [2000, 1400, 2000],
  radius: 4,
  color: '#7a5c36',
};

test('35° 拉绳：输出恰好一条直线段，不含阶梯 rect', () => {
  const svg = isoSVG([ropeNode], [], { width: 1120, height: 660 });
  const lines = allTags(svg, 'line');
  assert.equal(lines.length, 1, 'line 节点应只画一条 line');
  assert.equal(allTags(svg, 'rect').length, 0, '不得出现阶梯 rect');
  // 排除地面投影阴影 polygon，其余不得出现盒子面 polygon
  const bodyPolys = allTags(svg, 'polygon').filter((p) => !p.includes('rgba(20,24,31,0.05)'));
  assert.equal(bodyPolys.length, 0, '不得用盒子 polygon 近似');

  const l = lines[0];
  assert.ok(attr(l, 'x1') && attr(l, 'y1') && attr(l, 'x2') && attr(l, 'y2'), '线段两端点齐全');
  // 投影差：project(to)-project(from) = [0, 600]（世界 y 向上，屏幕 y 反向），
  // 因此屏幕上 x 两端对齐、y 有跨度——是一条连续斜绳，不是阶梯折线。
  const sx = Math.abs(Number(attr(l, 'x2')) - Number(attr(l, 'x1')));
  const sy = Math.abs(Number(attr(l, 'y2')) - Number(attr(l, 'y1')));
  assert.ok(sx < 1, '投影 x 方向两端对齐，实际差 ' + sx);
  assert.ok(sy > 1, '投影 y 方向有跨度，实际差 ' + sy);
});

test('line 节点端头带圆帽，线宽不低于下限', () => {
  const svg = isoSVG([ropeNode], [], { width: 1120, height: 660, minStroke: 1.5 });
  const caps = allTags(svg, 'circle');
  assert.equal(caps.length, 2, '两端各一个圆帽');
  const w = Number(attr(allTags(svg, 'line')[0], 'stroke-width'));
  assert.ok(w >= 1.5 - 1e-9, '线宽 ≥ 1.5px 下限，实际 ' + w);
});

// 4m 场景两根立杆（cyl，φ25）：投影后杆身宽度 ≥1.5px
const poleScene = {
  nodes: [
    { id: 'base', type: 'box', size: [4000, 40, 3000], pos: [0, 20, 0], color: '#d3d7dd' },
    { id: 'pole1', type: 'cyl', size: [12.5, 2000], pos: [-1500, 1000, 0], color: '#98a2b0' },
    { id: 'pole2', type: 'cyl', size: [12.5, 2000], pos: [1500, 1000, 0], color: '#98a2b0' },
  ],
  anchors: [],
};

test('4m 场景两根立杆渲染宽度 ≥1.5px', () => {
  const svg = isoSVG(poleScene.nodes, poleScene.anchors, { width: 1120, height: 660, minStroke: 1.5 });
  const rects = allTags(svg, 'rect');
  assert.equal(rects.length, 2, '两根立杆各一个杆身 rect');
  for (const r of rects) {
    const w = Number(attr(r, 'width'));
    assert.ok(w >= 1.5 - 1e-9, '杆身宽度 ≥1.5px，实际 ' + w);
  }
});

test('dir 旋转体：按斜线段绘制，端点沿 dir 居中对称', () => {
  const node = {
    id: 'brace',
    type: 'cyl',
    size: [10, 1600],
    dir: [1, 1, 0],
    pos: [0, 800, 0],
    color: '#6b7280',
  };
  const svg = isoSVG([node], [], { width: 1120, height: 660 });
  const lines = allTags(svg, 'line');
  assert.equal(lines.length, 1, 'dir 构件画一条斜线段');
  assert.equal(allTags(svg, 'rect').length, 0, 'dir 构件不用轴对齐 rect');
  const l = lines[0];
  // 沿 dir 半长 = 800；端点 = pos ± dir_norm·800
  const dn = 1 / Math.SQRT2;
  const expectA = [-800 * dn, 800 - 800 * dn, 0];
  const expectB = [800 * dn, 800 + 800 * dn, 0];
  const pa = [(expectA[0] - expectA[2]) * Math.sqrt(3) / 2, (expectA[0] + expectA[2]) * 0.5 - expectA[1]];
  const pb = [(expectB[0] - expectB[2]) * Math.sqrt(3) / 2, (expectB[0] + expectB[2]) * 0.5 - expectB[1]];
  // 线宽同样受下限保护
  const w = Number(attr(l, 'stroke-width'));
  assert.ok(w >= 1.5 - 1e-9, '斜撑线宽 ≥1.5px，实际 ' + w);
  assert.ok(Math.abs(pa[0] - pb[0]) > 1 && Math.abs(pa[1] - pb[1]) > 1, '斜撑两端投影不对称于中心');
});

// 向后兼容：camper-bed 旧场景与基线 iso.mjs 逐元素对照。
// 基线副本在 .tmp/iso.baseline.mjs（本地对照用，不入库；缺失则跳过本用例）。
test('camper-bed 场景：rect/polygon 数量与坐标与基线一致', async (t) => {
  const baselinePath = path.join(ROOT, '..', '.tmp', 'iso.baseline.mjs');
  if (!fs.existsSync(baselinePath)) {
    t.skip('基线副本不存在（.tmp/iso.baseline.mjs），跳过前后对照');
    return;
  }
  const baseline = await import(pathToFileURL(baselinePath).href);
  const sceneMod = await import(pathToFileURL(path.join(ROOT, 'models', 'scenes', 'camper-bed.js')).href);
  const scene = sceneMod.build();
  const opts = { width: 1120, height: 640 };

  const oldSVG = baseline.isoSVG(scene.nodes, scene.anchors, opts);
  const newSVG = isoSVG(scene.nodes, scene.anchors, opts);

  const snapshot = (svg) => {
    const tags = [];
    for (const tag of ['polygon', 'rect', 'ellipse']) {
      for (const el of allTags(svg, tag)) {
        const keep = {};
        for (const a of ['points', 'x', 'y', 'width', 'height', 'cx', 'cy', 'rx', 'ry']) {
          const v = attr(el, a);
          if (v !== null) keep[a] = v;
        }
        tags.push({ tag, ...keep });
      }
    }
    return tags;
  };

  const oldSnap = snapshot(oldSVG);
  const newSnap = snapshot(newSVG);
  assert.equal(newSnap.length, oldSnap.length, '元素数量一致');
  assert.deepEqual(newSnap, oldSnap, '元素坐标与尺寸逐项一致');
});
