/**
 * 行业势力图的布局 / 动画 / 命中测试（纯函数，便于单测）。
 *
 * 为什么不用物理引擎：行业层级是**确定**的父子关系，不是自由网络。
 * 用「一级排外环、二级按父节点扇区排内弧」的解析式布局，位置逐日稳定
 * （同一行业今天和明天的角度一致，颜色变化才是当天的信息量），
 * 也天然避免力导向那种展开时的抖动与相互挤压。
 *
 * 动画统统走「当前值 → 目标值」的指数趋近：
 *   cur += (target - cur) * (1 - exp(-k * dt))
 * 好处是与帧率无关（掉帧也只是走得慢一点，不会跳变），也不会过冲抖振。
 */

export interface ForceQuote {
  code: string;
  name: string;
  changePct: number;
}

export interface ForceNodeInput {
  code: string;
  name: string;
  changePct: number;
  amountYi: number;
  memberCount: number;
  memberTotal: number;
  upCount: number;
  downCount: number;
  flatCount: number;
  leader?: ForceQuote | null;
  laggard?: ForceQuote | null;
  children?: ForceNodeInput[];
}

export interface GraphNode {
  id: string;
  code: string;
  name: string;
  /** 0 = 大盘中枢，1 = 一级行业，2 = 二级行业 */
  level: 0 | 1 | 2;
  parentId: string | null;
  data: ForceNodeInput;
  /** 当前显示状态（参与动画） */
  x: number;
  y: number;
  r: number;
  alpha: number;
  /** 目标状态（布局算出来的） */
  tx: number;
  ty: number;
  tr: number;
  talpha: number;
  /** 交互态 */
  hovered: boolean;
  active: boolean;
}

export interface GraphEdge {
  sourceId: string;
  targetId: string;
  level: 1 | 2;
}

export interface GraphState {
  nodes: GraphNode[];
  nodeIndex: Map<string, GraphNode>;
  edges: GraphEdge[];
  expanded: Set<string>;
  width: number;
  height: number;
  centerX: number;
  centerY: number;
}

export interface LayoutMetrics {
  centerX: number;
  centerY: number;
  ringRadius: number;
  childRingRadius: number;
}

export const MARKET_NODE_ID = '__market__';

/** 指数趋近系数：位移与半径用同一档，透明度略快，避免「淡入已经完成但还在飞」。 */
const POSITION_K = 9.5;
const ALPHA_K = 13;

/** 动画收敛阈值：都小于这个值就认为静止，可以停下 rAF（省电、也便于测延迟）。 */
const SETTLE_EPSILON = 0.22;
const SETTLE_ALPHA = 0.01;

/** 二级节点的最小半径与最小间隙：放射堆叠时按这两个值算一圈能放几个。 */
const MIN_CHILD_RADIUS = 2.4;
const CHILD_GAP = 1.8;

export function nodeRadius(amountYi: number, maxAmountYi: number, level: 0 | 1 | 2): number {
  const safeMax = maxAmountYi > 0 ? maxAmountYi : 1;
  const ratio = Math.max(0, Math.min(1, amountYi / safeMax));
  const scaled = Math.sqrt(ratio);
  if (level === 0) return 20 + 8 * scaled;
  if (level === 1) return 11 + 25 * scaled;
  return 4.5 + 11 * scaled;
}

export function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

/**
 * 按「这段弧上分给每个节点的长度」反推半径上限。
 *
 * 节点数一多（申万一级 31 个、某个大类下 10+ 个二级），固定半径必然互相压住；
 * 这里用弧长均分来兜底：圆再多也不会重叠，代价是极端情况下「面积 ∝ 成交额」
 * 会被压到上限（也仍然保持单调，不会颠倒大小关系）。
 */
export function capRadiusFor(count: number, ringRadius: number, span: number, min: number, max: number): number {
  const arcPerNode = (ringRadius * span) / Math.max(1, count);
  return clamp(arcPerNode / 2 - 2.5, min, max);
}

/** A 股口径：红涨绿跌；透明度随幅度放大（与热力图方块同一套观感）。 */
export function colorFor(changePct: number, alpha = 1): string {
  const intensity = Math.min(Math.abs(changePct) / 4, 1);
  const a = (0.42 + 0.55 * intensity) * alpha;
  if (changePct > 0) return `rgba(229, 57, 53, ${a.toFixed(3)})`;
  if (changePct < 0) return `rgba(0, 137, 123, ${a.toFixed(3)})`;
  return `rgba(128, 136, 148, ${(0.34 * alpha).toFixed(3)})`;
}

export function computeMetrics(width: number, height: number): LayoutMetrics {
  const centerX = width / 2;
  const centerY = height / 2;
  const base = Math.max(120, Math.min(width, height));
  return {
    centerX,
    centerY,
    ringRadius: base * 0.34,
    childRingRadius: base * 0.19,
  };
}

const level1Angle = (index: number, count: number): number =>
  -Math.PI / 2 + (index / Math.max(1, count)) * Math.PI * 2;

/**
 * 按「一级外环 + 二级内弧」算目标位置，并把新出现 / 消失的节点接进现有动画状态。
 *
 * - 收起时二级节点目标 opacity=0、半径收缩，动画结束后从 state 里剔除；
 * - 展开时二级节点从父节点位置出发（x/y 初值 = 父节点当前位置），再移到内弧目标。
 */
export function layoutGraph(
  previous: GraphState | null,
  industries: ForceNodeInput[],
  expanded: ReadonlySet<string>,
  width: number,
  height: number,
): GraphState {
  const metrics = computeMetrics(width, height);
  const nodes: GraphNode[] = [];
  const nodeIndex = new Map<string, GraphNode>();
  const edges: GraphEdge[] = [];

  const maxLevel1Amount = industries.reduce((max, item) => Math.max(max, item.amountYi), 0);
  const maxChildAmount = industries.reduce(
    (max, item) => (item.children ?? []).reduce((inner, child) => Math.max(inner, child.amountYi), max),
    0,
  );

  const mkNode = (
    id: string,
    level: 0 | 1 | 2,
    parentId: string | null,
    data: ForceNodeInput,
    tx: number,
    ty: number,
    tr: number,
    talpha: number,
  ): GraphNode => {
    const prev = previous?.nodeIndex.get(id);
    const parent = parentId ? previous?.nodeIndex.get(parentId) : undefined;
    // 之前就看得见的节点接着当前位置走（不瞬移）；隐藏态刚展开的二级节点
    // 从父节点位置长出来。首次布局没有前态，直接落在目标位置（首屏不该乱飞）。
    const start = prev && prev.talpha > 0 ? prev : (previous ? parent ?? prev : undefined);
    const node: GraphNode = {
      id,
      code: data.code,
      name: data.name,
      level,
      parentId,
      data,
      x: start ? start.x : tx,
      y: start ? start.y : ty,
      r: prev ? prev.r : level === 2 ? tr * 0.2 : tr,
      // 已有节点保持当前透明度，避免每次切换到视图时整体闪一下
      alpha: prev ? prev.alpha : level === 2 ? 0 : 1,
      tx,
      ty,
      tr,
      talpha,
      hovered: false,
      active: previous?.nodeIndex.get(id)?.active ?? false,
    };
    nodes.push(node);
    nodeIndex.set(id, node);
    return node;
  };

  // 中枢：所有一级行业都连到它，用一条视觉主线表达「大盘 ↔ 行业」的关联
  mkNode(
    MARKET_NODE_ID,
    0,
    null,
    {
      code: MARKET_NODE_ID,
      name: '大盘',
      changePct: averageChange(industries),
      amountYi: industries.reduce((sum, item) => sum + item.amountYi, 0),
      memberCount: industries.reduce((sum, item) => sum + item.memberCount, 0),
      memberTotal: industries.reduce((sum, item) => sum + item.memberTotal, 0),
      upCount: industries.reduce((sum, item) => sum + item.upCount, 0),
      downCount: industries.reduce((sum, item) => sum + item.downCount, 0),
      flatCount: industries.reduce((sum, item) => sum + item.flatCount, 0),
    },
    metrics.centerX,
    metrics.centerY,
    nodeRadius(1, 1, 0),
    1,
  );

  const sorted = [...industries].sort((left, right) => right.amountYi - left.amountYi);
  // 外环上每两个一级节点之间的弧长决定半径上限：31 个大类也不会互相压住
  const level1Cap = capRadiusFor(sorted.length, metrics.ringRadius, Math.PI * 2, 6, 34);
  sorted.forEach((item, index) => {
    const angle = level1Angle(index, sorted.length);
    const x = metrics.centerX + Math.cos(angle) * metrics.ringRadius;
    const y = metrics.centerY + Math.sin(angle) * metrics.ringRadius;
    mkNode(
      item.code,
      1,
      MARKET_NODE_ID,
      item,
      x,
      y,
      Math.min(nodeRadius(item.amountYi, maxLevel1Amount, 1), level1Cap),
      1,
    );
    edges.push({ sourceId: MARKET_NODE_ID, targetId: item.code, level: 1 });

    const children = item.children ?? [];
    const isOpen = expanded.has(item.code);
    const sector = (Math.PI * 2) / Math.max(1, sorted.length);
    const span = sector * 0.78;
    const childCount = children.length;

    // 二级节点排在内弧上：一圈放不下就往外再叠一圈（同一扇区内放射堆叠）。
    // 半径始终按「本圈弧长 ÷ 本圈节点数」收紧，所以无论多少个二级行业都不会互相压住；
    // 真到了放不下的地步（面板太窄 + 全部展开），宁可不画也不硬塞。
    const maxChildRing = Math.max(metrics.childRingRadius + 4, metrics.ringRadius - level1Cap - 6);
    let ring = Math.max(6, Math.min(metrics.childRingRadius, maxChildRing));
    let cursor = 0;
    while (cursor < childCount && ring <= maxChildRing + 0.001) {
      const perRing = Math.max(1, Math.floor((ring * span) / (MIN_CHILD_RADIUS * 2 + CHILD_GAP)));
      const slice = children.slice(cursor, cursor + perRing);
      const cap = capRadiusFor(slice.length, ring, span, MIN_CHILD_RADIUS, 15);
      const radii = slice.map((child) => Math.min(nodeRadius(child.amountYi, maxChildAmount, 2), cap));
      const widest = radii.length ? Math.max(...radii) : MIN_CHILD_RADIUS;

      slice.forEach((child, sliceIndex) => {
        const t = slice.length === 1 ? 0.5 : (sliceIndex + 0.5) / slice.length;
        const childAngle = angle - span / 2 + span * t;
        const cx = metrics.centerX + Math.cos(childAngle) * ring;
        const cy = metrics.centerY + Math.sin(childAngle) * ring;
        const id = `${item.code}::${child.code}`;
        mkNode(
          id,
          2,
          item.code,
          child,
          isOpen ? cx : metrics.centerX + Math.cos(angle) * ring,
          isOpen ? cy : metrics.centerY + Math.sin(angle) * ring,
          radii[sliceIndex],
          isOpen ? 1 : 0,
        );
        edges.push({ sourceId: item.code, targetId: id, level: 2 });
      });

      cursor += slice.length;
      ring += widest * 2 + CHILD_GAP;
    }
  });

  return {
    nodes,
    nodeIndex,
    edges,
    expanded: new Set(expanded),
    width,
    height,
    centerX: metrics.centerX,
    centerY: metrics.centerY,
  };
}

export function averageChange(industries: ForceNodeInput[]): number {
  if (!industries.length) return 0;
  const sum = industries.reduce((total, item) => total + item.changePct, 0);
  return Math.round((sum / industries.length) * 100) / 100;
}

/**
 * 推进一帧动画：返回 true 表示还没停稳（调用方继续 rAF），false 可以停。
 * 同时把完全淡出的二级节点从状态里摘掉，避免越积越多。
 */
export function stepGraph(state: GraphState, dtSeconds: number): boolean {
  const dt = Math.max(0, Math.min(0.1, dtSeconds));
  const positionEase = 1 - Math.exp(-POSITION_K * dt);
  const alphaEase = 1 - Math.exp(-ALPHA_K * dt);
  let moving = false;

  for (const node of state.nodes) {
    const dx = node.tx - node.x;
    const dy = node.ty - node.y;
    const dr = node.tr - node.r;
    const da = node.talpha - node.alpha;
    node.x += dx * positionEase;
    node.y += dy * positionEase;
    node.r += dr * positionEase;
    node.alpha += da * alphaEase;

    if (Math.abs(dx) > SETTLE_EPSILON || Math.abs(dy) > SETTLE_EPSILON || Math.abs(dr) > SETTLE_EPSILON) {
      moving = true;
    } else {
      node.x = node.tx;
      node.y = node.ty;
      node.r = node.tr;
    }
    if (Math.abs(da) > SETTLE_ALPHA) moving = true;
    else node.alpha = node.talpha;
  }

  const faded = state.nodes.filter((node) => node.level === 2 && node.talpha === 0 && node.alpha < 0.02);
  if (faded.length) {
    const dropped = new Set(faded.map((node) => node.id));
    state.nodes = state.nodes.filter((node) => !dropped.has(node.id));
    dropped.forEach((id) => state.nodeIndex.delete(id));
    state.edges = state.edges.filter((edge) => !dropped.has(edge.targetId));
    moving = true;
  }

  return moving;
}

/** 命中测试：从最上层（后画的）往前找，先命中小的二级节点。 */
export function hitTest(state: GraphState, x: number, y: number, padding = 3): GraphNode | null {
  for (let index = state.nodes.length - 1; index >= 0; index -= 1) {
    const node = state.nodes[index];
    if (node.alpha < 0.25) continue;
    const dx = node.x - x;
    const dy = node.y - y;
    const radius = node.r + padding;
    if (dx * dx + dy * dy <= radius * radius) return node;
  }
  return null;
}

/** 有序绘制顺序：一级/中枢在下，二级浮在它们之上。 */
export function drawOrder(state: GraphState): GraphNode[] {
  return [...state.nodes].sort((left, right) => left.level - right.level);
}

export function formatAmountYi(value: number): string {
  if (!Number.isFinite(value)) return '--';
  if (value >= 10000) return `${(value / 10000).toFixed(2)} 万亿`;
  return `${value.toFixed(0)} 亿`;
}

export function formatSignedPct(value: number): string {
  if (!Number.isFinite(value)) return '--';
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;
}

export interface LabelPlacement {
  x: number;
  y: number;
  align: 'left' | 'right' | 'center';
}

/**
 * 一级行业的名称沿半径向外放（而不是统一压在节点下方）。
 *
 * 31 个节点绕成一圈时，邻居之间的角距只有 20 多像素，统一方向写名字必然互相压；
 * 沿半径向外、并按左右半边换对齐方式，标签朝圆外散开，冲突面最小。
 * 二级节点数量多、且贴着自己的父节点，仍放在节点正下方。
 */
export function labelPlacement(node: GraphNode, centerX: number, centerY: number): LabelPlacement {
  if (node.level !== 1) {
    return { x: node.x, y: node.y + node.r + 8, align: 'center' };
  }
  const dirX = node.x - centerX;
  const dirY = node.y - centerY;
  const length = Math.hypot(dirX, dirY) || 1;
  const offset = node.r + 7;
  return {
    x: node.x + (dirX / length) * offset,
    y: node.y + (dirY / length) * offset,
    align: dirX >= 0 ? 'left' : 'right',
  };
}
