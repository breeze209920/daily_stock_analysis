import { describe, expect, it } from 'vitest';

import {
  computeBounds,
  easeFactor,
  fitViewport,
  hitTestNodes,
  layoutGalaxy,
  placeLabels,
  screenToWorld,
  stepGalaxy,
  zoomAt,
  worldToScreen,
  type GalaxyLink,
  type GalaxyNode,
} from '../forceClusterLayout';

function makeNode(
  id: string,
  level: 0 | 1 | 2 | 3,
  weight: number,
  parentId: string | null = null,
  label = id,
): GalaxyNode {
  return {
    id,
    parentId,
    level,
    label,
    weight,
    changePct: 0,
    x: Number.NaN,
    y: Number.NaN,
    tx: 0,
    ty: 0,
    r: 0,
    tr: 0,
    alpha: 0,
    talpha: 1,
    clusterId: 'market',
  };
}

function buildFixture() {
  const nodes: GalaxyNode[] = [makeNode('market', 0, 1000)];
  const links: GalaxyLink[] = [];
  for (let i = 0; i < 6; i += 1) {
    const id = `i1:${i}`;
    nodes.push(makeNode(id, 1, 100 - i * 10, 'market', `行业${i}`));
    links.push({ id: `h:market->${id}`, source: 'market', target: id, kind: 'hierarchy', progress: 0, curve: 0 });
    for (let j = 0; j < 4; j += 1) {
      const childId = `i2:${i}-${j}`;
      nodes.push(makeNode(childId, 2, 20 - j, id, `二级${i}-${j}`));
      links.push({ id: `h:${id}->${childId}`, source: id, target: childId, kind: 'hierarchy', progress: 0, curve: 0 });
    }
  }
  return { nodes, links };
}

const layoutOnce = () => {
  const { nodes, links } = buildFixture();
  const bounds = layoutGalaxy(nodes, links, { width: 960, height: 600, iterations: 30 });
  return { nodes, links, bounds };
};

describe('forceClusterLayout', () => {
  it('布局可复现：同样输入得到同样目标位', () => {
    const a = layoutOnce();
    const b = layoutOnce();
    for (const node of a.nodes) {
      const other = b.nodes.find((item) => item.id === node.id)!;
      expect(other.tx).toBeCloseTo(node.tx, 6);
      expect(other.ty).toBeCloseTo(node.ty, 6);
    }
  });

  it('市场在中心，一级行业在外环', () => {
    const { nodes } = layoutOnce();
    const market = nodes.find((node) => node.id === 'market')!;
    expect(Math.hypot(market.tx, market.ty)).toBeLessThan(1);
    const industries = nodes.filter((node) => node.level === 1);
    const distances = industries.map((node) => Math.hypot(node.tx, node.ty));
    const minDistance = Math.min(...distances);
    expect(minDistance).toBeGreaterThan(100);
  });

  it('二级行业聚在自己的一级行业周围（聚类生效）', () => {
    const { nodes } = layoutOnce();
    const parents = nodes.filter((node) => node.level === 1);
    for (const parent of parents) {
      const children = nodes.filter((node) => node.parentId === parent.id);
      const ownDistance =
        children.reduce((sum, child) => sum + Math.hypot(child.tx - parent.tx, child.ty - parent.ty), 0) /
        children.length;
      const otherParents = parents.filter((item) => item.id !== parent.id);
      const otherDistance = Math.min(
        ...otherParents.map((other) =>
          children.reduce(
            (sum, child) => sum + Math.hypot(child.tx - other.tx, child.ty - other.ty),
            0,
          ) / children.length,
        ),
      );
      expect(ownDistance).toBeLessThan(otherDistance);
    }
  });

  it('碰撞松弛后节点不再明显重叠', () => {
    const { nodes } = layoutOnce();
    let worst = 0;
    for (let i = 0; i < nodes.length; i += 1) {
      for (let j = i + 1; j < nodes.length; j += 1) {
        const distance = Math.hypot(nodes[i].tx - nodes[j].tx, nodes[i].ty - nodes[j].ty);
        const limit = nodes[i].tr + nodes[j].tr;
        if (limit > 0) worst = Math.max(worst, (limit - distance) / limit);
      }
    }
    // 允许少量残余重叠（环形簇边界），但不能整块压在一起
    expect(worst).toBeLessThan(0.45);
  });

  it('stepGalaxy 会收敛到目标位并自行停下', () => {
    const { nodes, links } = layoutOnce();
    let moving = true;
    for (let i = 0; i < 400 && moving; i += 1) {
      moving = stepGalaxy(nodes, links, 1 / 60);
    }
    expect(moving).toBe(false);
    for (const node of nodes) {
      expect(node.x).toBeCloseTo(node.tx, 3);
      expect(node.y).toBeCloseTo(node.ty, 3);
      expect(node.alpha).toBeCloseTo(node.talpha, 3);
    }
  });

  it('拖拽松手后能把节点拉回布局目标位', () => {
    const { nodes, links } = layoutOnce();
    for (let i = 0; i < 200; i += 1) stepGalaxy(nodes, links, 1 / 60);
    const target = nodes.find((node) => node.level === 1)!;
    const originX = target.tx;
    target.tx = originX + 400;
    target.x = originX + 400;
    target.tx = originX; // 模拟松手：目标位交回布局
    for (let i = 0; i < 200; i += 1) stepGalaxy(nodes, links, 1 / 60);
    expect(target.x).toBeCloseTo(originX, 2);
  });

  it('缩放以指针为锚点（锚点下的世界坐标不变）', () => {
    const viewport = { scale: 1, offsetX: 0, offsetY: 0 };
    const before = screenToWorld(300, 200, viewport);
    const next = zoomAt(viewport, 300, 200, 1.8);
    const after = screenToWorld(300, 200, next);
    expect(after.x).toBeCloseTo(before.x, 6);
    expect(after.y).toBeCloseTo(before.y, 6);
    expect(next.scale).toBeGreaterThan(viewport.scale);
  });

  it('缩放有上下限，不会翻转或消失', () => {
    let viewport = { scale: 1, offsetX: 0, offsetY: 0 };
    for (let i = 0; i < 40; i += 1) viewport = zoomAt(viewport, 100, 100, 0.5);
    expect(viewport.scale).toBeGreaterThanOrEqual(0.15);
    for (let i = 0; i < 80; i += 1) viewport = zoomAt(viewport, 100, 100, 2);
    expect(viewport.scale).toBeLessThanOrEqual(3.2);
  });

  it('fitViewport 把整张图放进画布', () => {
    const { nodes } = layoutOnce();
    const bounds = computeBounds(nodes);
    const viewport = fitViewport(bounds, 800, 500, 40);
    const corners = [
      worldToScreen({ x: bounds.minX, y: bounds.minY }, viewport),
      worldToScreen({ x: bounds.maxX, y: bounds.maxY }, viewport),
    ];
    for (const corner of corners) {
      expect(corner.x).toBeGreaterThanOrEqual(-1);
      expect(corner.x).toBeLessThanOrEqual(801);
      expect(corner.y).toBeGreaterThanOrEqual(-1);
      expect(corner.y).toBeLessThanOrEqual(501);
    }
  });

  it('命中测试能选中指针下的节点，且忽略淡出的节点', () => {
    const { nodes } = layoutOnce();
    const industry = nodes.find((node) => node.level === 1)!;
    industry.alpha = 1;
    industry.r = industry.tr;
    expect(hitTestNodes(nodes, industry.x, industry.y)?.id).toBe(industry.id);
    industry.alpha = 0.05;
    expect(hitTestNodes(nodes, industry.x, industry.y)).toBeNull();
  });

  it('标签避让：输出的标签互不重叠', () => {
    const { nodes } = layoutOnce();
    for (const node of nodes) {
      node.alpha = 1;
      node.r = node.tr;
    }
    const labels = placeLabels(nodes, { fontSize: 11, maxLabels: 200 });
    const rects = [...labels.values()];
    expect(rects.length).toBeGreaterThan(0);
    for (let i = 0; i < rects.length; i += 1) {
      for (let j = i + 1; j < rects.length; j += 1) {
        const a = rects[i];
        const b = rects[j];
        const overlap =
          a.x - a.width / 2 < b.x + b.width / 2 &&
          a.x + a.width / 2 > b.x - b.width / 2 &&
          a.y - a.height / 2 < b.y + b.height / 2 &&
          a.y + a.height / 2 > b.y - b.height / 2;
        expect(overlap).toBe(false);
      }
    }
  });

  it('标签避让：拥挤时宁可不画，也不会叠在一起', () => {
    const nodes: GalaxyNode[] = [];
    for (let i = 0; i < 80; i += 1) {
      const node = makeNode(`n${i}`, 2, 10, null, '同位置标签');
      node.tx = 0;
      node.ty = 0;
      node.x = 0;
      node.y = 0;
      node.r = 6;
      node.tr = 6;
      node.alpha = 1;
      nodes.push(node);
    }
    const labels = placeLabels(nodes, { fontSize: 11, maxLabels: 200 });
    expect(labels.size).toBeLessThan(nodes.length);
  });

  it('easeFactor 与帧率无关：同样时长内推进比例一致', () => {
    const single = easeFactor(1 / 15, 0.16);
    const half = easeFactor(1 / 30, 0.16);
    const composed = 1 - (1 - half) * (1 - half);
    expect(composed).toBeCloseTo(single, 3);
  });
});
