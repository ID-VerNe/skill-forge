// fitCamera 单测：相机空间投影 → 取景距离自适应。运行：node --test tell-parents/tests/fit.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  boundingBox, fitCamera, nodeBounds, worstNDC, FIT_DEFAULTS,
} from '../lib/fit.mjs';
import { canopy } from './fixtures/canopy-awning.mjs';

const EPS = 1.0001;

// 所有场景点在返回距离下的最差 NDC；|x|/|y| ≤ 1 即入画。
function worst(nodes, anchors, fit, opts = {}) {
  return worstNDC(nodes, anchors, fit, opts);
}

function assertInFrame(nodes, anchors, fit, opts = {}) {
  const w = worst(nodes, anchors, fit, opts);
  assert.ok(Math.abs(w.x) <= EPS, `ndcX=${w.x} 出画 @ ${JSON.stringify(w.point)}`);
  assert.ok(Math.abs(w.y) <= EPS, `ndcY=${w.y} 出画 @ ${JSON.stringify(w.point)}`);
  return w;
}

const bedNodes = [
  { type: 'box', size: [1900, 40, 40], pos: [0, 430, -680] },
  { type: 'box', size: [1900, 18, 698], pos: [0, 459, 0] },
  { type: 'box', size: [40, 450, 40], pos: [-930, 225, -680] },
  { type: 'box', size: [40, 450, 40], pos: [930, 225, 680] },
];

test('2m 床架：距离在以上限内，角点 NDC 全入画', () => {
  const fit = fitCamera(bedNodes, []);
  assert.ok(fit.distance >= FIT_DEFAULTS.minDistance, '距离不应低于下限');
  assert.ok(fit.distance < 3800, '小场景不应被推得过远');
  const w = assertInFrame(bedNodes, [], fit);
  assert.deepEqual(fit.span, { x: 1900, y: 468, z: 1400 });
  assert.ok(Math.abs(w.x) < 1 && Math.abs(w.y) < 1, '应留有边距');
});

// 4m 合成天幕：4000×3000 篷布 + 4 根 φ25 立杆 + 4 条斜拉绳/地钉，跨度接近真实 canopy。
function buildSyntheticCanopy() {
  const nodes = [];
  nodes.push({ type: 'box', size: [4000, 3, 3000], pos: [0, 2025, 1500] });
  const poles = [[-1800, 0], [1800, 0], [-1800, 3000], [1800, 3000]];
  poles.forEach(([x, z]) => nodes.push({ type: 'cyl', size: [12.5, 1950], pos: [x, 975, z] }));
  const guys = [
    { tx: 1800, gx: 2500, gz: 3900 },
    { tx: 1800, gx: 2600, gz: 3000 },
    { tx: -1800, gx: -2500, gz: 3900 },
    { tx: -1800, gx: -2600, gz: 3000 },
  ];
  guys.forEach((g) => {
    const mx = (g.tx + g.gx) / 2;
    const mz = (3000 + g.gz) / 2;
    nodes.push({ type: 'box', size: [Math.abs(g.gx - g.tx), 8, Math.abs(g.gz - 3000)], pos: [mx, 975, mz] });
    nodes.push({ type: 'box', size: [8, 975, 8], pos: [g.gx, 487, g.gz] });
    nodes.push({ type: 'cyl', size: [4, 260], pos: [g.gx, 130, g.gz] });
  });
  return nodes;
}

test('4m 合成天幕：立杆/拉绳/地钉角点 NDC 全入画', () => {
  const nodes = buildSyntheticCanopy();
  const fit = fitCamera(nodes, [], { theta: 38, phi: 55 });
  assert.ok(fit.span.x >= 4000 && fit.span.z >= 3900, '跨度应接近真实 4m 天幕');
  assert.ok(fit.distance >= 6000, '大跨度场景距离需相应拉大');
  const w = assertInFrame(nodes, [], fit, { theta: 38, phi: 55 });
  assert.ok(Math.abs(w.x) < 1 && Math.abs(w.y) < 1, '应留有边距');
});

test('真实 canopy 夹具：四角拉绳/地钉/锚点 6 全部入画（theta38/phi55）', () => {
  const fit = fitCamera(canopy.nodes, canopy.anchors, { theta: 38, phi: 55 });
  const w = assertInFrame(canopy.nodes, canopy.anchors, fit, { theta: 38, phi: 55 });
  // 锚点 6 挂在 r1h 上，单独复核其 NDC 在框内。
  const a6 = canopy.anchors.find((a) => a.num === 6);
  const n6 = canopy.nodes.find((n) => n.id === a6.node);
  const p6 = [n6.pos[0] + a6.offset[0], n6.pos[1] + a6.offset[1], n6.pos[2] + a6.offset[2]];
  const basis = { theta: 38, phi: 55 };
  const n6ndc = worstNDC([{ pos: p6, size: [0, 0, 0] }], [], { target: fit.target, distance: fit.distance }, basis);
  assert.ok(Math.abs(n6ndc.x) <= EPS && Math.abs(n6ndc.y) <= EPS, '锚点 6 应在画面内');
  assert.ok(fit.distance > 9000, '真实 4m 天幕在该方位下需远距取景（评审参考约 11566）');
});

test('cyl 按半径计入 x/z 包围盒，而不是按直径', () => {
  const b = nodeBounds({ type: 'cyl', size: [12.5, 1950], pos: [100, 975, 0] });
  assert.deepEqual(b.min, [87.5, 0, -12.5]);
  assert.deepEqual(b.max, [112.5, 1950, 12.5]);
});

test('锚点 offset 纳入包围盒，编号圆标不被推出画', () => {
  const nodes = [{ id: 'beam', type: 'box', size: [400, 40, 40], pos: [0, 2000, 0] }];
  const anchors = [{ node: 'beam', offset: [700, 20, 20] }];
  const box = boundingBox(nodes, anchors);
  assert.ok(box.max[0] >= 700, '锚点外伸量应计入 x 上界');
  const fit = fitCamera(nodes, anchors);
  assertInFrame(nodes, anchors, fit);
});

test('margin 被钳制在 1.15–1.3 区间', () => {
  const low = fitCamera(bedNodes, [], { margin: 0.5 });
  const high = fitCamera(bedNodes, [], { margin: 2 });
  assert.equal(low.margin, 1.15);
  assert.equal(high.margin, 1.3);
});

test('空场景不抛错，包围盒归零', () => {
  const box = boundingBox([], []);
  assert.deepEqual(box.span, [0, 0, 0]);
  assert.deepEqual(box.center, [0, 0, 0]);
});
