import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Maximize2, RotateCcw, ZoomIn, ZoomOut } from 'lucide-react';

import {
  marketForceMapApi,
  type MarketForceSnapshot,
  type MarketForceStockMetrics,
} from '../../api/marketForceMap';
import { useInViewport } from '../../hooks/useInViewport';
import {
  computeBounds,
  fitViewport,
  hitTestNodes,
  layoutGalaxy,
  placeLabels,
  screenToWorld,
  stepGalaxy,
  zoomAt,
  type GalaxyLink,
  type GalaxyNode,
  type Viewport,
} from '../../utils/forceClusterLayout';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';
import { DataFreshnessBadge } from '../common/DataFreshnessBadge';

export interface IndustryForceGalaxyPanelProps {
  selectedStockCode?: string;
  selectedStockName?: string;
  onSelectStock?: (code: string, name?: string) => void;
  className?: string;
}

interface Palette {
  up: string;
  down: string;
  flat: string;
  text: string;
  border: string;
  bg: string;
  accent: string;
}

/** 设计 token 里颜色多为裸 HSL 三元组（如 `210 33% 98%`），交给 canvas 前要包成 hsl() */
function readCssColor(name: string, fallback: string): string {
  if (typeof window === 'undefined') return fallback;
  const raw = window.getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  if (!raw) return fallback;
  return /^[\d.]/.test(raw) ? `hsl(${raw})` : raw;
}

/**
 * 给颜色加透明度。
 * 设计 token 可能是 `hsl(228 10% 48%)` 这种形式，直接拼 `aa` 会变成非法颜色，
 * 让 addColorStop 抛异常并中断整帧绘制，所以按颜色语法分别处理。
 */
function withAlpha(color: string, alpha: number): string {
  const clamped = Math.max(0, Math.min(1, alpha));
  if (color.startsWith('hsl(')) return color.replace(/\)$/, ` / ${clamped})`);
  if (color.startsWith('rgba(')) return color;
  if (color.startsWith('rgb(')) return color.replace(/^rgb\(/, 'rgba(').replace(/\)$/, `, ${clamped})`);
  if (/^#[0-9a-f]{6}$/i.test(color)) {
    return `${color}${Math.round(clamped * 255).toString(16).padStart(2, '0')}`;
  }
  return color;
}

function readPalette(): Palette {
  return {
    up: readCssColor('--kline-up', palette('red-20')),
    down: readCssColor('--kline-down', palette('green-01')),
    flat: readCssColor('--muted-text', palette('blue-39')),
    text: readCssColor('--foreground', palette('blue-47')),
    border: readCssColor('--border', palette('blue-21')),
    bg: readCssColor('--card', palette('blue-15')),
    accent: readCssColor('--primary', palette('cyan-12')),
  };
}

const LEVEL1_PREFIX = 'i1:';
const LEVEL2_PREFIX = 'i2:';
const STOCK_PREFIX = 'st:';
const MARKET_ID = 'market';

const MAX_STOCKS_PER_INDUSTRY = 24;

interface BuildResult {
  nodes: GalaxyNode[];
  links: GalaxyLink[];
  visibleLevel2: Set<string>;
}

function toNumber(value: unknown, fallback = 0): number {
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : fallback;
}

function changeColor(palette: Palette, changePct: number | null | undefined): string {
  if (changePct == null || !Number.isFinite(changePct) || changePct === 0) return palette.flat;
  return changePct > 0 ? palette.up : palette.down;
}

/**
 * 从快照重建图结构。
 * 展开状态决定可见层级：一级行业常驻，二级默认展开，个股按需展开。
 */
function buildGraph(
  snapshot: MarketForceSnapshot,
  collapsed: Set<string>,
  expandedStocks: Set<string>,
): BuildResult {
  const nodes: GalaxyNode[] = [];
  const links: GalaxyLink[] = [];
  const visibleLevel2 = new Set<string>();

  const makeNode = (
    id: string,
    level: 0 | 1 | 2 | 3,
    label: string,
    weight: number,
    parentId: string | null,
    changePct?: number | null,
    code?: string,
  ): GalaxyNode => ({
    id,
    parentId,
    level,
    label,
    weight,
    changePct: changePct ?? null,
    code,
    x: Number.NaN,
    y: Number.NaN,
    tx: 0,
    ty: 0,
    r: 0,
    tr: 0,
    alpha: 0,
    talpha: 1,
    clusterId: MARKET_ID,
  });

  const marketAmount = toNumber(
    (snapshot.marketStats as { totalAmountYi?: number } | undefined)?.totalAmountYi,
    0,
  );
  nodes.push(makeNode(MARKET_ID, 0, snapshot.center?.label || '全市场', marketAmount, null));

  const level1 = (snapshot.industries ?? []).filter((item) => item.level === 1);
  const stocks = snapshot.stocks ?? {};

  for (const industry of level1) {
    const id = `${LEVEL1_PREFIX}${industry.code}`;
    const metrics = industry.metrics ?? {};
    const weight = toNumber(metrics.amountYi, toNumber(metrics.memberCount, 1));
    nodes.push(
      makeNode(id, 1, industry.name, weight, MARKET_ID, metrics.changePct ?? null, industry.code),
    );
    links.push({
      id: `h:${MARKET_ID}->${id}`,
      source: MARKET_ID,
      target: id,
      kind: 'hierarchy',
      progress: 0,
      curve: 0,
    });

    const children = (industry.children ?? []).filter((item) => item.level === 2);
    const level1Collapsed = collapsed.has(id);
    for (const child of children) {
      if (level1Collapsed) continue;
      const childId = `${LEVEL2_PREFIX}${child.code}`;
      const childMetrics = child.metrics ?? {};
      const childWeight = toNumber(childMetrics.amountYi, toNumber(childMetrics.memberCount, 1));
      nodes.push(
        makeNode(
          childId,
          2,
          child.name,
          childWeight,
          id,
          childMetrics.changePct ?? null,
          child.code,
        ),
      );
      links.push({
        id: `h:${id}->${childId}`,
        source: id,
        target: childId,
        kind: 'hierarchy',
        progress: 0,
        curve: 0,
      });
      visibleLevel2.add(child.code);

      // 个股只在用户主动展开该二级行业时出现，避免首屏塞上千个点
      if (!expandedStocks.has(child.code)) continue;
      const members = (child.members ?? [])
        .map((code) => ({ code, metrics: stocks[code] }))
        .filter((item) => Boolean(item.metrics))
        .sort(
          (a, b) =>
            toNumber(b.metrics?.amountYi, 0) - toNumber(a.metrics?.amountYi, 0) ||
            (a.code < b.code ? -1 : 1),
        )
        .slice(0, MAX_STOCKS_PER_INDUSTRY);
      for (const member of members) {
        const stockId = `${STOCK_PREFIX}${member.code}`;
        nodes.push(
          makeNode(
            stockId,
            3,
            member.metrics?.name || member.code,
            toNumber(member.metrics?.amountYi, 1),
            childId,
            toNumber(member.metrics?.changePct, 0),
            member.code,
          ),
        );
        links.push({
          id: `h:${childId}->${stockId}`,
          source: childId,
          target: stockId,
          kind: 'hierarchy',
          progress: 0,
          curve: 0,
        });
      }
    }
  }

  // 因子/资金关联：把快照里的跨行业边画成流动虚线，体现「势力关联」
  const known = new Set(nodes.map((node) => node.id));
  for (const [index, edge] of (snapshot.edges ?? []).entries()) {
    if (!edge || !edge.source || !edge.target || edge.type === 'market') continue;
    const sourceId = `${LEVEL1_PREFIX}${edge.source}`;
    const targetId = `${LEVEL1_PREFIX}${edge.target}`;
    if (!known.has(sourceId) || !known.has(targetId) || sourceId === targetId) continue;
    links.push({
      id: `f:${edge.source}->${edge.target}:${index}`,
      source: sourceId,
      target: targetId,
      kind: 'factor',
      progress: 0,
      // 固定曲率，避免每帧抖动
      curve: ((index % 2 === 0 ? 1 : -1) * (0.18 + (index % 5) * 0.03)),
    });
  }

  return { nodes, links, visibleLevel2 };
}

export const IndustryForceGalaxyPanel: React.FC<IndustryForceGalaxyPanelProps> = ({
  selectedStockCode,
  selectedStockName,
  onSelectStock,
  className = '',
}) => {
  const [snapshot, setSnapshot] = useState<MarketForceSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState<string | null>(null);
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const [expandedStocks, setExpandedStocks] = useState<Set<string>>(() => new Set());
  /** 行业展开时按需拉取的个股明细：快照默认只下发行业层（stocks 占整包 ~89%） */
  const stockMetricsRef = useRef<Record<string, MarketForceStockMetrics>>({});
  const loadingIndustriesRef = useRef<Set<string>>(new Set());
  const [panelRef, inView] = useInViewport<HTMLDivElement>({ rootMargin: '200px' });

  const stageRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const tooltipRef = useRef<HTMLDivElement | null>(null);
  const nodesRef = useRef<GalaxyNode[]>([]);
  const linksRef = useRef<GalaxyLink[]>([]);
  const viewportRef = useRef<Viewport>({ scale: 1, offsetX: 0, offsetY: 0 });
  const hoverRef = useRef<string | null>(null);
  const paletteRef = useRef<Palette>(readPalette());
  const hoverScaleRef = useRef(1);
  const frameRef = useRef<number | null>(null);
  const lastTsRef = useRef(0);
  const sizeRef = useRef({ width: 0, height: 0, dpr: 1 });
  const draggingRef = useRef<{ id: string; worldOffsetX: number; worldOffsetY: number; moved: boolean } | null>(null);
  const panningRef = useRef<{ startX: number; startY: number; offsetX: number; offsetY: number } | null>(null);
  const fittedRef = useRef(false);
  /** 布局目标位快照：拖拽松手后回弹到这里，而不是回弹到拖拽结束的手位 */
  const dragOrigins = useRef(new Map<string, { x: number; y: number }>());

  // ── 数据加载：与旧面板同一接口，命中服务端快照缓存 ──────────────────
  const load = useCallback(async () => {
    try {
      const response = await marketForceMapApi.get(selectedStockCode, { slimStocks: true });
      if (!response.success || !response.data) {
        setMessage(response.message || '市场势力图快照尚未生成');
        return;
      }
      setSnapshot(response.data);
      setMessage(null);
    } catch {
      setMessage('市场势力图加载失败');
    } finally {
      setLoading(false);
    }
  }, [selectedStockCode]);

  useEffect(() => {
    if (!inView) return undefined;
    void load();
    const timer = window.setInterval(() => {
      if (document.hidden) return;
      void load();
    }, 5 * 60_000);
    return () => window.clearInterval(timer);
  }, [inView, load]);

  // ── 绘制 ─────────────────────────────────────────────────────────────
  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const { width, height, dpr } = sizeRef.current;
    if (width <= 0 || height <= 0) return;

    const palette = paletteRef.current;
    const viewport = viewportRef.current;
    const nodes = nodesRef.current;
    const links = linksRef.current;
    const hoveredId = hoverRef.current;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const byId = new Map(nodes.map((node) => [node.id, node]));

    // 连线：父子从属为实线，因子关联为流动虚线；progress 控制绘制长度
    for (const link of links) {
      if (link.progress <= 0.001) continue;
      const source = byId.get(link.source);
      const target = byId.get(link.target);
      if (!source || !target) continue;
      const alpha = Math.min(source.alpha, target.alpha) * (link.kind === 'factor' ? 0.5 : 0.34);
      if (alpha <= 0.02) continue;

      const sx = source.x * viewport.scale + viewport.offsetX;
      const sy = source.y * viewport.scale + viewport.offsetY;
      const tx = target.x * viewport.scale + viewport.offsetX;
      const ty = target.y * viewport.scale + viewport.offsetY;
      const endX = sx + (tx - sx) * link.progress;
      const endY = sy + (ty - sy) * link.progress;

      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.strokeStyle = link.kind === 'factor' ? palette.accent : palette.border;
      ctx.lineWidth = link.kind === 'factor' ? 1 : 1.2;
      if (link.kind === 'factor') {
        ctx.setLineDash([5, 5]);
        ctx.lineDashOffset = -performance.now() / 60;
      }
      ctx.beginPath();
      ctx.moveTo(sx, sy);
      if (Math.abs(link.curve) > 0.01) {
        const midX = (sx + endX) / 2;
        const midY = (sy + endY) / 2;
        const normalX = -(endY - sy) * link.curve;
        const normalY = (endX - sx) * link.curve;
        ctx.quadraticCurveTo(midX + normalX, midY + normalY, endX, endY);
      } else {
        ctx.lineTo(endX, endY);
      }
      ctx.stroke();
      ctx.restore();
    }

    // 节点
    for (const node of nodes) {
      if (node.alpha <= 0.02) continue;
      const screenX = node.x * viewport.scale + viewport.offsetX;
      const screenY = node.y * viewport.scale + viewport.offsetY;
      const radius = Math.max(1.5, node.r * viewport.scale);
      if (
        screenX + radius < -40 ||
        screenX - radius > width + 40 ||
        screenY + radius < -40 ||
        screenY - radius > height + 40
      ) {
        continue;
      }

      const isHovered = node.id === hoveredId;
      const isSelected = node.level === 3 && node.code === selectedStockCode;
      const dim = hoveredId && !isHovered ? 0.42 : 1;
      const boost = isHovered ? hoverScaleRef.current : 1;
      const drawRadius = radius * boost;
      const color = changeColor(palette, node.changePct);

      ctx.save();
      ctx.globalAlpha = node.alpha * dim;
      if (isHovered) {
        ctx.shadowColor = color;
        ctx.shadowBlur = 18;
      }
      const gradient = ctx.createRadialGradient(
        screenX - drawRadius * 0.3,
        screenY - drawRadius * 0.3,
        Math.max(0.5, drawRadius * 0.15),
        screenX,
        screenY,
        drawRadius,
      );
      gradient.addColorStop(0, color);
      gradient.addColorStop(1, withAlpha(color, 0.68));
      ctx.fillStyle = gradient;
      ctx.beginPath();
      ctx.arc(screenX, screenY, drawRadius, 0, Math.PI * 2);
      ctx.fill();

      ctx.lineWidth = node.level === 0 ? 2 : node.level === 1 ? 1.4 : 1;
      ctx.strokeStyle = isSelected || isHovered ? palette.text : withAlpha(color, 0.8);
      ctx.stroke();
      ctx.restore();
    }

    // 标签：全部在 canvas 里画一次，按屏幕坐标做避让，避免与 DOM 文字叠加出重影
    if (viewport.scale >= 0.45) {
      const screenNodes = nodes
        .filter((node) => node.alpha > 0.2 && node.id !== hoveredId)
        .map((node) => ({
          ...node,
          x: node.x * viewport.scale + viewport.offsetX,
          y: node.y * viewport.scale + viewport.offsetY,
          r: node.r * viewport.scale,
        }));
      const labels = placeLabels(screenNodes, { fontSize: 11, maxLabels: 200 });
      ctx.save();
      ctx.font = '11px -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      for (const node of screenNodes) {
        const placement = labels.get(node.id);
        if (!placement) continue;
        ctx.globalAlpha = Math.min(1, node.alpha) * (hoveredId ? 0.6 : 0.92);
        // 先描一层底色，保证压在连线/节点上也清晰
        ctx.lineWidth = 3;
        ctx.strokeStyle = palette.bg;
        ctx.strokeText(node.label, placement.x, placement.y, placement.width);
        ctx.fillStyle = palette.text;
        ctx.fillText(node.label, placement.x, placement.y, placement.width);
      }
      ctx.restore();
    }
  }, [selectedStockCode]);

  const requestDraw = useCallback(() => {
    if (frameRef.current != null) return;
    lastTsRef.current = performance.now();
    frameRef.current = requestAnimationFrame(function tick(timestamp) {
      frameRef.current = null;
      const dt = Math.min(0.05, Math.max(0.001, (timestamp - lastTsRef.current) / 1000));
      lastTsRef.current = timestamp;
      const dragging = draggingRef.current;
      const moving = stepGalaxy(nodesRef.current, linksRef.current, dt, {
        draggingId: dragging?.id ?? null,
      });
      // 悬停放大同样是缓动，静止后一起停 rAF
      const hoverTarget = hoverRef.current ? 1.3 : 1;
      const hoverDelta = hoverTarget - hoverScaleRef.current;
      if (Math.abs(hoverDelta) > 0.005) {
        hoverScaleRef.current += hoverDelta * Math.min(1, dt / 0.12);
      } else {
        hoverScaleRef.current = hoverTarget;
      }
      draw();
      if (moving || Math.abs(hoverDelta) > 0.005 || panningRef.current || draggingRef.current) {
        frameRef.current = requestAnimationFrame(tick);
      }
    });
  }, [draw]);

  // ── 图结构重建 + 布局 ────────────────────────────────────────────────
  const rebuild = useCallback(() => {
    if (!snapshot) return;
    const { width, height } = sizeRef.current;
    const fetchedStocks = stockMetricsRef.current;
    const merged = Object.keys(fetchedStocks).length
      ? { ...snapshot, stocks: { ...(snapshot.stocks ?? {}), ...fetchedStocks } }
      : snapshot;
    const built = buildGraph(merged, collapsed, expandedStocks);
    const previous = new Map(nodesRef.current.map((node) => [node.id, node]));

    // 复用旧节点，保留当前位置，避免每次重建都从父节点重新长出
    const nextNodes = built.nodes.map((node) => {
      const old = previous.get(node.id);
      if (!old) return node;
      return {
        ...node,
        x: old.x,
        y: old.y,
        r: old.r,
        alpha: old.alpha,
        tx: old.tx,
        ty: old.ty,
        tr: old.tr,
      };
    });
    const nextIds = new Set(nextNodes.map((node) => node.id));
    // 被收起/移除的节点留在原处淡出，过一帧再彻底移除
    for (const old of nodesRef.current) {
      if (!nextIds.has(old.id) && old.alpha > 0.02) {
        nextNodes.push({ ...old, talpha: 0, parentId: old.parentId });
      }
    }

    const nextLinks = built.links.map((link) => {
      const old = linksRef.current.find((item) => item.id === link.id);
      return old ? { ...link, progress: old.progress } : link;
    });

    layoutGalaxy(nextNodes, nextLinks, { width, height });
    // 记录布局目标位，拖拽松手后回弹到真正的簇位置
    dragOrigins.current.clear();
    for (const node of nextNodes) {
      dragOrigins.current.set(node.id, { x: node.tx, y: node.ty });
    }
    nodesRef.current = nextNodes;
    linksRef.current = nextLinks;

    if (!fittedRef.current && width > 0 && height > 0) {
      viewportRef.current = fitViewport(computeBounds(nextNodes), width, height);
      fittedRef.current = true;
    }
    requestDraw();
  }, [snapshot, collapsed, expandedStocks, requestDraw]);

  // ── 尺寸 & 主题 ──────────────────────────────────────────────────────
  useEffect(() => {
    const stage = stageRef.current;
    const canvas = canvasRef.current;
    if (!stage || !canvas) return undefined;

    const applySize = () => {
      const rect = stage.getBoundingClientRect();
      const width = Math.max(1, Math.round(rect.width));
      const height = Math.max(1, Math.round(rect.height));
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const previous = sizeRef.current;
      if (previous.width === width && previous.height === height && previous.dpr === dpr) return;
      sizeRef.current = { width, height, dpr };
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      paletteRef.current = readPalette();
      if (!fittedRef.current) {
        viewportRef.current = fitViewport(computeBounds(nodesRef.current), width, height);
      }
      requestDraw();
    };

    applySize();
    const observer = new ResizeObserver(applySize);
    observer.observe(stage);
    return () => observer.disconnect();
  }, [requestDraw]);

  // 数据 / 展开状态变化后重算布局
  useEffect(() => {
    rebuild();
  }, [rebuild]);

  // 选中股票变化时把视口对准它
  useEffect(() => {
    if (!selectedStockCode) return;
    const target = nodesRef.current.find(
      (node) => node.code === selectedStockCode && node.level === 3,
    );
    if (!target) return;
    const { width, height } = sizeRef.current;
    const scale = Math.max(viewportRef.current.scale, 0.9);
    viewportRef.current = {
      scale,
      offsetX: width / 2 - target.tx * scale,
      offsetY: height / 2 - target.ty * scale,
    };
    requestDraw();
  }, [selectedStockCode, requestDraw]);

  // ── 滚轮缩放（非 passive，才能 preventDefault）────────────────────────
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const factor = Math.exp(-event.deltaY * 0.0015);
      viewportRef.current = zoomAt(
        viewportRef.current,
        event.clientX - rect.left,
        event.clientY - rect.top,
        factor,
      );
      requestDraw();
    };
    canvas.addEventListener('wheel', onWheel, { passive: false });
    return () => canvas.removeEventListener('wheel', onWheel);
  }, [requestDraw]);

  // ── 指针交互：拖节点 / 拖空白平移 / 悬停 / 点击 ───────────────────────
  const updateTooltip = useCallback((node: GalaxyNode | null, clientX: number, clientY: number) => {
    const element = tooltipRef.current;
    if (!element) return;
    if (!node) {
      element.style.opacity = '0';
      return;
    }
    const pct = node.changePct;
    const pctText = pct == null ? '--' : `${pct > 0 ? '+' : ''}${pct.toFixed(2)}%`;
    const hint =
      node.level === 3
        ? '点击查看该股'
        : node.level === 0
          ? '全市场中枢'
          : node.level === 1
            ? '点击收起 / 展开二级行业'
            : '点击展开 / 收起成分股';
    // 用 textContent 逐节点构造，避免把后端的行业名称 / 股票代码当作 HTML 解析。
    // tooltip 内容来自行情数据，虽然一般不含标记，但 innerHTML 拼接会引入注入面。
    element.replaceChildren();
    const labelRow = document.createElement('div');
    labelRow.className = 'font-semibold text-foreground';
    labelRow.textContent = node.label;
    const codeRow = document.createElement('div');
    codeRow.className = 'mt-0.5 font-mono text-caption text-muted-text';
    codeRow.textContent = `${node.code ?? ''} ${pctText}`;
    const hintRow = document.createElement('div');
    hintRow.className = 'mt-1 text-caption text-secondary-text';
    hintRow.textContent = hint;
    element.append(labelRow, codeRow, hintRow);
    element.style.opacity = '1';
    element.style.transform = `translate3d(${clientX + 14}px, ${clientY + 14}px, 0)`;
  }, []);

  const pickNode = useCallback((clientX: number, clientY: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const world = screenToWorld(clientX - rect.left, clientY - rect.top, viewportRef.current);
    return hitTestNodes(nodesRef.current, world.x, world.y, 3 / viewportRef.current.scale);
  }, []);

  const handlePointerDown = useCallback(
    (event: React.PointerEvent<HTMLCanvasElement>) => {
      const node = pickNode(event.clientX, event.clientY);
      const canvas = canvasRef.current;
      if (!canvas) return;
      canvas.setPointerCapture(event.pointerId);
      if (node) {
        const rect = canvas.getBoundingClientRect();
        const world = screenToWorld(event.clientX - rect.left, event.clientY - rect.top, viewportRef.current);
        draggingRef.current = {
          id: node.id,
          worldOffsetX: node.tx - world.x,
          worldOffsetY: node.ty - world.y,
          moved: false,
        };
      } else {
        panningRef.current = {
          startX: event.clientX,
          startY: event.clientY,
          offsetX: viewportRef.current.offsetX,
          offsetY: viewportRef.current.offsetY,
        };
      }
      requestDraw();
    },
    [pickNode, requestDraw],
  );

  const handlePointerMove = useCallback(
    (event: React.PointerEvent<HTMLCanvasElement>) => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      const rect = canvas.getBoundingClientRect();

      if (draggingRef.current) {
        const world = screenToWorld(event.clientX - rect.left, event.clientY - rect.top, viewportRef.current);
        const node = nodesRef.current.find((item) => item.id === draggingRef.current?.id);
        if (node) {
          node.tx = world.x + draggingRef.current.worldOffsetX;
          node.ty = world.y + draggingRef.current.worldOffsetY;
          draggingRef.current.moved = true;
        }
        requestDraw();
        return;
      }

      if (panningRef.current) {
        viewportRef.current = {
          ...viewportRef.current,
          offsetX: panningRef.current.offsetX + (event.clientX - panningRef.current.startX),
          offsetY: panningRef.current.offsetY + (event.clientY - panningRef.current.startY),
        };
        requestDraw();
        return;
      }

      const node = pickNode(event.clientX, event.clientY);
      const nextHover = node?.id ?? null;
      if (nextHover !== hoverRef.current) {
        hoverRef.current = nextHover;
        canvas.style.cursor = node ? 'pointer' : 'grab';
      }
      updateTooltip(node, event.clientX, event.clientY);
      if (nextHover) requestDraw();
    },
    [pickNode, requestDraw, updateTooltip],
  );

  /**
   * 展开某个二级行业时才拉它的成员明细。
   * 快照默认不下发 stocks（占整包 ~89%），这里按 members 代码补齐后重建图。
   */
  const loadIndustryStocks = useCallback(
    async (industryCode: string) => {
      if (!snapshot || loadingIndustriesRef.current.has(industryCode)) return;
      const level2 = (snapshot.industries ?? [])
        .flatMap((item) => item.children ?? [])
        .find((item) => item.code === industryCode);
      const baseStocks = snapshot.stocks ?? {};
      const missing = (level2?.members ?? []).filter(
        (code) => !stockMetricsRef.current[code] && !baseStocks[code],
      );
      if (!missing.length) return;
      loadingIndustriesRef.current.add(industryCode);
      try {
        const fetched = await marketForceMapApi.getStocks(missing);
        if (Object.keys(fetched).length) {
          stockMetricsRef.current = { ...stockMetricsRef.current, ...fetched };
          rebuild();
        }
      } catch {
        // 拉取失败保持行业层展示，下次展开会重试
      } finally {
        loadingIndustriesRef.current.delete(industryCode);
      }
    },
    [snapshot, rebuild],
  );

  const handleNodeClick = useCallback(
    (id: string) => {
      const node = nodesRef.current.find((item) => item.id === id);
      if (!node) return;
      if (node.level === 3 && node.code) {
        onSelectStock?.(node.code, node.label);
        return;
      }
      const key = node.id.replace(LEVEL1_PREFIX, '').replace(LEVEL2_PREFIX, '');
      if (node.level === 2) {
        const willExpand = !expandedStocks.has(key);
        setExpandedStocks((previous) => {
          const next = new Set(previous);
          if (next.has(key)) next.delete(key);
          else next.add(key);
          return next;
        });
        if (willExpand) void loadIndustryStocks(key);
        return;
      }
      if (node.level === 1) {
        setCollapsed((previous) => {
          const next = new Set(previous);
          if (next.has(id)) next.delete(id);
          else next.add(id);
          return next;
        });
      }
    },
    [onSelectStock, expandedStocks, loadIndustryStocks],
  );

  const handlePointerUp = useCallback(
    (event: React.PointerEvent<HTMLCanvasElement>) => {
      const canvas = canvasRef.current;
      if (canvas?.hasPointerCapture(event.pointerId)) canvas.releasePointerCapture(event.pointerId);
      const dragging = draggingRef.current;
      draggingRef.current = null;
      panningRef.current = null;

      if (dragging) {
        // 松手后目标位交回布局：节点会平滑回弹到它该在的簇位置
        const node = nodesRef.current.find((item) => item.id === dragging.id);
        const origin = dragOrigins.current.get(dragging.id);
        if (node && origin) {
          node.tx = origin.x;
          node.ty = origin.y;
        }
        if (!dragging.moved) {
          handleNodeClick(dragging.id);
        }
      }
      requestDraw();
    },
    [handleNodeClick, requestDraw],
  );

  const resetView = useCallback(() => {
    const { width, height } = sizeRef.current;
    fittedRef.current = false;
    viewportRef.current = fitViewport(computeBounds(nodesRef.current), width, height);
    fittedRef.current = true;
    requestDraw();
  }, [requestDraw]);

  const zoomBy = useCallback(
    (factor: number) => {
      const { width, height } = sizeRef.current;
      viewportRef.current = zoomAt(viewportRef.current, width / 2, height / 2, factor);
      requestDraw();
    },
    [requestDraw],
  );

  return (
    <div ref={panelRef} className={`dashboard-card overflow-hidden p-0 ${className}`} data-testid="industry-force-galaxy">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/40 px-3 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="text-sm font-bold text-foreground">{uiText('auto.components.798')}</span>
          {selectedStockName ? (
            <span className="truncate text-caption text-primary">{uiText('auto.components.787')} {selectedStockName}</span>
          ) : null}
          <span className="truncate text-caption text-muted-text">
            {snapshot
              ? `${snapshot.tradeDate || ''} · 一级 ${snapshot.industries.filter((i) => i.level === 1).length} / 二级 ${snapshot.industries.filter((i) => i.level === 2).length}`
              : uiText('auto.components.333')}
          </span>
          <DataFreshnessBadge date={snapshot?.tradeDate} testId="industry-galaxy-stale-badge" />
        </div>
        <div className="no-scrollbar flex w-full shrink-0 flex-nowrap items-center justify-end gap-1 overflow-x-auto md:w-auto md:flex-wrap md:overflow-visible">
          <button
            type="button"
            onClick={() => zoomBy(1.25)}
            className="rounded-md p-1 text-muted-text hover:bg-hover hover:text-foreground"
            aria-label={uiText('auto.components.799')}
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => zoomBy(0.8)}
            className="rounded-md p-1 text-muted-text hover:bg-hover hover:text-foreground"
            aria-label={uiText('auto.components.800')}
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={resetView}
            className="rounded-md p-1 text-muted-text hover:bg-hover hover:text-foreground"
            aria-label={uiText('auto.components.801')}
          >
            <RotateCcw className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={() => {
              setCollapsed(new Set());
              setExpandedStocks(new Set());
            }}
            className="flex items-center gap-1 rounded-md border border-border/50 px-1.5 py-0.5 text-caption text-muted-text hover:text-foreground"
            aria-label={uiText('auto.components.802')}
          >
            <Maximize2 className="h-3 w-3" />
            {uiText('auto.components.803')}
          </button>
        </div>
      </div>

      <div
        ref={stageRef}
        className="relative h-[420px] w-full sm:h-[520px] lg:h-[600px]"
        onPointerLeave={() => {
          hoverRef.current = null;
          updateTooltip(null, 0, 0);
          requestDraw();
        }}
      >
        <canvas
          ref={canvasRef}
          className="block h-full w-full cursor-grab touch-none"
          data-testid="industry-force-galaxy-canvas"
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={handlePointerUp}
          onDoubleClick={resetView}
        />

        {loading && !snapshot ? (
          <div className="pointer-events-none absolute inset-0 grid place-items-center text-xs text-muted-text">
            {uiText('auto.components.804')}
          </div>
        ) : null}
        {!loading && message && !snapshot ? (
          <div className="absolute inset-0 grid place-items-center px-6 text-center text-xs text-muted-text">
            {message}
          </div>
        ) : null}

        <div className="pointer-events-none absolute bottom-2 left-3 space-y-0.5 text-caption text-muted-text">
          <div>{uiText('auto.components.805')}</div>
          <div className="flex items-center gap-2">
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-danger" />{uiText('auto.components.806')}
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-success" />{uiText('auto.components.807')}
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-px w-4 bg-border" />{uiText('auto.components.808')}
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="h-px w-4 border-t border-dashed border-primary" />{uiText('auto.components.644')}
            </span>
          </div>
        </div>

        <div
          ref={tooltipRef}
          className="pointer-events-none fixed left-0 top-0 z-floating max-w-[220px] rounded-lg border border-border/60 bg-card/95 px-2.5 py-1.5 text-labelToken shadow-lg backdrop-blur"
          style={{ opacity: 0 }}
        />
      </div>
    </div>
  );
};
