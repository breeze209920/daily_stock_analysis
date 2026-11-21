import { describe, expect, it } from 'vitest';
import {
  DEFAULT_SPIN,
  LENS_MAX_SCALE,
  LENS_MAX_SCALE_CHILD,
  LENS_MIN_READABLE_RADIUS,
  MARKET_NODE_ID,
  averageChange,
  colorFor,
  computeMetrics,
  formatAmountYi,
  formatSignedPct,
  hitTest,
  labelPlacement,
  layoutGraph,
  nodeRadius,
  nodeRenderState,
  stepGraph,
  toLayoutPoint,
  toScreenPoint,
  type ForceNodeInput,
  type GraphState,
} from '../forceGraphLayout';

const child = (over: Partial<ForceNodeInput> = {}): ForceNodeInput => ({
  code: '801016.SI',
  name: '种植业',
  changePct: 1.5,
  amountYi: 100,
  memberCount: 12,
  memberTotal: 14,
  upCount: 8,
  downCount: 3,
  flatCount: 1,
  children: [],
  ...over,
});

const level1 = (over: Partial<ForceNodeInput> = {}): ForceNodeInput => ({
  code: '801010.SI',
  name: '农林牧渔',
  changePct: 1.0,
  amountYi: 300,
  memberCount: 30,
  memberTotal: 32,
  upCount: 20,
  downCount: 9,
  flatCount: 1,
  children: [child()],
  ...over,
});

const INDUSTRIES = [
  level1(),
  level1({ code: '801080.SI', name: '电子', changePct: -2.0, amountYi: 900, children: [child({ code: '801081.SI', name: '半导体' })] }),
  level1({ code: '801780.SI', name: '银行', changePct: 0, amountYi: 600, children: [] }),
];

const settle = (state: GraphState, frames = 240): GraphState => {
  // 自转会让循环永远「还在动」，平滑位置相关断言先停转，避免把旋转算进去
  state.spin = 0;
  for (let index = 0; index < frames; index += 1) stepGraph(state, 1 / 60);
  return state;
};

describe('forceGraphLayout', () => {
  it('一级行业按成交额降序排在外环，且角度固定（逐日稳定）', () => {
    const state = layoutGraph(null, INDUSTRIES, new Set(), 800, 600);
    const ring = state.nodes.filter((node) => node.level === 1);

    expect(ring.map((node) => node.name)).toEqual(['电子', '银行', '农林牧渔']);
    const metrics = computeMetrics(800, 600);
    for (const node of ring) {
      const distance = Math.hypot(node.tx - metrics.centerX, node.ty - metrics.centerY);
      expect(distance).toBeCloseTo(metrics.ringRadius, 4);
    }
    // 重复布局（同一份数据）角度不变：位置稳定才看得出当天的颜色变化
    const again = layoutGraph(null, INDUSTRIES, new Set(), 800, 600);
    expect(again.nodeIndex.get('801080.SI')!.tx).toBeCloseTo(state.nodeIndex.get('801080.SI')!.tx, 6);
    expect(again.nodeIndex.get('801080.SI')!.ty).toBeCloseTo(state.nodeIndex.get('801080.SI')!.ty, 6);
  });

  it('大盘中枢连到每个一级行业，二级节点只连自己的父节点', () => {
    const state = layoutGraph(null, INDUSTRIES, new Set(['801010.SI']), 800, 600);

    const hubEdges = state.edges.filter((edge) => edge.sourceId === MARKET_NODE_ID);
    expect(hubEdges).toHaveLength(3);
    const childEdge = state.edges.find((edge) => edge.level === 2 && edge.targetId.startsWith('801010.SI'));
    expect(childEdge).toEqual({ sourceId: '801010.SI', targetId: '801010.SI::801016.SI', level: 2 });
    expect(state.nodeIndex.get(MARKET_NODE_ID)!.level).toBe(0);
  });

  it('二级节点展开：首屏就地淡入；挂载后展开则从父节点长出来', () => {
    // 首次布局（无前态）：直接落在内环目标位置，靠透明度淡入，首屏不乱飞
    const first = layoutGraph(null, INDUSTRIES, new Set(['801010.SI']), 800, 600);
    const firstChild = first.nodeIndex.get('801010.SI::801016.SI')!;
    expect(firstChild.x).toBeCloseTo(firstChild.tx, 6);
    expect(firstChild.y).toBeCloseTo(firstChild.ty, 6);
    expect(firstChild.alpha).toBe(0);

    const collapsed = layoutGraph(null, INDUSTRIES, new Set(), 800, 600);
    const collapsedChild = collapsed.nodeIndex.get('801010.SI::801016.SI')!;
    expect(collapsedChild.talpha).toBe(0);
    expect(collapsedChild.alpha).toBe(0);

    // 挂载后从收起态展开：起点 = 父节点位置（「从一级行业长出来」）
    const expanded = layoutGraph(collapsed, INDUSTRIES, new Set(['801010.SI']), 800, 600);
    const childNode = expanded.nodeIndex.get('801010.SI::801016.SI')!;
    const parent = expanded.nodeIndex.get('801010.SI')!;
    expect(childNode.talpha).toBe(1);
    expect(childNode.x).toBeCloseTo(parent.x, 6);
    expect(childNode.y).toBeCloseTo(parent.y, 6);

    const metrics = computeMetrics(800, 600);
    settle(expanded);
    expect(Math.hypot(childNode.x - metrics.centerX, childNode.y - metrics.centerY)).toBeLessThan(metrics.ringRadius);
    expect(childNode.alpha).toBe(1);
  });

  it('已存在的节点在重算布局时不瞬移，目标位置随尺寸平滑迁移', () => {
    const wide = settle(layoutGraph(null, INDUSTRIES, new Set(['801010.SI']), 1200, 700));
    const node = wide.nodeIndex.get('801010.SI')!;
    const before = { x: node.x, y: node.y };

    const narrow = layoutGraph(wide, INDUSTRIES, new Set(['801010.SI']), 640, 700);
    const moved = narrow.nodeIndex.get('801010.SI')!;
    // 单帧前进量受指数趋近限制，不会一步跳到新目标
    expect(moved.x).toBeCloseTo(before.x, 6);
    expect(moved.y).toBeCloseTo(before.y, 6);
    expect(Math.abs(moved.tx - moved.x)).toBeGreaterThan(1);
    settle(narrow);
    expect(moved.x).toBeCloseTo(moved.tx, 1);
  });

  it('收起后二级节点淡出并被回收，不会越积越多', () => {
    let state = layoutGraph(null, INDUSTRIES, new Set(['801010.SI', '801080.SI']), 800, 600);
    expect(state.nodes.some((node) => node.level === 2)).toBe(true);

    state = layoutGraph(state, INDUSTRIES, new Set(), 800, 600);
    state = settle(state);

    expect(state.nodes.every((node) => node.level !== 2)).toBe(true);
    expect(state.edges.every((edge) => edge.level !== 2)).toBe(true);
  });

  it('动画收敛：stepGraph 返回值从「还在动」变成「已停稳」', () => {
    const state = layoutGraph(null, INDUSTRIES, new Set(['801010.SI']), 800, 600);

    expect(stepGraph(state, 1 / 60)).toBe(true);
    const settled = settle(state);
    expect(stepGraph(settled, 1 / 60)).toBe(false);
    for (const node of settled.nodes) {
      expect(node.x).toBeCloseTo(node.tx, 1);
      expect(node.y).toBeCloseTo(node.ty, 1);
      expect(node.r).toBeCloseTo(node.tr, 1);
    }
  });

  it('帧率无关：一帧走 100ms 与两帧各走 50ms 落点接近', () => {
    const fast = settle(layoutGraph(null, INDUSTRIES, new Set(['801010.SI']), 800, 600), 0);
    const slow = settle(layoutGraph(null, INDUSTRIES, new Set(['801010.SI']), 800, 600), 0);
    stepGraph(fast, 0.1);
    stepGraph(slow, 0.05);
    stepGraph(slow, 0.05);

    const a = fast.nodeIndex.get('801080.SI')!;
    const b = slow.nodeIndex.get('801080.SI')!;
    expect(Math.abs(a.x - b.x)).toBeLessThan(1.5);
    expect(Math.abs(a.y - b.y)).toBeLessThan(1.5);
  });

  it('命中测试按半径判定，空白处返回 null', () => {
    const state = layoutGraph(null, INDUSTRIES, new Set(['801010.SI']), 800, 600);
    settle(state);

    const hub = state.nodeIndex.get(MARKET_NODE_ID)!;
    expect(hitTest(state, hub.x, hub.y)?.id).toBe(MARKET_NODE_ID);
    expect(hitTest(state, hub.x + hub.r + 6, hub.y)).toBeNull();

    const childNode = state.nodeIndex.get('801010.SI::801016.SI')!;
    expect(hitTest(state, childNode.x, childNode.y)?.id).toBe(childNode.id);
  });

  it('二级节点刚出现（透明度低）时不参与命中，避免点不到却被抢焦点', () => {
    const state = layoutGraph(null, INDUSTRIES, new Set(['801010.SI']), 800, 600);
    const childNode = state.nodeIndex.get('801010.SI::801016.SI')!;
    childNode.alpha = 0.05;
    expect(hitTest(state, childNode.x, childNode.y)?.id).not.toBe(childNode.id);
  });

  it('半径与颜色：成交额越大越大，红涨绿跌', () => {
    expect(nodeRadius(900, 900, 1)).toBeGreaterThan(nodeRadius(100, 900, 1));
    expect(nodeRadius(100, 900, 1)).toBeGreaterThan(nodeRadius(100, 900, 2));
    expect(colorFor(3)).toContain('229, 57, 53');
    expect(colorFor(-3)).toContain('0, 137, 123');
    expect(colorFor(0)).toContain('128, 136, 148');
    // 幅度越大越不透明
    expect(colorFor(4)).not.toBe(colorFor(0.4));
  });

  it('汇总与格式化：中枢取一级等权平均，金额/百分比显示稳定', () => {
    expect(averageChange(INDUSTRIES)).toBeCloseTo(-0.33, 2);
    expect(averageChange([])).toBe(0);
    expect(formatAmountYi(512.3)).toBe('512 亿');
    expect(formatAmountYi(20000)).toBe('2.00 万亿');
    expect(formatSignedPct(1.234)).toBe('+1.23%');
    expect(formatSignedPct(-1.2)).toBe('-1.20%');
  });

  it('窗口尺寸变化时重算半径与中心，不残留旧坐标', () => {
    const wide = layoutGraph(null, INDUSTRIES, new Set(), 1200, 500);
    const narrow = layoutGraph(wide, INDUSTRIES, new Set(), 640, 500);

    expect(narrow.centerX).toBeCloseTo(320, 4);
    expect(narrow.nodeIndex.get('801080.SI')!.tx).toBeLessThan(wide.nodeIndex.get('801080.SI')!.tx);
    expect(narrow.nodes).toHaveLength(wide.nodes.length);
  });

  it('申万真实规模（31 一级 / 131 二级）下同层节点不重叠，且都在画布内', () => {
    const realScale: ForceNodeInput[] = Array.from({ length: 31 }, (_, index) =>
      level1({
        code: `8010${String(index).padStart(2, '0')}.SI`,
        name: `行业${index}`,
        // 成交额差异拉满，逼出最大的半径分档
        amountYi: index === 0 ? 1000 : 1000 / (index + 1),
        children: Array.from({ length: index < 5 ? 12 : 3 }, (_, childIndex) =>
          child({
            code: `8010${String(index).padStart(2, '0')}${childIndex}.SI`,
            name: `子行业${index}-${childIndex}`,
            amountYi: childIndex === 0 ? 300 : 300 / (childIndex + 1),
          }),
        ),
      }),
    );
    const expandedAll = new Set(realScale.map((item) => item.code));

    for (const [width, height] of [[1440, 460], [820, 460], [366, 460]] as const) {
      const state = settle(layoutGraph(null, realScale, expandedAll, width, height), 400);
      const levels: Array<0 | 1 | 2> = [1, 2];
      for (const level of levels) {
        const sameLevel = state.nodes.filter((node) => node.level === level);
        for (let i = 0; i < sameLevel.length; i += 1) {
          for (let j = i + 1; j < sameLevel.length; j += 1) {
            const a = sameLevel[i];
            const b = sameLevel[j];
            const gap = Math.hypot(a.x - b.x, a.y - b.y) - (a.r + b.r);
            // 容差 0.5px：半径已经按弧长均分收紧到上限，不该再有肉眼可见的重叠
            expect(gap).toBeGreaterThan(-0.5);
          }
        }
      }
      for (const node of state.nodes) {
        expect(node.x - node.r).toBeGreaterThanOrEqual(-1);
        expect(node.x + node.r).toBeLessThanOrEqual(width + 1);
        expect(node.y - node.r).toBeGreaterThanOrEqual(-1);
        expect(node.y + node.r).toBeLessThanOrEqual(height + 1);
      }
    }
  });

  it('标签沿半径向外散开：右半边左对齐、左半边右对齐，二级仍在正下方', () => {
    const state = layoutGraph(null, INDUSTRIES, new Set(['801010.SI']), 800, 600);
    settle(state);
    const metrics = computeMetrics(800, 600);

    const right = state.nodes.find((node) => node.level === 1 && node.x > metrics.centerX)!;
    const left = state.nodes.find((node) => node.level === 1 && node.x < metrics.centerX)!;
    const rightSpot = labelPlacement(right, metrics.centerX, metrics.centerY);
    const leftSpot = labelPlacement(left, metrics.centerX, metrics.centerY);

    expect(rightSpot.align).toBe('left');
    expect(leftSpot.align).toBe('right');
    // 标签比节点更靠外：不会压在圆环上
    expect(Math.hypot(rightSpot.x - metrics.centerX, rightSpot.y - metrics.centerY)).toBeGreaterThan(
      Math.hypot(right.x - metrics.centerX, right.y - metrics.centerY),
    );

    const childNode = state.nodeIndex.get('801010.SI::801016.SI')!;
    const childSpot = labelPlacement(childNode, metrics.centerX, metrics.centerY);
    expect(childSpot.align).toBe('center');
    expect(childSpot.y).toBeCloseTo(childNode.y + childNode.r + 8, 6);
  });

  it('自转：spin>0 时角度持续推进并保持循环在跑，spin=0 时静止', () => {
    const state = layoutGraph(null, INDUSTRIES, new Set(), 800, 600);
    expect(state.spin).toBeCloseTo(DEFAULT_SPIN, 6);

    const before = state.rotation;
    expect(stepGraph(state, 0.5)).toBe(true);
    expect(state.rotation).toBeGreaterThan(before);
    // 一整圈之后回到原点，不会无限增长
    for (let i = 0; i < 400; i += 1) stepGraph(state, 0.5);
    expect(Math.abs(state.rotation)).toBeLessThan(Math.PI * 2 + 1e-6);

    state.spin = 0;
    const frozen = state.rotation;
    settle(state, 400);
    expect(state.rotation).toBe(frozen);
  });

  it('自转只改「看得见的坐标」：布局目标与命中判定都跟着转', () => {
    const state = layoutGraph(null, INDUSTRIES, new Set(), 800, 600);
    settle(state, 400);
    const node = state.nodeIndex.get('801080.SI')!;
    const layout = { x: node.x, y: node.y };

    state.rotation = Math.PI / 2;
    const rotated = nodeRenderState(state, node);
    expect(Math.hypot(rotated.x - state.centerX, rotated.y - state.centerY)).toBeCloseTo(
      Math.hypot(layout.x - state.centerX, layout.y - state.centerY),
      6,
    );
    expect(node.x).toBeCloseTo(layout.x, 6);   // 布局目标本身没被改写

    // 命中测试按旋转后的位置判定，所以点「看到的地方」能选中
    expect(hitTest(state, rotated.x, rotated.y)?.id).toBe(node.id);
    // 反解回布局坐标也应能对上（指针换算用）
    const back = toLayoutPoint(state, rotated.x, rotated.y);
    expect(back.x).toBeCloseTo(layout.x, 6);
    expect(back.y).toBeCloseTo(layout.y, 6);
    // toScreenPoint 与 nodeRenderState 在同一旋转下一致
    const screen = toScreenPoint(state, layout.x, layout.y);
    expect(screen.x).toBeCloseTo(rotated.x, 6);
    expect(screen.y).toBeCloseTo(rotated.y, 6);
  });

  it('悬停放大镜：指针处放大到最大、镜片外不放大，且把附近节点向外推开', () => {
    const state = layoutGraph(null, INDUSTRIES, new Set(), 800, 600);
    settle(state, 400);
    state.rotation = 0;
    state.spin = 0;
    const node = state.nodeIndex.get('801080.SI')!;

    const plain = nodeRenderState(state, node);
    expect(plain.scale).toBe(1);
    expect(plain.r).toBeCloseTo(node.r, 6);

    // 指针正好落在节点上：最大放大、不位移
    state.pointer = { x: node.x, y: node.y };
    const magnified = nodeRenderState(state, node);
    expect(magnified.scale).toBeCloseTo(LENS_MAX_SCALE, 6);
    expect(magnified.r).toBeGreaterThan(plain.r * 1.5);
    expect(magnified.x).toBeCloseTo(node.x, 3);

    // 指针旁边（仍在镜片内）：既放大又被推离指针
    state.pointer = { x: node.x - state.lensRadius * 0.4, y: node.y };
    const pushed = nodeRenderState(state, node);
    expect(pushed.scale).toBeGreaterThan(1);
    expect(pushed.scale).toBeLessThan(LENS_MAX_SCALE);
    expect(pushed.x).toBeGreaterThan(node.x - 0.001);   // 往远离指针的方向挪

    // 镜片之外：完全不受影响
    state.pointer = { x: node.x + state.lensRadius * 2, y: node.y };
    const outside = nodeRenderState(state, node);
    expect(outside.scale).toBe(1);
    expect(outside.x).toBeCloseTo(node.x, 6);

    // 指针移开就恢复
    state.pointer = null;
    expect(nodeRenderState(state, node).scale).toBe(1);
  });

  it('放大是连续的：指针移动 1px 不会造成跳变（不会抖）', () => {
    const state = layoutGraph(null, INDUSTRIES, new Set(), 800, 600);
    settle(state, 400);
    state.rotation = 0;
    state.spin = 0;
    const node = state.nodeIndex.get('801080.SI')!;
    const sample = (offset: number) => {
      state.pointer = { x: node.x + offset, y: node.y };
      return nodeRenderState(state, node);
    };

    // 镜片中心附近最容易「弹飞」，这里每像素的位移必须几乎不可见
    for (const offset of [0, 1, 2, 3]) {
      const a = sample(offset);
      const b = sample(offset + 1);
      expect(Math.abs(a.x - b.x)).toBeLessThan(0.8);
      // 半径变化按「相对量」看：大节点绝对值天然更大，4%/px 属于平滑放大而非跳变
      expect(Math.abs(a.r - b.r)).toBeLessThan(a.r * 0.06);
    }
    // 整段扫过去每像素的变化都是有界的：是连续放大，不是跳变
    for (const offset of [0, 5, 10, 20, 30, 45, 60, 80, 100, 118, 119]) {
      const a = sample(offset);
      const b = sample(offset + 1);
      expect(Math.abs(a.r - b.r)).toBeLessThan(a.r * 0.08 + 0.2);
      expect(Math.abs(a.x - b.x)).toBeLessThan(2.2);
      expect(Math.abs(a.y - b.y)).toBeLessThan(0.8);
    }
    // 同一个输入得到同一个输出（纯函数，无累积状态）
    state.pointer = { x: node.x + 12, y: node.y };
    expect(nodeRenderState(state, node)).toEqual(nodeRenderState(state, node));
  });

  it('圈内小点（二级子行业）也能被放大到看得清', () => {
    // 造一个「同父节点下一大一小」的二级点：小的那个常态只有几像素
    const parent = level1({
      code: '801010.SI',
      name: '农林牧渔',
      children: [
        child({ code: '801016.SI', name: '种植业', amountYi: 300 }),
        child({ code: '801015.SI', name: '渔业', amountYi: 1 }),
      ],
    });
    const state = layoutGraph(null, [parent, ...INDUSTRIES.slice(1)], new Set(['801010.SI']), 800, 600);
    settle(state, 400);
    state.rotation = 0;
    state.spin = 0;
    const dot = state.nodeIndex.get('801010.SI::801015.SI')!;
    expect(dot.r).toBeLessThan(8);            // 常态就是个小点
    const big = state.nodeIndex.get('801010.SI::801016.SI')!;
    expect(big.r).toBeGreaterThan(dot.r);

    const plain = nodeRenderState(state, dot);
    state.pointer = { x: dot.x, y: dot.y };
    const magnified = nodeRenderState(state, dot);

    expect(magnified.r).toBeGreaterThanOrEqual(LENS_MIN_READABLE_RADIUS - 0.01);
    expect(magnified.r).toBeGreaterThan(plain.r * 3);
    expect(magnified.scale).toBeLessThanOrEqual(LENS_MAX_SCALE_CHILD);
    // 小点在镜片边缘依旧回到原样
    state.pointer = { x: dot.x + state.lensRadius * 1.2, y: dot.y };
    expect(nodeRenderState(state, dot).scale).toBe(1);
  });

  it('标签在竖直方向附近淡出：自转经过正上 / 正下时不出现跳边', () => {
    const state = layoutGraph(null, INDUSTRIES, new Set(), 800, 600);
    settle(state, 400);
    const metrics = computeMetrics(800, 600);
    const radius = metrics.ringRadius;

    const atTop = layoutGraph(null, INDUSTRIES, new Set(), 800, 600).nodes.find((node) => node.level === 1)!;
    atTop.x = metrics.centerX;
    atTop.y = metrics.centerY - radius;
    expect(labelPlacement(atTop, metrics.centerX, metrics.centerY).alpha).toBe(0);

    const atRight = { ...atTop, x: metrics.centerX + radius, y: metrics.centerY };
    expect(labelPlacement(atRight, metrics.centerX, metrics.centerY).alpha).toBe(1);

    const slightlyOff = { ...atTop, x: metrics.centerX + radius * Math.sin(0.2), y: metrics.centerY - radius * Math.cos(0.2) };
    const partial = labelPlacement(slightlyOff, metrics.centerX, metrics.centerY).alpha;
    expect(partial).toBeGreaterThanOrEqual(0);
    expect(partial).toBeLessThanOrEqual(1);
  });
});
