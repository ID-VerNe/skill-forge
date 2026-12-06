// 露营车承重快拆箱：18mm 桦木胶合板六面 + 底部中撑 + 四角角码 + 蝶形螺母快拆
// 坐标单位 mm，y 向上；x 为箱长方向，z 为箱宽方向。

export const meta = {
  id: 'quickbox',
  name: '露营车承重快拆箱',
  tags: ['露营车', '收纳箱', '快拆', '胶合板', '角码', '蝶形螺母'],
  params: {
    length: { default: 1060, unit: 'mm', label: '箱外长' },
    width: { default: 600, unit: 'mm', label: '箱外宽' },
    height: { default: 360, unit: 'mm', label: '箱外高' },
    panel: { default: 18, unit: 'mm', label: '板材厚度' },
  },
};

export function build(input = {}) {
  const p = { ...Object.fromEntries(Object.entries(meta.params).map(([k, v]) => [k, v.default])), ...input };
  const L = Number(p.length);
  const W = Number(p.width);
  const H = Number(p.height);
  const T = Number(p.panel);
  const wallH = H - 2 * T; // 侧壁高度（夹在底板与盖板之间）

  const nodes = [];
  const anchors = [];

  // 1. 底板 + 底部中撑条（把宽度方向跨度 600 分成两个 300）
  nodes.push({
    id: 'floor',
    name: '底板',
    type: 'box',
    size: [L, T, W],
    pos: [0, T / 2, 0],
    color: '#d7b283',
    step: 1,
    explode: [0, -90, 0],
    spec: '18mm 桦木胶合板 ' + L + '×' + W,
    qty: 1,
  });
  nodes.push({
    id: 'rib',
    name: '底部中撑条',
    type: 'box',
    size: [L, T, 70],
    pos: [0, T + T / 2, 0],
    color: '#c9a574',
    step: 1,
    explode: [0, -170, 0],
    spec: '18mm 桦木 ' + L + '×70，沿长度方向压在底板中线上',
    qty: 1,
  });

  // 2. 四块侧壁
  [-1, 1].forEach((sz, i) => {
    nodes.push({
      id: 'wallLong' + (i + 1),
      name: '长侧壁',
      type: 'box',
      size: [L, wallH, T],
      pos: [0, T + wallH / 2, sz * (W / 2 - T / 2)],
      color: '#dcb98c',
      step: 2,
      explode: [0, 0, sz * 200],
      spec: '18mm 桦木 ' + L + '×' + wallH,
      qty: 1,
    });
  });
  [-1, 1].forEach((sx, i) => {
    nodes.push({
      id: 'wallShort' + (i + 1),
      name: '短侧壁',
      type: 'box',
      size: [T, wallH, W - 2 * T],
      pos: [sx * (L / 2 - T / 2), T + wallH / 2, 0],
      color: '#d2af7f',
      step: 2,
      explode: [sx * 200, 0, 0],
      spec: '18mm 桦木 ' + (W - 2 * T) + '×' + wallH,
      qty: 1,
    });
  });

  // 3. 四角固定角码
  const corners = [
    [-1, -1],
    [1, -1],
    [-1, 1],
    [1, 1],
  ];
  corners.forEach(([sx, sz], i) => {
    nodes.push({
      id: 'bracket' + (i + 1),
      name: '固定角码',
      type: 'box',
      size: [34, 34, 34],
      pos: [sx * (L / 2 - 30), T + wallH - 20, sz * (W / 2 - 30)],
      color: '#8b95a3',
      step: 3,
      explode: [sx * 60, 90, sz * 60],
      spec: '钢角码 34×34，连接相邻两块壁板',
      qty: 1,
    });
  });

  // 4. 盖板
  nodes.push({
    id: 'lid',
    name: '盖板',
    type: 'box',
    size: [L, T, W],
    pos: [0, H - T / 2, 0],
    color: '#d7b283',
    step: 4,
    explode: [0, 240, 0],
    spec: '18mm 桦木胶合板 ' + L + '×' + W,
    qty: 1,
  });

  // 5. 四角蝶形螺母（手拧快拆，不用工具）
  corners.forEach(([sx, sz], i) => {
    nodes.push({
      id: 'nut' + (i + 1),
      name: '蝶形螺母',
      type: 'cyl',
      size: [12, 14, 0],
      pos: [sx * (L / 2 - 30), H + 7, sz * (W / 2 - 30)],
      color: '#5b6472',
      step: 5,
      explode: [sx * 60, 340, sz * 60],
      spec: 'M6 蝶形螺母 + 手拧螺栓，盖板快拆',
      qty: 1,
    });
  });

  // 锚点编号与页内图例一一对应（共 6 条）
  anchors.push(
    { id: 'a1', node: 'floor', offset: [L / 4, -T / 2 + 3, W / 2 - 30], num: 1, text: '底板', sub: '18mm 桦木胶合板 1060×600' },
    { id: 'a2', node: 'wallLong2', offset: [-L / 4, 40, T / 2 + 8], num: 2, text: '长侧壁', sub: '18mm 桦木 1060×324，共 2 块' },
    { id: 'a3', node: 'bracket4', offset: [24, -10, 24], num: 3, text: '固定角码', sub: '钢角码 ×4，锁住相邻壁板' },
    { id: 'a4', node: 'lid', offset: [-L / 4, T / 2, -W / 4], num: 4, text: '盖板', sub: '18mm 桦木胶合板 1060×600' },
    { id: 'a5', node: 'nut4', offset: [16, 10, 16], num: 5, text: '蝶形螺母', sub: '手拧快拆 ×4，不用工具' },
    { id: 'a6', node: 'rib', offset: [-L / 4, T / 2, 0], num: 6, text: '底部中撑条', sub: '1060×70，把跨度 600 降到 300' }
  );

  return {
    nodes,
    anchors,
    camera: { target: [0, H * 0.55, 0], distance: 3200, theta: 38, phi: 62 },
    bounds: { x: [-L / 2, L / 2], y: [0, H + 120], z: [-W / 2, W / 2] },
  };
}
