// 露营车床架：4040 铝型材 + 18mm 拼板床面
// 坐标单位 mm，y 向上；x 为床长方向，z 为床宽方向。

export const meta = {
  id: 'camper-bed',
  name: '露营车床架',
  tags: ['露营车', '床架', '铝型材', '4040', '拼板'],
  params: {
    length: { default: 1900, unit: 'mm', label: '床长' },
    width: { default: 1400, unit: 'mm', label: '床宽' },
    height: { default: 450, unit: 'mm', label: '床面高度' },
    panel: { default: 18, unit: 'mm', label: '床板厚度' },
  },
};

export function build(input = {}) {
  const p = { ...Object.fromEntries(Object.entries(meta.params).map(([k, v]) => [k, v.default])), ...input };
  const L = Number(p.length);
  const W = Number(p.width);
  const H = Number(p.height);
  const T = 40; // 4040 型材截面
  const P = Number(p.panel);

  const nodes = [];
  const anchors = [];

  // 1. 四根立柱
  const corners = [
    [-1, -1],
    [1, -1],
    [-1, 1],
    [1, 1],
  ];
  corners.forEach(([sx, sz], i) => {
    nodes.push({
      id: 'leg' + (i + 1),
      name: '4040 立柱',
      type: 'box',
      size: [T, H, T],
      pos: [sx * (L / 2 - T / 2), H / 2, sz * (W / 2 - T / 2)],
      color: '#98a2b0',
      step: 1,
      explode: [0, -120, 0],
      spec: '4040 × 450mm',
      qty: 1,
    });
  });

  // 2. 两根长边横梁
  [-1, 1].forEach((sz, i) => {
    nodes.push({
      id: 'railX' + (i + 1),
      name: '长边横梁',
      type: 'box',
      size: [L, T, T],
      pos: [0, H - T / 2, sz * (W / 2 - T / 2)],
      color: '#b9c2ce',
      step: 2,
      explode: [0, 170, 0],
      spec: '4040 × ' + L + 'mm',
      qty: 1,
    });
  });

  // 3. 两根短边横梁
  [-1, 1].forEach((sx, i) => {
    nodes.push({
      id: 'railZ' + (i + 1),
      name: '短边横梁',
      type: 'box',
      size: [T, T, W - 2 * T],
      pos: [sx * (L / 2 - T / 2), H - T / 2, 0],
      color: '#aeb8c5',
      step: 3,
      explode: [0, 280, 0],
      spec: '4040 × ' + (W - 2 * T) + 'mm',
      qty: 1,
    });
  });

  // 4. 床板（两块 700 宽拼成，中间留 4mm 拼缝）
  [-1, 1].forEach((sz, i) => {
    nodes.push({
      id: 'deck' + (i + 1),
      name: '床板',
      type: 'box',
      size: [L, P, W / 2 - 2],
      pos: [0, H + P / 2, sz * (W / 4 + 1)],
      color: i === 0 ? '#d7b283' : '#dcb98c',
      step: 4,
      explode: [0, 400, sz * 30],
      spec: P + 'mm 桦木板 ' + L + '×' + (W / 2) + '（两块拼）',
      qty: 1,
    });
  });

  // 标注锚点：位置 = 零件中心 + offset，编号与页内图例对应
  anchors.push(
    { id: 'a1', node: 'leg3', offset: [-T / 2 - 12, 90, 0], num: 1, text: '4040 立柱', sub: '450mm ×4 根' },
    { id: 'a2', node: 'railX2', offset: [-400, 18, T / 2 + 10], num: 2, text: '长边横梁', sub: '1900mm ×2 根' },
    { id: 'a3', node: 'railZ2', offset: [T / 2 + 12, 40, 0], num: 3, text: '短边横梁', sub: (W - 80) + 'mm ×2 根' },
    { id: 'a4', node: 'deck2', offset: [300, P / 2 + 8, W / 4], num: 4, text: '床板', sub: '18mm 拼板 1900×1400' }
  );

  return {
    nodes,
    anchors,
    camera: { target: [0, H * 0.62, 0], distance: 3200, theta: 38, phi: 62 },
    bounds: { x: [-L / 2, L / 2], y: [0, H + 120], z: [-W / 2, W / 2] },
  };
}
