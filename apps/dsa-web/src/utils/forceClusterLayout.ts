/**
 * 行业势力图（Galaxy 版）布局引擎。
 *
 * 与旧的 `forceGraphLayout.ts` 不同，这里不做「固定圆周 + 一次性公式」，
 * 而是先按聚类关系（市场 → 一级行业 → 二级行业 → 个股）生成带簇的目标位，
 * 再做若干轮碰撞松弛，最后交给渲染层做帧率无关的缓动逼近。
 *
 * 这样拆开的好处：
 * 1) 位置是纯函数算出来的，可单测、可复现（不使用 Math.random）；
 * 2) 渲染层每帧只做插值，拖动/回弹/展开/缩放都复用同一套缓动；
 * 3) 节点规模上千时也不会出现每帧全量物理解算的抖动。
 */

export type GalaxyLevel = 0 | 1 | 2 | 3;

export interface GalaxyNodeInput {
  id: string;
  parentId: string | null;
  level: GalaxyLevel;
  label: string;
  /** 权重（成交额 / 成员数），决定节点半径 */
  weight: number;
  changePct?: number | null;
  code?: string;
}

export interface GalaxyLinkInput {
  id: string;
  source: string;
  target: string;
  /** hierarchy = 父子从属；factor = 因子/资金关联（虚线动态绘制） */
  kind: 'hierarchy' | 'factor';
}

export interface GalaxyNode extends GalaxyNodeInput {
  /** 当前渲染位置 */
  x: number;
  y: number;
  /** 目标位置（布局算出，拖拽回弹也回到这里） */
  tx: number;
  ty: number;
  /** 当前 / 目标半径 */
  r: number;
  tr: number;
  /** 当前 / 目标透明度（展开收起靠它淡入淡出） */
  alpha: number;
  talpha: number;
  /** 所属簇（一级行业 id；中心节点是自己） */
  clusterId: string;
}

export interface GalaxyLink extends GalaxyLinkInput {
  /** 0..1 连线绘制进度 */
  progress: number;
  /** 曲线控制点偏移比例（-1..1），布局阶段定死避免每帧抖动 */
  curve: number;
}

export interface GalaxyLayoutOptions {
  /** 画布逻辑尺寸，用于估算初始环半径 */
  width: number;
  height: number;
  /** 最大节点半径 */
  maxRadius?: number;
  /** 碰撞松弛轮数 */
  iterations?: number;
}

export interface GalaxyBounds {
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
  width: number;
  height: number;
}

const TAU = Math.PI * 2;

/** 稳定哈希：同一个 id 永远得到同一个 [0,1) 值，保证布局可复现 */
export function hash01(seed: string): number {
  let h = 2166136261;
  for (let i = 0; i < seed.length; i += 1) {
    h ^= seed.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return ((h >>> 0) % 100000) / 100000;
}

/** 权重 → 半径：平方根压缩，避免成交额差两个数量级时半径失控 */
export function radiusForWeight(weight: number, level: GalaxyLevel, maxRadius = 42): number {
  const safe = Number.isFinite(weight) && weight > 0 ? weight : 0;
  const base = level === 0 ? 0 : level === 1 ? 5 : level === 2 ? 3.4 : 2.2;
  const scaled = Math.sqrt(safe) * (level === 0 ? 4.2 : level === 1 ? 5.2 : level === 2 ? 4.2 : 3.2);
  const cap = level === 0 ? maxRadius : level === 1 ? maxRadius * 0.62 : level === 2 ? maxRadius * 0.4 : maxRadius * 0.26;
  return Math.max(base, Math.min(cap, base + scaled));
}

const compareWeight = (a: GalaxyNode, b: GalaxyNode) => {
  if (b.weight !== a.weight) return b.weight - a.weight;
  return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
};

/** 一圈放下 count 个半径 r 的节点所需的最小环半径 */
function ringRadius(count: number, maxNodeRadius: number, minRadius: number): number {
  if (count <= 1) return Math.max(minRadius, maxNodeRadius);
  const needed = (count * (2 * maxNodeRadius + 10)) / TAU;
  return Math.max(minRadius, needed);
}

/** 把节点按 id 索引，父节点不存在时退化到根 */
function indexById(nodes: GalaxyNode[]): Map<string, GalaxyNode> {
  const map = new Map<string, GalaxyNode>();
  for (const node of nodes) map.set(node.id, node);
  return map;
}

/**
 * 计算全量目标位：市场在中心，一级行业按权重排成外环，
 * 二级行业与个股围绕各自父节点成簇，最后用碰撞松弛把重叠推开。
 */
export function layoutGalaxy(
  nodes: GalaxyNode[],
  links: GalaxyLink[],
  options: GalaxyLayoutOptions,
): GalaxyBounds {
  const width = Math.max(320, options.width || 960);
  const height = Math.max(240, options.height || 560);
  const maxRadius = options.maxRadius ?? 42;
  const iterations = options.iterations ?? 28;
  const byId = indexById(nodes);

  // 1) 半径映射
  for (const node of nodes) {
    node.tr = radiusForWeight(node.weight, node.level, maxRadius);
  }

  const center = nodes.find((node) => node.level === 0);
  if (center) {
    center.tx = 0;
    center.ty = 0;
    center.clusterId = center.id;
  }

  // 2) 一级行业外环：按成交额降序固定起始角，保证每次刷新位置一致
  const level1 = nodes.filter((node) => node.level === 1).sort(compareWeight);
  const maxLevel1Radius = level1.reduce((max, node) => Math.max(max, node.tr), 8);
  const minRing = Math.min(width, height) * 0.3;
  const outerRing = ringRadius(level1.length, maxLevel1Radius, minRing);
  const sector = level1.length > 0 ? TAU / level1.length : TAU;

  level1.forEach((node, index) => {
    const angle = -Math.PI / 2 + index * sector;
    node.tx = Math.cos(angle) * outerRing;
    node.ty = Math.sin(angle) * outerRing;
    node.clusterId = node.id;
  });

  // 3) 二级行业：围绕父节点在自身扇区内铺开，放不下时向外叠圈
  const level2ByParent = new Map<string, GalaxyNode[]>();
  for (const node of nodes) {
    if (node.level !== 2 || !node.parentId) continue;
    const list = level2ByParent.get(node.parentId) ?? [];
    list.push(node);
    level2ByParent.set(node.parentId, list);
  }

  const placeChildren = (
    parent: GalaxyNode,
    children: GalaxyNode[],
    baseAngle: number,
    spread: number,
    clusterId: string,
  ) => {
    if (children.length === 0) return;
    children.sort(compareWeight);
    const maxChildRadius = children.reduce((max, node) => Math.max(max, node.tr), 6);
    const localMin = Math.max(parent.tr + maxChildRadius + 14, 46);
    const localRadius = ringRadius(children.length, maxChildRadius, localMin);
    const step = Math.min(TAU / children.length, spread / children.length);
    children.forEach((child, index) => {
      const offset = (index - (children.length - 1) / 2) * step;
      const angle = baseAngle + offset;
      child.tx = parent.tx + Math.cos(angle) * localRadius;
      child.ty = parent.ty + Math.sin(angle) * localRadius;
      child.clusterId = clusterId;
    });
  };

  level1.forEach((industry, index) => {
    const children = level2ByParent.get(industry.id) ?? [];
    const baseAngle = -Math.PI / 2 + index * sector;
    placeChildren(industry, children, baseAngle, Math.max(sector * 0.86, Math.PI / 6), industry.id);
  });

  // 4) 个股：围绕所属二级行业（没有二级则挂一级），只在展开时可见
  const level3ByParent = new Map<string, GalaxyNode[]>();
  for (const node of nodes) {
    if (node.level !== 3 || !node.parentId) continue;
    const list = level3ByParent.get(node.parentId) ?? [];
    list.push(node);
    level3ByParent.set(node.parentId, list);
  }
  for (const [parentId, children] of level3ByParent) {
    const parent = byId.get(parentId);
    if (!parent) continue;
    const maxChildRadius = children.reduce((max, node) => Math.max(max, node.tr), 4);
    const localMin = Math.max(parent.tr + maxChildRadius + 12, 40);
    // 个股多时按两圈摆，避免一张饼摊得过开
    const ring1Count = Math.min(children.length, Math.ceil(children.length / 2));
    children.sort(compareWeight);
    children.forEach((child, index) => {
      const onOuter = index >= ring1Count;
      const ringIndex = onOuter ? index - ring1Count : index;
      const ringCount = onOuter ? children.length - ring1Count : ring1Count;
      const radius = onOuter
        ? localMin + maxChildRadius * 2 + 16
        : ringRadius(ringCount, maxChildRadius, localMin);
      const angle = (ringIndex / Math.max(1, ringCount)) * TAU + (onOuter ? Math.PI / ringCount : 0);
      child.tx = parent.tx + Math.cos(angle) * radius;
      child.ty = parent.ty + Math.sin(angle) * radius;
      child.clusterId = parent.clusterId;
    });
  }

  // 5) 未定位的节点兜底到中心附近的确定性散点，避免全挤在 (0,0)
  nodes.forEach((node, index) => {
    if (Number.isFinite(node.tx) && Number.isFinite(node.ty)) return;
    const angle = hash01(node.id + index) * TAU;
    const radius = 40 + hash01(node.id) * 160;
    node.tx = Math.cos(angle) * radius;
    node.ty = Math.sin(angle) * radius;
  });

  // 6) 碰撞松弛：推开重叠节点，同时保留轻微向父节点的向心力以维持簇形
  relaxPositions(nodes, byId, links, iterations);

  // 7) 首帧位置：从父节点附近长出（入场动画的起点），已有位置的保持不动
  for (const node of nodes) {
    if (Number.isFinite(node.x) && Number.isFinite(node.y)) continue;
    const parent = node.parentId ? byId.get(node.parentId) : null;
    if (parent && Number.isFinite(parent.tx)) {
      node.x = parent.tx * 0.92;
      node.y = parent.ty * 0.92;
    } else {
      node.x = node.tx;
      node.y = node.ty;
    }
  }

  return computeBounds(nodes);
}

/** 用空间网格做碰撞松弛，避免 O(n²) 全对比 */
function relaxPositions(
  nodes: GalaxyNode[],
  byId: Map<string, GalaxyNode>,
  links: GalaxyLink[],
  iterations: number,
): void {
  if (nodes.length < 2 || iterations <= 0) return;
  const maxRadius = nodes.reduce((max, node) => Math.max(max, node.tr), 8);
  const cellSize = Math.max(24, maxRadius * 2);
  const pad = 6;

  const parentOf = new Map<string, GalaxyNode>();
  for (const link of links) {
    if (link.kind !== 'hierarchy') continue;
    const child = byId.get(link.target);
    const parent = byId.get(link.source);
    if (child && parent) parentOf.set(child.id, parent);
  }

  // 一级行业的外环半径先记下来：松弛时按半径回拉，避免被「向父节点收」吸到中心
  const ringRadiusOf = new Map<string, number>();
  for (const node of nodes) {
    if (node.level === 1) ringRadiusOf.set(node.id, Math.hypot(node.tx, node.ty));
  }

  for (let iter = 0; iter < iterations; iter += 1) {
    const grid = new Map<string, GalaxyNode[]>();
    for (const node of nodes) {
      const key = `${Math.floor(node.tx / cellSize)}:${Math.floor(node.ty / cellSize)}`;
      const bucket = grid.get(key);
      if (bucket) bucket.push(node);
      else grid.set(key, [node]);
    }

    const strength = iter < iterations * 0.6 ? 0.5 : 0.28;
    for (const node of nodes) {
      const cx = Math.floor(node.tx / cellSize);
      const cy = Math.floor(node.ty / cellSize);
      for (let dx = -1; dx <= 1; dx += 1) {
        for (let dy = -1; dy <= 1; dy += 1) {
          const bucket = grid.get(`${cx + dx}:${cy + dy}`);
          if (!bucket) continue;
          for (const other of bucket) {
            if (other === node) continue;
            if (other.id < node.id) continue; // 每对只处理一次
            const diffX = other.tx - node.tx;
            const diffY = other.ty - node.ty;
            const distance = Math.hypot(diffX, diffY) || 0.01;
            const minDistance = node.tr + other.tr + pad;
            if (distance >= minDistance) continue;
            const push = ((minDistance - distance) / distance) * strength * 0.5;
            node.tx -= diffX * push;
            node.ty -= diffY * push;
            other.tx += diffX * push;
            other.ty += diffY * push;
          }
        }
      }
    }

    // 向父节点收一点，防止松弛把簇打散；一级行业改为按外环半径回拉
    for (const node of nodes) {
      const targetRadius = ringRadiusOf.get(node.id);
      if (targetRadius != null) {
        const distance = Math.hypot(node.tx, node.ty) || 0.01;
        const pull = 0.04;
        const nextDistance = distance + (targetRadius - distance) * pull;
        node.tx = (node.tx / distance) * nextDistance;
        node.ty = (node.ty / distance) * nextDistance;
        continue;
      }
      const parent = parentOf.get(node.id);
      if (!parent) continue;
      const pull = node.level === 3 ? 0.05 : 0.03;
      node.tx += (parent.tx - node.tx) * pull;
      node.ty += (parent.ty - node.ty) * pull;
    }
  }
}

export function computeBounds(nodes: GalaxyNode[]): GalaxyBounds {
  if (nodes.length === 0) {
    return { minX: 0, maxX: 0, minY: 0, maxY: 0, width: 1, height: 1 };
  }
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const node of nodes) {
    minX = Math.min(minX, node.tx - node.tr);
    maxX = Math.max(maxX, node.tx + node.tr);
    minY = Math.min(minY, node.ty - node.tr);
    maxY = Math.max(maxY, node.ty + node.tr);
  }
  return {
    minX,
    maxX,
    minY,
    maxY,
    width: Math.max(1, maxX - minX),
    height: Math.max(1, maxY - minY),
  };
}

/** 帧率无关的指数缓动系数 */
export function easeFactor(dt: number, tau: number): number {
  if (!Number.isFinite(dt) || dt <= 0) return 0;
  return 1 - Math.exp(-dt / Math.max(0.001, tau));
}

export interface StepOptions {
  /** 拖拽中的节点：位置直接跟随指针，不参与缓动 */
  draggingId?: string | null;
  /** 位置缓动时间常数（秒） */
  moveTau?: number;
  /** 透明度缓动时间常数（秒） */
  fadeTau?: number;
}

/** 推进一帧缓动；返回是否仍在动（用于决定是否继续 rAF） */
export function stepGalaxy(
  nodes: GalaxyNode[],
  links: GalaxyLink[],
  dt: number,
  options: StepOptions = {},
): boolean {
  const moveK = easeFactor(dt, options.moveTau ?? 0.16);
  const fadeK = easeFactor(dt, options.fadeTau ?? 0.2);
  let moving = false;

  for (const node of nodes) {
    if (node.id !== options.draggingId) {
      const dx = node.tx - node.x;
      const dy = node.ty - node.y;
      if (Math.abs(dx) > 0.05 || Math.abs(dy) > 0.05) {
        node.x += dx * moveK;
        node.y += dy * moveK;
        moving = true;
      } else if (dx !== 0 || dy !== 0) {
        node.x = node.tx;
        node.y = node.ty;
      }
    }
    if (Math.abs(node.tr - node.r) > 0.05) {
      node.r += (node.tr - node.r) * moveK;
      moving = true;
    } else {
      node.r = node.tr;
    }
    if (Math.abs(node.talpha - node.alpha) > 0.004) {
      node.alpha += (node.talpha - node.alpha) * fadeK;
      moving = true;
    } else {
      node.alpha = node.talpha;
    }
  }

  for (const link of links) {
    if (link.progress < 1) {
      link.progress = Math.min(1, link.progress + dt / 0.6);
      moving = true;
    }
  }

  return moving;
}

export interface Viewport {
  scale: number;
  offsetX: number;
  offsetY: number;
}

/** 让整张图刚好放进画布，留出边距 */
export function fitViewport(bounds: GalaxyBounds, width: number, height: number, padding = 48): Viewport {
  const scale = Math.min(
    (width - padding * 2) / Math.max(1, bounds.width),
    (height - padding * 2) / Math.max(1, bounds.height),
  );
  const clamped = Math.max(0.12, Math.min(2.4, scale));
  const centerX = (bounds.minX + bounds.maxX) / 2;
  const centerY = (bounds.minY + bounds.maxY) / 2;
  return {
    scale: clamped,
    offsetX: width / 2 - centerX * clamped,
    offsetY: height / 2 - centerY * clamped,
  };
}

export function worldToScreen(node: { x: number; y: number }, viewport: Viewport) {
  return {
    x: node.x * viewport.scale + viewport.offsetX,
    y: node.y * viewport.scale + viewport.offsetY,
  };
}

export function screenToWorld(x: number, y: number, viewport: Viewport) {
  return {
    x: (x - viewport.offsetX) / viewport.scale,
    y: (y - viewport.offsetY) / viewport.scale,
  };
}

/** 以指针为锚点缩放，返回新的视口 */
export function zoomAt(viewport: Viewport, screenX: number, screenY: number, factor: number): Viewport {
  const nextScale = Math.max(0.15, Math.min(3.2, viewport.scale * factor));
  const world = screenToWorld(screenX, screenY, viewport);
  return {
    scale: nextScale,
    offsetX: screenX - world.x * nextScale,
    offsetY: screenY - world.y * nextScale,
  };
}

/** 命中测试：从后往前找（后画的在上层） */
export function hitTestNodes(
  nodes: GalaxyNode[],
  worldX: number,
  worldY: number,
  tolerance = 2,
): GalaxyNode | null {
  for (let i = nodes.length - 1; i >= 0; i -= 1) {
    const node = nodes[i];
    if (node.alpha < 0.25) continue;
    const distance = Math.hypot(node.x - worldX, node.y - worldY);
    if (distance <= node.r + tolerance) return node;
  }
  return null;
}

export interface LabelPlacement {
  /** 标签中心（世界坐标） */
  x: number;
  y: number;
  width: number;
  height: number;
}

interface Rect {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

const intersects = (a: Rect, b: Rect) =>
  a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;

/**
 * 标签避让：优先放在节点上方，放不下依次尝试下/右/左/斜上方。
 * 所有候选都冲突时宁可不画，也不叠出重影。
 */
export function placeLabels(
  nodes: GalaxyNode[],
  options: { fontSize?: number; maxLabels?: number; maxWidth?: number } = {},
): Map<string, LabelPlacement> {
  const fontSize = options.fontSize ?? 11;
  const maxWidth = options.maxWidth ?? 96;
  const maxLabels = options.maxLabels ?? 220;
  const placed: Rect[] = [];
  const result = new Map<string, LabelPlacement>();

  const candidates = nodes
    .filter((node) => node.talpha > 0.2 && node.alpha > 0.2 && node.level <= 2)
    .sort((a, b) => {
      if (a.level !== b.level) return a.level - b.level;
      if (b.weight !== a.weight) return b.weight - a.weight;
      return a.id < b.id ? -1 : 1;
    })
    .slice(0, maxLabels);

  for (const node of candidates) {
    const estimated = Math.min(maxWidth, Math.max(16, node.label.length * fontSize * 0.72));
    const height = fontSize + 4;
    const gap = node.r + 5;
    const offsets: Array<[number, number]> = [
      [0, -gap - height / 2],
      [0, gap + height / 2],
      [gap + estimated / 2 + 2, 0],
      [-gap - estimated / 2 - 2, 0],
      [0, -gap - height * 1.6],
    ];
    for (const [dx, dy] of offsets) {
      const rect: Rect = {
        left: node.x + dx - estimated / 2,
        top: node.y + dy - height / 2,
        right: node.x + dx + estimated / 2,
        bottom: node.y + dy + height / 2,
      };
      // 与节点圆本身也不该重叠（外圈标签允许贴边）
      const hitsNode =
        Math.abs(dx) < estimated / 2 + node.r && Math.abs(dy) < height / 2 + node.r;
      if (hitsNode && dx === 0 && dy === 0) continue;
      if (placed.some((other) => intersects(rect, other))) continue;
      placed.push(rect);
      result.set(node.id, { x: node.x + dx, y: node.y + dy, width: estimated, height });
      break;
    }
  }

  return result;
}
