import { useEffect, useMemo, useRef, useState, type MouseEvent, type ReactNode } from 'react';
import { useTheme } from 'next-themes';

import { klineApi, type KLineBar } from '../../api/kline';
import type { AgentStatus, MonitorAgentRun } from '../../api/monitorAgents';
import { useMonitorAgents } from '../../hooks/useMonitorAgents';
import { AcceptanceConsole } from './AcceptanceConsole';
import { AgentSkillConsole } from './AgentSkillConsole';
import {
  reasoningHubStatusLabel,
  useOptionalReasoningHub,
  type HubStatus,
  type SpiderStage,
} from '../../contexts/ReasoningHubContext';
import { useInViewport } from '../../hooks/useInViewport';
import { formatOhlc, summarizeOhlc } from '../../types/ohlc';
import { uiText } from '../../i18n/translate';

/**
 * 首页常驻「智能体盯盘大屏」场景。
 *
 * 视觉结构（一条 27s 循环的镜头时间线）：
 *   0–12s   场景 A：全屏交易大屏 —— 实时 K 线 + 8 个 agent skill 节点 + 粒子/脉冲联动；
 *   12–15.5s 镜头拉远：大屏内容收进显示器，房间 / 桌面 / 人物淡入；
 *   15.5–24s 场景 B：一人一桌一电脑，屏幕内呈现完整 K 线界面，数据粒子从屏幕流向人物；
 *   24–27s  推回全屏，无缝接回场景 A。
 *
 * 性能约定：
 *   - 全部动画在一张 canvas 上用单个 rAF 驱动，不产生 React 每帧 setState；
 *   - 所有渐变按 1280×560 虚拟坐标**只创建一次**，每帧只做 transform + draw；
 *   - DPR 上限 2；后台标签页 / 离开视口显式取消 rAF，恢复时从原时间线相位继续；
 *   - `prefers-reduced-motion` 只画静态帧，且运行中切换系统开关会实时生效。
 *
 * 数据说明：K 线优先使用 `GET /api/v1/kline/SH000001` 的真实上证指数日线
 * （后端 akshare 指数通道，页面可见时每 60s 刷新一次）；接口不可用时回落到
 * 内置的确定性演示序列，并在底部如实标注当前数据来源，不把演示数据冒充真实行情。
 */

const VW = 1280;
const VH = 560;
const LOOP_SECONDS = 27;
const PULL_START = 12;
const PULL_END = 15.5;
const PUSH_START = 24;
const PUSH_END = 27;
const CANDLE_STEP = 1.45;

const FONT = '"Inter", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif';
const MONO = '"JetBrains Mono", "SFMono-Regular", Consolas, "Liberation Mono", monospace';

/**
 * 语义色板：暗色（默认）与亮色两套。所有绘制只引用下面这些语义名，
 * 主题切换时由 ``applySceneTheme`` 整体替换，避免每个绘制函数各写一份分支。
 */
const DARK_PALETTE = {
  up: '#ff4d5e',
  down: '#22e0a1',
  accent: '#38e1ff',
  violet: '#8b7cff',
  amber: '#ffc861',
  danger: '#f87171',
  text: 'rgba(226,238,255,0.92)',
  muted: 'rgba(148,170,200,0.72)',
  grid: 'rgba(90,140,200,0.13)',
  panelBorder: 'rgba(90,140,200,0.18)',
};

/**
 * 亮色主题：浅底深字。
 * 语义色保留色相、压低亮度，保证白底下的可读性（红涨绿跌方向不变）。
 */
const LIGHT_PALETTE = {
  up: '#c81e33',
  down: '#0a8f5f',
  accent: '#0a7f9c',
  violet: '#5647cf',
  amber: '#a96300',
  danger: '#b91c1c',
  text: 'rgba(17,30,48,0.92)',
  muted: 'rgba(64,88,120,0.78)',
  grid: 'rgba(120,150,190,0.22)',
  panelBorder: 'rgba(120,150,190,0.3)',
};

/**
 * 场景面板 / 底板 / 房间的实体颜色。
 *
 * 这些颜色**不做 HSL 反相**：暗色面板反相后会变成接近纯白的浅灰，
 * 叠在白底上对比度几乎为零（正是亮色主题泛白的根因）。两套主题各写一份显式色值，
 * 亮色用白卡片 + 冷灰底，保证层级与可读性。
 */
const DARK_SURFACE = {
  bgA: '#060c18',
  bgB: '#07101d',
  bgC: '#040810',
  panel: 'rgba(8,14,26,0.55)',
  panelSolid: 'rgba(10,18,32,0.9)',
  cardHead: 'rgba(8,14,26,0.55)',
  coreA: 'rgba(28,44,78,0.95)',
  coreB: 'rgba(16,26,48,0.95)',
  chip: 'rgba(10,18,32,0.8)',
  roomA: '#0d1626',
  roomB: '#0a1220',
  roomC: '#05080f',
  screenBg: '#050b14',
  screenHeadA: 'rgba(17,29,48,0.98)',
  screenHeadB: 'rgba(8,15,26,0.98)',
  bezel: '#0b1119',
  stand: '#080d15',
  deskA: 'rgba(20,28,42,0.95)',
  deskB: 'rgba(4,7,12,1)',
  keyboard: 'rgba(12,18,28,0.95)',
  keyCap: 'rgba(120,170,220,0.25)',
  chair: '#070c14',
  silhouette: '#05090f',
  badgeA: 'rgba(18,32,52,0.96)',
  badgeB: 'rgba(6,12,22,0.96)',
  onColor: '#08101c',
  vignette: 'rgba(0,0,0,0.55)',
  topGlow0: 'rgba(56,225,255,0.16)',
  topGlow1: 'rgba(56,225,255,0.04)',
  topGlow2: 'rgba(56,225,255,0)',
  coreGlow0: 'rgba(139,124,255,0.55)',
  coreGlow1: 'rgba(56,225,255,0.18)',
  coreGlow2: 'rgba(56,225,255,0)',
  screenGlow0: 'rgba(96,190,255,0.34)',
  screenGlow1: 'rgba(56,160,230,0.14)',
  screenGlow2: 'rgba(56,160,230,0)',
  deskGlow0: 'rgba(80,180,240,0.20)',
  deskGlow1: 'rgba(80,180,240,0)',
  scan0: 'rgba(56,225,255,0)',
  scan1: 'rgba(56,225,255,0.16)',
  rim0: 'rgba(120,200,255,0)',
  rim1: 'rgba(120,200,255,0.8)',
  rim2: 'rgba(120,200,255,0.12)',
  shoulder0: 'rgba(90,170,235,0.30)',
  shoulder1: 'rgba(90,170,235,0)',
  hair: 'rgba(150,210,255,0.4)',
  wall: 'rgba(90,130,180,0.08)',
  dustA: 'rgba(139,124,255,0.45)',
  dustB: 'rgba(120,200,255,0.38)',
  monitorEdge: 'rgba(140,210,255,0.35)',
};

type SurfaceKey = keyof typeof DARK_SURFACE;

const LIGHT_SURFACE: Record<SurfaceKey, string> = {
  bgA: '#f7fafd',
  bgB: '#eef4fa',
  bgC: '#e4ecf6',
  panel: 'rgba(255,255,255,0.9)',
  panelSolid: 'rgba(255,255,255,0.97)',
  cardHead: 'rgba(238,245,252,0.95)',
  coreA: 'rgba(255,255,255,0.98)',
  coreB: 'rgba(234,242,252,0.98)',
  chip: 'rgba(255,255,255,0.92)',
  roomA: '#eef4fa',
  roomB: '#e6eef8',
  roomC: '#dde7f3',
  screenBg: '#fbfdff',
  screenHeadA: 'rgba(238,245,252,0.99)',
  screenHeadB: 'rgba(226,238,250,0.99)',
  bezel: '#c3d0e0',
  stand: '#b4c3d5',
  deskA: 'rgba(222,231,242,0.98)',
  deskB: 'rgba(198,212,229,1)',
  keyboard: 'rgba(235,242,250,0.98)',
  keyCap: 'rgba(110,140,175,0.35)',
  chair: '#cbd8e8',
  silhouette: '#44546b',
  badgeA: 'rgba(255,255,255,0.97)',
  badgeB: 'rgba(240,246,253,0.97)',
  onColor: '#ffffff',
  vignette: 'rgba(148,170,200,0.10)',
  topGlow0: 'rgba(56,170,210,0.10)',
  topGlow1: 'rgba(56,170,210,0.03)',
  topGlow2: 'rgba(56,170,210,0)',
  coreGlow0: 'rgba(120,110,220,0.20)',
  coreGlow1: 'rgba(56,170,210,0.08)',
  coreGlow2: 'rgba(56,170,210,0)',
  screenGlow0: 'rgba(96,170,230,0.16)',
  screenGlow1: 'rgba(56,160,230,0.06)',
  screenGlow2: 'rgba(56,160,230,0)',
  deskGlow0: 'rgba(80,160,220,0.12)',
  deskGlow1: 'rgba(80,160,220,0)',
  scan0: 'rgba(56,170,210,0)',
  scan1: 'rgba(56,170,210,0.12)',
  rim0: 'rgba(70,140,200,0)',
  rim1: 'rgba(70,140,200,0.55)',
  rim2: 'rgba(70,140,200,0.1)',
  shoulder0: 'rgba(70,140,200,0.18)',
  shoulder1: 'rgba(70,140,200,0)',
  hair: 'rgba(70,140,200,0.35)',
  wall: 'rgba(110,140,180,0.12)',
  dustA: 'rgba(120,110,220,0.25)',
  dustB: 'rgba(70,140,200,0.22)',
  monitorEdge: 'rgba(70,140,200,0.35)',
};

let lightMode = false;
let SURFACE: Record<SurfaceKey, string> = DARK_SURFACE;
let UP = DARK_PALETTE.up;
let DOWN = DARK_PALETTE.down;
let ACCENT = DARK_PALETTE.accent;
let VIOLET = DARK_PALETTE.violet;
let AMBER = DARK_PALETTE.amber;
let DANGER = DARK_PALETTE.danger;
let TEXT = DARK_PALETTE.text;
let MUTED = DARK_PALETTE.muted;
let GRID = DARK_PALETTE.grid;
let PANEL_BORDER = DARK_PALETTE.panelBorder;

/** 面板 / 底板色：两套主题显式取值，不走反相。 */
function sf(key: SurfaceKey): string {
  return SURFACE[key];
}

/** 给语义色套透明度，避免逐处手写 rgba 造成主题漂移。 */
function tint(color: string, alpha: number): string {
  const parsed = parseColor(color);
  if (!parsed) return color;
  return `rgba(${parsed.r},${parsed.g},${parsed.b},${alpha})`;
}

/**
 * 发光 / 粒子叠加模式。
 *
 * 暗色主题用 `lighter` 做加色发光；亮色主题下同样的加色会把颜色推到纯白、
 * 叠在白底上等于消失，因此改用 `source-over`，让低透明度彩色自然浮在浅底之上。
 */
function glowBlend(): GlobalCompositeOperation {
  return lightMode ? 'source-over' : 'lighter';
}

/** 颜色转换缓存：逐帧重复读同一批字面量，缓存后只剩一次 Map 查询。 */
const colorCache = new Map<string, string>();

function parseColor(input: string): { r: number; g: number; b: number; a: number } | null {
  const value = input.trim();
  if (value.startsWith('#')) {
    const hex = value.slice(1);
    if (hex.length === 3 || hex.length === 4) {
      const parts = hex.split('').map((ch) => parseInt(ch + ch, 16));
      return { r: parts[0], g: parts[1], b: parts[2], a: (parts[3] ?? 255) / 255 };
    }
    if (hex.length === 6 || hex.length === 8) {
      return {
        r: parseInt(hex.slice(0, 2), 16),
        g: parseInt(hex.slice(2, 4), 16),
        b: parseInt(hex.slice(4, 6), 16),
        a: hex.length === 8 ? parseInt(hex.slice(6, 8), 16) / 255 : 1,
      };
    }
    return null;
  }
  const match = value.match(/^rgba?\(([^)]+)\)$/i);
  if (!match) return null;
  const parts = match[1].split(',').map((item) => Number(item.trim()));
  if (parts.length < 3 || parts.some((item) => !Number.isFinite(item))) return null;
  return { r: parts[0], g: parts[1], b: parts[2], a: parts[3] ?? 1 };
}

function rgbToHsl(r: number, g: number, b: number): [number, number, number] {
  const rn = r / 255;
  const gn = g / 255;
  const bn = b / 255;
  const max = Math.max(rn, gn, bn);
  const min = Math.min(rn, gn, bn);
  const l = (max + min) / 2;
  if (max === min) return [0, 0, l];
  const d = max - min;
  const s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
  let h: number;
  if (max === rn) h = ((gn - bn) / d + (gn < bn ? 6 : 0)) / 6;
  else if (max === gn) h = ((bn - rn) / d + 2) / 6;
  else h = ((rn - gn) / d + 4) / 6;
  return [h, s, l];
}

function hslToRgb(h: number, s: number, l: number): [number, number, number] {
  if (s === 0) {
    const value = Math.round(l * 255);
    return [value, value, value];
  }
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
  const p = 2 * l - q;
  const channel = (t: number) => {
    let tt = t;
    if (tt < 0) tt += 1;
    if (tt > 1) tt -= 1;
    if (tt < 1 / 6) return p + (q - p) * 6 * tt;
    if (tt < 1 / 2) return q;
    if (tt < 2 / 3) return p + (q - p) * (2 / 3 - tt) * 6;
    return p;
  };
  return [
    channel(h + 1 / 3) * 255,
    channel(h) * 255,
    channel(h - 1 / 3) * 255,
  ].map((value) => Math.round(value)) as [number, number, number];
}

/**
 * 暗色 → 亮色：
 * - 彩色（饱和度 ≥ 0.15）保留色相，亮度取反并夹到 0.3~0.9，保证白底对比度；
 * - 中性色只反相亮部（文字 / 面板底色），低亮度阴影保持偏暗并减淡透明度。
 */
function toLightColor(input: string): string {
  const parsed = parseColor(input);
  if (!parsed) return input;
  const [h, s, l] = rgbToHsl(parsed.r, parsed.g, parsed.b);
  let alpha = parsed.a;
  let nextL: number;
  if (s < 0.15) {
    if (l > 0.5) {
      nextL = 1 - l;
    } else {
      nextL = Math.min(0.2, l + 0.08);
      alpha *= 0.35;
    }
  } else {
    nextL = Math.min(0.9, Math.max(0.3, 1 - l));
  }
  const [r, g, b] = hslToRgb(h, s, nextL);
  const rounded = alpha >= 1 ? 1 : Math.round(alpha * 100) / 100;
  return `rgba(${r},${g},${b},${rounded})`;
}

/** 主题色解析：暗色原样返回；亮色按 HSL 转换并缓存。 */
function wh(color: string): string {
  if (!lightMode) return color;
  const cached = colorCache.get(color);
  if (cached) return cached;
  const next = toLightColor(color);
  colorCache.set(color, next);
  return next;
}

/** 切换绘制调色板（组件在主题变化时调用，并重建渐变与画布）。 */
function applySceneTheme(light: boolean): void {
  lightMode = light;
  colorCache.clear();
  const palette = light ? LIGHT_PALETTE : DARK_PALETTE;
  SURFACE = light ? LIGHT_SURFACE : DARK_SURFACE;
  UP = palette.up;
  DOWN = palette.down;
  ACCENT = palette.accent;
  VIOLET = palette.violet;
  AMBER = palette.amber;
  DANGER = palette.danger;
  TEXT = palette.text;
  MUTED = palette.muted;
  GRID = palette.grid;
  PANEL_BORDER = palette.panelBorder;
}

const CHART_CARD = { x: 26, y: 78, w: 706, h: 344 };
const LOG_STRIP = { x: 26, y: 438, w: 706, h: 84 };
const CORE = { x: 1000, y: 266, r: 56 };
const MONITOR = { x: 560, y: 110, w: 560, h: 326 };

const CANDLE_COUNT = 44;
const CANDLE_TOTAL = 96;

interface SkillDef {
  /** 与后端 Agent 单元 key 一一对应；共识是中心节点，不在环上。 */
  key: string;
  label: string;
  sub: string;
}

/** 环上 9 个独立单元（共识作为中心核心，OHLC 与校验同样独立成环）。 */
const SKILLS: SkillDef[] = [
  { key: 'market', label: '大盘', sub: '指数·外围' },
  { key: 'capital', label: '资金', sub: '量比·OBV' },
  { key: 'sentiment', label: '情绪', sub: '连板·热度' },
  { key: 'breadth', label: '盘面', sub: '区间·影线' },
  { key: 'factor', label: '因子', sub: '动量·IC' },
  { key: 'scenario', label: '情景', sub: '三价·概率' },
  { key: 'kline', label: 'K线', sub: '均线·结构' },
  { key: 'ohlc', label: 'OHLC', sub: '四价·优化' },
  { key: 'validator', label: '校验', sub: '质量门' },
];

const BIAS_CHAR: Record<string, string> = {
  bullish: '多',
  bearish: '空',
  neutral: '中',
};

/** Agent 单元在画布上的呈现：状态、分数、状态文案都直接来自后端结果。 */
interface AgentNodeView {
  key: string;
  label: string;
  sub: string;
  state: SkillState;
  score: number | null;
  statusText: string;
}

interface SceneAgentView {
  nodes: AgentNodeView[];
  consensus: { score: number | null; bias: string } | null;
  logs: Array<[string, string, string]>;
  counts: { ok: number; skipped: number; insufficient: number; error: number };
  latencyMs: number;
  live: boolean;
}

function stateOfStatus(status: AgentStatus): SkillState {
  if (status === 'ok') return 'done';
  if (status === 'error' || status === 'timeout') return 'error';
  return 'idle';
}

function statusTextOf(status: AgentStatus): string {
  if (status === 'ok') return '完成';
  if (status === 'insufficient') return '数据不足';
  if (status === 'skipped') return '已停用';
  if (status === 'timeout') return '超时';
  if (status === 'tripped') return '熔断';
  return '异常';
}

/** 单元页里状态圆点：与 AgentSkillConsole 的语义一致，只是这里不引入组件依赖。 */
const AGENT_STATUS_DOT: Record<AgentStatus, string> = {
  ok: 'bg-emerald-500',
  insufficient: 'bg-amber-500',
  skipped: 'bg-slate-400',
  error: 'bg-rose-500',
  timeout: 'bg-orange-500',
  tripped: 'bg-fuchsia-500',
};

function logNoteOf(
  key: string,
  status: AgentStatus,
  score: number | null,
  notes: string[],
  elapsedMs: number,
): string {
  const head = notes.find((note) => Boolean(note?.trim()));
  if (head) return head.length > 46 ? `${head.slice(0, 45)}…` : head;
  const scoreText = score == null ? '—' : score.toFixed(0);
  return `${key} · ${statusTextOf(status)} · 分数 ${scoreText} · ${elapsedMs.toFixed(0)}ms`;
}

/** 把后端 `MonitorAgentRun` 折叠成画布需要的视图模型；无结果时返回 null 走演示动画。 */
function buildSceneAgentView(run: MonitorAgentRun | null): SceneAgentView | null {
  if (!run || run.agents.length === 0) return null;
  const byKey = new Map(run.agents.map((output) => [output.key, output]));
  const nodes = SKILLS.map((def) => {
    const output = byKey.get(def.key);
    if (!output) {
      return { ...def, state: 'idle' as SkillState, score: null, statusText: '待命' };
    }
    return {
      ...def,
      state: stateOfStatus(output.status),
      score: output.score,
      statusText: statusTextOf(output.status),
    };
  });
  const stamp = (run.generatedAt || '').slice(11, 19) || '--:--:--';
  const logs: Array<[string, string, string]> = run.agents.map((output) => [
    stamp,
    `${output.key}.run`,
    logNoteOf(output.key, output.status, output.score, output.notes, output.elapsedMs),
  ]);
  return {
    nodes,
    consensus: run.consensus
      ? { score: run.consensus.score, bias: run.consensus.bias }
      : null,
    logs,
    counts: {
      ok: run.summary.ok,
      skipped: run.summary.skipped,
      insufficient: run.summary.insufficient,
      error: run.summary.error,
    },
    latencyMs: Math.round(run.agents.reduce((sum, output) => sum + output.elapsedMs, 0)),
    live: true,
  };
}

interface Candle {
  o: number;
  h: number;
  l: number;
  c: number;
  v: number;
}

type SkillState = 'idle' | 'fetch' | 'reason' | 'done' | 'error';

interface Particle {
  link: number;
  t: number;
  speed: number;
  size: number;
  hue: string;
}

interface Ring {
  x: number;
  y: number;
  r: number;
  life: number;
  hue: string;
}

interface SceneState {
  particles: Particle[];
  rings: Ring[];
  spawnAcc: number;
  ringAcc: number;
  lastStates: SkillState[];
  /** 行情 / 预测刷新瞬间的闪入强度，1 → 0 衰减，不参与 React 状态。 */
  flash: number;
  /** 上一帧的数据签名：只有真实数据变化才触发闪入，演示循环不会误闪。 */
  dataSig: string;
}

const LINK_GEOMETRY = SKILLS.map((_, index) => {
  const angle = -Math.PI / 2 + (index * Math.PI * 2) / SKILLS.length;
  const x0 = CORE.x + Math.cos(angle) * 186;
  const y0 = CORE.y + Math.sin(angle) * 126;
  const cx = (x0 + CORE.x) / 2 + Math.cos(angle + Math.PI / 2) * 18;
  const cy = (y0 + CORE.y) / 2 + Math.sin(angle + Math.PI / 2) * 18;
  return { x0, y0, cx, cy, x1: CORE.x, y1: CORE.y, angle };
});

/**
 * 点击命中的 Agent 节点半径（画布虚拟坐标，节点本体半径 27）。
 * 取 42 让文字标签也算可点，同时避免相邻节点互相抢点击。
 */
const AGENT_HIT_RADIUS = 42;

/**
 * 把鼠标坐标换算回 1280×560 的画布虚拟坐标，返回命中的 Agent 下标。
 * 只在场景 A（镜头未拉远）调用，此时节点就画在固定坐标上。
 */
function agentIndexAt(
  clientX: number,
  clientY: number,
  canvas: HTMLCanvasElement,
): number | null {
  const rect = canvas.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return null;
  const vx = ((clientX - rect.left) / rect.width) * VW;
  const vy = ((clientY - rect.top) / rect.height) * VH;
  let best: number | null = null;
  let bestDistance = AGENT_HIT_RADIUS;
  LINK_GEOMETRY.forEach((geom, index) => {
    const distance = Math.hypot(vx - geom.x0, vy - geom.y0);
    if (distance <= bestDistance) {
      best = index;
      bestDistance = distance;
    }
  });
  return best;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function lerp(from: number, to: number, t: number): number {
  return from + (to - from) * t;
}

function easeInOut(t: number): number {
  return t < 0.5 ? 2 * t * t : 1 - ((-2 * t + 2) ** 2) / 2;
}

function smoothstep(edge0: number, edge1: number, value: number): number {
  const t = clamp((value - edge0) / (edge1 - edge0), 0, 1);
  return t * t * (3 - 2 * t);
}

function roundRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
): void {
  const radius = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.arcTo(x + w, y, x + w, y + h, radius);
  ctx.arcTo(x + w, y + h, x, y + h, radius);
  ctx.arcTo(x, y + h, x, y, radius);
  ctx.arcTo(x, y, x + w, y, radius);
  ctx.closePath();
}

function quadPoint(
  x0: number, y0: number, cx: number, cy: number, x1: number, y1: number, t: number,
): { x: number; y: number } {
  const mt = 1 - t;
  return {
    x: mt * mt * x0 + 2 * mt * t * cx + t * t * x1,
    y: mt * mt * y0 + 2 * mt * t * cy + t * t * y1,
  };
}

function makeRng(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

function buildCandles(count: number): Candle[] {
  const rand = makeRng(20261026);
  let price = 3182.4;
  const candles: Candle[] = [];
  for (let i = 0; i < count; i += 1) {
    const open = price;
    const drift = (rand() - 0.47) * 7.2;
    const close = open + drift;
    const high = Math.max(open, close) + rand() * 3.4;
    const low = Math.min(open, close) - rand() * 3.4;
    candles.push({ o: open, h: high, l: low, c: close, v: 0.32 + rand() * 0.95 });
    price = close;
  }
  return candles;
}

const CANDLES = buildCandles(CANDLE_TOTAL);

/** 首页大屏盯盘标的：上证指数（后端指数日线通道）。 */
const INDEX_CODE = 'SH000001';
const INDEX_NAME = '上证指数';
const INDEX_REFRESH_MS = 60_000;
/** 拿不到账号名时的占位：未登录、旧版本地口令模式或接口暂不可用。 */
const OPERATOR_FALLBACK = '访客';
/** 未拿到权益标签时的占位（平台未启用 = 本地账户；已启用但无权益 = 未授权）。 */
const TIER_FALLBACK = '本地账户';
const BINDING_FALLBACK = '未绑定设备';

/** 推理中枢 / 天气 / 蜘蛛爬虫的实时环境信息，逐帧读取，不参与动画循环重建。 */
interface SceneAmbient {
  operator: string;
  tier: string;
  binding: string;
  link: HubStatus;
  weather: { label: string; temperature: number | null; posture: string } | null;
  /** 天气模块被配置停用（与「暂无数据」区分，避免误报待接入）。 */
  weatherDisabled: boolean;
  spider: SpiderStage;
}

const WEATHER_LABELS: Record<string, string> = {
  sunny: '晴',
  cloudy: '多云',
  rain: '雨',
  storm: '风暴',
};

/** 画布使用的行情快照，真实数据与演示兜底共用同一结构。 */
interface SceneData {
  code: string;
  name: string;
  subtitle: string;
  /** true = 真实行情（锚定最新一段，不做价格插值）；false = 演示序列 */
  live: boolean;
  sourceLabel: string;
  candles: Candle[];
  /** 次日 OHLC 预测（来自模块化 Agent 链路）；无可用预测时为 null。 */
  forecast: Candle | null;
}

const DEMO_SCENE: SceneData = {
  code: INDEX_CODE,
  name: INDEX_NAME,
  subtitle: '1D · 演示合成',
  live: false,
  sourceLabel: '演示数据 · SIMULATED STREAM',
  candles: CANDLES,
  forecast: null,
};

/** 把接口返回的 KLineBar[] 映射成画布 Candle[]，成交量按区间最大值归一。 */
function barsToScene(bars: KLineBar[], stockCode?: string, stockName?: string): SceneData | null {
  const raw: Candle[] = [];
  for (const bar of bars) {
    if (bar.open == null || bar.high == null || bar.low == null || bar.close == null) continue;
    raw.push({ o: bar.open, h: bar.high, l: bar.low, c: bar.close, v: bar.volume ?? 0 });
  }
  if (raw.length === 0) return null;
  const maxVolume = Math.max(...raw.map((candle) => candle.v), 1);
  const candles = raw.map((candle) => ({ ...candle, v: candle.v / maxVolume }));
  return {
    code: stockCode || INDEX_CODE,
    name: stockName || INDEX_NAME,
    subtitle: '1D · 实时行情',
    live: true,
    sourceLabel: '实时行情 · AKSHARE',
    candles,
    forecast: null,
  };
}

/** 次日 OHLC 预测：只有四价都是有限数值时才上屏，否则保持「无预测」状态。 */
function forecastFromRun(run: MonitorAgentRun | null): Candle | null {
  if (!run?.ohlc) return null;
  const pick = (key: string): number | null => {
    const value = run.ohlc?.[key];
    return typeof value === 'number' && Number.isFinite(value) ? value : null;
  };
  const open = pick('open');
  const high = pick('high');
  const low = pick('low');
  const close = pick('close');
  if (open == null || high == null || low == null || close == null) return null;
  return { o: open, h: high, l: low, c: close, v: 0 };
}

function movingAverage(candles: Candle[], period: number): (number | null)[] {
  return candles.map((_, index) => {
    if (index < period - 1) return null;
    let sum = 0;
    for (let i = index - period + 1; i <= index; i += 1) sum += candles[i].c;
    return sum / period;
  });
}

function skillStateAt(t: number, index: number): { state: SkillState; progress: number } {
  const period = 4.6;
  const local = ((t + index * 0.55) % period) / period;
  if (local < 0.1) return { state: 'idle', progress: 0 };
  if (local < 0.32) return { state: 'fetch', progress: (local - 0.1) / 0.22 };
  if (local < 0.74) return { state: 'reason', progress: (local - 0.32) / 0.42 };
  return { state: 'done', progress: 1 };
}

function stateColor(state: SkillState): string {
  if (state === 'fetch') return ACCENT;
  if (state === 'reason') return VIOLET;
  if (state === 'done') return DOWN;
  if (state === 'error') return DANGER;
  return wh('rgba(120,150,185,0.7)');
}

function stateLabel(state: SkillState): string {
  if (state === 'fetch') return '取数';
  if (state === 'reason') return '推理';
  if (state === 'done') return '完成';
  if (state === 'error') return '异常';
  return '待命';
}

function visibleCandles(t: number, data: SceneData): { list: Candle[]; live: Candle; start: number } {
  const total = data.candles.length;
  const windowSize = Math.min(CANDLE_COUNT, total);

  if (data.live) {
    // 真实日线始终锚定最新一段，不对已收盘价格做插值，避免伪造走势。
    const start = Math.max(0, total - windowSize);
    const list = data.candles.slice(start);
    return { list, live: list[list.length - 1], start };
  }

  const index = Math.floor((t % LOOP_SECONDS) / CANDLE_STEP);
  const start = clamp(index, 0, Math.max(0, total - windowSize - 1));
  const list = data.candles.slice(start, start + windowSize);
  const base = list[list.length - 1];
  const progress = ((t % LOOP_SECONDS) / CANDLE_STEP) % 1;
  const live: Candle = {
    o: base.o,
    c: lerp(base.o, base.c, clamp(progress, 0.15, 1)),
    h: lerp(base.o, base.h, clamp(progress, 0.15, 1)),
    l: lerp(base.o, base.l, clamp(progress, 0.15, 1)),
    v: base.v * clamp(progress, 0.2, 1),
  };
  const merged = [...list.slice(0, -1), live];
  return { list: merged, live, start };
}

function priceRange(list: Candle[]): { min: number; max: number } {
  let min = Number.POSITIVE_INFINITY;
  let max = Number.NEGATIVE_INFINITY;
  for (const candle of list) {
    if (candle.l < min) min = candle.l;
    if (candle.h > max) max = candle.h;
  }
  const pad = Math.max(1.2, (max - min) * 0.08);
  return { min: min - pad, max: max + pad };
}

function formatPrice(value: number): string {
  return value.toFixed(2);
}

/** 最新一根相对前一根的涨跌幅（真实行情用它显示当日涨跌）。 */
function lastChangePct(candles: Candle[]): number {
  const total = candles.length;
  if (total < 2) return 0;
  const previous = candles[total - 2].c;
  if (!previous) return 0;
  return ((candles[total - 1].c - previous) / previous) * 100;
}

function formatClock(): string {
  const now = new Date();
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
}

/** 大屏底板渐变：虚拟坐标固定，只在挂载 / 主题切换时创建一次。 */
function buildGradients(ctx: CanvasRenderingContext2D) {
  const bg = ctx.createLinearGradient(0, 0, VW * 0.35, VH);
  bg.addColorStop(0, sf('bgA'));
  bg.addColorStop(0.55, sf('bgB'));
  bg.addColorStop(1, sf('bgC'));

  const topGlow = ctx.createRadialGradient(VW * 0.5, -60, 0, VW * 0.5, -60, 620);
  topGlow.addColorStop(0, sf('topGlow0'));
  topGlow.addColorStop(0.55, sf('topGlow1'));
  topGlow.addColorStop(1, sf('topGlow2'));

  const coreGlow = ctx.createRadialGradient(CORE.x, CORE.y, 4, CORE.x, CORE.y, CORE.r * 2.6);
  coreGlow.addColorStop(0, sf('coreGlow0'));
  coreGlow.addColorStop(0.45, sf('coreGlow1'));
  coreGlow.addColorStop(1, sf('coreGlow2'));

  const room = ctx.createLinearGradient(0, 0, 0, VH);
  room.addColorStop(0, sf('roomA'));
  room.addColorStop(0.62, sf('roomB'));
  room.addColorStop(1, sf('roomC'));

  const screenGlow = ctx.createRadialGradient(
    MONITOR.x + MONITOR.w / 2, MONITOR.y + MONITOR.h / 2, 10,
    MONITOR.x + MONITOR.w / 2, MONITOR.y + MONITOR.h / 2, 560,
  );
  screenGlow.addColorStop(0, sf('screenGlow0'));
  screenGlow.addColorStop(0.45, sf('screenGlow1'));
  screenGlow.addColorStop(1, sf('screenGlow2'));

  // 收盘价下方的能量带：虚拟坐标固定，逐帧只做填充。
  const plotTop = CHART_CARD.y + 64;
  const plotH = CHART_CARD.h - 64 - 62;
  const plotFill = ctx.createLinearGradient(0, plotTop, 0, plotTop + plotH);
  plotFill.addColorStop(0, tint(ACCENT, 0.2));
  plotFill.addColorStop(0.55, tint(ACCENT, 0.07));
  plotFill.addColorStop(1, tint(ACCENT, 0));

  // 扫描光带：0–52 局部坐标建立一次，逐帧只平移；中间一道高亮芯线 + 两侧柔光。
  const scan = ctx.createLinearGradient(0, 0, 52, 0);
  scan.addColorStop(0, tint(ACCENT, 0));
  scan.addColorStop(0.45, tint(ACCENT, 0.05));
  scan.addColorStop(0.5, tint(ACCENT, 0.42));
  scan.addColorStop(0.55, tint(ACCENT, 0.05));
  scan.addColorStop(1, tint(ACCENT, 0));

  // 背景极光：两团低频漂移的柔光，暗色走 lighter、亮色走 source-over。
  const auroraViolet = ctx.createRadialGradient(0, 0, 0, 0, 0, 560);
  auroraViolet.addColorStop(0, tint(VIOLET, 0.16));
  auroraViolet.addColorStop(0.55, tint(VIOLET, 0.05));
  auroraViolet.addColorStop(1, tint(VIOLET, 0));

  const auroraAccent = ctx.createRadialGradient(0, 0, 0, 0, 0, 480);
  auroraAccent.addColorStop(0, tint(ACCENT, 0.13));
  auroraAccent.addColorStop(0.6, tint(ACCENT, 0.04));
  auroraAccent.addColorStop(1, tint(ACCENT, 0));

  // 横向扫过的柔光带。
  const band = ctx.createLinearGradient(0, 0, 240, 0);
  band.addColorStop(0, tint(ACCENT, 0));
  band.addColorStop(0.5, tint(ACCENT, 0.06));
  band.addColorStop(1, tint(ACCENT, 0));

  // 品牌菱形柔光与头部分隔线的流动高光。
  const brandGlow = ctx.createRadialGradient(0, 0, 0, 0, 0, 30);
  brandGlow.addColorStop(0, tint(ACCENT, 0.42));
  brandGlow.addColorStop(1, tint(ACCENT, 0));

  const headerSweep = ctx.createLinearGradient(0, 0, 150, 0);
  headerSweep.addColorStop(0, tint(ACCENT, 0));
  headerSweep.addColorStop(0.5, tint(ACCENT, 0.5));
  headerSweep.addColorStop(1, tint(ACCENT, 0));

  // 9 条连线的方向性渐变（节点 → 核心），随主题一起重建。
  const linkGrads = LINK_GEOMETRY.map((link) => {
    const grad = ctx.createLinearGradient(link.x0, link.y0, link.x1, link.y1);
    grad.addColorStop(0, tint(ACCENT, 0.34));
    grad.addColorStop(1, tint(VIOLET, 0.5));
    return grad;
  });

  // 共识核心的球面感渐变：局部坐标建立一次，绘制时由 translate/scale 定位。
  const coreFill = ctx.createLinearGradient(-CORE.r, -CORE.r, CORE.r, CORE.r);
  coreFill.addColorStop(0, sf('coreA'));
  coreFill.addColorStop(1, sf('coreB'));

  return {
    bg, topGlow, coreGlow, room, screenGlow,
    plotFill, scan, auroraViolet, auroraAccent, band, brandGlow, headerSweep, linkGrads, coreFill,
  };
}

type Gradients = ReturnType<typeof buildGradients>;

function drawBackdrop(ctx: CanvasRenderingContext2D, grads: Gradients, t: number): void {
  ctx.fillStyle = grads.bg;
  ctx.fillRect(0, 0, VW, VH);

  // 极光柔光：两团低频漂移，给静态网格底下增加缓慢呼吸的空间层次。
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.globalAlpha = 0.85;
  ctx.translate(430 + Math.sin(t * 0.11) * 130, 40 + Math.cos(t * 0.09) * 46);
  ctx.fillStyle = grads.auroraViolet;
  ctx.beginPath();
  ctx.arc(0, 0, 560, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.globalAlpha = 0.7;
  ctx.translate(920 + Math.sin(t * 0.13 + 1.4) * 90, 480 + Math.cos(t * 0.1 + 0.8) * 36);
  ctx.fillStyle = grads.auroraAccent;
  ctx.beginPath();
  ctx.arc(0, 0, 480, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  ctx.strokeStyle = GRID;
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let x = 32; x < VW; x += 64) {
    ctx.moveTo(x, 64);
    ctx.lineTo(x, VH);
  }
  for (let y = 64; y < VH; y += 64) {
    ctx.moveTo(0, y);
    ctx.lineTo(VW, y);
  }
  ctx.stroke();

  // 横向扫过的柔光带：让底板保持“有数据在流动”的低频动态。
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.globalAlpha = 0.8;
  ctx.translate((((t * 26) % (VW + 480)) - 240), 0);
  ctx.fillStyle = grads.band;
  ctx.fillRect(0, 0, 240, VH);
  ctx.restore();

  ctx.fillStyle = grads.topGlow;
  ctx.fillRect(0, 0, VW, VH);
}

function drawHeader(
  ctx: CanvasRenderingContext2D,
  t: number,
  ambient: SceneAmbient,
  grads: Gradients,
): void {
  ctx.save();

  // 品牌标记：柔光 + 旋转菱形
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.globalAlpha = 0.5 + 0.22 * Math.sin(t * 1.6);
  ctx.translate(38, 40);
  ctx.fillStyle = grads.brandGlow;
  ctx.beginPath();
  ctx.arc(0, 0, 30, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  ctx.translate(38, 40);
  ctx.rotate((t * 0.35) % (Math.PI * 2));
  ctx.strokeStyle = ACCENT;
  ctx.lineWidth = 1.6;
  ctx.globalAlpha = 0.9;
  ctx.beginPath();
  ctx.moveTo(0, -7);
  ctx.lineTo(7, 0);
  ctx.lineTo(0, 7);
  ctx.lineTo(-7, 0);
  ctx.closePath();
  ctx.stroke();
  ctx.restore();

  ctx.textBaseline = 'middle';
  ctx.font = `600 15px ${FONT}`;
  ctx.fillStyle = TEXT;
  ctx.fillText('AGENT SKILLS · 实时推理中枢', 58, 40);

  ctx.font = `500 9px ${FONT}`;
  ctx.fillStyle = wh('rgba(120,155,195,0.8)');
  ctx.fillText('MULTI-FACTOR CONSENSUS ENGINE', 58, 55);

  // LIVE 指示灯：颜色跟随推理中枢长连接状态
  const pulse = 0.55 + 0.45 * Math.sin(t * 3.2);
  const online = ambient.link === 'online';
  const linkColor = online ? '34,224,161' : ambient.link === 'offline' ? '248,113,113' : '251,191,36';
  ctx.beginPath();
  ctx.fillStyle = `rgba(${linkColor},${0.45 + pulse * 0.5})`;
  ctx.arc(1002, 40, 3.4 + pulse * 1.2, 0, Math.PI * 2);
  ctx.fill();
  ctx.font = `600 10px ${FONT}`;
  ctx.fillStyle = `rgba(${linkColor},0.9)`;
  ctx.fillText(reasoningHubStatusLabel(ambient.link).toUpperCase(), 1012, 40);

  ctx.font = `500 11px ${MONO}`;
  ctx.fillStyle = wh('rgba(150,178,210,0.85)');
  ctx.textAlign = 'right';
  ctx.fillText(formatClock(), VW - 26, 40);

  // 天气预测接入：竞态与情绪一并显示在标题栏第二行，缺数据时如实标注「天气待接入」
  ctx.font = `500 9px ${MONO}`;
  ctx.fillStyle = wh('rgba(148,180,215,0.8)');
  const weatherText = ambient.weather
    ? `${ambient.weather.label}${ambient.weather.temperature != null ? ` ${ambient.weather.temperature}°C` : ''} · ${ambient.weather.posture}`
    : ambient.weatherDisabled ? '天气 · 已停用' : '天气 · 待接入';
  ctx.fillText(weatherText, VW - 26, 56);
  ctx.textAlign = 'left';

  ctx.strokeStyle = wh('rgba(90,140,200,0.16)');
  ctx.beginPath();
  ctx.moveTo(26, 66);
  ctx.lineTo(VW - 26, 66);
  ctx.stroke();

  // 分隔线上缓慢流动的高光，弱化“一条死线”的观感。
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.translate((((t * 34) % (VW + 300)) - 150), 65);
  ctx.fillStyle = grads.headerSweep;
  ctx.fillRect(0, 0, 150, 2);
  ctx.restore();
}

function drawCandles(
  ctx: CanvasRenderingContext2D,
  plot: { x: number; y: number; w: number; h: number },
  t: number,
  data: SceneData,
  grads: Gradients,
  flash: number,
): { last: Candle; change: number; list: Candle[]; forecast: Candle | null } {
  const { list } = visibleCandles(t, data);
  const forecast = data.forecast;
  /** 预测占一个额外槽位，价格区间必须把预测四价算进去，否则预测会被裁掉。 */
  const slots = list.length + (forecast ? 1 : 0);
  const { min, max } = priceRange(forecast ? [...list, forecast] : list);
  const range = max - min;
  const barW = plot.w / Math.max(1, slots);
  const yOf = (value: number) => plot.y + plot.h - ((value - min) / range) * plot.h;
  const firstClose = list[0].c;
  const last = list[list.length - 1];

  // 横向网格
  ctx.strokeStyle = wh('rgba(90,140,200,0.10)');
  ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i += 1) {
    const y = plot.y + (plot.h / 4) * i;
    ctx.beginPath();
    ctx.moveTo(plot.x, y);
    ctx.lineTo(plot.x + plot.w, y);
    ctx.stroke();
  }

  // 收盘价下方的能量带：给折线走势增加“体积”，不新增任何 DOM / 折线元素。
  ctx.save();
  ctx.beginPath();
  ctx.moveTo(plot.x + barW * 0.5, plot.y + plot.h);
  for (let i = 0; i < list.length; i += 1) {
    ctx.lineTo(plot.x + barW * (i + 0.5), yOf(list[i].c));
  }
  ctx.lineTo(plot.x + barW * (list.length - 0.5), plot.y + plot.h);
  ctx.closePath();
  ctx.fillStyle = grads.plotFill;
  ctx.fill();
  ctx.restore();

  // 蜡烛
  for (let i = 0; i < list.length; i += 1) {
    const candle = list[i];
    const up = candle.c >= candle.o;
    const color = up ? UP : DOWN;
    const cx = plot.x + barW * (i + 0.5);
    const bodyTop = yOf(Math.max(candle.o, candle.c));
    const bodyBottom = yOf(Math.min(candle.o, candle.c));
    ctx.strokeStyle = color;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(cx, yOf(candle.h));
    ctx.lineTo(cx, yOf(candle.l));
    ctx.stroke();

    const bodyW = Math.max(2, barW * 0.58);
    const bodyH = Math.max(1.2, bodyBottom - bodyTop);
    ctx.fillStyle = up ? UP : DOWN;
    ctx.fillRect(cx - bodyW / 2, bodyTop, bodyW, bodyH);

    // 最新一根加光晕
    if (i === list.length - 1) {
      ctx.save();
      ctx.globalAlpha = 0.35 + 0.25 * Math.sin(t * 4);
      ctx.fillStyle = color;
      ctx.fillRect(cx - bodyW / 2 - 1, bodyTop - 1, bodyW + 2, bodyH + 2);
      ctx.restore();
    }
  }

  const lastX = plot.x + barW * (list.length - 0.5);
  const lastY = yOf(last.c);
  const lastColor = last.c >= last.o ? UP : DOWN;

  // 最新价呼吸光斑 + 两圈外扩脉冲：实时数据更新的视觉锚点。
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.globalAlpha = 0.16 + 0.1 * Math.sin(t * 3.4);
  ctx.fillStyle = lastColor;
  ctx.beginPath();
  ctx.arc(lastX, lastY, 16, 0, Math.PI * 2);
  ctx.fill();
  for (let k = 0; k < 2; k += 1) {
    const phase = (t * 0.8 + k * 0.5) % 1;
    ctx.globalAlpha = 0.4 * (1 - phase);
    ctx.strokeStyle = lastColor;
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.arc(lastX, lastY, 5 + phase * 24, 0, Math.PI * 2);
    ctx.stroke();
  }
  ctx.restore();

  // 最新价参考线：随呼吸节奏明暗变化，替代静态死线。
  ctx.save();
  ctx.globalAlpha = 0.24 + 0.12 * Math.sin(t * 2.6);
  ctx.strokeStyle = tint(lastColor, 0.75);
  ctx.lineWidth = 1;
  ctx.setLineDash([6, 6]);
  ctx.beginPath();
  ctx.moveTo(plot.x, lastY);
  ctx.lineTo(plot.x + plot.w, lastY);
  ctx.stroke();
  ctx.restore();

  // 次日 OHLC 预测：空心虚线蜡烛 + 预测收盘参考线，和已成交 K 线明确区分
  if (forecast) {
    const fx = plot.x + barW * (list.length + 0.5);
    ctx.save();
    ctx.strokeStyle = VIOLET;
    ctx.lineWidth = 1.1;
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(fx, yOf(forecast.h));
    ctx.lineTo(fx, yOf(forecast.l));
    ctx.stroke();

    ctx.setLineDash([]);
    const fTop = yOf(Math.max(forecast.o, forecast.c));
    const fBottom = yOf(Math.min(forecast.o, forecast.c));
    const fWidth = Math.max(2, barW * 0.58);
    ctx.strokeRect(fx - fWidth / 2, fTop, fWidth, Math.max(1.6, fBottom - fTop));

    ctx.globalAlpha = 0.5;
    ctx.setLineDash([5, 4]);
    ctx.beginPath();
    ctx.moveTo(plot.x, yOf(forecast.c));
    ctx.lineTo(plot.x + plot.w, yOf(forecast.c));
    ctx.stroke();
    ctx.restore();

    ctx.font = `600 8px ${FONT}`;
    ctx.fillStyle = VIOLET;
    ctx.textAlign = 'center';
    ctx.fillText('预测', fx, plot.y + 10);
    ctx.textAlign = 'left';
  }

  // MA5 / MA20
  const ma5 = movingAverage(list, 5);
  const ma20 = movingAverage(list, 20);
  const drawMa = (values: (number | null)[], color: string) => {
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.4;
    ctx.globalAlpha = 0.85;
    ctx.beginPath();
    let started = false;
    for (let i = 0; i < values.length; i += 1) {
      const value = values[i];
      if (value == null) continue;
      const x = plot.x + barW * (i + 0.5);
      const y = yOf(value);
      if (!started) {
        ctx.moveTo(x, y);
        started = true;
      } else {
        ctx.lineTo(x, y);
      }
    }
    ctx.stroke();
    ctx.globalAlpha = 1;
  };
  drawMa(ma5, ACCENT);
  drawMa(ma20, AMBER);

  // 扫描线：复用预建渐变，逐帧只平移，避免每帧创建渐变对象。
  const scanX = plot.x + ((t * 0.12) % 1) * plot.w;
  ctx.save();
  ctx.translate(scanX - 26, plot.y);
  ctx.fillStyle = grads.scan;
  ctx.fillRect(0, 0, 52, plot.h);
  ctx.restore();

  // 最新价标签
  const tagW = 58;
  const tagX = plot.x + plot.w + 4;
  ctx.fillStyle = last.c >= firstClose ? UP : DOWN;
  roundRect(ctx, tagX, lastY - 9, tagW, 18, 3);
  ctx.fill();
  ctx.fillStyle = sf('onColor');
  ctx.font = `600 10px ${MONO}`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(formatPrice(last.c), tagX + tagW / 2, lastY);
  ctx.textAlign = 'left';

  // 数据刷新闪入：竖光束 + 外扩光环，让“刚更新”这件事在画布上被看见。
  if (flash > 0) {
    ctx.save();
    ctx.globalAlpha = flash * 0.4;
    ctx.fillStyle = lastColor;
    ctx.fillRect(lastX - 1.5, plot.y, 3, plot.h);
    ctx.globalAlpha = flash * 0.85;
    ctx.strokeStyle = tint(lastColor, 0.9);
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.arc(lastX, lastY, 8 + (1 - flash) * 28, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();
  }

  return {
    last,
    change: data.live ? lastChangePct(data.candles) : ((last.c - firstClose) / firstClose) * 100,
    list,
    forecast,
  };
}

function drawChartCard(
  ctx: CanvasRenderingContext2D,
  t: number,
  grads: Gradients,
  data: SceneData,
  flash: number,
): void {
  const card = CHART_CARD;
  const plot = {
    x: card.x + 16,
    y: card.y + 64,
    w: card.w - 16 - 70,
    h: card.h - 64 - 62,
  };
  const { last, change, list } = drawCandles(ctx, plot, t, data, grads, flash);

  // 成交量
  const volumeTop = plot.y + plot.h + 12;
  const volumeHeight = 34;
  const barW = plot.w / Math.max(1, list.length);
  for (let i = 0; i < list.length; i += 1) {
    const candle = list[i];
    const height = candle.v * volumeHeight;
    ctx.fillStyle = candle.c >= candle.o ? tint(UP, 0.3) : tint(DOWN, 0.3);
    ctx.fillRect(plot.x + barW * (i + 0.18), volumeTop + (volumeHeight - height), barW * 0.64, height);
  }

  // 最新一根成交量高亮：与价格脉冲同频，强化“正在放量”的观感。
  if (list.length > 0) {
    const candle = list[list.length - 1];
    const height = candle.v * volumeHeight;
    const vx = plot.x + barW * (list.length - 1 + 0.18);
    ctx.save();
    ctx.globalCompositeOperation = glowBlend();
    ctx.globalAlpha = 0.35 + 0.2 * Math.sin(t * 3.4);
    ctx.fillStyle = candle.c >= candle.o ? UP : DOWN;
    ctx.fillRect(vx - 1, volumeTop + (volumeHeight - height), barW * 0.64 + 2, height);
    ctx.restore();
  }

  // 卡片外框
  ctx.strokeStyle = PANEL_BORDER;
  ctx.lineWidth = 1;
  roundRect(ctx, card.x, card.y, card.w, card.h, 12);
  ctx.stroke();

  ctx.fillStyle = sf('cardHead');
  roundRect(ctx, card.x, card.y, card.w, 44, 12);
  ctx.fill();

  // 卡头
  ctx.textBaseline = 'middle';
  ctx.font = `600 12px ${FONT}`;
  ctx.fillStyle = TEXT;
  ctx.fillText(`${data.code} · ${data.name}`, card.x + 16, card.y + 22);

  ctx.font = `500 9px ${FONT}`;
  ctx.fillStyle = wh('rgba(120,155,195,0.75)');
  ctx.fillText(`1D · ${list.length}BARS`, card.x + 168, card.y + 22);

  // OHLC 标准输出：四价必须同屏可见，避免只展示收盘价导致口径歧义
  const ohlcSummary = summarizeOhlc(list.map((candle) => ({
    date: '',
    open: candle.o,
    high: candle.h,
    low: candle.l,
    close: candle.c,
    volume: candle.v,
  })));
  ctx.font = `500 9px ${MONO}`;
  ctx.fillStyle = wh('rgba(150,190,225,0.82)');
  ctx.fillText(formatOhlc(ohlcSummary), card.x + 16, card.y + 35);

  const chipW = 62;
  roundRect(ctx, card.x + card.w - 16 - chipW, card.y + 11, chipW, 22, 6);
  ctx.strokeStyle = wh('rgba(56,225,255,0.35)');
  ctx.stroke();
  ctx.font = `600 9px ${FONT}`;
  ctx.fillStyle = ACCENT;
  ctx.textAlign = 'center';
  ctx.fillText('KRONOS', card.x + card.w - 16 - chipW / 2, card.y + 22);
  ctx.textAlign = 'left';

  ctx.font = `600 17px ${MONO}`;
  ctx.fillStyle = change >= 0 ? UP : DOWN;
  ctx.textAlign = 'right';
  ctx.fillText(formatPrice(last.c), card.x + card.w - 90, card.y + 22);
  ctx.font = `500 10px ${MONO}`;
  ctx.fillText(`${change >= 0 ? '+' : ''}${change.toFixed(2)}%`, card.x + card.w - 90 - 62, card.y + 22);
  ctx.textAlign = 'left';

  // 价格轴
  const { min, max } = priceRange(data.forecast ? [...list, data.forecast] : list);
  ctx.font = `500 9px ${MONO}`;
  ctx.fillStyle = wh('rgba(130,160,195,0.7)');
  ctx.textAlign = 'left';
  for (let i = 0; i <= 4; i += 1) {
    const value = max - ((max - min) / 4) * i;
    ctx.fillText(value.toFixed(1), card.x + card.w - 62, plot.y + (plot.h / 4) * i);
  }

  // 图表底部微光
  ctx.fillStyle = wh('rgba(56,225,255,0.05)');
  ctx.fillRect(card.x + 1, card.y + card.h - 3, card.w - 2, 2);

  ctx.save();
  ctx.globalAlpha = 0.5;
  ctx.fillStyle = grads.topGlow;
  ctx.fillRect(card.x, card.y, card.w, 44);
  ctx.restore();
}

function drawAgentGraph(
  ctx: CanvasRenderingContext2D,
  t: number,
  grads: Gradients,
  state: SceneState,
  view: SceneAgentView | null,
): void {
  // 每个单元的当前状态先算一遍：连线流动强度与相位都以真实状态为准。
  const nodeStates: SkillState[] = SKILLS.map(
    (_, index) => view?.nodes[index]?.state ?? skillStateAt(t, index).state,
  );

  // 连线（先画，压在节点下层）
  for (let i = 0; i < LINK_GEOMETRY.length; i += 1) {
    const link = LINK_GEOMETRY[i];
    const active = nodeStates[i] === 'fetch' || nodeStates[i] === 'reason';
    ctx.strokeStyle = wh('rgba(80,130,190,0.16)');
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(link.x0, link.y0);
    ctx.quadraticCurveTo(link.cx, link.cy, link.x1, link.y1);
    ctx.stroke();

    if (!active) continue;
    // 活跃连线：方向性渐变 + 流向核心的流动虚线，把“数据在传输”画出来。
    ctx.save();
    ctx.strokeStyle = grads.linkGrads[i];
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.moveTo(link.x0, link.y0);
    ctx.quadraticCurveTo(link.cx, link.cy, link.x1, link.y1);
    ctx.stroke();
    ctx.setLineDash([7, 13]);
    ctx.lineDashOffset = -t * 46 - i * 7;
    ctx.strokeStyle = tint(stateColor(nodeStates[i]), 0.7);
    ctx.lineWidth = 1.3;
    ctx.stroke();
    ctx.setLineDash([]);

    // 沿连线滑向核心的数据光点：一眼就能看出“数据在往裁决中心汇”。
    const phase = (t * 0.32 + i * 0.11) % 1;
    const mt = 1 - phase;
    const beadX = mt * mt * link.x0 + 2 * mt * phase * link.cx + phase * phase * link.x1;
    const beadY = mt * mt * link.y0 + 2 * mt * phase * link.cy + phase * phase * link.y1;
    ctx.globalAlpha = 0.35 + 0.6 * Math.sin(phase * Math.PI);
    ctx.fillStyle = stateColor(nodeStates[i]);
    ctx.beginPath();
    ctx.arc(beadX, beadY, 2.2, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  // 共识核心
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.fillStyle = grads.coreGlow;
  ctx.fillRect(CORE.x - CORE.r * 2.6, CORE.y - CORE.r * 2.6, CORE.r * 5.2, CORE.r * 5.2);
  ctx.restore();

  const breathe = 1 + 0.03 * Math.sin(t * 2.1);
  ctx.save();
  ctx.translate(CORE.x, CORE.y);
  ctx.rotate(t * 0.5);
  ctx.strokeStyle = wh('rgba(56,225,255,0.45)');
  ctx.lineWidth = 1.2;
  ctx.setLineDash([7, 11]);
  ctx.beginPath();
  ctx.arc(0, 0, CORE.r + 12, 0, Math.PI * 2);
  ctx.stroke();
  ctx.restore();

  // 反向虚线环 + 两道反向旋转扫描弧：核心保持持续运转，而不是静态圆。
  ctx.save();
  ctx.translate(CORE.x, CORE.y);
  ctx.strokeStyle = tint(VIOLET, 0.32);
  ctx.lineWidth = 1;
  ctx.setLineDash([3, 9]);
  ctx.lineDashOffset = t * 26;
  ctx.beginPath();
  ctx.arc(0, 0, CORE.r + 24, 0, Math.PI * 2);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.lineDashOffset = 0;
  for (let k = 0; k < 2; k += 1) {
    const start = t * 1.1 + k * Math.PI;
    ctx.strokeStyle = tint(ACCENT, k === 0 ? 0.75 : 0.4);
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(0, 0, CORE.r + 7, start, start + Math.PI * 0.42);
    ctx.stroke();
  }
  ctx.restore();

  ctx.save();
  ctx.translate(CORE.x, CORE.y);
  ctx.scale(breathe, breathe);
  ctx.fillStyle = grads.coreFill;
  ctx.beginPath();
  ctx.arc(0, 0, CORE.r, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = wh('rgba(139,124,255,0.55)');
  ctx.lineWidth = 1.4;
  ctx.stroke();
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  if (view?.consensus) {
    // 真实共识分数：核心节点是整条链路的唯一裁决出口
    ctx.fillStyle = TEXT;
    ctx.font = `700 23px ${MONO}`;
    ctx.fillText(view.consensus.score != null ? view.consensus.score.toFixed(0) : '—', 0, -10);
    ctx.fillStyle = VIOLET;
    ctx.font = `600 9px ${FONT}`;
    ctx.fillText(`共识 · ${BIAS_CHAR[view.consensus.bias] ?? '中'}`, 0, 13);
  } else {
    ctx.fillStyle = TEXT;
    ctx.font = `600 16px ${FONT}`;
    ctx.fillText('共识', 0, -6);
    ctx.font = `500 8px ${MONO}`;
    ctx.fillStyle = wh('rgba(150,178,215,0.8)');
    ctx.fillText('CONSENSUS', 0, 12);
  }
  ctx.textAlign = 'left';
  ctx.restore();

  // 9 个独立单元节点
  let done = 0;
  let fetching = 0;
  let reasoning = 0;
  for (let i = 0; i < SKILLS.length; i += 1) {
    const geom = LINK_GEOMETRY[i];
    const simulated = skillStateAt(t, i);
    const nodeView = view?.nodes[i] ?? null;
    const skillState: SkillState = nodeView ? nodeView.state : simulated.state;
    // 真实结果没有逐帧进度；演示模式才画进度环。
    const progress = nodeView ? (skillState === 'done' ? 1 : 0) : simulated.progress;
    if (skillState === 'done') done += 1;
    if (skillState === 'fetch') fetching += 1;
    if (skillState === 'reason') reasoning += 1;

    // 状态切换时打一个脉冲环
    if (state.lastStates[i] !== skillState && skillState === 'done') {
      state.rings.push({ x: geom.x0, y: geom.y0, r: 28, life: 0, hue: DOWN });
    }
    state.lastStates[i] = skillState;

    const color = stateColor(skillState);
    const glow = skillState === 'idle' ? 0 : 0.35 + 0.2 * Math.sin(t * 5 + i);
    ctx.save();
    ctx.globalCompositeOperation = glowBlend();
    ctx.fillStyle = color;
    ctx.globalAlpha = glow * 0.35;
    ctx.beginPath();
    ctx.arc(geom.x0, geom.y0, 34, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // 节点底座
    ctx.fillStyle = sf('panelSolid');
    ctx.beginPath();
    ctx.arc(geom.x0, geom.y0, 27, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = color;
    ctx.globalAlpha = skillState === 'idle' ? 0.35 : 0.9;
    ctx.lineWidth = 1.4;
    ctx.stroke();
    ctx.globalAlpha = 1;

    // 进度环
    if (progress > 0 && progress < 1) {
      ctx.strokeStyle = color;
      ctx.lineWidth = 2.2;
      ctx.beginPath();
      ctx.arc(geom.x0, geom.y0, 32, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * progress);
      ctx.stroke();
    }

    // 活跃单元的环绕轨道弧：与进度环错开半径与相位，避免同圈叠加。
    if (skillState === 'fetch' || skillState === 'reason') {
      const spin = t * 1.5 + i * 0.7;
      ctx.save();
      ctx.strokeStyle = tint(color, 0.8);
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(geom.x0, geom.y0, 36, spin, spin + 0.85);
      ctx.stroke();
      ctx.globalAlpha = 0.45;
      ctx.beginPath();
      ctx.arc(geom.x0, geom.y0, 36, spin + Math.PI, spin + Math.PI + 0.5);
      ctx.stroke();
      ctx.restore();
    }

    // 文字：单元名 + 真实分数（无分数时保留维度说明）
    const subText = nodeView?.score != null ? `分 ${nodeView.score.toFixed(0)}` : SKILLS[i].sub;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.font = `600 13px ${FONT}`;
    ctx.fillStyle = TEXT;
    ctx.fillText(SKILLS[i].label, geom.x0, geom.y0 - 3);
    ctx.font = `500 8px ${FONT}`;
    ctx.fillStyle = MUTED;
    ctx.fillText(subText, geom.x0, geom.y0 + 12);

    const labelY = geom.y0 + (Math.sin(geom.angle) > 0.2 ? 40 : -40);
    ctx.font = `600 9px ${FONT}`;
    ctx.fillStyle = color;
    const labelText = nodeView
      ? nodeView.statusText
      : `${stateLabel(skillState)}${skillState === 'idle' ? '' : ` ${Math.round(progress * 100)}%`}`;
    ctx.fillText(labelText, geom.x0, labelY);
    ctx.textAlign = 'left';
  }

  // 底部状态条：真实数据用「正常 / 停用 / 异常」计数，演示模式保留推理阶段计数
  const stats: Array<[string, string, string]> = view
    ? [
        ['正常', String(view.counts.ok), DOWN],
        ['停用', String(view.counts.skipped + view.counts.insufficient), MUTED],
        ['异常', String(view.counts.error), DANGER],
      ]
    : [
        ['取数', String(fetching), ACCENT],
        ['推理', String(reasoning), VIOLET],
        ['完成', String(done), DOWN],
      ];
  let chipX = 760;
  const chipY = 494;
  ctx.font = `600 10px ${FONT}`;
  for (const [label, value, color] of stats) {
    const width = 92;
    roundRect(ctx, chipX, chipY, width, 26, 7);
    ctx.fillStyle = sf('chip');
    ctx.fill();
    ctx.strokeStyle = wh('rgba(90,140,200,0.22)');
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.fillStyle = color;
    ctx.fillText(label, chipX + 12, chipY + 13.5);
    ctx.fillStyle = TEXT;
    ctx.font = `600 12px ${MONO}`;
    ctx.fillText(value, chipX + width - 26, chipY + 13.5);
    ctx.font = `600 10px ${FONT}`;
    chipX += width + 8;
  }

  ctx.textAlign = 'right';
  ctx.font = `500 9px ${MONO}`;
  ctx.fillStyle = wh('rgba(130,160,195,0.65)');
  ctx.fillText(`LATENCY ${view ? view.latencyMs : 142}ms`, CORE.x + 232, chipY + 13.5);
  ctx.textAlign = 'left';

  // 粒子与脉冲
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  for (const particle of state.particles) {
    const link = LINK_GEOMETRY[particle.link];
    const point = quadPoint(link.x0, link.y0, link.cx, link.cy, link.x1, link.y1, particle.t);
    const previous = quadPoint(
      link.x0, link.y0, link.cx, link.cy, link.x1, link.y1, Math.max(0, particle.t - 0.06),
    );
    ctx.strokeStyle = particle.hue;
    ctx.globalAlpha = 0.35 * (1 - particle.t);
    ctx.lineWidth = particle.size * 1.6;
    ctx.beginPath();
    ctx.moveTo(previous.x, previous.y);
    ctx.lineTo(point.x, point.y);
    ctx.stroke();

    ctx.globalAlpha = 0.9 * (1 - particle.t * 0.7);
    ctx.fillStyle = particle.hue;
    ctx.beginPath();
    ctx.arc(point.x, point.y, particle.size, 0, Math.PI * 2);
    ctx.fill();
  }

  for (const ring of state.rings) {
    ctx.strokeStyle = ring.hue;
    ctx.globalAlpha = (1 - ring.life) * 0.55;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(ring.x, ring.y, ring.r + ring.life * 46, 0, Math.PI * 2);
    ctx.stroke();
  }
  ctx.restore();
  ctx.globalAlpha = 1;
}

const LOG_ROWS: Array<[string, string, string]> = [
  ['18:32:07', 'data.fund_flow', '北向成交占比 12.4% · 3,182 只'],
  ['18:32:09', 'factor.ic_scan', 'Alpha158 · RankIC 0.041'],
  ['18:32:11', 'kronos.predict', '次日 OHLC · 8,204 只 · 4.8s'],
  ['18:32:13', 'sentiment.build', '涨跌停 46/12 · 情绪 63.2'],
  ['18:32:15', 'consensus.vote', '基准 0.52 / 乐观 0.28 / 悲观 0.20'],
  ['18:32:18', 'anchor.guard', '锚点校验通过 · 拒写 3'],
];

function drawLogStrip(
  ctx: CanvasRenderingContext2D,
  t: number,
  data: SceneData,
  ambient: SceneAmbient,
  view: SceneAgentView | null,
): void {
  const { x, y, w, h } = LOG_STRIP;
  ctx.fillStyle = sf('panel');
  roundRect(ctx, x, y, w, h, 10);
  ctx.fill();
  ctx.strokeStyle = PANEL_BORDER;
  ctx.lineWidth = 1;
  ctx.stroke();

  ctx.textBaseline = 'middle';
  ctx.font = `600 9px ${FONT}`;
  ctx.fillStyle = wh('rgba(120,155,195,0.75)');
  ctx.fillText('TOOL CALLS / 推理流水', x + 14, y + 15);

  // 最新一行的高亮底 + 左侧强调条：模拟日志正在写入。
  const writePulse = 0.5 + 0.5 * Math.sin(((t % 2.3) / 2.3) * Math.PI);
  ctx.save();
  ctx.globalAlpha = writePulse * 0.55;
  ctx.fillStyle = tint(ACCENT, 0.09);
  roundRect(ctx, x + 8, y + 25, w - 16, 21, 5);
  ctx.fill();
  ctx.fillStyle = ACCENT;
  ctx.fillRect(x + 8, y + 25, 2, 21);
  ctx.restore();

  // 蜘蛛爬虫接入状态：空闲 / 抓取中 / OHLC 已推送 / 失败
  const spiderLabel = ambient.spider === 'ready'
    ? 'SPIDER · OHLC 已推送'
    : ambient.spider === 'running'
      ? 'SPIDER · 抓取中'
      : ambient.spider === 'error'
        ? 'SPIDER · 抓取失败'
        : 'SPIDER · 待订阅';
  const spiderColor = ambient.spider === 'ready'
    ? DOWN
    : ambient.spider === 'error'
      ? DANGER
      : wh('rgba(140,170,205,0.75)');
  ctx.font = `600 8px ${MONO}`;
  ctx.fillStyle = spiderColor;
  ctx.textAlign = 'right';
  ctx.fillText(spiderLabel, x + w - 14, y + 15);
  ctx.textAlign = 'left';

  // 有真实结果就滚真实单元流水，否则保持演示条目
  const rows = view?.logs.length ? view.logs : LOG_ROWS;
  const offset = Math.floor(t / 2.3) % rows.length;
  for (let row = 0; row < 3; row += 1) {
    const entry = rows[(offset + row) % rows.length];
    const rowY = y + 24 + row * 22;
    const appear = row === 0 ? 0.55 + 0.45 * Math.sin((t % 2.3) / 2.3 * Math.PI) : 0.85;
    ctx.globalAlpha = appear;
    ctx.font = `500 9px ${MONO}`;
    ctx.fillStyle = wh('rgba(120,150,185,0.9)');
    ctx.fillText(entry[0], x + 14, rowY + 8);
    ctx.fillStyle = ACCENT;
    ctx.fillText(entry[1], x + 76, rowY + 8);
    ctx.fillStyle = wh('rgba(200,215,235,0.9)');
    ctx.fillText(entry[2], x + 196, rowY + 8);
    ctx.globalAlpha = 1;
  }

  ctx.textAlign = 'right';
  ctx.font = `500 8px ${MONO}`;
  ctx.fillStyle = wh('rgba(110,140,175,0.6)');
  ctx.fillText(data.sourceLabel, x + w - 12, y + h - 11);
  ctx.textAlign = 'left';
}

/** 底部横向滚动行情带：把「数据在跑」这件事直接画出来。 */
const TICKER_ITEMS: Array<[string, string, string]> = [
  ['上证指数', '3104.60', '+0.82%'],
  ['深证成指', '9876.12', '-0.31%'],
  ['创业板指', '2014.77', '+1.24%'],
  ['沪深300', '3642.18', '+0.56%'],
  ['北向成交', '1182.4亿', '+6.3%'],
  ['主力净流入', '86.2亿', '+12.1%'],
  ['涨跌停', '46 / 12', '情绪 63.2'],
  ['两融余额', '1.62万亿', '+0.4%'],
];

/** 行情带首项用当前盯盘标的的真实收盘价与涨跌幅覆盖，其余条目保持展示位。 */
function tickerItems(data: SceneData, view: SceneAgentView | null): Array<[string, string, string]> {
  const items = [...TICKER_ITEMS];
  if (view?.consensus) {
    items.splice(1, 0, [
      '共识分数',
      view.consensus.score != null ? view.consensus.score.toFixed(1) : '—',
      `偏${BIAS_CHAR[view.consensus.bias] ?? '中'}`,
    ]);
  }
  const total = data.candles.length;
  if (total === 0) return items;
  const last = data.candles[total - 1];
  const pct = lastChangePct(data.candles);
  const live: [string, string, string] = [
    data.name,
    formatPrice(last.c),
    `${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%`,
  ];
  const leading: Array<[string, string, string]> = [live];
  if (data.forecast && last.c) {
    const expected = ((data.forecast.c - last.c) / last.c) * 100;
    leading.push([
      '次日OHLC收',
      formatPrice(data.forecast.c),
      `${expected >= 0 ? '+' : ''}${expected.toFixed(2)}%`,
    ]);
  }
  return [...leading, ...items.slice(1)];
}

function drawTicker(
  ctx: CanvasRenderingContext2D,
  t: number,
  data: SceneData,
  view: SceneAgentView | null,
): void {
  const y = 528;
  const h = 20;
  const left = 26;
  const right = VW - 26;
  ctx.save();
  ctx.beginPath();
  ctx.rect(left, y, right - left, h);
  ctx.clip();

  ctx.textBaseline = 'middle';
  ctx.font = `500 9px ${MONO}`;
  const itemW = 176;
  const items = tickerItems(data, view);
  const total = items.length * itemW;
  const offset = (t * 30) % total;
  for (let i = 0; i < items.length + 1; i += 1) {
    const [label, value, pct] = items[i % items.length];
    const itemX = left + i * itemW - offset;
    if (itemX > right || itemX < left - itemW) continue;
    ctx.fillStyle = wh('rgba(128,158,195,0.75)');
    ctx.fillText(label, itemX, y + h / 2);
    const numeric = pct.includes('%');
    const rising = !pct.startsWith('-');
    ctx.fillStyle = numeric ? (rising ? UP : DOWN) : MUTED;
    ctx.fillText(value, itemX + 57, y + h / 2);
    ctx.fillStyle = numeric ? tint(rising ? UP : DOWN, 0.85) : MUTED;
    ctx.fillText(pct, itemX + 110, y + h / 2);
  }

  ctx.restore();
}

function drawSceneAContent(
  ctx: CanvasRenderingContext2D,
  t: number,
  grads: Gradients,
  state: SceneState,
  data: SceneData,
  ambient: SceneAmbient,
  view: SceneAgentView | null,
): void {
  drawHeader(ctx, t, ambient, grads);
  drawChartCard(ctx, t, grads, data, state.flash);
  drawAgentGraph(ctx, t, grads, state, view);
  drawLogStrip(ctx, t, data, ambient, view);
  drawTicker(ctx, t, data, view);
}

function drawSceneA(
  ctx: CanvasRenderingContext2D,
  t: number,
  grads: Gradients,
  state: SceneState,
  data: SceneData,
  ambient: SceneAmbient,
  view: SceneAgentView | null,
): void {
  drawBackdrop(ctx, grads, t);
  drawSceneAContent(ctx, t, grads, state, data, ambient, view);
}

/** 场景 B 显示器内的完整 K 线界面（独立排版，保证缩小后仍清晰）。 */
function drawMonitorScreen(
  ctx: CanvasRenderingContext2D,
  rect: { x: number; y: number; w: number; h: number },
  t: number,
  data: SceneData,
  view: SceneAgentView | null,
): void {
  const { x, y, w, h } = rect;
  ctx.save();
  roundRect(ctx, x, y, w, h, 6);
  ctx.clip();
  ctx.fillStyle = sf('screenBg');
  ctx.fillRect(x, y, w, h);

  const { list } = visibleCandles(t, data);
  const { min, max } = priceRange(data.forecast ? [...list, data.forecast] : list);
  const last = list[list.length - 1];
  const change = data.live ? lastChangePct(data.candles) : ((last.c - list[0].c) / list[0].c) * 100;
  const rising = change >= 0;

  // 标题栏
  const headerH = 38;
  const headerGrad = ctx.createLinearGradient(x, y, x, y + headerH);
  headerGrad.addColorStop(0, sf('screenHeadA'));
  headerGrad.addColorStop(1, sf('screenHeadB'));
  ctx.fillStyle = headerGrad;
  ctx.fillRect(x, y, w, headerH);
  ctx.strokeStyle = wh('rgba(90,140,200,0.2)');
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(x, y + headerH);
  ctx.lineTo(x + w, y + headerH);
  ctx.stroke();

  ctx.textBaseline = 'middle';
  ctx.font = `500 11px ${MONO}`;
  ctx.fillStyle = wh('rgba(120,205,240,0.95)');
  ctx.fillText(data.code, x + 16, y + 15);
  ctx.font = `600 13px ${FONT}`;
  ctx.fillStyle = TEXT;
  ctx.fillText(data.name, x + 86, y + 15);
  ctx.font = `500 9px ${FONT}`;
  ctx.fillStyle = MUTED;
  ctx.fillText(data.subtitle, x + 86, y + 29);
  ctx.textAlign = 'right';
  ctx.font = `700 19px ${MONO}`;
  ctx.fillStyle = rising ? UP : DOWN;
  ctx.fillText(formatPrice(last.c), x + w - 16, y + 16);
  ctx.font = `600 10px ${MONO}`;
  ctx.fillText(`${rising ? '+' : ''}${change.toFixed(2)}%`, x + w - 16, y + 31);
  ctx.textAlign = 'left';

  // 主图区域
  const padX = 16;
  const axisW = 58;
  const plot = { x: x + padX, y: y + headerH + 20, w: w - padX - axisW, h: h - headerH - 20 - 70 };
  const barW = plot.w / Math.max(1, list.length);
  const range = max - min;
  const yOf = (value: number) => plot.y + plot.h - ((value - min) / range) * plot.h;

  // 图例
  const legend: Array<[string, string]> = [['MA5', ACCENT], ['MA20', AMBER]];
  let legendX = plot.x;
  ctx.font = `500 9px ${MONO}`;
  for (const [label, color] of legend) {
    ctx.fillStyle = color;
    ctx.fillRect(legendX, y + headerH + 8, 8, 2);
    ctx.fillText(label, legendX + 12, y + headerH + 9);
    legendX += 44;
  }

  // 横向网格 + 价格轴
  ctx.strokeStyle = wh('rgba(90,140,200,0.12)');
  ctx.lineWidth = 1;
  ctx.font = `500 9px ${MONO}`;
  ctx.fillStyle = wh('rgba(130,160,195,0.78)');
  ctx.textBaseline = 'middle';
  for (let i = 0; i <= 3; i += 1) {
    const gy = plot.y + (plot.h / 3) * i;
    ctx.beginPath();
    ctx.moveTo(plot.x, gy);
    ctx.lineTo(plot.x + plot.w, gy);
    ctx.stroke();
    ctx.fillText((max - ((max - min) / 3) * i).toFixed(1), x + w - 50, gy);
  }

  // 蜡烛图
  for (let i = 0; i < list.length; i += 1) {
    const candle = list[i];
    const up = candle.c >= candle.o;
    const cx = plot.x + barW * (i + 0.5);
    const top = yOf(Math.max(candle.o, candle.c));
    const bottom = yOf(Math.min(candle.o, candle.c));
    ctx.strokeStyle = up ? UP : DOWN;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(cx, yOf(candle.h));
    ctx.lineTo(cx, yOf(candle.l));
    ctx.stroke();
    ctx.fillStyle = up ? UP : DOWN;
    const bodyW = Math.max(2, barW * 0.56);
    ctx.fillRect(cx - bodyW / 2, top, bodyW, Math.max(1.4, bottom - top));
  }

  // 均线
  const drawMa = (period: number, color: string) => {
    const values = movingAverage(list, period);
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.3;
    ctx.beginPath();
    let started = false;
    for (let i = 0; i < values.length; i += 1) {
      const value = values[i];
      if (value == null) continue;
      const px = plot.x + barW * (i + 0.5);
      const py = yOf(value);
      if (!started) {
        ctx.moveTo(px, py);
        started = true;
      } else {
        ctx.lineTo(px, py);
      }
    }
    ctx.stroke();
  };
  drawMa(5, ACCENT);
  drawMa(20, AMBER);

  // 最新价参考线
  const lastY = yOf(last.c);
  ctx.save();
  ctx.strokeStyle = tint(rising ? UP : DOWN, 0.55);
  ctx.setLineDash([4, 5]);
  ctx.beginPath();
  ctx.moveTo(plot.x, lastY);
  ctx.lineTo(plot.x + plot.w, lastY);
  ctx.stroke();
  ctx.restore();
  const tagW = 52;
  roundRect(ctx, x + w - tagW - 6, lastY - 8, tagW, 16, 3);
  ctx.fillStyle = rising ? UP : DOWN;
  ctx.fill();
  ctx.fillStyle = sf('onColor');
  ctx.textAlign = 'center';
  ctx.font = `600 9px ${MONO}`;
  ctx.fillText(last.c.toFixed(1), x + w - tagW / 2 - 6, lastY);
  ctx.textAlign = 'left';

  // 成交量
  const volumeTop = plot.y + plot.h + 10;
  const volumeH = 30;
  const maxVolume = Math.max(...list.map((candle) => candle.v));
  for (let i = 0; i < list.length; i += 1) {
    const candle = list[i];
    const height = (candle.v / maxVolume) * volumeH;
    ctx.fillStyle = candle.c >= candle.o ? tint(UP, 0.42) : tint(DOWN, 0.42);
    ctx.fillRect(plot.x + barW * (i + 0.24), volumeTop + (volumeH - height), barW * 0.52, height);
  }

  // 底部 agent 状态：优先展示真实单元的完成 / 异常
  ctx.textBaseline = 'middle';
  const pillY = y + h - 20;
  const pills = view
    ? view.nodes.slice(0, 4).map((node) => `${node.label} ${node.state === 'error' ? '!' : node.state === 'done' ? '✓' : '·'}`)
    : ['大盘 ✓', '资金 ✓', '情绪 ✓', '共识 ✓'];
  let pillX = x + 16;
  ctx.font = `600 9px ${FONT}`;
  for (const pill of pills) {
    const width = 56;
    const pending = pill.endsWith('·');
    const failed = pill.endsWith('!');
    const pillColor = failed ? DANGER : pending ? MUTED : DOWN;
    roundRect(ctx, pillX, pillY, width, 15, 4);
    ctx.fillStyle = tint(failed ? DANGER : pending ? MUTED : DOWN, 0.12);
    ctx.fill();
    ctx.strokeStyle = tint(failed ? DANGER : pending ? MUTED : DOWN, 0.35);
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.fillStyle = pillColor;
    ctx.textAlign = 'center';
    ctx.fillText(pill, pillX + width / 2, pillY + 7.5);
    pillX += width + 6;
  }
  ctx.textAlign = 'right';
  ctx.font = `500 9px ${MONO}`;
  ctx.fillStyle = ACCENT;
  ctx.fillText('LIVE · 60FPS', x + w - 16, pillY + 7.5);
  ctx.textAlign = 'left';

  ctx.restore();
}

function drawPerson(ctx: CanvasRenderingContext2D, alpha: number, t = 0): void {
  if (alpha <= 0) return;
  ctx.save();
  ctx.globalAlpha = alpha;

  // 椅背
  ctx.fillStyle = sf('chair');
  roundRect(ctx, 196, 292, 258, 246, 26);
  ctx.fill();

  /**
   * 呼吸起伏：胸 / 头 / 手臂整体做 1.4px 的竖向正弦位移。
   * 幅度压到亚像素级，用来消除「一人一桌一电脑」场景的静态贴图感，
   * 又不会在缩小成卡片后显得晃动。
   */
  ctx.save();
  ctx.translate(0, Math.sin(t * 0.9) * 1.4);

  // 人体（背影）
  ctx.fillStyle = sf('silhouette');
  ctx.beginPath();
  ctx.moveTo(224, 472);
  ctx.bezierCurveTo(228, 356, 258, 306, 322, 306);
  ctx.bezierCurveTo(386, 306, 416, 356, 420, 472);
  ctx.closePath();
  ctx.fill();

  // 头
  ctx.beginPath();
  ctx.arc(322, 252, 39, 0, Math.PI * 2);
  ctx.fill();

  // 右臂伸向键盘
  ctx.strokeStyle = sf('silhouette');
  ctx.lineWidth = 26;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.moveTo(400, 372);
  ctx.quadraticCurveTo(470, 400, 528, 452);
  ctx.stroke();

  // 屏幕方向的轮廓光
  const rim = ctx.createLinearGradient(300, 200, 430, 420);
  rim.addColorStop(0, sf('rim0'));
  rim.addColorStop(0.55, sf('rim1'));
  rim.addColorStop(1, sf('rim2'));
  ctx.strokeStyle = rim;
  ctx.lineWidth = 2.4;
  ctx.beginPath();
  ctx.arc(322, 252, 40, -Math.PI * 0.42, Math.PI * 0.35);
  ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(352, 300);
  ctx.bezierCurveTo(392, 330, 412, 370, 420, 470);
  ctx.stroke();

  // 左肩被屏幕反射照亮的柔光
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  const shoulder = ctx.createRadialGradient(414, 340, 4, 414, 340, 96);
  shoulder.addColorStop(0, sf('shoulder0'));
  shoulder.addColorStop(1, sf('shoulder1'));
  ctx.fillStyle = shoulder;
  ctx.beginPath();
  ctx.arc(410, 344, 96, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  // 头发高光
  ctx.strokeStyle = sf('hair');
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  ctx.arc(322, 252, 33, -Math.PI * 0.6, Math.PI * 0.1);
  ctx.stroke();

  ctx.restore(); // 结束呼吸位移
  ctx.restore();
}

/**
 * 人物头上的操作员铭牌：「一人一桌一电脑」场景需要一眼看到当前登录的是谁。
 * 画成「头像 + 大字号账号名 + 权益等级 / 设备绑定」，悬在头顶上方并用细线指向人物。
 */
function drawOperatorBadge(
  ctx: CanvasRenderingContext2D,
  alpha: number,
  ambient: SceneAmbient,
  t = 0,
): void {
  if (alpha <= 0) return;
  const rawName = ambient.operator || OPERATOR_FALLBACK;
  const label = rawName.length > 14 ? `${rawName.slice(0, 13)}…` : rawName;
  const tier = ambient.tier || TIER_FALLBACK;
  const padX = 13;
  const avatarR = 10;
  const gap = 9;
  const nameW = Math.max(label.length * 9.6, 120);
  const w = padX + avatarR * 2 + gap + nameW + padX;
  const h = 48;
  const x = 322 - w / 2;
  /** 极缓的上下浮动：铭牌与人物呼吸错开相位，画面更有「活人坐在电脑前」的感觉。 */
  const y = 151 + Math.sin(t * 0.7) * 2;

  ctx.save();
  ctx.globalAlpha = alpha;

  // 指向人物头顶的连线 + 锚点
  ctx.strokeStyle = wh('rgba(96,180,255,0.42)');
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(322, y + h);
  ctx.lineTo(322, y + h + 14);
  ctx.stroke();
  ctx.fillStyle = wh('rgba(120,200,255,0.9)');
  ctx.beginPath();
  ctx.arc(322, y + h + 15, 1.6, 0, Math.PI * 2);
  ctx.fill();

  // 铭牌底板
  const plate = ctx.createLinearGradient(x, y, x, y + h);
  plate.addColorStop(0, sf('badgeA'));
  plate.addColorStop(1, sf('badgeB'));
  ctx.fillStyle = plate;
  roundRect(ctx, x, y, w, h, 10);
  ctx.fill();
  ctx.strokeStyle = wh('rgba(96,180,255,0.44)');
  ctx.stroke();

  // 头像：取账号名首字，避免依赖后端头像资源
  const ax = x + padX + avatarR;
  const ay = y + h / 2;
  const face = ctx.createRadialGradient(ax - 3, ay - 4, 1, ax, ay, avatarR);
  face.addColorStop(0, wh('rgba(160,225,255,0.95)'));
  face.addColorStop(1, wh('rgba(38,108,190,0.9)'));
  ctx.fillStyle = face;
  ctx.beginPath();
  ctx.arc(ax, ay, avatarR, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = wh('#04101c');
  ctx.font = `700 11px ${MONO}`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(label.slice(0, 1).toUpperCase(), ax, ay + 0.5);

  // 大字号账号名 + 权益等级 · 设备绑定
  ctx.textAlign = 'left';
  ctx.textBaseline = 'middle';
  const textX = ax + avatarR + gap;
  ctx.font = `700 17px ${MONO}`;
  ctx.fillStyle = TEXT;
  ctx.fillText(label, textX, ay - 9);
  const tierColor = tier === '授权用户' || tier === '管理员'
    ? AMBER
    : MUTED;
  ctx.font = `500 9px ${MONO}`;
  ctx.fillStyle = tierColor;
  ctx.fillText(`${tier} · ${ambient.binding || BINDING_FALLBACK}`, textX, ay + 11);

  ctx.restore();
}

function drawDesk(ctx: CanvasRenderingContext2D, alpha: number): void {
  if (alpha <= 0) return;
  ctx.save();
  ctx.globalAlpha = alpha;

  const deskGrad = ctx.createLinearGradient(0, 464, 0, VH);
  deskGrad.addColorStop(0, sf('deskA'));
  deskGrad.addColorStop(1, sf('deskB'));
  ctx.fillStyle = deskGrad;
  ctx.fillRect(0, 470, VW, VH - 470);

  ctx.strokeStyle = wh('rgba(120,180,240,0.10)');
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(0, 470);
  ctx.lineTo(VW, 470);
  ctx.stroke();

  // 键盘
  ctx.fillStyle = sf('keyboard');
  roundRect(ctx, 470, 486, 232, 30, 5);
  ctx.fill();
  ctx.strokeStyle = wh('rgba(90,140,200,0.25)');
  ctx.stroke();
  ctx.fillStyle = sf('keyCap');
  for (let row = 0; row < 2; row += 1) {
    for (let col = 0; col < 13; col += 1) {
      ctx.fillRect(480 + col * 16, 491 + row * 12, 11, 7);
    }
  }

  ctx.restore();
}

function drawRoomAtmosphere(ctx: CanvasRenderingContext2D, t: number, alpha: number): void {
  if (alpha <= 0) return;
  ctx.save();
  ctx.globalAlpha = alpha;

  // 墙面竖向分缝
  ctx.strokeStyle = sf('wall');
  ctx.lineWidth = 1;
  for (let x = 96; x < VW; x += 152) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, 470);
    ctx.stroke();
  }

  // 浮尘光点
  ctx.globalCompositeOperation = glowBlend();
  for (let i = 0; i < 26; i += 1) {
    const phase = i * 1.7;
    const px = 80 + ((i * 173) % 1100) + Math.sin(t * 0.28 + phase) * 18;
    const py = 90 + ((i * 97) % 330) + Math.cos(t * 0.22 + phase) * 14;
    const radius = 0.8 + (i % 3) * 0.7;
    ctx.fillStyle = i % 4 === 0 ? sf('dustA') : sf('dustB');
    ctx.beginPath();
    ctx.arc(px, py, radius, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.globalCompositeOperation = 'source-over';
  ctx.restore();
}

function drawSceneB(
  ctx: CanvasRenderingContext2D,
  t: number,
  grads: Gradients,
  alpha: number,
  screenAlpha: number,
  data: SceneData,
  ambient: SceneAmbient,
  view: SceneAgentView | null,
): void {
  if (alpha <= 0) return;
  ctx.save();
  ctx.globalAlpha = alpha;

  // 镜头极缓微推，避免死画面
  const drift = 1.008 + 0.006 * Math.sin(t * 0.34);
  ctx.translate(VW / 2, VH / 2);
  ctx.scale(drift, drift);
  ctx.translate(-VW / 2, -VH / 2);

  ctx.fillStyle = grads.room;
  ctx.fillRect(-40, -40, VW + 80, VH + 80);

  // 屏幕泛光
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.fillStyle = grads.screenGlow;
  ctx.fillRect(0, 0, VW, VH);
  ctx.restore();

  // 显示器
  const bezel = 9;
  ctx.fillStyle = sf('bezel');
  roundRect(
    ctx,
    MONITOR.x - bezel, MONITOR.y - bezel,
    MONITOR.w + bezel * 2, MONITOR.h + bezel * 2,
    10,
  );
  ctx.fill();
  ctx.strokeStyle = wh('rgba(120,180,240,0.22)');
  ctx.lineWidth = 1.2;
  ctx.stroke();

  // 支架
  ctx.fillStyle = sf('stand');
  ctx.fillRect(MONITOR.x + MONITOR.w / 2 - 16, MONITOR.y + MONITOR.h + bezel, 32, 58);
  ctx.beginPath();
  ctx.ellipse(MONITOR.x + MONITOR.w / 2, MONITOR.y + MONITOR.h + bezel + 60, 62, 9, 0, 0, Math.PI * 2);
  ctx.fill();

  ctx.save();
  ctx.globalAlpha = alpha * screenAlpha;
  drawMonitorScreen(ctx, MONITOR, t, data, view);
  ctx.restore();

  // 屏幕边缘高光
  ctx.strokeStyle = sf('monitorEdge');
  ctx.lineWidth = 1;
  roundRect(ctx, MONITOR.x - 1, MONITOR.y - 1, MONITOR.w + 2, MONITOR.h + 2, 6);
  ctx.stroke();

  // 桌面 / 人物
  drawDesk(ctx, alpha);

  // 屏幕在桌面上的反光
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  const deskGlow = ctx.createRadialGradient(
    MONITOR.x + MONITOR.w / 2, 474, 10,
    MONITOR.x + MONITOR.w / 2, 474, 360,
  );
  deskGlow.addColorStop(0, sf('deskGlow0'));
  deskGlow.addColorStop(1, sf('deskGlow1'));
  ctx.fillStyle = deskGlow;
  ctx.fillRect(MONITOR.x - 240, 466, MONITOR.w + 480, VH - 466);
  ctx.restore();

  drawPerson(ctx, alpha, t);
  drawOperatorBadge(ctx, alpha, ambient, t);
  drawRoomAtmosphere(ctx, t, alpha);

  // 从屏幕流向人物的数据粒子
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  for (let i = 0; i < 14; i += 1) {
    const phase = ((t * 0.42 + i * 0.37) % 1);
    const startX = MONITOR.x + 20;
    const startY = MONITOR.y + 40 + ((i * 37) % 190);
    const endX = 402;
    const endY = 300 + ((i * 19) % 90);
    const px = lerp(startX, endX, phase);
    const py = lerp(startY, endY, phase) - Math.sin(phase * Math.PI) * 22;
    const fade = Math.sin(phase * Math.PI);
    ctx.fillStyle = i % 3 === 0 ? VIOLET : ACCENT;
    ctx.globalAlpha = fade * 0.55;
    ctx.beginPath();
    ctx.arc(px, py, 1.6 + fade * 1.4, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.globalAlpha = 1;
  ctx.restore();

  ctx.restore();
}

interface TransitionGeom {
  x: number;
  y: number;
  w: number;
  h: number;
}

function monitorRectAt(p: number): TransitionGeom {
  const eased = easeInOut(clamp(p, 0, 1));
  return {
    x: lerp(0, MONITOR.x, eased),
    y: lerp(0, MONITOR.y, eased),
    w: lerp(VW, MONITOR.w, eased),
    h: lerp(VH, MONITOR.h, eased),
  };
}

function drawTransition(
  ctx: CanvasRenderingContext2D,
  t: number,
  grads: Gradients,
  state: SceneState,
  p: number,
  data: SceneData,
  ambient: SceneAmbient,
  view: SceneAgentView | null,
): void {
  const rect = monitorRectAt(p);

  // 大屏底板淡出
  ctx.save();
  ctx.globalAlpha = 1 - smoothstep(0.05, 0.85, p);
  drawBackdrop(ctx, grads, t);
  ctx.restore();

  // 房间淡入
  drawSceneB(ctx, t, grads, smoothstep(0.12, 0.75, p), 0, data, ambient, view);

  // 大屏内容收进显示器（只画内容，不画底板，否则缩放后会盖住房间）
  const contentAlpha = 1 - smoothstep(0.15, 0.82, p);
  if (contentAlpha > 0) {
    ctx.save();
    ctx.beginPath();
    roundRect(ctx, rect.x, rect.y, rect.w, rect.h, 6);
    ctx.clip();
    ctx.globalAlpha = contentAlpha;
    ctx.translate(rect.x, rect.y);
    ctx.scale(rect.w / VW, rect.h / VH);
    drawSceneAContent(ctx, t, grads, state, data, ambient, view);
    ctx.restore();
  }

  // 显示器内逐步换成清晰版 K 线界面
  const screenAlpha = smoothstep(0.5, 0.98, p);
  if (screenAlpha > 0) {
    ctx.save();
    ctx.globalAlpha = screenAlpha;
    drawMonitorScreen(ctx, rect, t, data, view);
    ctx.restore();
  }
}

export interface AgentTradingSceneProps {
  className?: string;
  /** 当前登录账号名（平台模式取 display_name/username）；缺省显示「访客」。 */
  operatorName?: string;
  /** 权益等级：注册版 → 授权用户、试用版 → 试用用户、管理员；缺省「本地账户」。 */
  operatorTier?: string;
  /** 一人一电脑绑定状态（如「本机已绑定 · A1B2」）。 */
  operatorBinding?: string;
  /**
   * 工作台内容：实时推理中枢（含天气）、系统控制中心等原先散落在 TAB 条上方的模块。
   * 默认与大屏自带的 Agent 控制台 / 模块验收一起收进折叠工作台。
   */
  workbench?: ReactNode;
  /** 工作台展开态；由页面持有，便于「恢复天气」等外部入口一并展开。缺省组件内部管理。 */
  workbenchOpen?: boolean;
  onToggleWorkbench?: () => void;
}

/**
 * 首页顶部常驻的「智能体盯盘大屏」。
 * 画面主体为 canvas；账号铭牌与中枢/天气/爬虫状态用 DOM 叠层常驻显示，
 * 避免只在「人物场景」的几秒内才出现，且不随 rAF 循环重建。
 */
export function AgentTradingScene({
  className,
  operatorName,
  operatorTier,
  operatorBinding,
  workbench,
  workbenchOpen,
  onToggleWorkbench,
}: AgentTradingSceneProps) {
  const [wrapRef, inView] = useInViewport<HTMLDivElement>({ rootMargin: '240px' });
  /** 工作台默认收起：只露一行状态，点开后才展开中枢/天气、系统控制与两个控制台。 */
  const [dockerOpen, setDockerOpen] = useState(false);
  /**
   * 画布上的「单元页」：点中某个 Agent 节点后，就地切换到该单元详情页；
   * null 表示停留在交易大屏首页。页面始终在大屏画布内，不向外延伸。
   */
  const [agentPage, setAgentPage] = useState<string | null>(null);
  /** 当前 rAF 循环时间（秒），供点击命中判断是否处于可点的场景 A。 */
  const sceneClockRef = useRef(6.2);
  /**
   * DOM overlay 层需要知道当前处于哪个场景段，才能把 HUD 胶囊锚定到正确的基线上。
   * 不直接用 rAF 每帧 setState（避免整棵 overlay 每帧重渲染），而是每 400ms 从 ref
   * 同步一次，精度够切换 HUD 定位用。
   */
  const [scenePhase, setScenePhase] = useState<'A' | 'pull' | 'B' | 'push'>('A');
  useEffect(() => {
    const tick = () => {
      const t = sceneClockRef.current;
      let next: typeof scenePhase = 'A';
      if (t >= PUSH_START) next = 'push';
      else if (t >= PULL_END) next = 'B';
      else if (t >= PULL_START) next = 'pull';
      setScenePhase((prev) => (prev === next ? prev : next));
    };
    const id = window.setInterval(tick, 400);
    tick();
    return () => window.clearInterval(id);
  }, []);
  /** 亮/暗主题：canvas 内所有颜色由 `applySceneTheme` 统一切换。 */
  const { resolvedTheme } = useTheme();
  const isLight = resolvedTheme === 'light';
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  /** 行情快照放在 ref 里：rAF 闭包每帧读取，数据刷新不重建动画循环。 */
  const sceneDataRef = useRef<SceneData>(DEMO_SCENE);
  /**
   * 10 个 Agent 单元的链路结果：同上放 ref，逐帧读取，避免 React 状态变化重建 rAF。
   * 真实结果不可用（总开关关闭 / 接口失败）时为 null，画面回落到演示序列。
   */
  const agentViewRef = useRef<SceneAgentView | null>(null);
  /** 静态降级（reduced-motion）下，数据更新后主动补画一帧。 */
  const redrawRef = useRef<(() => void) | null>(null);
  /** 模块化 Agent 数据源：清单 + 完整链路结果 + 单单元调试。 */
  const agents = useMonitorAgents(INDEX_CODE);
  /** 推理中枢（长连接）状态；无 Provider 时安全降级为空。 */
  const hub = useOptionalReasoningHub();
  /** 环境信息保持稳定引用：内容不变就不触发补画与 rAF 闭包重建。 */
  const ambient: SceneAmbient = useMemo(() => ({
    operator: operatorName?.trim() || OPERATOR_FALLBACK,
    tier: operatorTier?.trim() || TIER_FALLBACK,
    binding: operatorBinding?.trim() || BINDING_FALLBACK,
    link: hub?.status ?? 'offline',
    weather: hub?.weather
      ? {
          label: WEATHER_LABELS[hub.weather.status] ?? hub.weather.status,
          temperature: hub.weather.temperature ?? null,
          posture: hub.weather.global_context?.posture_label ?? hub.weather.description ?? '',
        }
      : null,
    weatherDisabled: hub?.capabilities?.weatherEnabled === false,
    spider: hub?.spiderStage ?? 'idle',
  }), [hub, operatorName, operatorTier, operatorBinding]);
  /** 环境信息同理放 ref：逐帧读取，状态变化不重建 rAF 循环。 */
  const ambientRef = useRef<SceneAmbient>(ambient);

  // 环境变化时写回 ref，并让静态降级模式补画一帧（动态模式由 rAF 自然取到）
  useEffect(() => {
    ambientRef.current = ambient;
    redrawRef.current?.();
  }, [ambient]);

  /**
   * 链路结果变化时同步两件事：
   * 1. 环形图 / 日志条 / 底部状态胶囊改用真实单元状态；
   * 2. K 线卡片追加次日 OHLC 预测蜡烛（四价齐全才画，避免残缺渲染）。
   * 两者都只写 ref，不触发组件重渲染。
   */
  useEffect(() => {
    agentViewRef.current = buildSceneAgentView(agents.run);
    const forecast = forecastFromRun(agents.run);
    const current = sceneDataRef.current;
    if (forecast !== current.forecast) {
      sceneDataRef.current = { ...current, forecast };
    }
    redrawRef.current?.();
  }, [agents.run]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const wrap = wrapRef.current;
    if (!canvas || !wrap) return undefined;
    const ctx = canvas.getContext('2d');
    if (!ctx) return undefined;

    // 先切换调色板，再构建渐变：亮色主题下渐变底色必须重新生成。
    applySceneTheme(isLight);
    const grads = buildGradients(ctx);
    const state: SceneState = {
      particles: [],
      rings: [],
      spawnAcc: 0,
      ringAcc: 0,
      lastStates: SKILLS.map(() => 'idle'),
      flash: 0,
      dataSig: '',
    };

    const layout = { scale: 1, offsetX: 0, offsetY: 0, dpr: 1 };
    /** 静态降级（reduced-motion / 未进入视口）时，resize 需要重画，否则清屏后留白。 */
    let staticMode = false;
    /**
     * 动画时钟（秒）：只累加「可见且在播」的帧间隔，不使用 rAF 的绝对时间戳。
     *
     * 旧实现用 ``timestamp / 1000 % LOOP_SECONDS``，切走标签页 8s 再回来会直接跳过
     * 半个 27s 时间线（可能从场景 A 瞬移到过渡段），是"场景跳帧"的根因。
     * 改为自累加后，暂停/恢复都从原相位继续。
     */
    let clock = 6.2;

    const applyBaseTransform = () => {
      ctx.setTransform(
        layout.dpr * layout.scale, 0, 0, layout.dpr * layout.scale,
        layout.dpr * layout.offsetX, layout.dpr * layout.offsetY,
      );
    };

    const clearCanvas = () => {
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, canvas.width, canvas.height);
    };

    const paintVignette = () => {
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      const vignette = ctx.createRadialGradient(
        canvas.width / 2, canvas.height / 2, canvas.height * 0.28,
        canvas.width / 2, canvas.height / 2, canvas.height * 0.92,
      );
      vignette.addColorStop(0, tint(sf('vignette'), 0));
      vignette.addColorStop(1, sf('vignette'));
      ctx.fillStyle = vignette;
      ctx.fillRect(0, 0, canvas.width, canvas.height);
    };

    const drawStaticFrame = () => {
      clearCanvas();
      applyBaseTransform();
      clock = 6.2;
      sceneClockRef.current = clock;
      drawSceneA(ctx, clock, grads, state, sceneDataRef.current, ambientRef.current, agentViewRef.current);
      paintVignette();
    };
    redrawRef.current = () => {
      if (staticMode) drawStaticFrame();
    };

    const resize = () => {
      // 量 canvas 而不是外层容器：容器带 1px 边框与圆角，用容器宽高会让画面轻微溢出。
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const width = Math.max(1, Math.round(rect.width * dpr));
      const height = Math.max(1, Math.round(rect.height * dpr));
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
      layout.dpr = dpr;
      layout.scale = Math.min(rect.width / VW, rect.height / VH);
      layout.offsetX = (rect.width - VW * layout.scale) / 2;
      layout.offsetY = (rect.height - VH * layout.scale) / 2;
      if (staticMode) drawStaticFrame();
    };

    /** 系统「减少动态效果」查询：保留 MediaQueryList，便于运行中实时响应开关变化。 */
    const motionQuery = window.matchMedia?.('(prefers-reduced-motion: reduce)') ?? null;
    let reducedMotion = motionQuery?.matches ?? false;
    /** 帧间隔计时：恢复播放时归零，保证恢复首帧只推进 16ms，不产生时间线跳变。 */
    let lastFrameTs = 0;

    const render = (timestamp: number) => {
      const elapsed = lastFrameTs ? (timestamp - lastFrameTs) / 1000 : 0.016;
      lastFrameTs = timestamp;
      const dt = Math.min(0.06, Math.max(0, elapsed));
      clock = (clock + dt) % LOOP_SECONDS;
      const cycle = clock;
      sceneClockRef.current = cycle;

      // 粒子推进（只在场景 A 与过渡段）
      state.spawnAcc += dt;
      while (state.spawnAcc > 0.09) {
        state.spawnAcc -= 0.09;
        if (state.particles.length < 120) {
          state.particles.push({
            link: Math.floor(Math.random() * LINK_GEOMETRY.length),
            t: 0,
            speed: 0.55 + Math.random() * 0.5,
            size: 1.1 + Math.random() * 1.3,
            hue: Math.random() > 0.45 ? ACCENT : VIOLET,
          });
        }
      }
      for (const particle of state.particles) particle.t += dt * particle.speed;
      state.particles = state.particles.filter((particle) => particle.t < 1);

      state.ringAcc += dt;
      if (state.ringAcc > 1.5) {
        state.ringAcc = 0;
        state.rings.push({ x: CORE.x, y: CORE.y, r: CORE.r + 12, life: 0, hue: ACCENT });
      }
      for (const ring of state.rings) ring.life += dt * 0.9;
      state.rings = state.rings.filter((ring) => ring.life < 1);

      const pull = clamp((cycle - PULL_START) / (PULL_END - PULL_START), 0, 1);
      const push = clamp((cycle - PUSH_START) / (PUSH_END - PUSH_START), 0, 1);
      const p = pull > 0 ? easeInOut(pull) : push > 0 ? 1 - easeInOut(push) : 0;

      const data = sceneDataRef.current;
      // 数据签名变化才触发闪入：真实行情 / 次日预测更新时闪一次，演示循环不误闪。
      const sig = [
        data.code,
        data.live ? 'live' : 'demo',
        data.candles.length,
        data.candles[data.candles.length - 1]?.c ?? 0,
        data.forecast?.c ?? 0,
      ].join('|');
      if (sig !== state.dataSig) {
        state.dataSig = sig;
        state.flash = 1;
      }
      state.flash = Math.max(0, state.flash - dt * 1.4);

      clearCanvas();
      applyBaseTransform();

      if (p <= 0.001) {
        drawSceneA(ctx, cycle, grads, state, data, ambientRef.current, agentViewRef.current);
      } else if (p >= 0.999) {
        drawSceneB(ctx, cycle, grads, 1, 1, data, ambientRef.current, agentViewRef.current);
      } else {
        drawTransition(ctx, cycle, grads, state, p, data, ambientRef.current, agentViewRef.current);
      }

      paintVignette();
    };

    let frame = 0;
    let running = false;

    const stopLoop = () => {
      if (!running) return;
      running = false;
      if (frame) window.cancelAnimationFrame(frame);
      frame = 0;
    };

    const tick = (timestamp: number) => {
      // stop 之后可能仍有已排队的回调，直接退出，避免多条 rAF 链叠加。
      if (!running) return;
      render(timestamp);
      frame = window.requestAnimationFrame(tick);
    };

    const startLoop = () => {
      if (running || staticMode || reducedMotion || !inView) return;
      if (document.visibilityState === 'hidden') return;
      running = true;
      // 起播首帧不继承暂停前的 lastFrameTs，恢复时只推进 16ms。
      lastFrameTs = 0;
      frame = window.requestAnimationFrame(tick);
    };

    /** 统一裁决「现在该不该跑」：隐藏标签页 / 减少动态 / 未进视口一律停帧。 */
    const syncPlayback = () => {
      if (staticMode || reducedMotion || !inView || document.visibilityState === 'hidden') {
        stopLoop();
      } else {
        startLoop();
      }
    };

    /**
     * 系统「减少动态效果」运行中被打开/关闭时实时切换：
     * 打开 → 停帧并补一张静态画面；关闭 → 视口内则恢复连续播放。
     */
    const handleMotionChange = () => {
      reducedMotion = motionQuery?.matches ?? false;
      if (reducedMotion) {
        staticMode = true;
        stopLoop();
        drawStaticFrame();
      } else if (inView) {
        staticMode = false;
        syncPlayback();
      }
    };

    resize();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(resize);
    observer?.observe(canvas);

    staticMode = reducedMotion || !inView;
    if (staticMode) drawStaticFrame();

    // 隐藏标签页时浏览器仍会保留 rAF 唤醒；显式取消，恢复时重新起播，既省电也不跳帧。
    document.addEventListener('visibilitychange', syncPlayback);
    motionQuery?.addEventListener?.('change', handleMotionChange);
    syncPlayback();

    return () => {
      redrawRef.current = null;
      stopLoop();
      observer?.disconnect();
      document.removeEventListener('visibilitychange', syncPlayback);
      motionQuery?.removeEventListener?.('change', handleMotionChange);
    };
  }, [inView, wrapRef, isLight]);

  // 真实行情：首屏拉取上证指数日线，页面可见时每 60s 刷新；失败保留演示序列。
  useEffect(() => {
    let cancelled = false;

    const load = async () => {
      try {
        const response = await klineApi.getMultiPeriodKLine(INDEX_CODE, {
          periods: ['day'],
          withAnnotations: false,
          fast: true,
          fullHistory: true,
        });
        if (cancelled) return;
        const bars = response.periods.find((item) => item.period === 'day')?.bars ?? [];
        const scene = barsToScene(bars, response.stockCode, response.stockName);
        if (!scene) return;
        // 行情刷新不丢预测蜡烛：两者刷新节奏独立，缺失时下次链路结果会补齐。
        sceneDataRef.current = { ...scene, forecast: sceneDataRef.current.forecast };
        redrawRef.current?.();
      } catch {
        // 上游行情不可用时保留演示序列，不影响页面其它模块
      }
    };

    void load();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void load();
    }, INDEX_REFRESH_MS);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  const hubStatusText = reasoningHubStatusLabel(ambient.link);
  const hubDotClass = ambient.link === 'online'
    ? 'bg-emerald-400'
    : ambient.link === 'offline'
      ? 'bg-rose-400'
      : 'bg-amber-400';

  /** 工作台折叠行的一句话状态：中枢长连接 + Agent 链路结论。 */
  const agentSummary = agents.run?.summary ?? null;
  const agentHeadline = agents.disabled
    ? 'Agent 已停用'
    : agentSummary
      ? `Agent ${agentSummary.ok}/${agentSummary.total} 正常`
      : agents.loading
        ? 'Agent 加载中…'
        : 'Agent 暂无结果';
  const workbenchVisible = workbenchOpen ?? dockerOpen;
  const toggleWorkbench = () => {
    if (onToggleWorkbench) onToggleWorkbench();
    else setDockerOpen((prev) => !prev);
  };

  /** 单元页数据：描述取注册表，结果取当前链路输出；缺失时页面显示待运行提示。 */
  const focusedSkill = agentPage
    ? SKILLS.find((skill) => skill.key === agentPage) ?? null
    : null;
  const focusedOutput = agentPage
    ? agents.run?.agents.find((output) => output.key === agentPage) ?? null
    : null;
  const focusedDescriptor = agentPage
    ? agents.run?.registry.find((item) => item.key === agentPage) ?? null
    : null;
  const focusedEnabled = focusedDescriptor?.enabled ?? focusedOutput?.status !== 'skipped';
  const focusedFeatures = focusedOutput
    ? Object.entries(focusedOutput.features).filter(([, value]) => (
        typeof value === 'number' || typeof value === 'string' || typeof value === 'boolean'
      ))
    : [];

  /** 过渡段与场景 B 的节点已随镜头移动，只在场景 A 允许点击命中。 */
  const nodesClickable = () => sceneClockRef.current < PULL_START;
  const handleCanvasClick = (event: MouseEvent<HTMLCanvasElement>) => {
    if (!nodesClickable()) return;
    const index = agentIndexAt(event.clientX, event.clientY, event.currentTarget);
    if (index == null) return;
    setAgentPage(SKILLS[index].key);
  };
  /** 悬停到节点上给出手型光标，让「节点可点开单元页」有直观暗示。 */
  const handleCanvasMove = (event: MouseEvent<HTMLCanvasElement>) => {
    const hit = nodesClickable()
      ? agentIndexAt(event.clientX, event.clientY, event.currentTarget)
      : null;
    event.currentTarget.style.cursor = hit == null ? '' : 'pointer';
  };

  return (
    <div
      ref={wrapRef}
      className={`mb-3 w-full overflow-hidden rounded-xl border border-border/45 bg-background/40 ${className ?? ''}`}
    >
      {/* 画布与叠层单独成组：底部 HUD 常驻叠在画布下沿，不额外占行高，
          因此收起态整张卡片就是一块「大屏画面」，也不会压到下方吸顶 TAB 条。 */}
      <div className="relative">
        <canvas
          ref={canvasRef}
          role="img"
          aria-label={uiText('auto.components.1583')}
          className="block aspect-[1280/560] max-h-[560px] w-full"
          onClick={handleCanvasClick}
          onMouseMove={handleCanvasMove}
          onMouseLeave={(event) => {
            event.currentTarget.style.cursor = '';
          }}
        />

        {/* 右下角 HUD 行：工作台胶囊与「推理中枢 · 状态」胶囊。
            锚点随场景切换：场景 A 锚画布底部行情条上沿（bottom-6.5%），
            场景 B（一人一桌一电脑）锚桌面基线（bottom-13%），过渡段线性插值。
            两者用 flex + gap 同行排版，底边天然对齐、任意文案长度下都不重叠。 */}
        <div
          className={`pointer-events-none absolute right-3 z-10 flex max-w-[calc(100%-1.5rem)] items-end gap-2 transition-[bottom] duration-500 ${
            scenePhase === 'B' ? 'bottom-[13%]' : scenePhase === 'push' || scenePhase === 'pull' ? 'bottom-[9.5%]' : 'bottom-[6.5%]'
          }`}
        >

        {/* 工作台收起态：画布右下方（行情滚动条之上、日志条右侧空白处）的悬浮 HUD 胶囊，
            与右侧「推理中枢 · 状态」胶囊同一行，心跳点 + 中枢/Agent 结论 + 展开。
            不占卡片高度、不压住行情文字，视觉上与大屏同属一层画面。 */}
        <div
          className={`min-w-0 transition-opacity duration-200 ${
            workbenchVisible ? 'pointer-events-none invisible opacity-0' : 'pointer-events-auto opacity-100'
          }`}
        >
          <button
            type="button"
            data-testid="scene-workbench-open"
            aria-expanded={false}
            onClick={toggleWorkbench}
            className="group inline-flex max-w-full items-center gap-1.5 rounded-full border border-primary/30 bg-background/85 px-2.5 py-1 text-[11px] shadow-[0_0_14px_rgba(56,225,255,0.16)] backdrop-blur-md transition-colors hover:border-primary/60 hover:bg-background/95"
          >
            <span className="relative flex h-1.5 w-1.5 shrink-0">
              <span className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-60 ${hubDotClass}`} />
              <span className={`relative inline-flex h-1.5 w-1.5 rounded-full ${hubDotClass}`} />
            </span>
            <span className="shrink-0 font-semibold text-foreground">{uiText('auto.components.2629')}</span>
            <span className="hidden truncate text-muted-foreground sm:inline">
              {hubStatusText} · {agentHeadline}
            </span>
            <span className="inline-flex shrink-0 items-center gap-0.5 text-[10px] text-muted-foreground">
              {uiText('auto.components.1936')}
              <span aria-hidden className="transition-transform duration-300 group-hover:-translate-y-0.5">▲</span>
            </span>
          </button>
          </div>

          <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-border/40 bg-background/70 px-2 py-0.5 text-[10px] text-muted-foreground backdrop-blur">
            <span className={`h-1.5 w-1.5 rounded-full ${hubDotClass}`} />
            {uiText('auto.components.1584')} {hubStatusText}
          </span>
        </div>
        {/* 工作台展开态：不往下撑开页面，而是就地铺满同一块画布区域，
            相当于把这块大屏「切换」成控制台画面——中枢/天气、系统控制中心、
            Agent 控制台与模块验收都在画布内滚动操作。
            常驻挂载、仅用透明度切换，避免每次展开都重新拉取数据。 */}
        <div
          data-testid="scene-workbench-panel"
          className={`absolute inset-0 z-20 flex flex-col overflow-hidden text-xs transition-opacity duration-200 ${
            workbenchVisible
              ? 'visible bg-background/95 opacity-100 backdrop-blur-md'
              : 'pointer-events-none invisible opacity-0'
          }`}
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border/50 bg-card/60 px-3 py-1.5">
            <button
              type="button"
              data-testid="scene-workbench-close"
              aria-expanded={workbenchVisible}
              onClick={toggleWorkbench}
              className="group inline-flex items-center gap-1.5 font-semibold text-foreground"
            >
              <span className={`h-1.5 w-1.5 rounded-full ${hubDotClass}`} />
              {uiText('auto.components.2629')}
              <span className="font-normal text-muted-foreground">
                {hubStatusText} · {agentHeadline}
              </span>
              <span
                aria-hidden
                className="text-[10px] text-muted-foreground transition-transform duration-300 group-hover:-translate-y-0.5"
              >
                ▲
              </span>
              <span className="text-[10px] font-normal text-muted-foreground">{uiText('auto.components.2630')}</span>
            </button>
            <span className="ml-auto hidden text-[10px] text-muted-foreground sm:inline">
              {uiText('auto.components.2631')}
            </span>
          </div>

          {/* 统一 12 列内边距 + 2px 区块间距，所有子块对齐到同一基线。 */}
          <div className="min-h-0 flex-1 space-y-2 overflow-y-auto overscroll-contain px-3 py-2">
            {workbench ? <div>{workbench}</div> : null}

            {/* 10 个 Agent 单元的独立启停与调试入口。 */}
            <AgentSkillConsole
              run={agents.run}
              debug={agents.debug}
              loading={agents.loading}
              debugLoading={agents.debugLoading}
              error={agents.error}
              disabled={agents.disabled}
              onRefresh={(force) => void agents.refresh(force)}
              onToggle={(key, enabled) => void agents.toggleAgent(key, enabled)}
              onDebug={(key) => void agents.debugAgent(key)}
              onClearDebug={agents.clearDebug}
            />

            {/* 两个数据模块（全市场台账 / 下一交易日预测）的自动验收闭环状态。 */}
            <AcceptanceConsole />
          </div>
        </div>

        {/* Agent 单元页：点中画布节点后在同一块画布内切换的独立页，
            不是向外弹出的新模块。页头可返回大屏，页内可运行单元 / 启停单元。 */}
        {agentPage ? (
          <div
            data-testid="scene-agent-page"
            className="absolute inset-0 z-30 flex flex-col overflow-hidden bg-background/95 text-xs backdrop-blur-md"
          >
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border/50 bg-card/60 px-3 py-1.5">
              <button
                type="button"
                data-testid="scene-agent-back"
                onClick={() => setAgentPage(null)}
                className="rounded border border-border/60 px-1.5 py-0.5 text-[10px] text-muted-foreground transition-colors hover:text-foreground"
              >
                {uiText('auto.components.2632')}
              </button>
              <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    focusedOutput ? AGENT_STATUS_DOT[focusedOutput.status] : 'bg-slate-400'
                  }`}
                />
                {focusedSkill?.label ?? agentPage}
                <span className="font-mono text-[10px] text-muted-foreground">{agentPage}</span>
              </span>
              <span className="text-[10px] text-muted-foreground">
                {focusedSkill?.sub ?? ''}
                {' · '}
                {focusedOutput ? statusTextOf(focusedOutput.status) : uiText('auto.pages.433')}
              </span>
              <span className="ml-auto inline-flex items-center gap-1.5">
                <button
                  type="button"
                  data-testid="scene-agent-run"
                  disabled={agents.disabled || agents.loading}
                  onClick={() => void agents.debugAgent(agentPage)}
                  className="rounded border border-border/60 px-1.5 py-0.5 text-[10px] text-muted-foreground transition-colors hover:text-foreground disabled:opacity-40"
                >
                  {uiText('auto.components.2633')}
                </button>
                <button
                  type="button"
                  disabled={agents.disabled}
                  onClick={() => void agents.toggleAgent(agentPage, !focusedEnabled)}
                  className={`rounded px-1.5 py-0.5 text-[10px] transition-colors disabled:opacity-40 ${
                    focusedEnabled
                      ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                      : 'bg-slate-500/15 text-slate-600 dark:text-slate-300'
                  }`}
                >
                  {focusedEnabled ? uiText('auto.components.1579') : uiText('auto.components.1580')}
                </button>
              </span>
            </div>

            <div className="min-h-0 flex-1 space-y-2 overflow-y-auto overscroll-contain px-3 py-2">
              {focusedOutput ? (
                <>
                  <p className="text-[10px] text-muted-foreground">
                    {focusedDescriptor?.description ?? focusedSkill?.sub ?? ''}
                  </p>

                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                    <div className="rounded-lg border border-border/50 bg-card/40 px-2 py-1.5">
                      <p className="text-[10px] text-muted-foreground">{uiText('auto.components.2634')}</p>
                      <p className="font-mono text-sm font-semibold text-foreground">
                        {focusedOutput.score == null ? '—' : focusedOutput.score.toFixed(0)}
                      </p>
                    </div>
                    <div className="rounded-lg border border-border/50 bg-card/40 px-2 py-1.5">
                      <p className="text-[10px] text-muted-foreground">{uiText('auto.components.764')}</p>
                      <p className="text-sm font-semibold text-foreground">
                        {BIAS_CHAR[focusedOutput.bias] ?? focusedOutput.bias}
                      </p>
                    </div>
                    <div className="rounded-lg border border-border/50 bg-card/40 px-2 py-1.5">
                      <p className="text-[10px] text-muted-foreground">{uiText('auto.components.270')}</p>
                      <p className="font-mono text-sm font-semibold text-foreground">
                        {focusedOutput.confidence.toFixed(2)}
                      </p>
                    </div>
                    <div className="rounded-lg border border-border/50 bg-card/40 px-2 py-1.5">
                      <p className="text-[10px] text-muted-foreground">{uiText('auto.pages.132')}</p>
                      <p className="font-mono text-sm font-semibold text-foreground">
                        {focusedOutput.elapsedMs.toFixed(0)}ms
                      </p>
                    </div>
                  </div>

                  {focusedOutput.notes.filter(Boolean).length > 0 ? (
                    <ul className="space-y-0.5 text-[10px] text-muted-foreground">
                      {focusedOutput.notes.filter(Boolean).slice(0, 5).map((note) => (
                        <li key={note}>· {note}</li>
                      ))}
                    </ul>
                  ) : null}

                  {focusedOutput.error ? (
                    <p className="text-[10px] text-rose-500">{uiText('auto.components.2635')}{focusedOutput.error}</p>
                  ) : null}

                  {focusedFeatures.length > 0 ? (
                    <div>
                      <p className="mb-1 text-[10px] font-semibold text-muted-foreground">{uiText('auto.components.2636')}</p>
                      <dl className="grid grid-cols-2 gap-x-3 gap-y-1 sm:grid-cols-3">
                        {focusedFeatures.map(([key, value]) => (
                          <div
                            key={key}
                            className="flex items-baseline justify-between gap-2 border-b border-border/40 pb-0.5"
                          >
                            <dt className="truncate text-[10px] text-muted-foreground">{key}</dt>
                            <dd className="font-mono text-[10px] text-foreground">
                              {typeof value === 'number' ? Number(value.toFixed(4)) : String(value)}
                            </dd>
                          </div>
                        ))}
                      </dl>
                    </div>
                  ) : null}
                </>
              ) : (
                <p className="text-[11px] text-muted-foreground">
                  {uiText('auto.components.2637')}
                </p>
              )}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
