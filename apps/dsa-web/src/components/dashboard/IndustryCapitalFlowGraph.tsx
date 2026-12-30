import type React from 'react';
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react';
import { Maximize2, Pause, Play } from 'lucide-react';
import type { IndustryFlowData, IndustryFlowNode, IndustryFlowPeriod } from '../../api/industryFlow';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';
import { DataFreshnessBadge } from '../common/DataFreshnessBadge';

const TAU = Math.PI * 2;
const PERIODS: Array<{ value: IndustryFlowPeriod; label: string }> = [
  { value: '1d', label: '今日' },
  { value: '5d', label: '5 日' },
  { value: '20d', label: '20 日' },
];
/** 粒子池上限：31 个一级行业 / ≤48 条流向在这个量级下稳定 60fps */
const MAX_PARTICLES = 420;

type FlowFilter = 'all' | 'inflow' | 'outflow';

interface RenderNode {
  code: string;
  name: string;
  angle: number;
  radial: number;
  pinned: boolean;
  /** 动画值 → 目标值 */
  amount: number;
  amountTarget: number;
  strength: number;
  strengthTarget: number;
  change: number;
  changeTarget: number;
  netFlow: number;
  amountYi: number;
  node: IndustryFlowNode;
  alpha: number;
  alphaTarget: number;
  labelRank: number;
}

interface RenderFlow {
  key: string;
  source: string;
  target: string;
  strength: number;
  strengthTarget: number;
  amountYi: number;
  amountTarget: number;
  alpha: number;
  alphaTarget: number;
}

interface Particle {
  flow: RenderFlow | null;
  t: number;
  speed: number;
  size: number;
  life: number;
}

interface TooltipState {
  kind: 'node' | 'flow';
  x: number;
  y: number;
  node?: RenderNode;
  flow?: RenderFlow;
}

export interface IndustryCapitalFlowGraphProps {
  data: IndustryFlowData;
  period: IndustryFlowPeriod;
  onPeriodChange: (period: IndustryFlowPeriod) => void;
  onOpenMarket?: () => void;
  className?: string;
}

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));
/** 与帧率无关的指数趋近 */
const approach = (cur: number, target: number, k: number, dt: number) =>
  cur + (target - cur) * (1 - Math.exp(-k * dt));

/** A 股习惯：涨=红、跌=绿 */
function flowColor(change: number, alpha = 1): string {
  const t = clamp(change / 4, -1, 1);
  const hue = t >= 0 ? 2 : 158;
  const sat = 70 + Math.abs(t) * 22;
  const light = 56 - Math.abs(t) * 12;
  return `hsla(${hue}, ${sat}%, ${light}%, ${alpha})`;
}

function quadraticPoint(
  x0: number, y0: number, cx: number, cy: number, x1: number, y1: number, t: number,
) {
  const mt = 1 - t;
  return {
    x: mt * mt * x0 + 2 * mt * t * cx + t * t * x1,
    y: mt * mt * y0 + 2 * mt * t * cy + t * t * y1,
  };
}

function distToQuadratic(
  x0: number, y0: number, cx: number, cy: number, x1: number, y1: number,
  px: number, py: number,
): number {
  let best = Infinity;
  for (let i = 0; i <= 24; i += 1) {
    const p = quadraticPoint(x0, y0, cx, cy, x1, y1, i / 24);
    const d = Math.hypot(p.x - px, p.y - py);
    if (d < best) best = d;
  }
  return best;
}

const fmtYi = (v: number | null | undefined) => {
  const n = Number(v ?? 0);
  if (!Number.isFinite(n)) return '--';
  const abs = Math.abs(n);
  if (abs >= 10000) return `${(n / 10000).toFixed(2)} 万亿`;
  if (abs >= 1) return `${n.toFixed(1)} 亿`;
  return `${(n * 10000).toFixed(0)} 万`;
};

const fmtPct = (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(2)}%`;

/**
 * 行业资金流向势力图（canvas + rAF）。
 *
 * 视觉结构：一级行业按代码稳定排布在外环，资金从「净流出行业」流向「净流入行业」，
 * 弦上的粒子密度/速度/线宽都随流量的归一强度变化；数据刷新时半径、颜色、流量
 * 全部走指数趋近，不跳变。
 *
 * 交互：悬停节点/流向看明细；拖节点改角度与半径；拖空白平移；滚轮缩放；
 * 双击复位；点节点聚焦（其余变暗）；点圆心「大盘」回上层。
 */
export const IndustryCapitalFlowGraph: React.FC<IndustryCapitalFlowGraphProps> = ({
  data,
  period,
  onPeriodChange,
  onOpenMarket,
  className = '',
}) => {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const nodesRef = useRef<RenderNode[]>([]);
  const flowsRef = useRef<RenderFlow[]>([]);
  const particlesRef = useRef<Particle[]>([]);
  const pointerRef = useRef<{ x: number; y: number; inside: boolean }>({ x: 0, y: 0, inside: false });
  const viewRef = useRef({ zoom: 1, panX: 0, panY: 0 });
  const dragRef = useRef<
    | { mode: 'node'; code: string }
    | { mode: 'pan'; startX: number; startY: number; panX: number; panY: number }
    | null
  >(null);
  const hoverRef = useRef<{ kind: 'node' | 'flow'; key: string } | null>(null);
  const selectedRef = useRef<string | null>(null);
  const pausedRef = useRef(false);
  const sizeRef = useRef({ w: 640, h: 420 });
  const fpsRef = useRef({ frames: 0, last: 0, value: 60 });
  const [tooltip, setTooltip] = useState<TooltipState | null>(null);
  const [paused, setPaused] = useState(false);
  const [filter, setFilter] = useState<FlowFilter>('all');
  const [selectedLabel, setSelectedLabel] = useState<string | null>(null);
  const [fps, setFps] = useState(60);
  /** 键盘导航当前所在行业代码与读屏播报文案 */
  const keyboardCodeRef = useRef<string | null>(null);
  const [keyboardMessage, setKeyboardMessage] = useState('');

  const filterRef = useRef<FlowFilter>('all');
  filterRef.current = filter;

  /** 把接口数据同步进渲染态：老节点保留角度/半径，只更新目标值（平滑过渡） */
  useEffect(() => {
    const incoming = [...(data.industries ?? [])].sort((a, b) =>
      String(a.code).localeCompare(String(b.code)));
    const prev = new Map(nodesRef.current.map((n) => [n.code, n]));
    const rank = new Map(
      [...incoming].sort((a, b) => b.amountYi - a.amountYi).map((n, i) => [n.code, i]),
    );

    const nodes: RenderNode[] = incoming.map((item, index) => {
      const old = prev.get(item.code);
      const angle = old ? old.angle : (index / Math.max(1, incoming.length)) * TAU - Math.PI / 2;
      const safeAmount = Number(item.amountYi) || 0;
      const safeStrength = Number(item.flowStrength) || 0;
      return {
        code: item.code,
        name: item.name,
        angle,
        radial: old?.radial ?? 1,
        pinned: old?.pinned ?? false,
        amount: old?.amount ?? safeAmount,
        amountTarget: safeAmount,
        strength: old?.strength ?? safeStrength,
        strengthTarget: safeStrength,
        change: old?.change ?? (Number(item.changePct) || 0),
        changeTarget: Number(item.changePct) || 0,
        netFlow: Number(item.netFlowYi) || 0,
        amountYi: safeAmount,
        node: item,
        alpha: old?.alpha ?? 0,
        alphaTarget: 1,
        labelRank: rank.get(item.code) ?? 99,
      };
    });
    // 消失的节点保留一小会儿淡出
    prev.forEach((old) => {
      if (!incoming.some((i) => i.code === old.code)) {
        nodes.push({ ...old, alphaTarget: 0 });
      }
    });

    const oldFlows = new Map(flowsRef.current.map((f) => [f.key, f]));
    const flows: RenderFlow[] = (data.flows ?? []).map((link) => {
      const key = `${link.source}->${link.target}`;
      const old = oldFlows.get(key);
      return {
        key,
        source: link.source,
        target: link.target,
        strength: old?.strength ?? 0,
        strengthTarget: link.strength,
        amountYi: old?.amountYi ?? link.amountYi,
        amountTarget: link.amountYi,
        alpha: old?.alpha ?? 0,
        alphaTarget: 1,
      };
    });
    oldFlows.forEach((old) => {
      if (!flows.some((f) => f.key === old.key)) flows.push({ ...old, alphaTarget: 0 });
    });

    nodesRef.current = nodes;
    flowsRef.current = flows;
  }, [data]);

  /** canvas 尺寸跟随容器 */
  useEffect(() => {
    const wrap = wrapRef.current;
    const canvas = canvasRef.current;
    if (!wrap || !canvas) return;
    const observer = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (!rect) return;
      const w = Math.max(320, Math.round(rect.width));
      const h = Math.max(300, Math.round(rect.height));
      sizeRef.current = { w, h };
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      canvas.style.width = `${w}px`;
      canvas.style.height = `${h}px`;
    });
    observer.observe(wrap);
    return () => observer.disconnect();
  }, []);

  /** 布局：极坐标 → 屏幕坐标 */
  const layout = useCallback(() => {
    const { w, h } = sizeRef.current;
    const view = viewRef.current;
    const cx = w / 2 + view.panX;
    const cy = h / 2 + view.panY;
    const ring = Math.min(w, h) * 0.36 * view.zoom;
    const nodes = nodesRef.current;
    const pos = new Map<string, { x: number; y: number; r: number }>();
    const peak = Math.max(1, ...nodes.map((n) => n.amount));
    nodes.forEach((n) => {
      const x = cx + Math.cos(n.angle) * ring * n.radial;
      const y = cy + Math.sin(n.angle) * ring * n.radial;
      const r = (9 + 19 * Math.sqrt(clamp(n.amount / peak, 0, 1))) * (0.85 + 0.15 * view.zoom);
      pos.set(n.code, { x, y, r });
    });
    return { cx, cy, ring, pos, w, h };
  }, []);

  const pickAt = useCallback((px: number, py: number) => {
    const { pos } = layout();
    const nodes = nodesRef.current;
    for (let i = nodes.length - 1; i >= 0; i -= 1) {
      const n = nodes[i];
      if (n.alpha <= 0.05) continue;
      const p = pos.get(n.code);
      if (!p) continue;
      if (Math.hypot(p.x - px, p.y - py) <= p.r + 5) {
        return { kind: 'node' as const, key: n.code, node: n };
      }
    }
    const view = viewRef.current;
    const cx = sizeRef.current.w / 2 + view.panX;
    const cy = sizeRef.current.h / 2 + view.panY;
    let bestFlow: RenderFlow | null = null;
    let bestDistance = Infinity;
    for (const f of flowsRef.current) {
      if (f.alpha <= 0.05) continue;
      const a = pos.get(f.source);
      const b = pos.get(f.target);
      if (!a || !b) continue;
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      const cxp = mx + (cx - mx) * 0.55;
      const cyp = my + (cy - my) * 0.55;
      const d = distToQuadratic(a.x, a.y, cxp, cyp, b.x, b.y, px, py);
      if (d < bestDistance) {
        bestDistance = d;
        bestFlow = f;
      }
    }
    if (bestFlow && bestDistance <= 7) {
      return { kind: 'flow' as const, key: bestFlow.key, flow: bestFlow };
    }
    return null;
  }, [layout]);

  /** 主循环 */
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let raf = 0;
    let last = performance.now();

    const spawn = (): Particle => {
      const flows = flowsRef.current;
      let flow: RenderFlow | null = null;
      if (flows.length) {
        const total = flows.reduce((s, f) => s + Math.pow(Math.max(0.02, f.strength), 1.2), 0);
        let r = Math.random() * total;
        for (const f of flows) {
          r -= Math.pow(Math.max(0.02, f.strength), 1.2);
          if (r <= 0) { flow = f; break; }
        }
        flow = flow ?? flows[0];
      }
      return {
        flow,
        t: Math.random(),
        speed: 0.22 + 0.75 * (flow?.strength ?? 0.2),
        size: 0.9 + 1.8 * (flow?.strength ?? 0.2),
        life: 0,
      };
    };
    if (particlesRef.current.length === 0) {
      particlesRef.current = Array.from({ length: MAX_PARTICLES }, spawn);
    }

    const frame = (now: number) => {
      raf = requestAnimationFrame(frame);
      const dt = clamp((now - last) / 1000, 0.001, 0.1);
      last = now;

      // fps
      fpsRef.current.frames += 1;
      if (now - fpsRef.current.last > 800) {
        fpsRef.current.value = Math.round((fpsRef.current.frames * 1000) / (now - fpsRef.current.last));
        fpsRef.current.frames = 0;
        fpsRef.current.last = now;
        setFps(fpsRef.current.value);
      }

      const nodes = nodesRef.current;
      const flows = flowsRef.current;
      nodes.forEach((n) => {
        n.amount = approach(n.amount, n.amountTarget, 4.5, dt);
        n.strength = approach(n.strength, n.strengthTarget, 4.5, dt);
        n.change = approach(n.change, n.changeTarget, 4.5, dt);
        n.alpha = approach(n.alpha, n.alphaTarget, 6, dt);
      });
      flows.forEach((f) => {
        f.strength = approach(f.strength, f.strengthTarget, 4, dt);
        f.amountYi = approach(f.amountYi, f.amountTarget, 4, dt);
        f.alpha = approach(f.alpha, f.alphaTarget, 5, dt);
      });
      if (nodes.every((n) => n.alphaTarget === 1) && nodes.some((n) => n.alpha < 0.01 && n.alphaTarget === 0)) {
        nodesRef.current = nodes.filter((n) => !(n.alphaTarget === 0 && n.alpha < 0.01));
      }
      if (flows.some((f) => f.alphaTarget === 0 && f.alpha < 0.01)) {
        flowsRef.current = flows.filter((f) => !(f.alphaTarget === 0 && f.alpha < 0.01));
      }

      const { cx, cy, ring, pos, w, h } = layout();
      // 每帧建一次 code → 节点索引：原来在每条流向 / 每个粒子里 nodes.find 是 O(n²)
      const byCode = new Map(nodes.map((n) => [n.code, n]));
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);

      // 背景网格（轻）
      ctx.save();
      ctx.strokeStyle = 'rgba(148,163,184,0.06)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(cx, cy, ring, 0, TAU);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(cx, cy, ring * 0.55, 0, TAU);
      ctx.stroke();
      ctx.restore();

      const hover = hoverRef.current;
      const selected = selectedRef.current;
      const active = (code: string) =>
        !selected || selected === code ||
        flows.some((f) => f.alpha > 0.2 &&
          ((f.source === selected && f.target === code) || (f.target === selected && f.source === code)));
      const passFilter = (f: RenderFlow) => {
        if (filterRef.current === 'all') return true;
        const target = nodes.find((n) => n.code === f.target);
        if (!target) return false;
        return filterRef.current === 'inflow' ? target.netFlow > 0 : target.netFlow < 0;
      };

      // 流向弦
      ctx.save();
      ctx.lineCap = 'round';
      flows.forEach((f) => {
        if (f.alpha <= 0.02) return;
        const a = pos.get(f.source);
        const b = pos.get(f.target);
        if (!a || !b) return;
        const dim = selected && !(f.source === selected || f.target === selected);
        const filtered = !passFilter(f);
        const mx = (a.x + b.x) / 2;
        const my = (a.y + b.y) / 2;
        const cxp = mx + (cx - mx) * 0.55;
        const cyp = my + (cy - my) * 0.55;
        const grad = ctx.createLinearGradient(a.x, a.y, b.x, b.y);
        const sa = f.alpha * (dim || filtered ? 0.12 : 1);
        grad.addColorStop(0, flowColor(byCode.get(f.source)?.change ?? 0, 0.55 * sa));
        grad.addColorStop(1, flowColor(byCode.get(f.target)?.change ?? 0, 0.85 * sa));
        ctx.strokeStyle = grad;
        ctx.lineWidth = 0.7 + 5.2 * f.strength * (dim || filtered ? 0.35 : 1);
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.quadraticCurveTo(cxp, cyp, b.x, b.y);
        ctx.stroke();
      });
      ctx.restore();

      // 粒子
      if (!pausedRef.current) {
        ctx.save();
        ctx.globalCompositeOperation = 'lighter';
        particlesRef.current.forEach((p) => {
          if (!p.flow) return;
          p.t += p.speed * dt;
          if (p.t >= 1) {
            Object.assign(p, spawn());
            return;
          }
          const a = pos.get(p.flow.source);
          const b = pos.get(p.flow.target);
          if (!a || !b) return;
          const dim = selected && !(p.flow.source === selected || p.flow.target === selected);
          if (dim) return;
          const mx = (a.x + b.x) / 2;
          const my = (a.y + b.y) / 2;
          const cxp = mx + (cx - mx) * 0.55;
          const cyp = my + (cy - my) * 0.55;
          const pt = quadraticPoint(a.x, a.y, cxp, cyp, b.x, b.y, p.t);
          const fade = Math.sin(Math.PI * p.t);
          const target = byCode.get(p.flow.target);
          ctx.fillStyle = flowColor(target?.change ?? 0, 0.85 * fade);
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, p.size * (0.7 + 0.5 * fade), 0, TAU);
          ctx.fill();
        });
        ctx.restore();
      }

      // 节点
      nodes.forEach((n) => {
        if (n.alpha <= 0.02) return;
        const p = pos.get(n.code);
        if (!p) return;
        const dim = (selected && !active(n.code)) || (filterRef.current !== 'all' &&
          (filterRef.current === 'inflow' ? n.netFlow < 0 : n.netFlow > 0));
        const a = n.alpha * (dim ? 0.25 : 1);
        const isHover = hover?.kind === 'node' && hover.key === n.code;
        const glow = 0.25 + n.strength * 1.15;

        if (n.strength > 0.25) {
          const g = ctx.createRadialGradient(p.x, p.y, p.r * 0.4, p.x, p.y, p.r * (1.9 + glow));
          g.addColorStop(0, flowColor(n.change, 0.28 * a));
          g.addColorStop(1, flowColor(n.change, 0));
          ctx.fillStyle = g;
          ctx.beginPath();
          ctx.arc(p.x, p.y, p.r * (1.9 + glow), 0, TAU);
          ctx.fill();
        }

        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r, 0, TAU);
        const body = ctx.createRadialGradient(p.x - p.r * 0.3, p.y - p.r * 0.35, p.r * 0.2, p.x, p.y, p.r);
        body.addColorStop(0, flowColor(n.change, 0.95 * a));
        body.addColorStop(1, flowColor(n.change, 0.55 * a));
        ctx.fillStyle = body;
        ctx.fill();
        ctx.lineWidth = isHover ? 2.4 : 1.2;
        ctx.strokeStyle = isHover ? 'rgba(255,255,255,0.9)' : 'rgba(255,255,255,0.28)';
        ctx.stroke();

        // 净流入/流出方向的小箭头（中心 → 节点外侧）
        if (n.strength > 0.12) {
          const dir = n.netFlow >= 0 ? 1 : -1;
          const ex = p.x + Math.cos(n.angle) * (p.r + 4) * dir;
          const ey = p.y + Math.sin(n.angle) * (p.r + 4) * dir;
          ctx.beginPath();
          ctx.arc(ex, ey, 1.6 + 1.6 * n.strength, 0, TAU);
          ctx.fillStyle = flowColor(n.change, 0.9 * a);
          ctx.fill();
        }

        if (n.labelRank < 12 || isHover || (selected && selected === n.code)) {
          ctx.font = '600 11px ui-sans-serif, system-ui, "PingFang SC", "Microsoft YaHei", sans-serif';
          ctx.textAlign = 'center';
          ctx.textBaseline = 'middle';
          const lx = p.x + Math.cos(n.angle) * (p.r + 12);
          const ly = p.y + Math.sin(n.angle) * (p.r + 12);
          ctx.fillStyle = `rgba(226,232,240,${0.92 * a})`;
          ctx.fillText(n.name, lx, ly);
        }
      });

      // 中心「大盘」枢纽
      if (onOpenMarket) {
        const net = data.market?.netFlowYi ?? 0;
        ctx.beginPath();
        ctx.arc(cx, cy, 26, 0, TAU);
        ctx.fillStyle = net >= 0 ? 'rgba(239,68,68,0.16)' : 'rgba(16,185,129,0.16)';
        ctx.fill();
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = net >= 0 ? 'rgba(239,68,68,0.65)' : 'rgba(16,185,129,0.65)';
        ctx.stroke();
        ctx.fillStyle = 'rgba(226,232,240,0.9)';
        ctx.font = '700 11px ui-sans-serif, system-ui, "PingFang SC", "Microsoft YaHei", sans-serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText('大盘', cx, cy - 6);
        ctx.font = '600 10px ui-monospace, SFMono-Regular, Menlo, monospace';
        ctx.fillStyle = net >= 0 ? 'rgba(248,113,113,0.95)' : 'rgba(52,211,153,0.95)';
        ctx.fillText(`${net >= 0 ? '+' : ''}${net.toFixed(0)}亿`, cx, cy + 7);
      }
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [layout, data.market, onOpenMarket]);

  /** 指针交互 */
  const handlePointerMove = useCallback((event: React.PointerEvent<HTMLCanvasElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const x = event.clientX - rect.left;
    const y = event.clientY - rect.top;
    pointerRef.current = { x, y, inside: true };

    const drag = dragRef.current;
    if (drag) {
      if (drag.mode === 'node') {
        const node = nodesRef.current.find((n) => n.code === drag.code);
        if (node) {
          const view = viewRef.current;
          const cx = sizeRef.current.w / 2 + view.panX;
          const cy = sizeRef.current.h / 2 + view.panY;
          const dx = x - cx;
          const dy = y - cy;
          node.angle = Math.atan2(dy, dx);
          const ring = Math.min(sizeRef.current.w, sizeRef.current.h) * 0.36 * view.zoom;
          node.radial = clamp(Math.hypot(dx, dy) / Math.max(1, ring), 0.35, 1.35);
          node.pinned = true;
        }
      } else {
        viewRef.current.panX = drag.panX + (x - drag.startX);
        viewRef.current.panY = drag.panY + (y - drag.startY);
      }
      return;
    }

    const hit = pickAt(x, y);
    hoverRef.current = hit ? { kind: hit.kind, key: hit.key } : null;
    event.currentTarget.style.cursor = hit ? 'pointer' : 'grab';
    if (hit?.kind === 'node') {
      setTooltip({ kind: 'node', x, y, node: hit.node as RenderNode });
    } else if (hit?.kind === 'flow') {
      setTooltip({ kind: 'flow', x, y, flow: hit.flow as RenderFlow });
    } else {
      setTooltip(null);
    }
  }, [pickAt]);

  const handlePointerDown = useCallback((event: React.PointerEvent<HTMLCanvasElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const x = event.clientX - rect.left;
    const y = event.clientY - rect.top;
    event.currentTarget.setPointerCapture(event.pointerId);
    const hit = pickAt(x, y);
    if (hit?.kind === 'node') {
      dragRef.current = { mode: 'node', code: hit.key };
      selectedRef.current = hit.key;
      const node = nodesRef.current.find((n) => n.code === hit.key);
      setSelectedLabel(node?.name ?? null);
      return;
    }
    dragRef.current = {
      mode: 'pan',
      startX: x,
      startY: y,
      panX: viewRef.current.panX,
      panY: viewRef.current.panY,
    };
  }, [pickAt]);

  const handlePointerUp = useCallback(() => {
    dragRef.current = null;
  }, []);

  const handleWheel = useCallback((event: React.WheelEvent<HTMLCanvasElement>) => {
    event.preventDefault();
    const view = viewRef.current;
    const next = clamp(view.zoom * (event.deltaY < 0 ? 1.12 : 0.89), 0.5, 3);
    view.zoom = next;
  }, []);

  const resetView = useCallback(() => {
    viewRef.current = { zoom: 1, panX: 0, panY: 0 };
    selectedRef.current = null;
    setSelectedLabel(null);
  }, []);

  const togglePause = useCallback(() => {
    pausedRef.current = !pausedRef.current;
    setPaused(pausedRef.current);
  }, []);

  /** 键盘等价入口：把第 index 个可见行业设为当前选中节点（等价于点击节点）。 */
  const focusNodeAt = useCallback((index: number) => {
    const nodes = nodesRef.current.filter((node) => node.alphaTarget > 0.05);
    if (nodes.length === 0) return;
    const wrapped = ((index % nodes.length) + nodes.length) % nodes.length;
    const node = nodes[wrapped];
    keyboardCodeRef.current = node.code;
    selectedRef.current = node.code;
    hoverRef.current = { kind: 'node', key: node.code };
    setSelectedLabel(node.name);
    const { pos } = layout();
    const point = pos.get(node.code);
    if (point) {
      setTooltip({ kind: 'node', x: point.x, y: point.y, node });
    }
    setKeyboardMessage(
      `行业 ${wrapped + 1}/${nodes.length}：${node.name}，净流入 ${fmtYi(node.netFlow)}，涨跌 ${fmtPct(node.change)}`,
    );
  }, [layout]);

  const clearKeyboardFocus = useCallback(() => {
    keyboardCodeRef.current = null;
    selectedRef.current = null;
    hoverRef.current = null;
    setSelectedLabel(null);
    setTooltip(null);
    setKeyboardMessage('');
  }, []);

  const handleKeyDown = useCallback((event: ReactKeyboardEvent<HTMLCanvasElement>) => {
    const nodes = nodesRef.current.filter((node) => node.alphaTarget > 0.05);
    if (nodes.length === 0) return;
    const currentIndex = keyboardCodeRef.current
      ? nodes.findIndex((node) => node.code === keyboardCodeRef.current)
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
        event.preventDefault();
        if (currentIndex >= 0) focusNodeAt(currentIndex);
        else focusNodeAt(0);
        break;
      case 'Escape':
        event.preventDefault();
        clearKeyboardFocus();
        break;
      default:
        break;
    }
  }, [clearKeyboardFocus, focusNodeAt]);

  const stamp = useMemo(() => {
    if (!data.tradeDate) return '--';
    return `${data.tradeDate} · ${data.methodNote}`;
  }, [data.tradeDate, data.methodNote]);

  return (
    <div className={`relative ${className}`} data-testid="industry-flow-graph">
      <div className="mb-2 flex flex-wrap items-center gap-1.5 text-caption">
        <div className="flex h-6 items-center overflow-hidden rounded-full border border-border/50 bg-elevated">
          {PERIODS.map((item) => (
            <button
              key={item.value}
              type="button"
              onClick={() => onPeriodChange(item.value)}
              className={`h-full px-2.5 transition-colors ${
                period === item.value
                  ? 'bg-sky-500/15 font-semibold text-sky-400'
                  : 'text-muted-text hover:text-foreground'
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>
        <div className="flex h-6 items-center overflow-hidden rounded-full border border-border/50 bg-elevated">
          {([['all', uiText('auto.components.79')], ['inflow', uiText('auto.components.781')], ['outflow', uiText('auto.components.782')]] as const).map(([value, label]) => (
            <button
              key={value}
              type="button"
              onClick={() => setFilter(value)}
              className={`h-full px-2.5 transition-colors ${
                filter === value
                  ? 'bg-sky-500/15 font-semibold text-sky-400'
                  : 'text-muted-text hover:text-foreground'
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        <button
          type="button"
          onClick={togglePause}
          className="flex h-6 items-center gap-1 rounded-full border border-border/50 bg-elevated px-2 text-muted-text hover:text-foreground"
          data-tooltip={paused ? '继续流动' : '暂停流动'}
          aria-label={paused ? uiText('auto.components.783') : uiText('auto.components.784')}
        >
          {paused ? <Play className="h-3 w-3" /> : <Pause className="h-3 w-3" />}
          {paused ? uiText('auto.components.783') : uiText('auto.components.784')}
        </button>
        <button
          type="button"
          onClick={resetView}
          className="flex h-6 items-center gap-1 rounded-full border border-border/50 bg-elevated px-2 text-muted-text hover:text-foreground"
          data-tooltip="复位视角"
          aria-label={uiText('auto.components.785')}
        >
          <Maximize2 className="h-3 w-3" />
          {uiText('auto.components.786')}
        </button>
        {selectedLabel ? (
          <span className="rounded-full border border-sky-500/40 bg-sky-500/10 px-2 py-0.5 font-semibold text-sky-400">
            {uiText('auto.components.787')} {selectedLabel}{uiText('auto.components.788')}
          </span>
        ) : null}
        <span className="ml-auto font-mono text-microToken text-muted-text/70">{fps} FPS</span>
      </div>

      <div
        ref={wrapRef}
        className="relative h-[420px] w-full overflow-hidden rounded-lg border border-border/40 bg-[radial-gradient(circle_at_50%_50%,rgba(14,165,233,0.07),rgba(2,6,23,0)_62%)]"
      >
        <canvas
          ref={canvasRef}
          data-testid="industry-flow-canvas"
          className="block h-full w-full touch-none focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          tabIndex={0}
          role="application"
          aria-label={`行业资金流向图谱，${data.industries?.length ?? 0} 个行业。方向键切换行业节点，Esc 取消选中。`}
          onKeyDown={handleKeyDown}
          onBlur={() => {
            if (keyboardCodeRef.current) {
              keyboardCodeRef.current = null;
              hoverRef.current = null;
              setTooltip(null);
              setKeyboardMessage('');
            }
          }}
          onPointerMove={handlePointerMove}
          onPointerDown={handlePointerDown}
          onPointerUp={handlePointerUp}
          onPointerLeave={() => {
            pointerRef.current.inside = false;
            setTooltip(null);
            hoverRef.current = null;
          }}
          onWheel={handleWheel}
          onDoubleClick={resetView}
        />
        <span
          className="sr-only"
          role="status"
          aria-live="polite"
          data-testid="industry-flow-keyboard-status"
        >
          {keyboardMessage}
        </span>
        {tooltip ? (
          <div
            data-testid="industry-flow-tooltip"
            className="pointer-events-none absolute z-10 w-56 rounded-md border border-border/60 bg-background/95 p-2 text-caption shadow-xl backdrop-blur"
            style={{
              left: Math.min(tooltip.x + 14, Math.max(0, (wrapRef.current?.clientWidth ?? 640) - 232)),
              top: Math.min(tooltip.y + 14, Math.max(0, (wrapRef.current?.clientHeight ?? 420) - 150)),
            }}
          >
            {tooltip.kind === 'node' && tooltip.node ? (
              <div className="space-y-1">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="text-xs font-bold text-foreground">{tooltip.node.name}</span>
                  <span className="font-mono" style={{ color: tooltip.node.change >= 0 ? palette('red-15') : palette('green-14') }}>
                    {fmtPct(tooltip.node.change)}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-x-2 gap-y-0.5 text-muted-text">
                  <span>{uiText('auto.components.696')}</span><span className="text-right font-mono">{fmtYi(tooltip.node.amountYi)}</span>
                  <span>{uiText('auto.components.789')}</span>
                  <span className="text-right font-mono" style={{ color: tooltip.node.netFlow >= 0 ? palette('red-15') : palette('green-14') }}>
                    {tooltip.node.netFlow >= 0 ? '+' : ''}{fmtYi(tooltip.node.netFlow)}
                  </span>
                  <span>{uiText('auto.components.790')}</span>
                  <span className="text-right font-mono">{tooltip.node.node.upCount}/{tooltip.node.node.downCount}</span>
                  <span>{uiText('auto.components.791')}</span>
                  <span className="truncate text-right">{tooltip.node.node.leader?.name || '--'}</span>
                </div>
                <div className="pt-0.5 text-microToken text-muted-text/80">{uiText('auto.components.792')} {data.generatedAt?.replace('T', ' ').slice(0, 19)}</div>
              </div>
            ) : tooltip.flow ? (
              <div className="space-y-1">
                <div className="text-xs font-bold text-foreground">
                  {nodesRef.current.find((n) => n.code === tooltip.flow?.source)?.name}
                  <span className="mx-1 text-sky-400">→</span>
                  {nodesRef.current.find((n) => n.code === tooltip.flow?.target)?.name}
                </div>
                <div className="grid grid-cols-2 gap-x-2 gap-y-0.5 text-muted-text">
                  <span>{uiText('auto.components.793')}</span><span className="text-right font-mono">{fmtYi(tooltip.flow.amountYi)}</span>
                  <span>{uiText('auto.components.794')}</span><span className="text-right font-mono">{(tooltip.flow.strength * 100).toFixed(0)}%</span>
                  <span>{uiText('auto.components.795')}</span><span className="text-right">{data.period}</span>
                </div>
                <div className="pt-0.5 text-microToken text-muted-text/80">{uiText('auto.components.796')}</div>
              </div>
            ) : null}
          </div>
        ) : null}
      </div>

      <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-microToken text-muted-text">
        <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-red-500" />{uiText('auto.components.781')}</span>
        <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-emerald-500" />{uiText('auto.components.782')}</span>
        <span>{uiText('auto.components.797')}</span>
        <span className="ml-auto font-mono">{stamp}</span>
        <DataFreshnessBadge date={data.tradeDate} testId="industry-flow-stale-badge" />
      </div>
    </div>
  );
};
