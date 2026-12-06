// fitCamera 单测：包围盒 → 取景距离自适应。运行：node --test tell-parents/tests/fit.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { boundingBox, fitCamera, nodeBounds, FIT_DEFAULTS } from '../lib/fit.mjs';

const FOV = FIT_DEFAULTS.fov;
const ASPECT = FIT_DEFAULTS.viewport.width / FIT_DEFAULTS.viewport.height;
const halfTanV = Math.tan((FOV / 2) * Math.PI / 180);
const halfTanH = ASPECT * halfTanV;

// 在返回的距离下，视锥半宽/半高是否覆盖包围盒半跨度
function covers(fit) {
  const { x: sx, y: sy, z: sz } = fit.span;
  return (
    fit.distance * halfTanV >= sy / 2 &&
    fit.distance * halfTanH >= Math.max(sx, sz) / 2
  );
}

const bedNodes = [
  { type: 'box', size: [1900, 40, 40], pos: [0, 430, -680] },
  { type: 'box', size: [1900, 18, 698], pos: [0, 459, 0] },
  { type: 'box', size: [40, 450, 40], pos: [-930, 225, -680] },
  { type: 'box', size: [40, 450, 40], pos: [930, 225, 680] },
];

test('小床架场景：距离落在下限以上，且完整入画', () => {
  const fit = fitCamera(bedNodes, []);
  assert.ok(fit.distance >= FIT_DEFAULTS.minDistance, '距离不应低于下限');
  assert.ok(fit.distance < 3200, '小场景不应被推得过远');
  assert.ok(covers(fit), '视锥需覆盖包围盒');
  assert.deepEqual(fit.span, { x: 1900, y: 468, z: 1400 });
});

test('4m 级合成场景：span≈4000 时距离足够覆盖水平与竖直跨度', () => {
  const nodes = [
    { type: 'box', size: [4000, 2000, 2000], pos: [0, 1000, 0] },
    // 外侧立杆（cyl）：半径 12.5、高 1950，落在 footprint 内
    { type: 'cyl', size: [12.5, 1950], pos: [-1800, 975, 0] },
    { type: 'cyl', size: [12.5, 1950], pos: [1800, 975, 0] },
  ];
  const fit = fitCamera(nodes, []);
  assert.ok(fit.span.x >= 4000, '水平跨度应约 4m');
  assert.ok(fit.distance >= 4000, 'span≈4000 时 distance 需足够覆盖（≥4000）');
  assert.ok(fit.distance < 4300, '余量克制，不应过度推远');
  assert.ok(covers(fit), '视锥需覆盖包围盒');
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
  assert.ok(covers(fit));
});

test('margin 被钳制在 1.15–1.4 区间', () => {
  const low = fitCamera(bedNodes, [], { margin: 0.5 });
  const high = fitCamera(bedNodes, [], { margin: 2 });
  assert.equal(low.margin, 1.15);
  assert.equal(high.margin, 1.4);
});

test('空场景不抛错，包围盒归零', () => {
  const box = boundingBox([], []);
  assert.deepEqual(box.span, [0, 0, 0]);
  assert.deepEqual(box.center, [0, 0, 0]);
});
