import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react';
import type {
  CSSProperties,
  MouseEvent as ReactMouseEvent,
  PointerEvent as ReactPointerEvent,
} from 'react';
import { Activity, RotateCcw } from 'lucide-react';

import type {
  MarketForceIndustry,
  MarketForceStockMetrics,
} from '../../api/marketForceMap';
import {
  FACTOR_DEFINITIONS,
  buildFactorGraph,
  buildSpatialGrid,
  hitTestSpatialGrid,
  screenToWorld,
  worldToScreen,
  type FactorGraphNode,
  type FactorKey,
  type FactorModel,
  type ViewportTransform,
} from '../../utils/forceFactorModel';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

/**
 * 标签宽度缓存（font + text → px）。
 * 因子图上千个节点时，每帧对每个标签调用 measureText 是主要 CPU 开销之一；
 * 标签内容与字号在会话内基本不变，缓存后只在首帧付出成本。
 */
const labelWidthCache = new Map<string, number>();

interface FactorForceCanvasProps {
  industries: MarketForceIndustry[];
  stocks: Record<string, MarketForceStockMetrics>;
  factorModel: FactorModel;
  selectedStockCode?: string;
  onSelectStock?: (code: string, name?: string) => void;
  onSelectIndustry?: (code: string) => void;
  className?: string;
}

interface HoverState {
  node: FactorGraphNode;
  x: number;
  y: number;
}

const MIN_SCALE = 0.35;
const MAX_SCALE = 5;
const MUTED_EDGE = 'rgba(132, 151, 176, 0.13)';

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function nodeLabel(node: FactorGraphNode): string {
  if (node.kind === 'market') return 'A股市场 · 因子中枢';
  if (node.kind === 'factor') return `${node.label} · 权重 ${
    Math.round((FACTOR_DEFINITIONS.find((item) => item.key === node.factorKey)?.weight || 0) * 100)
  }%`;
  if (node.kind === 'stock') {
    return `${node.label} ${node.code || ''} · 综合 ${node.score?.toFixed(1) ?? '--'}`;
  }
  return `${node.label} · 综合 ${node.score?.toFixed(1) ?? '--'}`;
}

function nodeColor(node: FactorGraphNode, resolveColor: (color: string) => string): string {
  if (node.kind === 'market') return resolveColor('var(--text)');
  if (node.kind === 'factor') return resolveColor(node.color);
  if ((node.changePct || 0) > 0) return 'rgba(244, 93, 99, 0.92)';
  if ((node.changePct || 0) < 0) return 'rgba(31, 190, 159, 0.92)';
  return 'rgba(139, 153, 172, 0.9)';
}

export function FactorForceCanvas({
  industries,
  stocks,
  factorModel,
  selectedStockCode,
  onSelectStock,
  onSelectIndustry,
  className = '',
}: FactorForceCanvasProps) {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const viewportRef = useRef<ViewportTransform>({ scale: 0.55, offsetX: 0, offsetY: 0 });
  const dragRef = useRef<{
    pointerId: number;
    x: number;
    y: number;
    offsetX: number;
    offsetY: number;
    moved: number;
  } | null>(null);
  const hoverRef = useRef<FactorGraphNode | null>(null);
  const frameRef = useRef<number | null>(null);
  const suppressClickRef = useRef(false);
  const animationStartRef = useRef(0);
  const lastRenderedAtRef = useRef(0);
  // ── 轨道旋转 / 个股聚焦 ────────────────────────────────────────────────
  /** 当前整体旋转角（弧度），围绕图中心缓慢自转 */
  const rotationRef = useRef(0);
  /** 聚焦目标角：命中个股时把该节点转到正上方，到位后置空回到自转 */
  const rotationTargetRef = useRef<number | null>(null);
  /** 上一帧时间戳，用于把转速换算成帧率无关的增量 */
  const spinTsRef = useRef(0);
  /** 聚焦「转卖」特效起始时间（一次性脉冲） */
  const focusPulseRef = useRef(0);
  const [size, setSize] = useState({ width: 1000, height: 500 });
  const [selectedFactor, setSelectedFactor] = useState<FactorKey | null>(null);
  const [hover, setHover] = useState<HoverState | null>(null);
  const [frameStats, setFrameStats] = useState({ drawMs: 0, fps: 0 });
  /** 键盘导航当前聚焦的节点 id 与读屏播报文案 */
  const [keyboardNodeId, setKeyboardNodeId] = useState<string | null>(null);
  const [keyboardMessage, setKeyboardMessage] = useState('');

  const graph = useMemo(
    () => buildFactorGraph(industries, stocks, factorModel, 1000),
    [industries, stocks, factorModel],
  );
  const spatialGrid = useMemo(
    () => buildSpatialGrid(graph.nodes),
    [graph.nodes],
  );
  const selectedNodeId = selectedStockCode
    ? `stock:${selectedStockCode}`
    : '';

  const fitViewport = useCallback(() => {
    const maxExtent = graph.nodes.reduce(
      (maximum, node) => Math.max(maximum, Math.abs(node.x), Math.abs(node.y)),
      1,
    );
    const scale = clamp(
      Math.min((size.width - 88) / (maxExtent * 2), (size.height - 64) / (maxExtent * 2)),
      MIN_SCALE,
      MAX_SCALE,
    );
    viewportRef.current = { scale, offsetX: 0, offsetY: 0 };
  }, [graph.nodes, size.height, size.width]);

  useEffect(() => {
    const element = wrapRef.current;
    if (!element) return undefined;
    const update = () => {
      const rect = element.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        setSize({
          width: Math.round(rect.width),
          height: Math.round(rect.height),
        });
      }
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    fitViewport();
  }, [fitViewport]);

  const draw = useCallback(
    (now = performance.now()) => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      const ctx = canvas.getContext('2d', { alpha: true });
      if (!ctx) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 1.75);
      const targetWidth = Math.round(size.width * dpr);
      const targetHeight = Math.round(size.height * dpr);
      if (canvas.width !== targetWidth || canvas.height !== targetHeight) {
        canvas.width = targetWidth;
        canvas.height = targetHeight;
      }
      const drawStartedAt = performance.now();
      const { width, height } = size;
      const viewport = viewportRef.current;
      const graphScale = viewport.scale;
      const hoverNode = hoverRef.current;
      const wrapperStyle = wrapRef.current ? getComputedStyle(wrapRef.current) : null;
      const lightTheme = !document.documentElement.classList.contains('dark');
      const resolveColor = (color: string) => {
        if (!color.startsWith('var(')) return color;
        const variable = color.slice(4, -1).trim();
        return wrapperStyle?.getPropertyValue(variable).trim() || palette('blue-30');
      };
      const progress = animationStartRef.current
        ? clamp((now - animationStartRef.current) / 520, 0, 1)
        : 1;

      // 轨道旋转：节点绕图中心整体旋转；命中测试用逆变换把指针还原到未旋转坐标
      const rotation = rotationRef.current;
      const cosR = Math.cos(rotation);
      const sinR = Math.sin(rotation);
      const project = (nx: number, ny: number) =>
        worldToScreen(nx * cosR - ny * sinR, nx * sinR + ny * cosR, width, height, viewport);

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);
      ctx.lineCap = 'round';

      for (const [radius, opacity] of [
        [92, 0.16],
        [196, 0.12],
        [286, 0.09],
        [366, 0.06],
      ] as const) {
        const center = worldToScreen(0, 0, width, height, viewport);
        ctx.beginPath();
        ctx.arc(center.x, center.y, radius * graphScale, 0, Math.PI * 2);
        ctx.strokeStyle = `rgba(108, 188, 224, ${opacity * progress})`;
        ctx.lineWidth = 1;
        ctx.stroke();
      }

      const focusFactorId = selectedFactor ? `factor:${selectedFactor}` : '';
      const shouldDrawStockEdges = graphScale >= 0.72 || Boolean(hoverNode?.kind === 'stock');
      const connectedIndustryIds = new Set<string>();
      if (selectedFactor) {
        for (const edge of graph.edges) {
          if (edge.source === focusFactorId) connectedIndustryIds.add(edge.target);
        }
      }

      ctx.save();
      for (const edge of graph.edges) {
        if (edge.kind === 'stock' && !shouldDrawStockEdges) continue;
        const source = graph.nodeIndex.get(edge.source);
        const target = graph.nodeIndex.get(edge.target);
        if (!source || !target) continue;
        const selected =
          (!selectedFactor && !selectedNodeId) ||
          edge.source === focusFactorId ||
          (selectedFactor && connectedIndustryIds.has(edge.target)) ||
          edge.source === `industry:${selectedStockCode}` ||
          edge.target === selectedNodeId;
        if (!selected && (edge.kind === 'factor' || edge.kind === 'stock')) continue;
        const start = project(source.x, source.y);
        const end = project(target.x, target.y);
        if (
          Math.max(start.x, end.x) < -20 ||
          Math.min(start.x, end.x) > width + 20 ||
          Math.max(start.y, end.y) < -20 ||
          Math.min(start.y, end.y) > height + 20
        ) {
          continue;
        }
        ctx.beginPath();
        ctx.moveTo(start.x, start.y);
        ctx.lineTo(end.x, end.y);
        const highlighted =
          edge.source === focusFactorId ||
          edge.target === selectedNodeId;
        ctx.strokeStyle = highlighted
          ? 'rgba(93, 204, 235, 0.62)'
          : selectedFactor
            ? 'rgba(96, 191, 222, 0.16)'
            : MUTED_EDGE;
        ctx.lineWidth = highlighted ? 1.15 : 0.65;
        ctx.stroke();
      }
      ctx.restore();

      for (const node of graph.nodes) {
        const screen = project(node.x, node.y);
        const radius = Math.max(0.8, node.radius * graphScale);
        if (
          screen.x < -radius - 30 ||
          screen.x > width + radius + 30 ||
          screen.y < -radius - 30 ||
          screen.y > height + radius + 30
        ) {
          continue;
        }
        const isHovered = hoverNode?.id === node.id;
        const isSelected =
          node.id === selectedNodeId ||
          (selectedFactor != null && node.factorKey === selectedFactor);
        const factorRelated =
          !selectedFactor ||
          node.kind === 'market' ||
          node.kind === 'factor' ||
          connectedIndustryIds.has(node.id);
        const alpha = progress * (factorRelated || isSelected || isHovered ? 1 : 0.16);
        const paintRadius = radius * (isHovered || isSelected ? 1.35 : 1);

        ctx.beginPath();
        ctx.arc(screen.x, screen.y, paintRadius, 0, Math.PI * 2);
        ctx.fillStyle = nodeColor(node, resolveColor);
        ctx.globalAlpha = alpha;
        ctx.fill();
        ctx.globalAlpha = 1;
        if (isSelected || isHovered) {
          ctx.beginPath();
          ctx.arc(screen.x, screen.y, paintRadius + 3, 0, Math.PI * 2);
          ctx.strokeStyle = isHovered ? palette('white-04') : 'rgba(244, 197, 94, 0.9)';
          ctx.lineWidth = isHovered ? 1.3 : 1;
          ctx.stroke();
        }
      }

      // 聚焦「转卖」特效：选中个股处扩散两圈金色光环，0.9s 内淡出
      const pulseAge = focusPulseRef.current ? (now - focusPulseRef.current) / 900 : 1;
      if (pulseAge >= 0 && pulseAge < 1 && selectedNodeId) {
        const focused = graph.nodes.find((item) => item.id === selectedNodeId);
        if (focused) {
          const screen = project(focused.x, focused.y);
          const baseRadius = Math.max(6, focused.radius * graphScale);
          for (const delay of [0, 0.25]) {
            const t = pulseAge - delay;
            if (t < 0 || t > 1) continue;
            ctx.beginPath();
            ctx.arc(screen.x, screen.y, baseRadius * (1 + t * 3.2), 0, Math.PI * 2);
            ctx.strokeStyle = `rgba(244, 197, 94, ${(1 - t) * 0.85})`;
            ctx.lineWidth = Math.max(0.6, 2 - t * 1.4);
            ctx.stroke();
          }
        }
      }

      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      // 标签占位盒：先到先得，后来的标签若会压住已放置的标签就跳过，
      // 避免密集区的文字叠在一起出现「重影」观感。
      const placedLabels: Array<{ left: number; top: number; right: number; bottom: number }> = [];
      for (const node of graph.nodes) {
        const isHoveredNode = hoverNode?.id === node.id;
        const showLabel =
          node.kind === 'factor' ||
          node.kind === 'market' ||
          (node.kind === 'industry' && graphScale >= 0.46) ||
          (node.kind === 'subIndustry' && graphScale >= 1.15) ||
          (node.kind === 'stock' && node.id === selectedNodeId);
        if (!showLabel) continue;
        // 悬停节点由 DOM tooltip 负责显示，这里不再重复画一遍，避免文字重影
        if (isHoveredNode) continue;
        const screen = project(node.x, node.y);
        if (
          screen.x < -50 ||
          screen.x > width + 50 ||
          screen.y < -20 ||
          screen.y > height + 20
        ) {
          continue;
        }
        const label = node.label;
        const maxWidth = node.kind === 'stock' || node.kind === 'subIndustry' ? 90 : 116;
        const font =
          node.kind === 'factor' || node.kind === 'market'
            ? '11px Inter, "PingFang SC", "Microsoft YaHei", sans-serif'
            : node.kind === 'industry'
              ? '9px Inter, "PingFang SC", "Microsoft YaHei", sans-serif'
              : '8px Inter, "PingFang SC", "Microsoft YaHei", sans-serif';
        ctx.font = font;
        // 文本宽度按 font+label 缓存，避免每帧对上千个标签重复 measureText
        const cacheKey = `${font}|${label}`;
        let measured = labelWidthCache.get(cacheKey);
        if (measured == null) {
          measured = ctx.measureText(label).width;
          labelWidthCache.set(cacheKey, measured);
        }
        const textWidth = Math.min(maxWidth, measured);
        const labelY = screen.y - Math.max(8, node.radius * graphScale + 9);
        const rect = {
          left: screen.x - textWidth / 2 - 3,
          top: labelY - 6,
          right: screen.x + textWidth / 2 + 3,
          bottom: labelY + 6,
        };
        if (
          placedLabels.some(
            (other) =>
              rect.left < other.right &&
              rect.right > other.left &&
              rect.top < other.bottom &&
              rect.bottom > other.top,
          )
        ) {
          continue;
        }
        placedLabels.push(rect);
        // 与节点同一套透明度：入场进度 + 因子筛选后的淡化，标签跟着一起淡出
        const related =
          !selectedFactor ||
          node.kind === 'market' ||
          node.kind === 'factor' ||
          connectedIndustryIds.has(node.id);
        const nodeAlpha = progress * (related || node.id === selectedNodeId ? 1 : 0.18);
        ctx.globalAlpha = nodeAlpha;
        ctx.fillStyle = lightTheme
          ? 'rgba(255, 255, 255, 0.82)'
          : 'rgba(5, 12, 19, 0.72)';
        ctx.fillRect(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top);
        ctx.fillStyle = lightTheme
          ? 'rgba(39, 54, 74, 0.94)'
          : 'rgba(224, 235, 247, 0.92)';
        ctx.fillText(label, screen.x, labelY, maxWidth);
        ctx.globalAlpha = 1;
      }

      const elapsed = now - lastRenderedAtRef.current;
      lastRenderedAtRef.current = now;
      const drawMs = performance.now() - drawStartedAt;
      if (elapsed > 280) {
        setFrameStats({
          drawMs: Math.round(drawMs * 100) / 100,
          fps: elapsed > 0 ? Math.round(1000 / elapsed) : 0,
        });
      }
      wrapRef.current?.setAttribute('data-frame-ms', drawMs.toFixed(2));
      wrapRef.current?.setAttribute('data-node-count', String(graph.nodes.length));
      wrapRef.current?.setAttribute('data-stock-count', String(graph.stockNodeCount));
      wrapRef.current?.setAttribute('data-association-coverage', graph.associationCoverage.toFixed(4));
      wrapRef.current?.setAttribute('data-scale', graphScale.toFixed(3));
    },
    [
      graph,
      selectedFactor,
      selectedNodeId,
      size,
    ],
  );

  const scheduleDraw = useCallback(
    (animate = false) => {
      if (animate) animationStartRef.current = performance.now();
      if (frameRef.current != null) return;
      const tick = (now: number) => {
        frameRef.current = null;
        const last = spinTsRef.current || now;
        spinTsRef.current = now;
        const dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
        const idle = !dragRef.current && !hoverRef.current;
        const target = rotationTargetRef.current;
        if (target != null) {
          // 聚焦：把目标个股缓动转到正上方，到位后恢复自转
          const diff = Math.atan2(
            Math.sin(target - rotationRef.current),
            Math.cos(target - rotationRef.current),
          );
          rotationRef.current += diff * Math.min(1, dt / 0.22);
          if (Math.abs(diff) < 0.004) {
            rotationRef.current = target;
            rotationTargetRef.current = null;
          }
        } else if (idle && !document.hidden) {
          // 轨道自转：10 秒约 57°，慢速不晕；hover/拖拽/切后台时暂停
          rotationRef.current = (rotationRef.current + dt * 0.1) % (Math.PI * 2);
        }
        draw(now);
        if (animationStartRef.current && now - animationStartRef.current >= 540) {
          animationStartRef.current = 0;
        }
        if (rotationTargetRef.current != null || (idle && !document.hidden)) {
          frameRef.current = requestAnimationFrame(tick);
        }
      };
      frameRef.current = requestAnimationFrame(tick);
    },
    [draw],
  );

  useEffect(() => {
    animationStartRef.current = performance.now();
    scheduleDraw();
    return () => {
      if (frameRef.current != null) cancelAnimationFrame(frameRef.current);
      frameRef.current = null;
    };
  }, [graph.nodes.length, scheduleDraw, size.height, size.width]);

  // 中控台选中个股时：因子图谱转过去对准它，并播放一次聚焦脉冲
  useEffect(() => {
    if (!selectedStockCode) return;
    const node = graph.nodes.find((item) => item.code === selectedStockCode);
    if (!node) return;
    rotationTargetRef.current = -Math.PI / 2 - Math.atan2(node.y, node.x);
    focusPulseRef.current = performance.now();
    scheduleDraw();
  }, [selectedStockCode, graph.nodes, scheduleDraw]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const viewport = viewportRef.current;
      const before = screenToWorld(x, y, size.width, size.height, viewport);
      const nextScale = clamp(
        viewport.scale * (event.deltaY < 0 ? 1.13 : 0.885),
        MIN_SCALE,
        MAX_SCALE,
      );
      viewportRef.current = {
        scale: nextScale,
        offsetX: x - size.width / 2 - before.x * nextScale,
        offsetY: y - size.height / 2 - before.y * nextScale,
      };
      wrapRef.current?.setAttribute('data-scale', nextScale.toFixed(3));
      setHover(null);
      hoverRef.current = null;
      scheduleDraw();
    };
    canvas.addEventListener('wheel', onWheel, { passive: false });
    return () => canvas.removeEventListener('wheel', onWheel);
  }, [scheduleDraw, size.height, size.width]);

  useEffect(() => {
    scheduleDraw();
  }, [selectedFactor, selectedStockCode, scheduleDraw]);

  const updateHover = useCallback(
    (event: ReactPointerEvent<HTMLCanvasElement>) => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const world = screenToWorld(
        x,
        y,
        size.width,
        size.height,
        viewportRef.current,
      );
      // 画布上的点先逆旋转回「未旋转」坐标系，再拿去做命中测试
      const rotation = rotationRef.current;
      const cosI = Math.cos(-rotation);
      const sinI = Math.sin(-rotation);
      const node = hitTestSpatialGrid(
        spatialGrid,
        world.x * cosI - world.y * sinI,
        world.x * sinI + world.y * cosI,
        viewportRef.current.scale,
      );
      if (node?.id !== hoverRef.current?.id) {
        hoverRef.current = node;
        setHover(
          node
            ? {
                node,
                x: clamp(x + 14, 8, size.width - 238),
                y: clamp(y + 14, 8, size.height - 116),
              }
            : null,
        );
        scheduleDraw();
      }
    },
    [scheduleDraw, size.height, size.width, spatialGrid],
  );

  const handlePointerDown = useCallback(
    (event: ReactPointerEvent<HTMLCanvasElement>) => {
      event.currentTarget.setPointerCapture?.(event.pointerId);
      dragRef.current = {
        pointerId: event.pointerId,
        x: event.clientX,
        y: event.clientY,
        offsetX: viewportRef.current.offsetX,
        offsetY: viewportRef.current.offsetY,
        moved: 0,
      };
    },
    [],
  );

  const handlePointerMove = useCallback(
    (event: ReactPointerEvent<HTMLCanvasElement>) => {
      const drag = dragRef.current;
      if (!drag) {
        updateHover(event);
        return;
      }
      const dx = event.clientX - drag.x;
      const dy = event.clientY - drag.y;
      drag.moved += Math.abs(dx) + Math.abs(dy);
      viewportRef.current.offsetX = drag.offsetX + dx;
      viewportRef.current.offsetY = drag.offsetY + dy;
      wrapRef.current?.setAttribute('data-pan-x', String(Math.round(viewportRef.current.offsetX)));
      wrapRef.current?.setAttribute('data-pan-y', String(Math.round(viewportRef.current.offsetY)));
      if (hover) {
        hoverRef.current = null;
        setHover(null);
      }
      scheduleDraw();
    },
    [hover, scheduleDraw, updateHover],
  );

  const handlePointerUp = useCallback(
    (event: ReactPointerEvent<HTMLCanvasElement>) => {
      event.currentTarget.releasePointerCapture?.(event.pointerId);
      suppressClickRef.current = (dragRef.current?.moved || 0) > 6;
      dragRef.current = null;
    },
    [],
  );

  /** 激活节点：鼠标点击与键盘 Enter / 空格共用同一套语义。 */
  const activateNode = useCallback(
    (node: FactorGraphNode) => {
      if (node.kind === 'factor' && node.factorKey) {
        setSelectedFactor((current) =>
          current === node.factorKey ? null : node.factorKey || null,
        );
        return;
      }
      if (node.kind === 'stock' && node.code) {
        onSelectStock?.(node.code, node.label);
        return;
      }
      if ((node.kind === 'industry' || node.kind === 'subIndustry') && node.code) {
        onSelectIndustry?.(node.code);
      }
    },
    [onSelectIndustry, onSelectStock],
  );

  const handleClick = useCallback(
    (event: ReactMouseEvent<HTMLCanvasElement>) => {
      event.stopPropagation();
      if (suppressClickRef.current) {
        suppressClickRef.current = false;
        return;
      }
      const node = hoverRef.current;
      if (!node) return;
      activateNode(node);
    },
    [activateNode],
  );

  /** 键盘等价入口：把第 index 个节点设为当前焦点（复现鼠标悬停的提示与高亮）。 */
  const focusNodeAt = useCallback(
    (index: number) => {
      const nodes = graph.nodes;
      if (nodes.length === 0) return;
      const wrapped = ((index % nodes.length) + nodes.length) % nodes.length;
      const node = nodes[wrapped];
      hoverRef.current = node;
      const { width, height } = size;
      const rotation = rotationRef.current;
      const cosR = Math.cos(rotation);
      const sinR = Math.sin(rotation);
      const projected = worldToScreen(
        node.x * cosR - node.y * sinR,
        node.x * sinR + node.y * cosR,
        width,
        height,
        viewportRef.current,
      );
      setHover({
        node,
        x: clamp(projected.x + 14, 8, Math.max(8, width - 238)),
        y: clamp(projected.y + 14, 8, Math.max(8, height - 116)),
      });
      setKeyboardNodeId(node.id);
      setKeyboardMessage(`节点 ${wrapped + 1}/${nodes.length}：${nodeLabel(node)}`);
      scheduleDraw();
    },
    [graph.nodes, scheduleDraw, size],
  );

  const handleKeyDown = useCallback(
    (event: ReactKeyboardEvent<HTMLCanvasElement>) => {
      const nodes = graph.nodes;
      if (nodes.length === 0) return;
      const currentIndex = keyboardNodeId
        ? nodes.findIndex((node) => node.id === keyboardNodeId)
        : -1;
      switch (event.key) {
        case 'ArrowRight':
        case 'ArrowDown':
          event.preventDefault();
          focusNodeAt(currentIndex < 0 ? 0 : currentIndex + 1);
          break;
        case 'ArrowLeft':
        case 'ArrowUp':
          event.preventDefault();
          focusNodeAt(currentIndex < 0 ? nodes.length - 1 : currentIndex - 1);
          break;
        case 'Home':
          event.preventDefault();
          focusNodeAt(0);
          break;
        case 'End':
          event.preventDefault();
          focusNodeAt(nodes.length - 1);
          break;
        case 'Enter':
        case ' ':
          if (hoverRef.current) {
            event.preventDefault();
            activateNode(hoverRef.current);
          }
          break;
        case 'Escape':
          hoverRef.current = null;
          setHover(null);
          setKeyboardNodeId(null);
          setKeyboardMessage('');
          scheduleDraw();
          break;
        default:
          break;
      }
    },
    [activateNode, focusNodeAt, graph.nodes, keyboardNodeId, scheduleDraw],
  );

  const resetView = useCallback(() => {
    setSelectedFactor(null);
    fitViewport();
    setHover(null);
    hoverRef.current = null;
    scheduleDraw();
  }, [fitViewport, scheduleDraw]);

  return (
    <div
      ref={wrapRef}
      className={`factor-force-stage ${className}`}
      data-testid="factor-force-stage"
      data-node-count={graph.nodes.length}
      data-stock-count={graph.stockNodeCount}
      data-association-coverage={graph.associationCoverage}
    >
      <canvas
        ref={canvasRef}
        className="factor-force-canvas focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        tabIndex={0}
        role="application"
        aria-label={`因子关联图谱，${graph.nodes.length} 个节点，${graph.edges.length} 条关联。方向键切换节点，Enter 选中，Esc 取消。`}
        onKeyDown={handleKeyDown}
        onBlur={() => {
          hoverRef.current = null;
          setHover(null);
          setKeyboardNodeId(null);
          setKeyboardMessage('');
          scheduleDraw();
        }}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerLeave={() => {
          dragRef.current = null;
          hoverRef.current = null;
          setHover(null);
          scheduleDraw();
        }}
        onClick={handleClick}
        onDoubleClick={resetView}
      />
      {/* 键盘焦点变化时向读屏播报当前节点 */}
      <span
        className="sr-only"
        role="status"
        aria-live="polite"
        data-testid="factor-force-keyboard-status"
      >
        {keyboardMessage}
      </span>
      <div className="factor-stage-head">
        <span className="factor-stage-kicker">
          <Activity size={12} />
          {uiText('auto.components.642')}
        </span>
        <span>{graph.nodes.length} {uiText('auto.components.643')}</span>
        <span>{graph.edges.length} {uiText('auto.components.644')}</span>
        <span>
          {frameStats.drawMs
            ? `${frameStats.drawMs.toFixed(1)} ms · ${frameStats.fps || '--'} fps`
            : 'Canvas'}
        </span>
      </div>
      <div className="factor-filter-rail" aria-label={uiText('auto.components.645')}>
        {FACTOR_DEFINITIONS.map((factor) => (
          <button
            key={factor.key}
            type="button"
            className={selectedFactor === factor.key ? 'is-active' : ''}
            style={{ '--factor-color': factor.color } as CSSProperties}
            onClick={() =>
              setSelectedFactor((current) =>
                current === factor.key ? null : factor.key,
              )
            }
            data-tooltip={factor.metricLabel}
          >
            <i />
            {factor.shortLabel}
          </button>
        ))}
      </div>
      <button
        className="factor-reset"
        type="button"
        onClick={resetView}
        data-tooltip="复位视图"
        aria-label={uiText('auto.components.646')}
      >
        <RotateCcw size={14} />
      </button>
      {hover ? (
        <div
          className="factor-tooltip"
          style={{ left: hover.x, top: hover.y }}
          role="status"
        >
          <strong>{nodeLabel(hover.node)}</strong>
          {hover.node.kind === 'stock' || hover.node.kind === 'industry' || hover.node.kind === 'subIndustry' ? (
            <span>
              {hover.node.changePct != null
                ? `${hover.node.changePct > 0 ? '+' : ''}${hover.node.changePct.toFixed(2)}%`
                : '--'}
              {' · '}
              {hover.node.amountYi != null ? `${hover.node.amountYi.toFixed(0)} 亿` : uiText('auto.components.647')}
            </span>
          ) : (
            <span>{uiText('auto.components.648')}</span>
          )}
        </div>
      ) : null}
    </div>
  );
}

export default FactorForceCanvas;
