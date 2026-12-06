// 等轴测 SVG 渲染：服务端生成，用于打印、WebGL 失败兜底和截图自检。
// 世界坐标 mm，y 向上；x 向右前、z 向左前。

const COS = Math.sqrt(3) / 2;
const SIN = 0.5;

export function project(p) {
  return [(p[0] - p[2]) * COS, (p[0] + p[2]) * SIN - p[1]];
}

function shade(hex, f) {
  const h = hex.replace('#', '');
  const r = Math.min(255, Math.round(parseInt(h.slice(0, 2), 16) * f));
  const g = Math.min(255, Math.round(parseInt(h.slice(2, 4), 16) * f));
  const b = Math.min(255, Math.round(parseInt(h.slice(4, 6), 16) * f));
  return '#' + [r, g, b].map((v) => v.toString(16).padStart(2, '0')).join('');
}

function bboxOf(node) {
  const [sx, sy, sz] = node.size;
  const [x, y, z] = node.pos;
  if (node.type === 'cyl') {
    const r = sx;
    return { x0: x - r, x1: x + r, y0: y - sy / 2, y1: y + sy / 2, z0: z - r, z1: z + r };
  }
  return { x0: x - sx / 2, x1: x + sx / 2, y0: y - sy / 2, y1: y + sy / 2, z0: z - sz / 2, z1: z + sz / 2 };
}

function poly(points, fill, stroke) {
  return (
    '<polygon points="' +
    points.map((p) => p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' ') +
    '" fill="' + fill + '" stroke="' + stroke + '" stroke-width="0.8" stroke-linejoin="round"/>'
  );
}

export function isoSVG(nodes, anchors = [], opts = {}) {
  const width = opts.width || 1120;
  const height = opts.height || 660;
  const pad = opts.pad || 46;
  const stroke = opts.stroke || 'rgba(20,24,31,0.22)';

  // 投影包围盒
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  const boxes = nodes.map((n) => {
    const b = bboxOf(n);
    const corners = [];
    for (const x of [b.x0, b.x1]) for (const y of [b.y0, b.y1]) for (const z of [b.z0, b.z1]) corners.push(project([x, y, z]));
    corners.forEach((c) => {
      minX = Math.min(minX, c[0]); maxX = Math.max(maxX, c[0]);
      minY = Math.min(minY, c[1]); maxY = Math.max(maxY, c[1]);
    });
    return b;
  });

  const anchorPts = anchors.map((a) => {
    const node = nodes.find((n) => n.id === a.node);
    const base = node ? node.pos : [0, 0, 0];
    const pt = project([base[0] + a.offset[0], base[1] + a.offset[1], base[2] + a.offset[2]]);
    minX = Math.min(minX, pt[0]); maxX = Math.max(maxX, pt[0]);
    minY = Math.min(minY, pt[1]); maxY = Math.max(maxY, pt[1]);
    return { ...a, pt };
  });

  const spanX = Math.max(maxX - minX, 1);
  const spanY = Math.max(maxY - minY, 1);
  const scale = Math.min((width - pad * 2) / spanX, (height - pad * 2) / spanY);
  const ox = (width - spanX * scale) / 2 - minX * scale;
  const oy = (height - spanY * scale) / 2 - minY * scale;
  const T = (p) => [p[0] * scale + ox, p[1] * scale + oy];

  const parts = [];

  // 地面投影阴影
  const groundPts = [];
  for (const x of [-1, 1]) for (const z of [-1, 1]) {
    const b = boxes[0];
    const halfX = Math.max(...boxes.map((bb) => Math.abs(bb.x0)), 0) || 0;
    const halfZ = Math.max(...boxes.map((bb) => Math.abs(bb.z0)), 0) || 0;
    groundPts.push(project([x * halfX, 0, z * halfZ]));
  }
  if (groundPts.length) {
    const g = groundPts.map(T);
    parts.push(
      '<polygon points="' + g.map((p) => p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' ') +
      '" fill="rgba(20,24,31,0.05)" stroke="none"/>'
    );
  }

  // 远到近排序
  const ordered = nodes
    .map((n, i) => ({ n, i, d: n.pos[0] + n.pos[1] + n.pos[2] }))
    .sort((a, b) => a.d - b.d);

  for (const { n } of ordered) {
    const b = bboxOf(n);
    if (n.type === 'cyl') {
      const r = n.size[0];
      const cx = (b.x0 + b.x1) / 2, cz = (b.z0 + b.z1) / 2;
      const top = project([cx, b.y1, cz]);
      const t = T(top);
      const rx = r * COS * Math.SQRT2 * scale;
      const ry = r * SIN * Math.SQRT2 * scale;
      const h = (b.y1 - b.y0) * scale;
      parts.push('<rect x="' + (t[0] - rx) + '" y="' + t[1] + '" width="' + rx * 2 + '" height="' + h + '" fill="' + shade(n.color, 0.82) + '" stroke="' + stroke + '"/>');
      parts.push('<ellipse cx="' + t[0] + '" cy="' + t[1] + '" rx="' + rx + '" ry="' + ry + '" fill="' + shade(n.color, 1.12) + '" stroke="' + stroke + '"/>');
      continue;
    }
    const top = T(project([b.x0, b.y1, b.z0]));
    const top2 = T(project([b.x1, b.y1, b.z0]));
    const top3 = T(project([b.x1, b.y1, b.z1]));
    const top4 = T(project([b.x0, b.y1, b.z1]));
    const bot = T(project([b.x1, b.y0, b.z0]));
    const bot2 = T(project([b.x1, b.y0, b.z1]));
    const bot3 = T(project([b.x0, b.y0, b.z1]));
    parts.push(poly([top, top2, top3, top4], shade(n.color, 1.16), stroke));
    parts.push(poly([top2, bot, bot2, top3], shade(n.color, 0.86), stroke));
    parts.push(poly([top4, top3, bot2, bot3], shade(n.color, 0.72), stroke));
  }

  // 锚点圆标
  for (const a of anchorPts) {
    const t = T(a.pt);
    parts.push(
      '<g class="amk">' +
      '<circle cx="' + t[0].toFixed(1) + '" cy="' + t[1].toFixed(1) + '" r="22" fill="#16181d" stroke="#ffffff" stroke-width="2.5"/>' +
      '<text x="' + t[0].toFixed(1) + '" y="' + (t[1] + 7).toFixed(1) + '" text-anchor="middle" font-size="20" font-weight="700" fill="#ffffff" font-family="inherit">' + a.num + '</text>' +
      '</g>'
    );
  }

  return (
    '<svg class="iso" viewBox="0 0 ' + width + ' ' + height + '" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="模型等轴测图">' +
    parts.join('') +
    '</svg>'
  );
}
