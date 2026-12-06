// 相机取景自适应：按实际 theta/phi 方位建立相机基，把节点包围盒角点投影到
// 相机空间取 right/up 包络，再按 FOV 与视口反推保证全入画的距离。
// 世界坐标 mm，y 向上；FOV 为竖向视场角，视口与页面 stage（1120×640）一致。

export const FIT_DEFAULTS = {
  fov: 40, // 竖向 FOV（度），与 lib/client.mjs 的 PerspectiveCamera 一致
  viewport: { width: 1120, height: 640 },
  margin: 1.2, // 取景余量，允许区间 1.15–1.3
  minDistance: 2400, // 距离下限，避免小场景被推得过近
  theta: 38, // 方位角（度），与 client.mjs 默认一致
  phi: 55, // 仰角余量（度），elev = 90 - phi
};

function rad(deg) {
  return (deg * Math.PI) / 180;
}

function sub(a, b) { return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]; }
function dot(a, b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
function cross(a, b) {
  return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
}
function norm(a) {
  const l = Math.hypot(a[0], a[1], a[2]) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
}

// 相机基：与 client.mjs 的 applyCamera / lookAt 坐标系一致。
// dir 为 target→camera 单位方向；f 为前向；r 右；u 上。
export function cameraBasis(thetaDeg, phiDeg) {
  const theta = rad(thetaDeg);
  const elev = rad(90 - phiDeg);
  const ce = Math.cos(elev);
  const se = Math.sin(elev);
  const dir = norm([ce * Math.sin(theta), se, ce * Math.cos(theta)]);
  const up = [0, 1, 0];
  const r = norm(cross(dir, up));
  const u = cross(r, dir);
  const f = [-dir[0], -dir[1], -dir[2]];
  return { dir, f, r, u };
}

// 单个节点的世界坐标包围盒；cyl 用半径占 x/z、半高占 y。
export function nodeBounds(node) {
  const [x, y, z] = node.pos;
  const [a, b, c] = node.size || [0, 0, 0];
  if (node.type === 'cyl') {
    const r = a;
    const h = b;
    return { min: [x - r, y - h / 2, z - r], max: [x + r, y + h / 2, z + r] };
  }
  return { min: [x - a / 2, y - b / 2, z - c / 2], max: [x + a / 2, y + b / 2, z + c / 2] };
}

// 节点 AABB 的 8 个角点。
export function nodeCorners(node) {
  const b = nodeBounds(node);
  const [x0, y0, z0] = b.min;
  const [x1, y1, z1] = b.max;
  const pts = [];
  for (const x of [x0, x1]) for (const y of [y0, y1]) for (const z of [z0, z1]) pts.push([x, y, z]);
  return pts;
}

// 汇总节点 + 锚点（节点中心 + offset）的世界包围盒，避免编号圆标出画。
export function boundingBox(nodes, anchors = []) {
  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  const eat = (pt) => {
    for (let i = 0; i < 3; i++) {
      min[i] = Math.min(min[i], pt[i]);
      max[i] = Math.max(max[i], pt[i]);
    }
  };

  nodes.forEach((n) => {
    const b = nodeBounds(n);
    eat(b.min);
    eat(b.max);
  });

  const byId = new Map(nodes.map((n) => [n.id, n]));
  anchors.forEach((a) => {
    const n = byId.get(a.node);
    if (!n) return;
    eat([
      n.pos[0] + (a.offset?.[0] ?? 0),
      n.pos[1] + (a.offset?.[1] ?? 0),
      n.pos[2] + (a.offset?.[2] ?? 0),
    ]);
  });

  if (!nodes.length) {
    min.fill(0);
    max.fill(0);
  }
  const span = [max[0] - min[0], max[1] - min[1], max[2] - min[2]];
  const center = [(min[0] + max[0]) / 2, (min[1] + max[1]) / 2, (min[2] + max[2]) / 2];
  return { min, max, center, span };
}

// 场景内全部参与取景判断的点：节点角点 + 锚点位置。
function scenePoints(nodes, anchors) {
  const pts = [];
  nodes.forEach((n) => nodeCorners(n).forEach((p) => pts.push(p)));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  anchors.forEach((a) => {
    const n = byId.get(a.node);
    if (!n) return;
    pts.push([
      n.pos[0] + (a.offset?.[0] ?? 0),
      n.pos[1] + (a.offset?.[1] ?? 0),
      n.pos[2] + (a.offset?.[2] ?? 0),
    ]);
  });
  return pts;
}

// 世界点 → 相机空间坐标（right / up / fwd，相对 target）。
export function toCameraSpace(p, target, basis) {
  const v = sub(p, target);
  return { right: dot(v, basis.r), up: dot(v, basis.u), fwd: dot(v, basis.f) };
}

// 世界点在指定距离下的 NDC（归一化设备坐标，|x|/|y| ≤ 1 即入画）。
export function ndcForPoint(p, target, basis, distance, opts = {}) {
  const cfg = { ...FIT_DEFAULTS, ...opts };
  const aspect = cfg.viewport.width / cfg.viewport.height;
  const halfTanV = Math.tan(rad(cfg.fov / 2));
  const halfTanH = aspect * halfTanV;
  const c = toCameraSpace(p, target, basis);
  const depth = distance - dot(sub(p, target), basis.dir);
  return {
    x: (c.right / depth) / halfTanH,
    y: (c.up / depth) / halfTanV,
  };
}

// 按 FOV / 视口 / 余量反推相机距离，返回可直接覆盖到 camera 上的字段。
//
// 相机在 target + dir·distance；点 p 的前向深度 = distance - p·dir。
// 对每个角点分别约束：distance - p·dir ≥ margin·max(|r|/半视宽, |u|/半视高)，
// 再取所有点的最大所需距离，避免把全局最近点深度与全局最宽处横向跨度叠加。
export function fitCamera(nodes, anchors = [], opts = {}) {
  const cfg = { ...FIT_DEFAULTS, ...opts };
  const margin = Math.min(1.3, Math.max(1.15, cfg.margin));
  const aspect = cfg.viewport.width / cfg.viewport.height;
  const halfTanV = Math.tan(rad(cfg.fov / 2));
  const halfTanH = aspect * halfTanV;

  const box = boundingBox(nodes, anchors);
  const basis = cameraBasis(cfg.theta, cfg.phi);
  const pts = scenePoints(nodes, anchors);

  let distance = cfg.minDistance;
  pts.forEach((p) => {
    const v = sub(p, box.center);
    const r = dot(v, basis.r);
    const u = dot(v, basis.u);
    const q = dot(v, basis.dir);
    const dPoint = q + margin * Math.max(Math.abs(r) / halfTanH, Math.abs(u) / halfTanV);
    distance = Math.max(distance, dPoint);
  });

  return {
    target: box.center,
    distance: Math.round(distance),
    span: { x: box.span[0], y: box.span[1], z: box.span[2] },
    margin,
    fov: cfg.fov,
    theta: cfg.theta,
    phi: cfg.phi,
    viewport: { ...cfg.viewport },
  };
}

// 供测试/调试：返回所有点的最差 NDC（绝对值最大）。
export function worstNDC(nodes, anchors, fit, opts = {}) {
  const cfg = { ...FIT_DEFAULTS, ...opts };
  const basis = cameraBasis(cfg.theta, cfg.phi);
  let worst = { x: 0, y: 0, point: null };
  scenePoints(nodes, anchors).forEach((p) => {
    const n = ndcForPoint(p, fit.target, basis, fit.distance, cfg);
    if (Math.abs(n.x) > Math.abs(worst.x) || Math.abs(n.y) > Math.abs(worst.y)) {
      worst = { x: n.x, y: n.y, point: p };
    }
  });
  return worst;
}
