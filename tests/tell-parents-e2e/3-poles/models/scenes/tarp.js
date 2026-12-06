// 天幕撑杆场景：两杆单坡 / 四杆矩形。坐标 mm，y 向上；x 为长度方向，z 为宽度方向。

export const meta = {
  id: 'tarp',
  name: '天幕撑杆',
  tags: ['露营', '天幕', '风绳', '地钉', '单坡', '四杆'],
  params: {
    length: { default: 3000, unit: 'mm', label: '天幕长' },
    width: { default: 3000, unit: 'mm', label: '天幕宽' },
    hRear: { default: 1800, unit: 'mm', label: '后侧杆高' },
    hFront: { default: 1500, unit: 'mm', label: '前侧杆高' },
    poleCount: { default: 4, unit: '根', label: '立杆数量' },
  },
};

export function build(input = {}) {
  const p = { ...Object.fromEntries(Object.entries(meta.params).map(([k, v]) => [k, v.default])), ...input };
  const L = Number(p.length);
  const W = Number(p.width);
  const hR = Number(p.hRear);
  const hF = Number(p.hFront);
  const poles = Number(p.poleCount);

  const nodes = [];
  const anchors = [];

  const xH = L / 2;
  const zH = W / 2;

  // 1. 后侧两根高杆（始终有）
  [-1, 1].forEach((sx, i) => {
    nodes.push({
      id: 'poleR' + (i + 1),
      name: '后侧铝杆',
      type: 'cyl',
      size: [12.5, hR, 12.5],
      pos: [sx * xH, hR / 2, -zH],
      color: '#9aa7b8',
      step: 1,
      explode: [0, -150, 0],
      spec: 'φ25×2.0 铝杆 · ' + hR + 'mm',
      qty: 1,
    });
  });

  // 2. 前侧两根杆（四杆方案才有）
  if (poles >= 4) {
    [-1, 1].forEach((sx, i) => {
      nodes.push({
        id: 'poleF' + (i + 1),
        name: '前侧铝杆',
        type: 'cyl',
        size: [12.5, hF, 12.5],
        pos: [sx * xH, hF / 2, zH],
        color: '#8b99ab',
        step: 2,
        explode: [0, -150, 0],
        spec: 'φ25×2.0 铝杆 · ' + hF + 'mm',
        qty: 1,
      });
    });
  }

  // 3. 天幕布（前后两片，前低后高成坡）
  nodes.push({
    id: 'tarpR',
    name: '天幕布（后片）',
    type: 'box',
    size: [L, 8, W / 2],
    pos: [0, hR, -W / 4],
    color: '#7fb069',
    step: 3,
    explode: [0, 260, 0],
    spec: '3×3m 天幕布 · 后片',
    qty: 1,
  });
  nodes.push({
    id: 'tarpF',
    name: '天幕布（前片）',
    type: 'box',
    size: [L, 8, W / 2],
    pos: [0, hF, W / 4],
    color: '#8fbd76',
    step: 3,
    explode: [0, 260, 0],
    spec: '3×3m 天幕布 · 前片',
    qty: 1,
  });

  // 4. 风绳（贴地细长 box，示意从角点向外拉出的走向）
  const guyLen = 1800;
  const guys = [
    { id: 'guyL', size: [guyLen, 4, 4], pos: [-(xH + guyLen / 2), 40, 0], ex: -220, ez: 0 },
    { id: 'guyR', size: [guyLen, 4, 4], pos: [xH + guyLen / 2, 40, 0], ex: 220, ez: 0 },
    { id: 'guyB', size: [4, 4, guyLen], pos: [0, 40, -(zH + guyLen / 2)], ex: 0, ez: -220 },
    { id: 'guyF', size: [4, 4, guyLen], pos: [0, 40, zH + guyLen / 2], ex: 0, ez: 220 },
  ];
  guys.forEach((g) => {
    nodes.push({
      id: g.id,
      name: '风绳',
      type: 'box',
      size: g.size,
      pos: g.pos,
      color: '#8a6a42',
      step: 4,
      explode: [g.ex, 0, g.ez],
      spec: '4mm×3m 风绳',
      qty: 1,
    });
  });

  // 5. 地钉（入土半截，柱体示意）
  const stakes = [
    { id: 'stakeL', pos: [-(xH + guyLen), -60, 0] },
    { id: 'stakeR', pos: [xH + guyLen, -60, 0] },
    { id: 'stakeB', pos: [0, -60, -(zH + guyLen)] },
    { id: 'stakeF', pos: [0, -60, zH + guyLen] },
  ];
  stakes.forEach((s) => {
    nodes.push({
      id: s.id,
      name: '地钉',
      type: 'cyl',
      size: [6, 200, 6],
      pos: s.pos,
      color: '#6b7280',
      step: 5,
      explode: [0, -100, 0],
      spec: '20cm 钢钉',
      qty: 1,
    });
  });

  // 6. 前檐压布条
  nodes.push({
    id: 'strip',
    name: '压布条',
    type: 'box',
    size: [L, 6, 40],
    pos: [0, hF - 20, zH],
    color: '#c25b4e',
    step: 6,
    explode: [0, 120, 0],
    spec: '25mm 尼龙织带',
    qty: 1,
  });

  // 锚点：编号与页内图例一一对应
  anchors.push(
    { id: 'a1', node: 'poleR1', offset: [-20, 120, 0], num: 1, text: '铝杆立杆', sub: 'φ25×2.0 · 1.8m ×4 根' },
    { id: 'a2', node: 'tarpR', offset: [300, 10, -100], num: 2, text: '天幕布', sub: '3×3m 方形（已有）' },
    { id: 'a3', node: 'guyL', offset: [0, 30, 0], num: 3, text: '风绳', sub: '4mm×3m · 6 根' },
    { id: 'a4', node: 'stakeL', offset: [0, 60, 0], num: 4, text: '地钉', sub: '20cm 钢钉 ×8 根' },
    { id: 'a5', node: 'strip', offset: [200, 20, 0], num: 5, text: '压布条', sub: '25mm 织带 ×4 条' }
  );

  return {
    nodes,
    anchors,
    camera: { target: [0, 1100, 0], distance: 3600, theta: 38, phi: 60 },
    bounds: { x: [-xH - guyLen, xH + guyLen], y: [0, hR + 200], z: [-zH - guyLen, zH + guyLen] },
  };
}
