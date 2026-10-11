import type React from 'react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ChevronsDownUp, ChevronsUpDown } from 'lucide-react';
import { Tooltip } from '../common/Tooltip';
import {
  MARKET_NODE_ID,
  LENS_LABEL_SCALE,
  colorFor,
  computeMetrics,
  drawOrder,
  formatAmountYi,
  formatSignedPct,
  hitTest,
  labelPlacement,
  layoutGraph,
  nodeRenderState,
  DEFAULT_SPIN,
  stepGraph,
  toLayoutPoint,
  toScreenPoint,
  type ForceNodeInput,
  type GraphNode,
  type GraphState,
} from '../../utils/forceGraphLayout';

/** 默认展开成交额最大的前 N 个一级行业：首屏就有层级信息量，但不至于糊成一片。 */
const DEFAULT_EXPANDED = 3;
/** 二级行业超过这个数量只画点、不写字（悬停再显示），避免小字互相压住。 */
const CHILD_LABEL_LIMIT = 8;
/** 一级行业只给成交额最大的这些常驻名称，其余悬停再显示：31 个全写会糊成一片。 */
const LEVEL1_LABEL_LIMIT = 10;

interface IndustryForceGraphProps {
  industries: ForceNodeInput[];
  /** 点圆心「大盘」时的动作：交给上层打开大盘视图（复盘 / 大盘模块）。 */
  onOpenMarket?: () => void;
  className?: string;
}

/**
 * 可动势力图：申万一级（外环）→ 二级（内弧）的两层层级图。
 *
 * 渲染走 canvas + requestAnimationFrame（160+ 节点/边稳定 60fps），
 * 动画是「当前值 → 目标值」的指数趋近：位置、半径、透明度都不跳变；
 * 交互（悬停高亮、点击展开/收起、点选看明细）同帧响应，
 * 停稳后自动停掉 rAF，不空转。
 */
export const IndustryForceGraph: React.FC<IndustryForceGraphProps> = ({
  industries,
  onOpenMarket,
  className = '',
}) => {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stateRef = useRef<GraphState | null>(null);
  const rafRef = useRef<number | null>(null);
  const lastFrameRef = useRef<number>(0);
  const hoverIdRef = useRef<string | null>(null);
  const selectedIdRef = useRef<string | null>(null);
  /** 常驻显示名称的一级行业 id 集合（按成交额取头部）。 */
  const labelledRef = useRef<Set<string>>(new Set());
  /** 拖拽自转：按住拖动时用指针相对圆心的角度增量改自转角。 */
  const dragRef = useRef<{ angle: number; moved: number } | null>(null);
  /** 本次按下是否拖动了（拖动过就把随后的 click 当成「转图」而非「点节点」）。 */
  const draggedRef = useRef(false);
  const reducedMotionRef = useRef(false);

  const [size, setSize] = useState({ width: 720, height: 420 });
  /** 展开集合的「手动覆盖」：为空表示还没交互过，此时用默认展开的头部几个大类。 */
  const [expandedOverride, setExpandedOverride] = useState<Set<string> | null>(null);
  /** 提示卡内容：只在节点变化或位置真的移动时更新，避免每帧都触发 React 重渲染。 */
  const [focusSnapshot, setFocusSnapshot] = useState<{ node: GraphNode; x: number; y: number } | null>(null);

  // 默认展开成交额最大的几个大类；数据刷新时保留用户自己的展开状态（探索不被打断）
  const defaultExpanded = useMemo(
    () =>
      [...industries]
        .sort((left, right) => right.amountYi - left.amountYi)
        .slice(0, DEFAULT_EXPANDED)
        .map((item) => item.code),
    [industries],
  );
  const expanded = useMemo(
    () => expandedOverride ?? new Set(defaultExpanded),
    [expandedOverride, defaultExpanded],
  );

  useEffect(() => {
    labelledRef.current = new Set(
      [...industries]
        .sort((left, right) => right.amountYi - left.amountYi)
        .slice(0, LEVEL1_LABEL_LIMIT)
        .map((item) => item.code),
    );
  }, [industries]);

  // 尊重系统的「减少动态效果」：关掉自转，放大镜保留（它是交互反馈，不是装饰动画）
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return undefined;
    const query = window.matchMedia('(prefers-reduced-motion: reduce)');
    const apply = () => {
      reducedMotionRef.current = query.matches;
      const state = stateRef.current;
      if (state) state.spin = query.matches || state.pointer ? 0 : DEFAULT_SPIN;
    };
    apply();
    query.addEventListener?.('change', apply);
    return () => query.removeEventListener?.('change', apply);
  }, []);

  // 尺寸自适应（含 DPR），容器变了才重算
  useEffect(() => {
    const wrap = wrapRef.current;
    if (!wrap || typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (!rect) return;
      const width = Math.max(280, Math.round(rect.width));
      const height = Math.max(260, Math.round(rect.height));
      setSize((prev) => (Math.abs(prev.width - width) < 2 && Math.abs(prev.height - height) < 2 ? prev : { width, height }));
    });
    observer.observe(wrap);
    return () => observer.disconnect();
  }, []);

  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    const state = stateRef.current;
    if (!canvas || !state) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const dpr = typeof window === 'undefined' ? 1 : Math.min(window.devicePixelRatio || 1, 2);
    const { width, height } = state;
    if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const metrics = computeMetrics(width, height);

    // 层级参考环：给「内外两层」一个空间锚点
    ctx.save();
    ctx.setLineDash([3, 5]);
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.20)';
    ctx.lineWidth = 1;
    for (const radius of [metrics.childRingRadius, metrics.ringRadius]) {
      ctx.beginPath();
      ctx.arc(metrics.centerX, metrics.centerY, radius, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();

    const focusId = hoverIdRef.current ?? selectedIdRef.current;
    const focused = focusId ? state.nodeIndex.get(focusId) : undefined;
    const related = new Set<string>();
    if (focused) {
      related.add(focused.id);
      state.edges.forEach((edge) => {
        if (edge.sourceId === focused.id) related.add(edge.targetId);
        if (edge.targetId === focused.id) related.add(edge.sourceId);
      });
    }

    // 连线：中枢 → 一级 用更淡的底色线，一级 → 二级 在聚焦时提亮
    state.edges.forEach((edge) => {
      const source = state.nodeIndex.get(edge.sourceId);
      const target = state.nodeIndex.get(edge.targetId);
      if (!source || !target) return;
      const alpha = Math.min(source.alpha, target.alpha);
      if (alpha <= 0.02) return;
      const from = nodeRenderState(state, source);
      const to = nodeRenderState(state, target);
      const isRelated = related.has(edge.sourceId) && related.has(edge.targetId);
      const highlight = focused ? isRelated : edge.level === 1;
      ctx.beginPath();
      ctx.moveTo(from.x, from.y);
      ctx.lineTo(to.x, to.y);
      if (focused) {
        ctx.strokeStyle = highlight
          ? `rgba(226, 232, 240, ${0.55 * alpha})`
          : `rgba(148, 163, 184, ${0.10 * alpha})`;
        ctx.lineWidth = highlight ? 1.6 : 1;
      } else {
        ctx.strokeStyle = `rgba(148, 163, 184, ${(edge.level === 1 ? 0.24 : 0.34) * alpha})`;
        ctx.lineWidth = 1;
      }
      ctx.stroke();
    });

    // 节点
    ctx.font = '10px system-ui, -apple-system, "Segoe UI", sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    drawOrder(state).forEach((node) => {
      if (node.alpha <= 0.02) return;
      const dim = focused ? !related.has(node.id) : false;
      const nodeAlpha = node.alpha * (dim ? 0.32 : 1);
      const isFocused = focused?.id === node.id;
      const disp = nodeRenderState(state, node);
      const radius = disp.r * (isFocused ? 1.08 : 1);
      const pctText = formatSignedPct(node.data.changePct);

      ctx.beginPath();
      ctx.arc(disp.x, disp.y, radius, 0, Math.PI * 2);
      ctx.fillStyle = colorFor(node.data.changePct, nodeAlpha);
      ctx.fill();
      ctx.lineWidth = isFocused ? 2 : 1;
      ctx.strokeStyle = isFocused
        ? `rgba(248, 250, 252, ${0.95 * node.alpha})`
        : `rgba(15, 23, 42, ${0.55 * nodeAlpha})`;
      ctx.stroke();

      const showLabel =
        isFocused
        || (node.level === 1 && labelledRef.current.has(node.id))
        || (node.level === 2
          && (disp.scale >= LENS_LABEL_SCALE                     // 被放大镜放得够大：顺带把名字写出来
            || (state.expanded.has(node.parentId ?? '')
              && (node.parentId ? (state.nodeIndex.get(node.parentId)?.data.children?.length ?? 0) <= CHILD_LABEL_LIMIT : false))));

      if (!showLabel) {
        // 外圈没挂名称的节点：把涨跌直接打在节点里（够大）或紧贴节点下方，保证每个行业都看得到涨跌
        if (node.level > 1) return;
        const insidePct = radius >= 15;
        const text = pctText;
        ctx.font = `600 ${insidePct && radius >= 26 ? 11 : 10}px system-ui, -apple-system, "Segoe UI", sans-serif`;
        const textWidth = ctx.measureText(text).width;
        const textY = insidePct ? disp.y : disp.y + radius + 8;
        if (!insidePct) {
          ctx.fillStyle = `rgba(15, 23, 42, ${0.6 * nodeAlpha})`;
          ctx.fillRect(disp.x - textWidth / 2 - 3, textY - 5.5, textWidth + 6, 11);
        }
        ctx.textAlign = 'center';
        ctx.fillStyle = insidePct
          ? `rgba(255, 255, 255, ${0.95 * nodeAlpha})`
          : dim
            ? `rgba(226, 232, 240, ${0.5 * node.alpha})`
            : `rgba(241, 245, 249, ${0.95 * nodeAlpha})`;
        ctx.fillText(text, disp.x, textY);
        return;
      }

      // 有名称的节点：一级把涨跌并进这句标签里（一个节点只写一次涨跌），二级只写名字
      const label = node.level === 1 ? `${node.name} ${pctText}` : node.name;
      ctx.font = `${node.level === 1 ? 11 : 9}px system-ui, -apple-system, "Segoe UI", sans-serif`;
      const textWidth = ctx.measureText(label).width;
      const spot = labelPlacement({ ...node, x: disp.x, y: disp.y, r: disp.r }, metrics.centerX, metrics.centerY);
      const labelAlpha = nodeAlpha * spot.alpha * (isFocused ? 1 : 0.95);
      if (labelAlpha <= 0.02) return;
      ctx.textAlign = spot.align;
      const backdropX = spot.align === 'left' ? spot.x - 3 : spot.align === 'right' ? spot.x - textWidth - 3 : spot.x - textWidth / 2 - 3;
      ctx.fillStyle = `rgba(15, 23, 42, ${0.6 * labelAlpha})`;
      ctx.fillRect(backdropX, spot.y - 6, textWidth + 6, 12);
      ctx.fillStyle = dim ? `rgba(226, 232, 240, ${0.45 * node.alpha})` : `rgba(241, 245, 249, ${0.95 * labelAlpha})`;
      ctx.fillText(label, spot.x, spot.y);
      ctx.textAlign = 'center';
    });

    // 放大镜镜片：给悬停一个「看得见的作用范围」，也让放大这件事一眼可懂
    if (state.pointer) {
      const lens = toScreenPoint(state, state.pointer.x, state.pointer.y);
      const gradient = ctx.createRadialGradient(lens.x, lens.y, state.lensRadius * 0.25, lens.x, lens.y, state.lensRadius);
      gradient.addColorStop(0, 'rgba(148, 163, 184, 0.16)');
      gradient.addColorStop(1, 'rgba(148, 163, 184, 0)');
      ctx.beginPath();
      ctx.arc(lens.x, lens.y, state.lensRadius, 0, Math.PI * 2);
      ctx.fillStyle = gradient;
      ctx.fill();
      ctx.beginPath();
      ctx.arc(lens.x, lens.y, state.lensRadius, 0, Math.PI * 2);
      ctx.setLineDash([2, 4]);
      ctx.strokeStyle = 'rgba(226, 232, 240, 0.28)';
      ctx.lineWidth = 1;
      ctx.stroke();
      ctx.setLineDash([]);
    }
  }, []);

  const syncFocus = useCallback(() => {
    const state = stateRef.current;
    const focusId = hoverIdRef.current ?? selectedIdRef.current;
    const node = focusId && state ? state.nodeIndex.get(focusId) : undefined;
    setFocusSnapshot((prev) => {
      if (!node) return prev === null ? prev : null;
      if (prev && prev.node === node && Math.abs(prev.x - node.x) < 0.5 && Math.abs(prev.y - node.y) < 0.5) {
        return prev;
      }
      return { node, x: node.x, y: node.y };
    });
  }, []);

  /** 动画步进函数放在 ref 里：内部要递归排下一帧，用 ref 自引用可避免 TDZ 与闭包过期。 */
  const tickRef = useRef<(now: number) => void>(() => undefined);

  useEffect(() => {
    tickRef.current = (now: number) => {
      const state = stateRef.current;
      if (!state) {
        rafRef.current = null;
        return;
      }
      const dt = lastFrameRef.current ? (now - lastFrameRef.current) / 1000 : 1 / 60;
      lastFrameRef.current = now;
      const moving = stepGraph(state, dt);
      draw();
      syncFocus();
      // 观测点：自转角（供端到端校验「确实在转 / 悬停会停」）
      wrapRef.current?.setAttribute('data-rotation', state.rotation.toFixed(3));
      wrapRef.current?.setAttribute('data-lens', state.pointer ? 'on' : 'off');
      // 自转 / 悬停（放大镜要跟着指针走）时保持刷新，其余情况停掉循环不空转
      if (moving || hoverIdRef.current || state.pointer) {
        rafRef.current = window.requestAnimationFrame(tickRef.current);
      } else {
        rafRef.current = null;
      }
    };
  }, [draw, syncFocus]);

  /** 交互后确保动画循环在跑：静止时也要重绘一次（高亮 / 展开的起点）。 */
  const ensureLoop = useCallback(() => {
    if (rafRef.current !== null) return;
    lastFrameRef.current = 0;
    rafRef.current = window.requestAnimationFrame((time) => tickRef.current(time));
  }, []);

  useEffect(() => {
    if (!industries.length) {
      stateRef.current = null;
      setFocusSnapshot(null);
      return undefined;
    }
    stateRef.current = layoutGraph(stateRef.current, industries, expanded, size.width, size.height);
    draw();
    ensureLoop();
    return () => {
      if (rafRef.current !== null) {
        window.cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, [industries, expanded, size.width, size.height, draw, ensureLoop]);

  useEffect(() => () => {
    if (rafRef.current !== null) window.cancelAnimationFrame(rafRef.current);
  }, []);

  const toLocal = useCallback((event: React.PointerEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current;
    if (!canvas) return { x: 0, y: 0 };
    const rect = canvas.getBoundingClientRect();
    return { x: event.clientX - rect.left, y: event.clientY - rect.top };
  }, []);

  const handlePointerMove = useCallback(
    (event: React.PointerEvent<HTMLCanvasElement>) => {
      const state = stateRef.current;
      if (!state) return;
      const { x, y } = toLocal(event);

      // 拖拽转动：按住拖动时按「指针相对圆心的角度增量」改自转角
      const drag = dragRef.current;
      if (drag) {
        const angle = Math.atan2(y - state.centerY, x - state.centerX);
        let delta = angle - drag.angle;
        if (delta > Math.PI) delta -= Math.PI * 2;
        if (delta < -Math.PI) delta += Math.PI * 2;
        state.rotation = (state.rotation + delta) % (Math.PI * 2);
        drag.angle = angle;
        drag.moved += Math.abs(delta) * Math.max(state.centerX, state.centerY) * 0.5;
      }

      // 放大镜：指针换算回布局坐标后交给纯函数做局部放大，指针在图上时停转便于点选
      state.pointer = toLayoutPoint(state, x, y);
      if (state.spin !== 0) state.spin = 0;

      const node = hitTest(state, x, y);
      const nextId = node ? node.id : null;
      if (nextId === hoverIdRef.current && !drag) return;
      hoverIdRef.current = nextId;
      ensureLoop();
    },
    [toLocal, ensureLoop],
  );

  const handlePointerLeave = useCallback(() => {
    const state = stateRef.current;
    if (state) {
      state.pointer = null;
      if (!reducedMotionRef.current) state.spin = DEFAULT_SPIN;
    }
    dragRef.current = null;
    hoverIdRef.current = null;
    ensureLoop();
  }, [ensureLoop]);

  const handlePointerDown = useCallback(
    (event: React.PointerEvent<HTMLCanvasElement>) => {
      const state = stateRef.current;
      if (!state) return;
      const { x, y } = toLocal(event);
      dragRef.current = { angle: Math.atan2(y - state.centerY, x - state.centerX), moved: 0 };
      event.currentTarget.setPointerCapture?.(event.pointerId);
    },
    [toLocal],
  );

  const handlePointerUp = useCallback((event: React.PointerEvent<HTMLCanvasElement>) => {
    event.currentTarget.releasePointerCapture?.(event.pointerId);
    const moved = dragRef.current?.moved ?? 0;
    dragRef.current = null;
    // 拖动过就不算点击：避免「转一下图」被误判成展开 / 收起
    draggedRef.current = moved > 6;
  }, []);

  const handleClick = useCallback((event: React.PointerEvent<HTMLCanvasElement>) => {
    if (draggedRef.current) {
      draggedRef.current = false;
      return;
    }
    const state = stateRef.current;
    if (!state) return;
    const { x, y } = toLocal(event);
    const node = hitTest(state, x, y);
    if (!node) {
      selectedIdRef.current = null;
      setFocusSnapshot(null);
      return;
    }
    if (node.id === MARKET_NODE_ID) {
      // 圆心的大盘节点：点它看大盘（展开 / 收起全部挪到画布右上角的小按钮）
      onOpenMarket?.();
      return;
    }
    if (node.level === 1) {
      selectedIdRef.current = node.id;
      const next = new Set(expanded);
      if (next.has(node.id)) next.delete(node.id);
      else next.add(node.id);
      setExpandedOverride(next);
      ensureLoop();
      return;
    }
    selectedIdRef.current = node.id;
    setFocusSnapshot({ node, x: node.x, y: node.y });
    ensureLoop();
  }, [toLocal, ensureLoop, expanded, onOpenMarket]);

  /** 展开 / 收起全部二级行业（原先把这件事放在圆心，圆心让给「看大盘」了）。 */
  const toggleAllExpanded = useCallback(() => {
    const state = stateRef.current;
    setExpandedOverride((prev) => {
      const current = prev ?? new Set(defaultExpanded);
      if (current.size) return new Set();
      const all = state ? state.nodes.filter((item) => item.level === 1).map((item) => item.id) : [];
      return new Set(all);
    });
    ensureLoop();
  }, [defaultExpanded, ensureLoop]);

  const focusNode = focusSnapshot?.node ?? null;
  const focusX = focusSnapshot?.x ?? 0;
  const focusY = focusSnapshot?.y ?? 0;

  const ariaLabel = useMemo(() => {
    const top = [...industries]
      .sort((left, right) => right.amountYi - left.amountYi)
      .slice(0, 6)
      .map((item) => `${item.name}${formatSignedPct(item.changePct)}`)
      .join('，');
    return `行业势力图：${industries.length} 个申万一级行业（成交额降序前六：${top}）`;
  }, [industries]);

  return (
    <div
      ref={wrapRef}
      className={`relative h-[460px] w-full ${className}`}
      data-testid="industry-force-graph"
      data-expanded={expanded.size}
      data-selected={focusSnapshot?.node.id ?? ''}
    >
      <canvas
        ref={canvasRef}
        role="img"
        aria-label={ariaLabel}
        data-testid="industry-force-canvas"
        onPointerMove={handlePointerMove}
        onPointerLeave={handlePointerLeave}
        onPointerDown={handlePointerDown}
        onPointerUp={handlePointerUp}
        onClick={handleClick}
        className="h-full w-full cursor-pointer touch-none select-none"
        style={{ width: size.width, height: size.height }}
      />

      {focusNode ? (
        <div
          data-testid="industry-force-tooltip"
          className="pointer-events-none absolute z-10 w-56 rounded-lg border border-border/70 bg-elevated/95 px-3 py-2 text-[11px] leading-relaxed text-foreground shadow-lg backdrop-blur"
          style={{
            left: Math.min(Math.max(focusX + 12, 8), Math.max(8, size.width - 232)),
            top: Math.min(Math.max(focusY - 8, 8), Math.max(8, size.height - 120)),
          }}
        >
          <div className="flex items-center justify-between gap-2">
            <span className="font-semibold">{focusNode.name}</span>
            <span
              className="font-mono font-semibold"
              style={{ color: focusNode.data.changePct > 0 ? 'rgb(229,57,53)' : focusNode.data.changePct < 0 ? 'rgb(0,137,123)' : undefined }}
            >
              {formatSignedPct(focusNode.data.changePct)}
            </span>
          </div>
          <div className="mt-1 text-muted-text">
            {focusNode.level === 2 ? '申万二级' : focusNode.level === 1 ? '申万一级' : '全市场'} · 等权{' '}
            {focusNode.data.memberCount} 只（涨 {focusNode.data.upCount} / 跌 {focusNode.data.downCount} / 平{' '}
            {focusNode.data.flatCount}）
          </div>
          <div className="text-muted-text">成交额 {formatAmountYi(focusNode.data.amountYi)}</div>
          {focusNode.data.leader ? (
            <div className="text-muted-text">
              领涨 {focusNode.data.leader.name || focusNode.data.leader.code} {formatSignedPct(focusNode.data.leader.changePct)}
            </div>
          ) : null}
          {focusNode.data.laggard ? (
            <div className="text-muted-text">
              领跌 {focusNode.data.laggard.name || focusNode.data.laggard.code} {formatSignedPct(focusNode.data.laggard.changePct)}
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="pointer-events-none absolute bottom-1 left-2 flex items-center gap-2 text-[9px] text-muted-text">
        <span>跌幅</span>
        <span
          className="h-1.5 w-24 rounded-full"
          style={{
            background:
              'linear-gradient(90deg, rgba(0,137,123,0.94), rgba(0,137,123,0.36), rgba(128,136,148,0.34), rgba(229,57,53,0.36), rgba(229,57,53,0.94))',
          }}
        />
        <span>涨幅</span>
        <span className="ml-1">圆面积 = 成交额</span>
      </div>

      <div className="absolute right-1 top-1 flex items-center gap-1">
        <Tooltip content={expanded.size ? '收起全部二级行业' : '展开全部二级行业'}>
          <button
            type="button"
            onClick={toggleAllExpanded}
            aria-label={expanded.size ? '收起全部二级行业' : '展开全部二级行业'}
            data-testid="industry-force-toggle-all"
            className="rounded-lg border border-border/50 bg-elevated/80 p-1 text-muted-text transition-colors hover:border-sky-500/40 hover:text-sky-500"
          >
            {expanded.size ? (
              <ChevronsDownUp className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <ChevronsUpDown className="h-3.5 w-3.5" aria-hidden="true" />
            )}
          </button>
        </Tooltip>
      </div>
    </div>
  );
};

export default IndustryForceGraph;
