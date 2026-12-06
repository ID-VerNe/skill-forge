// 相机取景自适应：按场景节点包围盒反推距离，保证模型与锚点完整入画。
// 世界坐标 mm，y 向上；FOV 为竖向视场角，视口与页面 stage（1120×640）一致。

export const FIT_DEFAULTS = {
  fov: 40, // 竖向 FOV（度），与 lib/client.mjs 的 PerspectiveCamera 一致
  viewport: { width: 1120, height: 640 },
  margin: 1.3, // 取景余量，允许区间 1.15–1.4
  minDistance: 2400, // 距离下限，避免小场景被推得过近
};

function rad(deg) {
  return (deg * Math.PI) / 180;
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

// 汇总节点 + 锚点（节点中心 + offset）的包围盒，避免编号圆标出画。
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

// 按 FOV / 视口 / 余量反推相机距离，返回可直接覆盖到 camera 上的字段。
//
// 半视高 = tan(FOV/2)；半视宽 = aspect · tan(FOV/2)。
// dVertical 由竖直跨度推，dHorizontal 由水平跨度（x/z 取大）推，
// distance = margin · max(dVertical, dHorizontal)，并受 minDistance 下限保护。
export function fitCamera(nodes, anchors = [], opts = {}) {
  const cfg = { ...FIT_DEFAULTS, ...opts };
  const margin = Math.min(1.4, Math.max(1.15, cfg.margin));
  const aspect = cfg.viewport.width / cfg.viewport.height;
  const halfTanV = Math.tan(rad(cfg.fov / 2));
  const halfTanH = aspect * halfTanV;

  const box = boundingBox(nodes, anchors);
  const [sx, sy, sz] = box.span;

  const dVertical = sy / 2 / halfTanV;
  const dHorizontal = Math.max(sx, sz) / 2 / halfTanH;
  const distance = Math.max(cfg.minDistance, margin * Math.max(dVertical, dHorizontal));

  return {
    target: box.center,
    distance: Math.round(distance),
    span: { x: sx, y: sy, z: sz },
    margin,
    fov: cfg.fov,
    viewport: { ...cfg.viewport },
  };
}
