// 板材下料排版（仅展示排版，不替代施工复核）。
// 板材规格默认 1220×2440，锯缝 6mm，边距 12mm；每张板维护自己的自由矩形，优先填满已有板。

export function packPanels(panels, opts = {}) {
  const SW = opts.sheetW || 1220;
  const SH = opts.sheetH || 2440;
  const GAP = opts.gap || 6;
  const M = opts.margin || 12;

  const pieces = [];
  panels.forEach((p) => {
    for (let i = 0; i < (p.qty || 1); i++) pieces.push({ ...p, copy: i + 1 });
  });
  pieces.sort((a, b) => Math.max(b.w, b.h) - Math.max(a.w, a.h));

  const sheets = [];
  function newSheet() {
    const s = { w: SW, h: SH, pieces: [], free: [{ x: M, y: M, w: SW - 2 * M, h: SH - 2 * M }] };
    sheets.push(s);
    return s;
  }
  newSheet();

  for (const pc of pieces) {
    const options = [
      { w: pc.w, h: pc.h, rot: 0 },
      { w: pc.h, h: pc.w, rot: 90 },
    ].filter((o) => o.w <= SW - 2 * M && o.h <= SH - 2 * M);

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
    if (!done) {
      const s = newSheet();
      s.pieces.push({ ...pc, x: M, y: M, w: pc.w, h: pc.h, rot: 0, over: true });
    }
  }

  const pieceArea = pieces.reduce((sum, p) => sum + p.w * p.h, 0);
  const util = pieceArea / (sheets.length * SW * SH);
  return { sheets, SW, SH, M, GAP, util, count: pieces.length };
}

function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// 竖排（1220 宽、2440 高）；屏幕上横向滚动，打印时每张一页。
export function cutlistSVG(packed, opts = {}) {
  const maxW = opts.width || 320;
  const scale = maxW / packed.SW;

  return packed.sheets.map((s, idx) => {
    const rects = s.pieces.map((p) => {
      const x = (p.x * scale).toFixed(1);
      const y = (p.y * scale).toFixed(1);
      const w = (p.w * scale).toFixed(1);
      const h = (p.h * scale).toFixed(1);
      const fill = p.over ? '#f3c9c2' : idx % 2 ? '#ecd3ab' : '#e7c89b';
      const cx = parseFloat(x) + parseFloat(w) / 2;
      const cy = parseFloat(y) + parseFloat(h) / 2;
      const num = String(p.id || '');
      return (
        '<g><rect x="' + x + '" y="' + y + '" width="' + w + '" height="' + h +
        '" fill="' + fill + '" stroke="#7a5c36" stroke-width="0.9" rx="1.5"/>' +
        '<circle cx="' + cx.toFixed(1) + '" cy="' + cy.toFixed(1) + '" r="34" fill="#16181d" stroke="#fff" stroke-width="3"/>' +
        '<text x="' + cx.toFixed(1) + '" y="' + (cy + 8).toFixed(1) + '" text-anchor="middle" font-size="24" font-weight="700" fill="#fff" font-family="inherit">' + esc(num) + '</text>' +
        (p.rot ? '<text x="' + (parseFloat(x) + parseFloat(w) - 8).toFixed(1) + '" y="' + (parseFloat(y) + 22).toFixed(1) +
        '" font-size="16" text-anchor="end" fill="#8a6a42" font-family="inherit">↻</text>' : '') +
        '</g>'
      );
    }).join('');

    return (
      '<figure class="sheet">' +
      '<figcaption><b>板 ' + (idx + 1) + '</b><span>' + packed.SW + '×' + packed.SH + ' · 锯缝 ' + packed.GAP + 'mm</span></figcaption>' +
      '<svg viewBox="0 0 ' + packed.SW + ' ' + packed.SH + '" width="100%" style="max-width:' + maxW + 'px" role="img" aria-label="第 ' + (idx + 1) + ' 张板下料图">' +
      '<rect x="0" y="0" width="' + packed.SW + '" height="' + packed.SH + '" fill="#fbf7ef" stroke="#5b6472" stroke-width="1.5" rx="3"/>' +
      '<rect x="' + packed.M + '" y="' + packed.M + '" width="' + (packed.SW - 2 * packed.M) + '" height="' + (packed.SH - 2 * packed.M) +
      '" fill="none" stroke="#b9ae98" stroke-width="1" stroke-dasharray="6 5"/>' +
      rects +
      '</svg></figure>'
    );
  }).join('');
}
