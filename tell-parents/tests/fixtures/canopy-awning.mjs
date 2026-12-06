// 露营车天幕支架：内侧卡在车顶行李架，外侧两根立杆，四角拉绳 + 地钉。
// 坐标单位 mm，y 向上；x 沿车长方向，z 为伸出方向（z=0 靠车，z=P 为外沿）。

export const meta = {
  id: 'canopy-awning',
  name: '露营车天幕支架',
  tags: ['露营车', '天幕', '遮阳棚', '拉绳', '地钉', '铝杆'],
  params: {
    length: { default: 4000, unit: 'mm', label: '沿车长度' },
    projection: { default: 3000, unit: 'mm', label: '伸出宽度' },
    outerH: { default: 1950, unit: 'mm', label: '外侧立杆高' },
    innerH: { default: 2100, unit: 'mm', label: '内侧横梁高' },
  },
};

// 真实 4m 天幕夹具快照（L4000 / P3000 / Ho1950 / Hi2100），随测试目录自带，
// 不依赖仓库外任何场景目录。
export function buildCanopy(input = {}) {
  const p = { ...Object.fromEntries(Object.entries(meta.params).map(([k, v]) => [k, v.default])), ...input };
  const L = Number(p.length);
  const P = Number(p.projection);
  const Ho = Number(p.outerH);
  const Hi = Number(p.innerH);

  const nodes = [];
  const anchors = [];

  // 参考车体（灰色，只作位置参照，不是支架零件）
  nodes.push({
    id: 'van',
    name: '露营车（参照）',
    type: 'box',
    size: [L + 200, 1650, 1800],
    pos: [0, 825, -1500],
    color: '#d3d7dd',
    step: 1,
    explode: [0, 0, -140],
    spec: '车体参照',
    qty: 1,
  });

  // 1. 车顶行李架横杆 + 夹具短立柱 + 内横梁
  [-1, 1].forEach((sx, i) => {
    const x = sx * (L / 2 - 200);
    nodes.push({
      id: 'rack' + (i + 1),
      name: '车顶行李架横杆',
      type: 'box',
      size: [50, 30, 1700],
      pos: [x, 1665, -1500],
      color: '#5b6472',
      step: 1,
      explode: [0, -60, 0],
      spec: '原车行李架',
      qty: 1,
    });
    nodes.push({
      id: 'arm' + (i + 1),
      name: '夹具挑臂',
      type: 'box',
      size: [60, 30, 600],
      pos: [x, 1665, -300],
      color: '#6b7280',
      step: 1,
      explode: [0, -60, 0],
      spec: '连接横杆与短立柱',
      qty: 1,
    });
    nodes.push({
      id: 'clamp' + (i + 1),
      name: '车顶夹具短立柱',
      type: 'box',
      size: [60, Hi - 1650, 60],
      pos: [x, (Hi + 1650) / 2, 0],
      color: '#4b5563',
      step: 1,
      explode: [0, -120, 0],
      spec: '夹具短立柱 250mm',
      qty: 1,
    });
  });

  nodes.push({
    id: 'innerBeam',
    name: '内沿 4040 横梁',
    type: 'box',
    size: [L, 40, 40],
    pos: [0, Hi, 0],
    color: '#b9c2ce',
    step: 1,
    explode: [0, 160, 0],
    spec: '4040 × ' + L + 'mm',
    qty: 1,
  });

  // 2. 外侧立杆 + 外沿横梁 + 中间中吊绳
  [-1, 1].forEach((sx, i) => {
    const x = sx * (L / 2 - 200);
    nodes.push({
      id: 'pole' + (i + 1),
      name: '外侧铝立杆',
      type: 'cyl',
      size: [12.5, Ho],
      pos: [x, Ho / 2, P],
      color: '#98a2b0',
      step: 2,
      explode: [0, -160, 0],
      spec: 'φ25×1.6 × ' + Ho + 'mm',
      qty: 1,
    });
  });

  nodes.push({
    id: 'outerBeam',
    name: '外沿 4040 横梁',
    type: 'box',
    size: [L, 40, 40],
    pos: [0, Ho, P],
    color: '#aeb8c5',
    step: 2,
    explode: [0, 260, 0],
    spec: '4040 × ' + L + 'mm，中间中吊',
    qty: 1,
  });

  // 中吊绳：外沿梁中点 → 地面地钉（阶梯近似）
  nodes.push({
    id: 'slingH',
    name: '中吊绳（水平段）',
    type: 'box',
    size: [10, 10, 800],
    pos: [0, Ho / 2, P + 400],
    color: '#8a6a42',
    step: 2,
    explode: [0, 0, 80],
    spec: '托住外沿梁中点',
    qty: 1,
  });
  nodes.push({
    id: 'slingV',
    name: '中吊绳（竖直段）',
    type: 'box',
    size: [10, Ho / 2, 10],
    pos: [0, Ho / 4, P + 800],
    color: '#8a6a42',
    step: 2,
    explode: [0, 0, 80],
    spec: '落地',
    qty: 1,
  });

  // 3. 前后端横杆 + 天幕布
  [-1, 1].forEach((sx, i) => {
    nodes.push({
      id: 'endbar' + (i + 1),
      name: '端横杆',
      type: 'box',
      size: [40, 40, P],
      pos: [sx * (L / 2 - 200), (Hi + Ho) / 2, P / 2],
      color: '#b9c2ce',
      step: 3,
      explode: [sx * 120, 160, 0],
      spec: 'φ25 × ' + P + 'mm',
      qty: 1,
    });
  });

  nodes.push({
    id: 'fabric',
    name: '天幕布',
    type: 'box',
    size: [L, 3, P],
    pos: [0, (Hi + Ho) / 2, P / 2],
    color: '#cfe0c3',
    step: 3,
    explode: [0, 360, 0],
    spec: L + '×' + P + ' 单坡篷布',
    qty: 1,
  });

  // 4. 四角拉绳（两段阶梯近似斜向）+ 地钉
  const guys = [
    { id: 'r1', tx: L / 2 - 200, gx: L / 2 + 500, gz: P + 900 },
    { id: 'r2', tx: L / 2 - 200, gx: L / 2 + 600, gz: P },
    { id: 'r3', tx: -(L / 2 - 200), gx: -(L / 2 + 500), gz: P + 900 },
    { id: 'r4', tx: -(L / 2 - 200), gx: -(L / 2 + 600), gz: P },
  ];
  guys.forEach((g) => {
    const mx = (g.tx + g.gx) / 2;
    const mz = (P + g.gz) / 2;
    nodes.push({
      id: g.id + 'h',
      name: '拉绳（水平段）',
      type: 'box',
      size: [Math.abs(g.gx - g.tx), 8, Math.abs(g.gz - P)],
      pos: [mx, Ho / 2, mz],
      color: '#7a5c36',
      step: 4,
      explode: [Math.sign(g.gx) * 60, 0, 60],
      spec: '35° 斜拉',
      qty: 1,
    });
    nodes.push({
      id: g.id + 'v',
      name: '拉绳（竖直段）',
      type: 'box',
      size: [8, Ho / 2, 8],
      pos: [g.gx, Ho / 4, g.gz],
      color: '#7a5c36',
      step: 4,
      explode: [Math.sign(g.gx) * 60, 0, 60],
      spec: '落地',
      qty: 1,
    });
    nodes.push({
      id: g.id + 'nail',
      name: '地钉',
      type: 'cyl',
      size: [4, 260],
      pos: [g.gx, 130, g.gz],
      color: '#3f4750',
      step: 4,
      explode: [Math.sign(g.gx) * 60, 0, 60],
      spec: 'φ8×300 镀锌钢钉，反向 50° 打入',
      qty: 1,
    });
  });

  // 锚点：编号与图例一一对应，位置 = 零件中心 + offset
  anchors.push(
    { id: 'a1', node: 'clamp1', offset: [0, 0, 50], num: 1, text: '车顶夹具短立柱', sub: '250mm ×2 · 卡在行李架' },
    { id: 'a2', node: 'innerBeam', offset: [-700, 20, 20], num: 2, text: '内沿 4040 横梁', sub: '4000mm · 靠车顶一侧' },
    { id: 'a3', node: 'pole1', offset: [0, 975, 20], num: 3, text: '外侧铝立杆', sub: 'φ25×1.6 · 1950mm ×2' },
    { id: 'a4', node: 'outerBeam', offset: [700, 20, 20], num: 4, text: '外沿 4040 横梁', sub: '4000mm · 中间中吊托住' },
    { id: 'a5', node: 'fabric', offset: [0, 10, -700], num: 5, text: '天幕布', sub: '4000×3000 · 单坡' },
    { id: 'a6', node: 'r1h', offset: [0, 4, 0], num: 6, text: '拉绳 + 地钉', sub: '35° 落地 · 钉反向 50° 打入' }
  );

  return {
    nodes,
    anchors,
    camera: { target: [0, 1000, 800], distance: 6800, theta: 38, phi: 58 },
    bounds: { x: [-L / 2 - 600, L / 2 + 600], y: [0, Hi + 120], z: [-2400, P + 900] },
  };
}

export const canopy = buildCanopy();
