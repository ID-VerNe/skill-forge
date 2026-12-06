// 板材下料排版（仅展示排版，不替代施工复核）。
// 板材规格默认 1220×2440，锯缝 6mm，边距 12mm；每张板维护自己的自由矩形，优先填满已有板。
// 坐标系全程 mm：SVG viewBox 与之一致，渲染层不再二次缩放。

export function packPanels(panels, opts = {}) {
  const SW = opts.sheetW || 1220;
  const SH = opts.sheetH || 2440;
  const GAP = opts.gap || 6;
  const M = opts.margin || 12;
  const availW = SW - 2 * M;
  const availH = SH - 2 * M;

  const pieces = [];
  panels.forEach((p) => {
    for (let i = 0; i < (p.qty || 1); i++) pieces.push({ ...p, copy: i + 1 });
  });
  pieces.sort((a, b) => Math.max(b.w, b.h) - Math.max(a.w, a.h));

  const sheets = [];
  const warnings = [];
  function newSheet() {
    const s = { w: SW, h: SH, pieces: [], free: [{ x: M, y: M, w: availW, h: availH }] };
    sheets.push(s);
    return s;
  }
  newSheet();

  const fits = (o) => o.w <= availW && o.h <= availH;

  // 超大件硬校验：两个朝向都放不进可用板面 → 记 warning，板内红标占位，绝不画到板外。
  function markOver(pc, reason) {
    warnings.push({ id: pc.id, name: pc.name, w: pc.w, h: pc.h, reason });
    const s = newSheet();
    s.pieces.push({
      ...pc,
      x: M,
      y: M,
      w: Math.min(pc.w, availW),
      h: Math.min(pc.h, availH),
      rot: 0,
      over: true,
      rawW: pc.w,
      rawH: pc.h,
    });
    // 红标板不预留自由空间：后续正常件不得排上来盖住“需拼板/拆件”标签。
    s.free = [];
  }

  for (const pc of pieces) {
    const options = [
      { w: pc.w, h: pc.h, rot: 0 },
      { w: pc.h, h: pc.w, rot: 90 },
    ].filter(fits);

    if (options.length === 0) {
      markOver(pc, '任一方向超过可用板面 ' + availW + '×' + availH + 'mm，需拼板/拆件');
      continue;
    }

    let done = false;
    for (let attempt = 0; attempt < 2 && !done; attempt++) {
      let best = null;
      sheets.forEach((s, si) => {
        s.free.forEach((r, ri) => {
          for (const o of options) {
            if (o.w <= r.w && o.h <= r.h) {
              const score = (r.w * r.h - o.w * o.h) + si * 200000;
              if (!best || score < best.score) best = { s, si, ri, r, o, score };
            }
          }
        });
      });
      if (best) {
        const { s, ri, r, o } = best;
        s.pieces.push({ ...pc, x: r.x, y: r.y, w: o.w, h: o.h, rot: o.rot });
        s.free.splice(ri, 1);
        const rightW = r.w - o.w - GAP;
        const bottomH = r.h - o.h - GAP;
        if (rightW > 40) s.free.push({ x: r.x + o.w + GAP, y: r.y, w: rightW, h: o.h });
        if (bottomH > 40) s.free.push({ x: r.x, y: r.y + o.h + GAP, w: r.w, h: bottomH });
        done = true;
      } else if (attempt === 0) {
        newSheet();
      }
    }
    // 防御：新板空闲区必然能放下已通过 avail 校验的件；仍放不下时记 warning，不越界。
    if (!done) markOver(pc, '现有板面排不下（可用 ' + availW + '×' + availH + 'mm），需拼板/拆件');
  }

  // 丢弃没有任何料件的空板（全超大件场景下首张预建板不会落料，避免渲染成空白 figure）。
  const usedSheets = sheets.filter((s) => s.pieces.length > 0);
  const placed = usedSheets.flatMap((s) => s.pieces).filter((p) => !p.over);
  const pieceArea = placed.reduce((sum, p) => sum + p.w * p.h, 0);
  const sheetsUsed = Math.max(1, usedSheets.filter((s) => s.pieces.some((p) => !p.over)).length);
  const util = pieceArea / (sheetsUsed * SW * SH);

  return { sheets: usedSheets, SW, SH, M, GAP, availW, availH, util, count: pieces.length, warnings };
}

function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// 下料页结论句：有超大件/排不下的 warning 时，改写为拼板/拆件提示，不再写“按这个图下料”。
export function cutlistConclusion(packed) {
  if (packed.warnings.length) {
    return {
      hasWarning: true,
      text: '有 ' + packed.warnings.length + ' 件需要拼板/拆件，先看红标再下料。',
      note:
        '红标件：' +
        packed.warnings.map((w) => w.id + '（' + w.name + ' ' + w.w + '×' + w.h + 'mm）').join('、') +
        '；' + packed.warnings.map((w) => w.reason).join('；'),
    };
  }
  return {
    hasWarning: false,
    text: packed.sheets.length + ' 张 1220×2440 板，利用率约 ' + Math.round(packed.util * 100) + '%，按这个图下料。',
    note: '锯缝已按 ' + packed.GAP + 'mm 预留，边缘留 ' + packed.M + 'mm 修边；张数与利用率由本页排版自动算出，买板按整数张买。',
  };
}

// 编号标注几何（mm 坐标系）：圆心、半径、字号；小件走引线标注。渲染与测试共用。
// opts.slot：同板引线标签在右侧标签列中的槽位（纵向错开，避免编号互相压叠）。
export function labelForPiece(p, packed, opts = {}) {
  const cx = p.x + p.w / 2;
  const cy = p.y + p.h / 2;
  const short = Math.min(p.w, p.h);
  const r = Math.round(Math.min(Math.max(short * 0.2, 18), 55));
  const fs = Math.round(Math.min(Math.max(r * 1.1, 16), 34));

  if (p.over || short > 100) {
    return { cx, cy, r, fs, leader: false };
  }

  // 小件（短边 ≤100mm）：编号排到板面右侧标签列，按槽位纵向错开，引线指回料块右缘。
  const slot = opts.slot ?? 0;
  const pitch = 2 * r + 8;
  const lx = packed.SW - packed.M - r;
  const ly = Math.min(packed.SH - packed.M - r, packed.M + r + slot * pitch);
  const tx = p.x + p.w;
  const ty = cy;
  return { cx, cy, r, fs, leader: true, lx, ly, tx, ty };
}

// 竖排（1220 宽、2440 高）；屏幕上横向滚动，打印时每张一页。
export function cutlistSVG(packed, opts = {}) {
  const maxW = opts.width || 320;

  return packed.sheets.map((s, idx) => {
    let leaderSlot = 0;
    const rects = s.pieces.map((p) => {
      const num = String(p.id || '');
      const lb = labelForPiece(p, packed, { slot: leaderSlot });
      if (lb.leader) leaderSlot++;
      const fill = p.over ? '#f3c9c2' : idx % 2 ? '#ecd3ab' : '#e7c89b';
      const stroke = p.over ? '#c0392b' : '#7a5c36';
      const dash = p.over ? ' stroke-dasharray="8 5"' : '';

      let out =
        '<g><rect x="' + p.x + '" y="' + p.y + '" width="' + p.w + '" height="' + p.h +
        '" fill="' + fill + '" stroke="' + stroke + '" stroke-width="1.5" rx="1.5"' + dash + '/>';

      if (p.over) {
        // 红标：需拼板/拆件 + 真实尺寸；占位框已钳制在可用区域内。
        const realW = p.rawW ?? p.w;
        const realH = p.rawH ?? p.h;
        const ty = p.y + Math.min(p.h / 2, 56);
        out +=
          '<text x="' + (p.x + 16) + '" y="' + ty + '" font-size="26" font-weight="700" fill="#c0392b" font-family="inherit">需拼板/拆件</text>' +
          '<text x="' + (p.x + 16) + '" y="' + (ty + 30) + '" font-size="18" fill="#8a4a42" font-family="inherit">' +
          esc(num) + ' · ' + realW + '×' + realH + 'mm</text>';
      } else if (lb.leader) {
        out +=
          '<line x1="' + lb.lx + '" y1="' + lb.ly + '" x2="' + lb.tx + '" y2="' + lb.ty +
          '" stroke="#16181d" stroke-width="1" />' +
          '<circle cx="' + lb.lx + '" cy="' + lb.ly + '" r="' + lb.r + '" fill="#16181d" stroke="#fff" stroke-width="3"/>' +
          '<text x="' + lb.lx + '" y="' + (lb.ly + lb.fs * 0.35).toFixed(1) + '" text-anchor="middle" font-size="' + lb.fs +
          '" font-weight="700" fill="#fff" font-family="inherit">' + esc(num) + '</text>';
      } else {
        out +=
          '<circle cx="' + lb.cx.toFixed(1) + '" cy="' + lb.cy.toFixed(1) + '" r="' + lb.r +
          '" fill="#16181d" stroke="#fff" stroke-width="3"/>' +
          '<text x="' + lb.cx.toFixed(1) + '" y="' + (lb.cy + lb.fs * 0.35).toFixed(1) + '" text-anchor="middle" font-size="' + lb.fs +
          '" font-weight="700" fill="#fff" font-family="inherit">' + esc(num) + '</text>';
      }

      if (p.rot && !p.over) {
        out += '<text x="' + (p.x + p.w - 8) + '" y="' + (p.y + 22) +
          '" font-size="16" text-anchor="end" fill="#8a6a42" font-family="inherit">↻</text>';
      }
      out += '</g>';
      return out;
    }).join('');

    return (
      '<figure class="sheet">' +
      '<figcaption><b>板 ' + (idx + 1) + '</b><span>' + packed.SW + '×' + packed.SH + ' · 锯缝 ' + packed.GAP + 'mm</span></figcaption>' +
      '<svg viewBox="0 0 ' + packed.SW + ' ' + packed.SH + '" width="100%" style="max-width:' + maxW + 'px" role="img" aria-label="第 ' + (idx + 1) + ' 张板下料图">' +
      '<rect x="0" y="0" width="' + packed.SW + '" height="' + packed.SH + '" fill="#fbf7ef" stroke="#5b6472" stroke-width="1.5" rx="3"/>' +
      '<rect x="' + packed.M + '" y="' + packed.M + '" width="' + packed.availW + '" height="' + packed.availH +
      '" fill="none" stroke="#b9ae98" stroke-width="1" stroke-dasharray="6 5"/>' +
      rects +
      '</svg></figure>'
    );
  }).join('');
}
