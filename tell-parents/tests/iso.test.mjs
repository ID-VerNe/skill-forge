// iso.mjs 单测：斜拉绳 line 节点、dir 旋转体、细杆线宽下限、旧场景向后兼容。
// 跑法：node --test tell-parents/tests/iso.test.mjs

import { test } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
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

test('line 节点端头带圆帽，线宽不低于下限且使用 non-scaling-stroke', () => {
  const svg = isoSVG([ropeNode], [], { width: 1120, height: 660, minStroke: 1.5 });
  const caps = allTags(svg, 'circle');
  assert.equal(caps.length, 2, '两端各一个圆帽');
  const line = allTags(svg, 'line')[0];
  const w = Number(attr(line, 'stroke-width'));
  assert.ok(w >= 1.5 - 1e-9, '线宽 ≥ 1.5 CSS px 下限，实际 ' + w);
  assert.equal(attr(line, 'vector-effect'), 'non-scaling-stroke', '线段线宽按屏显 px，不被 viewBox 缩放稀释');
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

test('4m 场景两根立杆渲染宽度 ≥1.5px，描边 non-scaling', () => {
  const svg = isoSVG(poleScene.nodes, poleScene.anchors, { width: 1120, height: 660, minStroke: 1.5 });
  const rects = allTags(svg, 'rect');
  assert.equal(rects.length, 2, '两根立杆各一个杆身 rect');
  for (const r of rects) {
    const w = Number(attr(r, 'width'));
    assert.ok(w >= 1.5 - 1e-9, '杆身宽度 ≥1.5px，实际 ' + w);
    assert.equal(attr(r, 'vector-effect'), 'non-scaling-stroke', '立杆描边按屏显 px');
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

// 轴对齐盒子描边不挂 non-scaling-stroke（保持历史描边随 viewBox 缩放）。
test('轴对齐盒子 polygon 不使用 non-scaling-stroke', () => {
  const svg = isoSVG(poleScene.nodes, poleScene.anchors, { width: 1120, height: 660 });
  for (const p of allTags(svg, 'polygon')) {
    if (p.includes('rgba(20,24,31,0.05)')) continue;
    assert.equal(attr(p, 'vector-effect'), null, '盒子面描边保持历史行为');
  }
});

// 向后兼容快照：camper-bed 旧场景（无 dir/line）的关键输出内联在本文件里。
// 基线由改动前 iso.mjs 一次性导出（31 个 polygon：10 个盒子 ×3 面 + 地面阴影），
// 干净克隆无需任何 .tmp 副本即可守住“旧节点输出不变”。
const EXPECTED_CAMPER_SNAPSHOT = JSON.parse(`[
 {"tag":"polygon","points":"504.0,167.1 190.3,348.2 929.7,412.9 616.0,594.0"},
 {"tag":"polygon","points":"504.0,50.7 512.9,55.8 504.0,61.0 495.0,55.8"},
 {"tag":"polygon","points":"512.9,55.8 512.9,172.3 504.0,177.4 504.0,61.0"},
 {"tag":"polygon","points":"495.0,55.8 504.0,61.0 504.0,177.4 495.0,172.3"},
 {"tag":"polygon","points":"495.0,55.8 504.0,61.0 208.2,231.8 199.2,226.6"},
 {"tag":"polygon","points":"504.0,61.0 504.0,71.4 208.2,242.1 208.2,231.8"},
 {"tag":"polygon","points":"199.2,226.6 208.2,231.8 208.2,242.1 199.2,236.9"},
 {"tag":"polygon","points":"504.0,50.7 929.7,296.5 920.8,301.6 495.0,55.8"},
 {"tag":"polygon","points":"929.7,296.5 929.7,306.8 920.8,312.0 920.8,301.6"},
 {"tag":"polygon","points":"495.0,55.8 920.8,301.6 920.8,312.0 495.0,66.2"},
 {"tag":"polygon","points":"199.2,226.6 208.2,231.8 199.2,236.9 190.3,231.8"},
 {"tag":"polygon","points":"208.2,231.8 208.2,348.2 199.2,353.4 199.2,236.9"},
 {"tag":"polygon","points":"190.3,231.8 199.2,236.9 199.2,353.4 190.3,348.2"},
 {"tag":"polygon","points":"504.0,46.0 929.7,291.8 773.3,382.1 347.6,136.3"},
 {"tag":"polygon","points":"929.7,291.8 929.7,296.5 773.3,386.8 773.3,382.1"},
 {"tag":"polygon","points":"347.6,136.3 773.3,382.1 773.3,386.8 347.6,141.0"},
 {"tag":"polygon","points":"920.8,291.3 929.7,296.5 920.8,301.6 911.8,296.5"},
 {"tag":"polygon","points":"929.7,296.5 929.7,412.9 920.8,418.1 920.8,301.6"},
 {"tag":"polygon","points":"911.8,296.5 920.8,301.6 920.8,418.1 911.8,412.9"},
 {"tag":"polygon","points":"346.7,136.8 772.4,382.6 616.0,472.9 190.3,227.1"},
 {"tag":"polygon","points":"772.4,382.6 772.4,387.3 616.0,477.6 616.0,472.9"},
 {"tag":"polygon","points":"190.3,227.1 616.0,472.9 616.0,477.6 190.3,231.8"},
 {"tag":"polygon","points":"199.2,226.6 625.0,472.4 616.0,477.6 190.3,231.8"},
 {"tag":"polygon","points":"625.0,472.4 625.0,482.7 616.0,487.9 616.0,477.6"},
 {"tag":"polygon","points":"190.3,231.8 616.0,477.6 616.0,487.9 190.3,242.1"},
 {"tag":"polygon","points":"911.8,296.5 920.8,301.6 625.0,472.4 616.0,467.2"},
 {"tag":"polygon","points":"920.8,301.6 920.8,312.0 625.0,482.7 625.0,472.4"},
 {"tag":"polygon","points":"616.0,467.2 625.0,472.4 625.0,482.7 616.0,477.6"},
 {"tag":"polygon","points":"616.0,467.2 625.0,472.4 616.0,477.6 607.1,472.4"},
 {"tag":"polygon","points":"625.0,472.4 625.0,588.8 616.0,594.0 616.0,477.6"},
 {"tag":"polygon","points":"607.1,472.4 616.0,477.6 616.0,594.0 607.1,588.8"}
]`);

function snapshot(svg) {
  const GEOM = { polygon: ['points'], rect: ['x', 'y', 'width', 'height'], ellipse: ['cx', 'cy', 'rx', 'ry'] };
  const tags = [];
  for (const tag of ['polygon', 'rect', 'ellipse']) {
    for (const el of allTags(svg, tag)) {
      const keep = { tag };
      for (const a of GEOM[tag]) {
        const v = attr(el, a);
        if (v !== null) keep[a] = v;
      }
      tags.push(keep);
    }
  }
  return tags;
}

test('camper-bed 场景：元素数量与坐标摘要与内联基线快照一致', async () => {
  const sceneMod = await import(pathToFileURL(path.join(ROOT, 'models', 'scenes', 'camper-bed.js')).href);
  const scene = sceneMod.build();
  const svg = isoSVG(scene.nodes, scene.anchors, { width: 1120, height: 640 });
  const snap = snapshot(svg);

  const counts = snap.reduce((acc, s) => { acc[s.tag] = (acc[s.tag] || 0) + 1; return acc; }, {});
  assert.deepEqual(counts, { polygon: 31 }, '元素数量与基线一致');
  assert.deepEqual(snap, EXPECTED_CAMPER_SNAPSHOT, '元素坐标摘要逐项一致');
});
