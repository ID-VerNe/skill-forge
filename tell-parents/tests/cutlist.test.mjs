import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { packPanels, cutlistSVG, cutlistConclusion, labelForPiece } from '../lib/cutlist.mjs';

const design = JSON.parse(fs.readFileSync(new URL('../projects/camper/design.json', import.meta.url), 'utf8'));

const allPieces = (packed) => packed.sheets.flatMap((s) => s.pieces);

function inBounds(p, packed) {
  return (
    p.x >= packed.M - 1e-6 &&
    p.y >= packed.M - 1e-6 &&
    p.x + p.w <= packed.SW - packed.M + 1e-6 &&
    p.y + p.h <= packed.SH - packed.M + 1e-6
  );
}

function labelCenter(lb) {
  return lb.leader ? { x: lb.lx, y: lb.ly } : { x: lb.cx, y: lb.cy };
}

function labelsForSheet(sheet, packed) {
  let slot = 0;
  return sheet.pieces
    .filter((p) => !p.over)
    .map((p) => {
      const lb = labelForPiece(p, packed, { slot: slot });
      if (lb.leader) slot++;
      return lb;
    });
}

function assertLabelsNoOverlap(packed) {
  for (const s of packed.sheets) {
    const lbs = labelsForSheet(s, packed);
    for (let i = 0; i < lbs.length; i++) {
      for (let j = i + 1; j < lbs.length; j++) {
        const a = labelCenter(lbs[i]);
        const b = labelCenter(lbs[j]);
        const d = Math.hypot(a.x - b.x, a.y - b.y);
        assert.ok(
          d >= lbs[i].r + lbs[j].r - 1e-6,
          `编号圆重叠: d=${d.toFixed(1)} r=${lbs[i].r}+${lbs[j].r}`
        );
      }
    }
  }
}

test('正常组（camper panels）：全部在板内、无 warning、util 正确、编号不重叠', () => {
  const packed = packPanels(design.panels);
  assert.equal(packed.warnings.length, 0);
  const totalQty = design.panels.reduce((s, p) => s + (p.qty || 1), 0);
  assert.equal(packed.count, totalQty);

  for (const p of allPieces(packed)) {
    assert.ok(inBounds(p, packed), `${p.id} 越界: x=${p.x} y=${p.y} w=${p.w} h=${p.h}`);
  }

  const placed = allPieces(packed).filter((p) => !p.over);
  const area = placed.reduce((s, p) => s + p.w * p.h, 0);
  const sheetsUsed = packed.sheets.filter((s) => s.pieces.some((p) => !p.over)).length;
  assert.ok(Math.abs(packed.util - area / (sheetsUsed * packed.SW * packed.SH)) < 1e-9);
  assert.ok(packed.util > 0 && packed.util < 1);

  assertLabelsNoOverlap(packed);
});

test('#104: SVG 坐标全程 mm，viewBox 与板面一致，不再二次缩放', () => {
  const packed = packPanels(design.panels);
  const svg = cutlistSVG(packed, { width: 320 });
  assert.match(svg, /viewBox="0 0 1220 2440"/);
  const p = allPieces(packed).find((x) => !x.over);
  assert.ok(svg.includes('x="' + p.x + '"'), 'rect x 应为 mm 原值，不应再乘 scale');
  assert.ok(svg.includes('width="' + p.w + '"'), 'rect width 应为 mm 原值');
});

test('小件组（60×40×10）：引线标注、在板内、编号不重叠', () => {
  const panels = Array.from({ length: 10 }, (_, i) => ({
    id: 'S' + (i + 1),
    name: '小件' + (i + 1),
    w: 60,
    h: 40,
    qty: 1,
  }));
  const packed = packPanels(panels);
  assert.equal(packed.warnings.length, 0);
  assert.equal(packed.count, 10);

  for (const p of allPieces(packed)) {
    assert.ok(inBounds(p, packed));
    const lb = labelForPiece(p, packed);
    assert.equal(lb.leader, true, `${p.id} 短边 ≤100mm 应走引线标注`);
    assert.ok(lb.lx >= packed.M - lb.r - 1e-6 && lb.lx <= packed.SW - packed.M + lb.r + 1e-6);
    assert.ok(lb.ly >= packed.M - lb.r - 1e-6 && lb.ly <= packed.SH - packed.M + lb.r + 1e-6);
  }
  assertLabelsNoOverlap(packed);
});

test('超大件（1400×1500）：记 warning、占位框不越界、红标文案、结论句分流', () => {
  const packed = packPanels([{ id: 'X1', name: '超大板', w: 1400, h: 1500, qty: 1 }]);
  assert.equal(packed.warnings.length, 1);
  const w = packed.warnings[0];
  assert.equal(w.id, 'X1');
  assert.equal(w.w, 1400);
  assert.equal(w.h, 1500);
  assert.match(w.reason, /拼板|拆件/);

  const p = allPieces(packed)[0];
  assert.equal(p.over, true);
  assert.ok(inBounds(p, packed), '超大件占位框不允许画到板外');

  const svg = cutlistSVG(packed);
  assert.ok(svg.includes('需拼板/拆件'));
  assert.ok(svg.includes('1400×1500mm'));

  const concl = cutlistConclusion(packed);
  assert.equal(concl.hasWarning, true);
  assert.ok(concl.text.includes('需要拼板/拆件'));
  assert.ok(!concl.text.includes('按这个图下料'));
});

test('结论句：无 warning 保留原句；有 warning 不再出现“按这个图下料”', () => {
  const ok = packPanels(design.panels);
  const cOk = cutlistConclusion(ok);
  assert.equal(cOk.hasWarning, false);
  assert.ok(cOk.text.includes('按这个图下料'));

  const bad = packPanels([{ id: 'X1', name: '超大板', w: 1400, h: 1500, qty: 1 }]);
  const cBad = cutlistConclusion(bad);
  assert.ok(!cBad.text.includes('按这个图下料'));
});

test('3-poles e2e 回归：9 件全在板内，压布条走引线，编号不重叠', () => {
  // 数据复制自 tests/tell-parents-e2e/3-poles/projects/poles/design.json 的 panels 数组
  const panels = [
    { id: 'P1', name: '收纳盒底板', w: 300, h: 200, qty: 1, material: '3mm 胶合板' },
    { id: 'P2', name: '收纳盒侧板', w: 300, h: 120, qty: 2, material: '3mm 胶合板' },
    { id: 'P3', name: '收纳盒端板', w: 200, h: 120, qty: 2, material: '3mm 胶合板' },
    { id: 'P4', name: '压布条', w: 280, h: 25, qty: 4, material: '25mm 尼龙织带（裁剪）' },
  ];
  const packed = packPanels(panels);
  assert.equal(packed.warnings.length, 0);
  assert.equal(packed.count, 9);

  for (const p of allPieces(packed)) {
    assert.ok(inBounds(p, packed), `${p.id} 越界`);
  }
  const strips = allPieces(packed).filter((p) => p.id === 'P4');
  assert.equal(strips.length, 4);
  for (const s of strips) assert.equal(labelForPiece(s, packed).leader, true);

  assertLabelsNoOverlap(packed);
});

test('D1: 正常件不落到红标板上，红标标签不被遮挡', () => {
  // 复现序列：1000×2000 → 1400×1500 → 900×700 → 500×500
  const panels = [
    { id: 'N1', name: '大板', w: 1000, h: 2000, qty: 1 },
    { id: 'X1', name: '超大板', w: 1400, h: 1500, qty: 1 },
    { id: 'N2', name: '中板', w: 900, h: 700, qty: 1 },
    { id: 'N3', name: '中方', w: 500, h: 500, qty: 1 },
  ];
  const packed = packPanels(panels);
  assert.equal(packed.warnings.length, 1);
  assert.equal(packed.warnings[0].id, 'X1');

  const overSheets = packed.sheets.filter((s) => s.pieces.some((p) => p.over));
  const normalSheets = packed.sheets.filter((s) => !s.pieces.some((p) => p.over));
  assert.equal(overSheets.length, 1);

  // 红标板上只能有 over 件，正常件不得排上来盖住红标
  for (const p of overSheets.flatMap((s) => s.pieces)) {
    assert.equal(p.over, true, `${p.id} 不应落在红标板上`);
  }
  const normalOnOver = overSheets.flatMap((s) => s.pieces).filter((p) => !p.over);
  assert.equal(normalOnOver.length, 0);

  const normal = normalSheets.flatMap((s) => s.pieces);
  assert.equal(normal.length, 3);
  for (const p of allPieces(packed)) assert.ok(inBounds(p, packed), `${p.id} 越界`);

  const svg = cutlistSVG(packed);
  assert.ok(svg.includes('需拼板/拆件'));
  assert.ok(svg.includes('X1 · 1400×1500mm'));
});

test('D2: 全超大件场景不渲染空白板', () => {
  const packed = packPanels([
    { id: 'X1', name: '超大板 A', w: 1400, h: 1500, qty: 1 },
    { id: 'X2', name: '超大板 B', w: 1300, h: 1300, qty: 1 },
  ]);
  assert.equal(packed.warnings.length, 2);
  assert.equal(packed.sheets.length, 2);

  const svg = cutlistSVG(packed);
  const figures = (svg.match(/<figure class="sheet">/g) || []).length;
  assert.equal(figures, 2, '预建空板不应渲染成空白 figure');
});
