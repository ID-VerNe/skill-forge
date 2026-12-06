// 等轴测 SVG 渲染：服务端生成，用于打印、WebGL 失败兜底和截图自检。
// 世界坐标 mm，y 向上；x 向右前、z 向左前。
//
// 节点 schema（向后兼容）：
// - 既有：type 'box' / 'cyl'，pos 中心、size 截面与长度，行为与历史一致。
// - 新增 type 'line'：必填 from/to 两端点 [x,y,z]，可选 radius（绳径 mm，缺省 2），
//   输出一条两端带圆头的直线段；深度取两端点中点。
// - 既有 cyl/box 可选附加 dir:[dx,dy,dz]：轴线沿 dir（自动归一），静态图按投影
//   斜线段 + 端头圆帽绘制；深度取节点中心 pos。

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

function midpoint(a, b) {
  return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2];
}

function normalize(v) {
  const len = Math.hypot(v[0], v[1], v[2]) || 1;
  return [v[0] / len, v[1] / len, v[2] / len];
}

// 线段类节点（line 或带 dir 的旋转体）的端点/半径描述；轴对齐旧节点返回 null。
function nodeEndpoints(n) {
  if (n.type === 'line') {
    const r = n.radius ?? (n.size && n.size[0]) ?? 2;
    return { a: n.from, b: n.to, mid: midpoint(n.from, n.to), r };
  }
  if (n.dir) {
    const d = normalize(n.dir);
    const len = (n.size && n.size[1]) || Math.hypot(n.dir[0], n.dir[1], n.dir[2]);
    const half = [d[0] * len / 2, d[1] * len / 2, d[2] * len / 2];
    const a = [n.pos[0] - half[0], n.pos[1] - half[1], n.pos[2] - half[2]];
    const b = [n.pos[0] + half[0], n.pos[1] + half[1], n.pos[2] + half[2]];
    const r = n.type === 'cyl'
      ? n.size[0]
      : Math.min(n.size[0] ?? 0, n.size[2] ?? 0) / 2;
    return { a, b, mid: n.pos, r };
  }
  return null;
}

function bboxOf(node) {
  const ep = nodeEndpoints(node);
  if (ep) {
    const pts = [ep.a, ep.b];
    const x0 = Math.min(...pts.map((p) => p[0])), x1 = Math.max(...pts.map((p) => p[0]));
    const y0 = Math.min(...pts.map((p) => p[1])), y1 = Math.max(...pts.map((p) => p[1]));
    const z0 = Math.min(...pts.map((p) => p[2])), z1 = Math.max(...pts.map((p) => p[2]));
    return { x0, x1, y0, y1, z0, z1 };
  }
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

// 线段类构件：投影成一条圆头粗线，两端加圆帽；线宽按投影物理直径计算并设下限。
// vector-effect="non-scaling-stroke"：线宽按屏显 CSS px 给定，不随 viewBox 缩放稀释，
// 窄视口（390 宽）下细杆/拉绳仍可读；轴对齐盒子的描边不走这条路径。
function segmentParts(ep, T, scale, minStroke, color) {
  const A = T(project(ep.a));
  const B = T(project(ep.b));
  const w = Math.max(ep.r * 2 * scale, minStroke);
  const cap = w / 2;
  const fill = shade(color, 1);
  const parts = [];
  parts.push(
    '<line x1="' + A[0].toFixed(1) + '" y1="' + A[1].toFixed(1) +
    '" x2="' + B[0].toFixed(1) + '" y2="' + B[1].toFixed(1) +
    '" stroke="' + fill + '" stroke-width="' + w.toFixed(2) +
    '" stroke-linecap="round" vector-effect="non-scaling-stroke"/>'
  );
  parts.push('<circle cx="' + A[0].toFixed(1) + '" cy="' + A[1].toFixed(1) + '" r="' + cap.toFixed(2) + '" fill="' + fill + '"/>');
  parts.push('<circle cx="' + B[0].toFixed(1) + '" cy="' + B[1].toFixed(1) + '" r="' + cap.toFixed(2) + '" fill="' + fill + '"/>');
  return parts;
}

export function isoSVG(nodes, anchors = [], opts = {}) {
  const width = opts.width || 1120;
  const height = opts.height || 660;
  const pad = opts.pad || 46;
  const stroke = opts.stroke || 'rgba(20,24,31,0.22)';
  // 细构件线宽下限（屏显 CSS px；配合 non-scaling-stroke，窄视口不被 viewBox 缩放稀释）
  const minStroke = opts.minStroke ?? 1.5;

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
    const ep = node ? nodeEndpoints(node) : null;
    const base = node ? (ep ? ep.mid : node.pos) : [0, 0, 0];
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

  // 远到近排序（线段类取中点深度）
  const ordered = nodes
    .map((n, i) => {
      const ep = nodeEndpoints(n);
      const d = ep ? ep.mid[0] + ep.mid[1] + ep.mid[2] : n.pos[0] + n.pos[1] + n.pos[2];
      return { n, i, d };
    })
    .sort((a, b) => a.d - b.d);

  for (const { n } of ordered) {
    const ep = nodeEndpoints(n);
    if (ep) {
      segmentParts(ep, T, scale, minStroke, n.color || '#8a6a42').forEach((p) => parts.push(p));
      continue;
    }
    const b = bboxOf(n);
    if (n.type === 'cyl') {
      const r = n.size[0];
      const cx = (b.x0 + b.x1) / 2, cz = (b.z0 + b.z1) / 2;
      const top = project([cx, b.y1, cz]);
      const t = T(top);
      let rx = r * COS * Math.SQRT2 * scale;
      let ry = r * SIN * Math.SQRT2 * scale;
      // 细杆可见性：投影半径低于下限钳制，避免细杆在大图里消失。
      rx = Math.max(rx, minStroke / 2);
      ry = Math.max(ry, minStroke / 2);
      const h = (b.y1 - b.y0) * scale;
      parts.push('<rect x="' + (t[0] - rx) + '" y="' + t[1] + '" width="' + rx * 2 + '" height="' + h + '" fill="' + shade(n.color, 0.82) + '" stroke="' + stroke + '" vector-effect="non-scaling-stroke"/>');
      // 杆芯非缩放线段：窄视口下杆身填充被 viewBox 缩放稀释时，芯线仍保持 ≥minStroke 屏显 px。
      const tb = T(project([cx, b.y0, cz]));
      const coreW = Math.max(2 * r * scale, minStroke);
      parts.push('<line x1="' + t[0].toFixed(1) + '" y1="' + t[1].toFixed(1) + '" x2="' + tb[0].toFixed(1) + '" y2="' + tb[1].toFixed(1) + '" stroke="' + shade(n.color, 0.82) + '" stroke-width="' + coreW.toFixed(2) + '" stroke-linecap="round" vector-effect="non-scaling-stroke"/>');
      parts.push('<ellipse cx="' + t[0] + '" cy="' + t[1] + '" rx="' + rx + '" ry="' + ry + '" fill="' + shade(n.color, 1.12) + '" stroke="' + stroke + '" vector-effect="non-scaling-stroke"/>');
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
