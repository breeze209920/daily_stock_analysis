import type { HubStatus } from '../../contexts/ReasoningHubContext';
import { palette } from '../../theme/tokens';
import {
  HUB_ROUTES,
  HUB_ROUTE_GROUPS,
  endpointTail,
  hubRouteStatusLabel,
  isHubRouteOnline,
  type HubRouteStatus,
  type HubRouteSummary,
} from './hubRoutes';

/**
 * 「一人一桌一电脑」场景渲染层。
 *
 * 与旧版的区别（重构目标）：
 * - 旧版是 27s 在「全屏交易大屏 A」与「一人一桌一电脑 B」之间来回推拉的镜头时间线，
 *   中枢环上只有 9 个写死的 Agent 演示节点，和系统真实路由 / 接口没有联动。
 * - 新版 **只有 B 场景**：桌子、人物、一台显示器常驻；显示器本身就是「实时推理中枢」，
 *   内容由系统真实数据驱动（路由接口连通性 / Agent 链路 / 行情 / WS / 天气）。
 * - 总动画不再是「场景切换」，而是一条连续、低频、语义化的巡检动画：呼吸、屏幕扫描、
 *   节点逐一点亮（对应真实在线状态）、数据流从屏幕汇向操作员、数据变化时的闪入。
 *
 * 性能约定沿用旧版：全部绘制在一张 canvas 上由单个 rAF 驱动；渐变只建一次；
 * 主题切换整体换色板；jsdom 无 2D 上下文时由上层直接返回，不抛错。
 */

export const VW = 1280;
export const VH = 560;

/** 显示器几何（虚拟坐标）。人物在左侧、屏幕在右侧，广角同框展示「一人一桌一电脑」。 */
export const MONITOR = { x: 500, y: 76, w: 742, h: 388 };
const HEADER_H = 42;
const FOOTER_H = 30;
const BODY_TOP = HEADER_H;
const BODY_BOTTOM = MONITOR.h - FOOTER_H;
const BODY_H = BODY_BOTTOM - BODY_TOP;

const FONT = '"Inter", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif';
const MONO = '"JetBrains Mono", "SFMono-Regular", Consolas, "Liberation Mono", monospace';

// ─── 语义色板 ────────────────────────────────────────────────────────────────

const DARK_PALETTE = {
  up: palette('red-23'), down: palette('green-13'), accent: palette('cyan-13'), violet: palette('blue-37'),
  amber: palette('orange-18'), danger: palette('red-15'),
  text: 'rgba(226,238,255,0.92)', muted: 'rgba(148,170,200,0.72)',
  grid: 'rgba(90,140,200,0.13)', panelBorder: 'rgba(90,140,200,0.18)',
};

const LIGHT_PALETTE = {
  up: palette('red-02'), down: palette('green-03'), accent: palette('cyan-07'), violet: palette('blue-29'),
  amber: palette('orange-01'), danger: palette('red-01'),
  text: 'rgba(17,30,48,0.92)', muted: 'rgba(64,88,120,0.78)',
  grid: 'rgba(120,150,190,0.22)', panelBorder: 'rgba(120,150,190,0.3)',
};

/**
 * 实体面 / 发光色：两套主题各写一份显式值，不走 HSL 反相。
 * 反相会把暗面板变成接近纯白的浅灰，叠在白底上对比度几乎为零。
 */
const DARK_SURFACE = {
  bgA: palette('blue-05'), bgB: palette('blue-07'), bgC: palette('blue-02'),
  roomA: palette('blue-13'), roomB: palette('blue-11'), roomC: palette('black-01'),
  panel: 'rgba(8,14,26,0.55)', panelSolid: 'rgba(10,18,32,0.92)',
  cardHead: 'rgba(8,14,26,0.55)', chip: 'rgba(10,18,32,0.86)',
  coreA: 'rgba(28,44,78,0.95)', coreB: 'rgba(16,26,48,0.95)',
  screenBg: palette('blue-04'), screenHeadA: 'rgba(17,29,48,0.98)', screenHeadB: 'rgba(8,15,26,0.98)',
  bezel: palette('blue-12'), stand: palette('blue-08'),
  deskA: 'rgba(20,28,42,0.95)', deskB: 'rgba(4,7,12,1)',
  keyboard: 'rgba(12,18,28,0.95)', keyCap: 'rgba(120,170,220,0.25)',
  chair: palette('blue-06'), silhouette: 'rgba(34,52,80,0.98)',
  badgeA: 'rgba(18,32,52,0.96)', badgeB: 'rgba(6,12,22,0.96)',
  onColor: palette('blue-09'), wall: 'rgba(90,130,180,0.08)',
  topGlow0: 'rgba(56,225,255,0.16)', topGlow1: 'rgba(56,225,255,0.04)', topGlow2: 'rgba(56,225,255,0)',
  coreGlow0: 'rgba(139,124,255,0.42)', coreGlow1: 'rgba(56,225,255,0.12)', coreGlow2: 'rgba(56,225,255,0)',
  screenGlow0: 'rgba(96,190,255,0.30)', screenGlow1: 'rgba(56,160,230,0.10)', screenGlow2: 'rgba(56,160,230,0)',
  deskGlow0: 'rgba(80,180,240,0.18)', deskGlow1: 'rgba(80,180,240,0)',
  scan1: 'rgba(56,225,255,0.20)', sweep: 'rgba(56,225,255,0.42)',
  brandGlow: 'rgba(56,225,255,0.42)',
  rim0: 'rgba(120,200,255,0)', rim1: 'rgba(120,200,255,0.8)', rim2: 'rgba(120,200,255,0.12)',
  shoulder0: 'rgba(90,170,235,0.30)', shoulder1: 'rgba(90,170,235,0)',
  hair: 'rgba(150,210,255,0.4)', monitorEdge: 'rgba(140,210,255,0.35)',
  dustA: 'rgba(139,124,255,0.45)', dustB: 'rgba(120,200,255,0.38)',
  vignette: 'rgba(0,0,0,0.55)',

  // ── 实体层（桌 / 电脑 / 人）：显式双主题值，不走 HSL 反相 ──────────
  deskGrain: 'rgba(150,190,230,0.045)',
  deskEdge: 'rgba(140,200,255,0.20)',
  deskShade: 'rgba(0,0,0,0.45)',
  propShadow: 'rgba(0,0,0,0.40)',
  keySide: 'rgba(3,6,12,0.95)',
  keyTop: 'rgba(120,170,220,0.28)',
  keyHi: 'rgba(190,225,255,0.40)',
  mugA: 'rgba(214,228,246,0.94)',
  mugB: 'rgba(112,142,178,0.94)',
  mugRim: 'rgba(236,246,255,0.96)',
  mugShade: 'rgba(20,32,50,0.55)',
  steam: 'rgba(205,230,255,0.30)',
  paper: 'rgba(255,208,110,0.86)',
  paperInk: 'rgba(88,68,28,0.55)',
  bezelHi: 'rgba(150,205,255,0.26)',
  bezelInner: 'rgba(2,5,10,0.96)',
  standA: 'rgba(28,40,60,0.98)',
  standB: 'rgba(7,12,22,0.98)',
  standHi: 'rgba(150,205,255,0.30)',
  baseA: 'rgba(32,46,68,0.98)',
  baseB: 'rgba(6,11,20,0.98)',
  glassA: 'rgba(190,225,255,0.055)',
  glassB: 'rgba(190,225,255,0)',
  glassEdge: 'rgba(0,0,0,0.28)',
  led: palette('green-15'),
  chairHi: 'rgba(120,180,235,0.14)',
  chairMesh: 'rgba(120,180,235,0.06)',
  fabricA: 'rgba(44,64,94,0.98)',
  fabricB: 'rgba(20,32,54,0.98)',
  fabricHi: 'rgba(120,180,240,0.28)',
  hairA: 'rgba(58,80,112,0.98)',
  hairB: 'rgba(26,38,60,0.98)',
  hairHi: 'rgba(170,215,255,0.45)',
  phoneA: 'rgba(66,90,124,0.98)',
  phoneHi: 'rgba(170,215,255,0.45)',
};

type SurfaceKey = keyof typeof DARK_SURFACE;

const LIGHT_SURFACE: Record<SurfaceKey, string> = {
  bgA: palette('white-03'), bgB: palette('blue-52'), bgC: palette('blue-50'),
  roomA: palette('blue-52'), roomB: palette('blue-51'), roomC: palette('blue-48'),
  panel: 'rgba(255,255,255,0.9)', panelSolid: 'rgba(255,255,255,0.97)',
  cardHead: 'rgba(238,245,252,0.95)', chip: 'rgba(255,255,255,0.94)',
  coreA: 'rgba(255,255,255,0.98)', coreB: 'rgba(234,242,252,0.98)',
  screenBg: palette('white-06'), screenHeadA: 'rgba(238,245,252,0.99)', screenHeadB: 'rgba(226,238,250,0.99)',
  bezel: palette('blue-42'), stand: palette('blue-41'),
  deskA: 'rgba(222,231,242,0.98)', deskB: 'rgba(198,212,229,1)',
  keyboard: 'rgba(235,242,250,0.98)', keyCap: 'rgba(110,140,175,0.35)',
  chair: palette('blue-46'), silhouette: palette('blue-26'),
  badgeA: 'rgba(255,255,255,0.97)', badgeB: 'rgba(240,246,253,0.97)',
  onColor: palette('white-08'), wall: 'rgba(110,140,180,0.12)',
  topGlow0: 'rgba(56,170,210,0.10)', topGlow1: 'rgba(56,170,210,0.03)', topGlow2: 'rgba(56,170,210,0)',
  coreGlow0: 'rgba(120,110,220,0.20)', coreGlow1: 'rgba(56,170,210,0.08)', coreGlow2: 'rgba(56,170,210,0)',
  screenGlow0: 'rgba(96,170,230,0.16)', screenGlow1: 'rgba(56,160,230,0.06)', screenGlow2: 'rgba(56,160,230,0)',
  deskGlow0: 'rgba(80,160,220,0.12)', deskGlow1: 'rgba(80,160,220,0)',
  scan1: 'rgba(56,170,210,0.12)', sweep: 'rgba(56,170,210,0.35)',
  brandGlow: 'rgba(56,170,210,0.28)',
  rim0: 'rgba(70,140,200,0)', rim1: 'rgba(70,140,200,0.55)', rim2: 'rgba(70,140,200,0.1)',
  shoulder0: 'rgba(70,140,200,0.18)', shoulder1: 'rgba(70,140,200,0)',
  hair: 'rgba(70,140,200,0.35)', monitorEdge: 'rgba(70,140,200,0.35)',
  dustA: 'rgba(120,110,220,0.25)', dustB: 'rgba(70,140,200,0.22)',
  vignette: 'rgba(148,170,200,0.10)',

  deskGrain: 'rgba(90,120,160,0.07)',
  deskEdge: 'rgba(255,255,255,0.9)',
  deskShade: 'rgba(90,115,150,0.22)',
  propShadow: 'rgba(70,95,130,0.20)',
  keySide: 'rgba(150,172,198,0.98)',
  keyTop: 'rgba(255,255,255,0.95)',
  keyHi: 'rgba(255,255,255,1)',
  mugA: 'rgba(255,255,255,0.98)',
  mugB: 'rgba(196,214,234,0.98)',
  mugRim: 'rgba(255,255,255,1)',
  mugShade: 'rgba(120,145,175,0.35)',
  steam: 'rgba(255,255,255,0.65)',
  paper: 'rgba(255,224,150,0.95)',
  paperInk: 'rgba(120,92,40,0.6)',
  bezelHi: 'rgba(255,255,255,0.9)',
  bezelInner: 'rgba(150,168,190,0.95)',
  standA: 'rgba(226,236,248,0.98)',
  standB: 'rgba(176,196,220,0.98)',
  standHi: 'rgba(255,255,255,0.95)',
  baseA: 'rgba(230,240,250,0.98)',
  baseB: 'rgba(166,188,214,0.98)',
  glassA: 'rgba(255,255,255,0.16)',
  glassB: 'rgba(255,255,255,0)',
  glassEdge: 'rgba(120,145,175,0.18)',
  led: palette('green-04'),
  chairHi: 'rgba(255,255,255,0.8)',
  chairMesh: 'rgba(110,140,175,0.12)',
  fabricA: 'rgba(74,92,118,0.98)',
  fabricB: 'rgba(40,56,78,0.98)',
  fabricHi: 'rgba(255,255,255,0.28)',
  hairA: 'rgba(48,62,84,0.98)',
  hairB: 'rgba(24,34,52,0.98)',
  hairHi: 'rgba(255,255,255,0.55)',
  phoneA: 'rgba(58,74,98,0.98)',
  phoneHi: 'rgba(255,255,255,0.55)',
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
let GRID_LINE = DARK_PALETTE.grid;
let PANEL_BORDER = DARK_PALETTE.panelBorder;

function sf(key: SurfaceKey): string {
  return SURFACE[key];
}

function glowBlend(): GlobalCompositeOperation {
  return lightMode ? 'source-over' : 'lighter';
}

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
        r: parseInt(hex.slice(0, 2), 16), g: parseInt(hex.slice(2, 4), 16),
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

function tint(color: string, alpha: number): string {
  const parsed = parseColor(color);
  if (!parsed) return color;
  return `rgba(${parsed.r},${parsed.g},${parsed.b},${alpha})`;
}

/** 硬编码的浅色 rgba 在亮色主题下做一次 HSL 反相；彩色保留色相。 */
function wh(color: string): string {
  if (!lightMode) return color;
  const cached = colorCache.get(color);
  if (cached) return cached;
  const parsed = parseColor(color);
  if (!parsed) return color;
  const rn = parsed.r / 255, gn = parsed.g / 255, bn = parsed.b / 255;
  const max = Math.max(rn, gn, bn), min = Math.min(rn, gn, bn);
  const l = (max + min) / 2;
  let h = 0, s = 0;
  if (max !== min) {
    const d = max - min;
    s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
    if (max === rn) h = ((gn - bn) / d + (gn < bn ? 6 : 0)) / 6;
    else if (max === gn) h = ((bn - rn) / d + 2) / 6;
    else h = ((rn - gn) / d + 4) / 6;
  }
  const nextL = s < 0.15
    ? (l > 0.5 ? 1 - l : Math.min(0.2, l + 0.08))
    : Math.min(0.9, Math.max(0.3, 1 - l));
  let alpha = parsed.a;
  if (s < 0.15 && l <= 0.5) alpha *= 0.35;
  const q = nextL < 0.5 ? nextL * (1 + s) : nextL + s - nextL * s;
  const p = 2 * nextL - q;
  const channel = (t: number) => {
    let tt = t;
    if (tt < 0) tt += 1;
    if (tt > 1) tt -= 1;
    if (tt < 1 / 6) return p + (q - p) * 6 * tt;
    if (tt < 1 / 2) return q;
    if (tt < 2 / 3) return p + (q - p) * (2 / 3 - tt) * 6;
    return p;
  };
  const [r, g, b] = [channel(h + 1 / 3) * 255, channel(h) * 255, channel(h - 1 / 3) * 255]
    .map((v) => Math.round(v));
  const result = `rgba(${r},${g},${b},${alpha >= 1 ? 1 : Math.round(alpha * 100) / 100})`;
  colorCache.set(color, result);
  return result;
}

export function applySceneTheme(light: boolean): void {
  lightMode = light;
  colorCache.clear();
  const palette = light ? LIGHT_PALETTE : DARK_PALETTE;
  SURFACE = light ? LIGHT_SURFACE : DARK_SURFACE;
  UP = palette.up; DOWN = palette.down; ACCENT = palette.accent;
  VIOLET = palette.violet; AMBER = palette.amber; DANGER = palette.danger;
  TEXT = palette.text; MUTED = palette.muted; GRID_LINE = palette.grid;
  PANEL_BORDER = palette.panelBorder;
}

// ─── 类型 ────────────────────────────────────────────────────────────────────

export interface SceneCandle { o: number; h: number; l: number; c: number; v: number }

export interface SceneData {
  code: string;
  name: string;
  subtitle: string;
  /** Whether candles come from a real market-data response, not whether they are intraday. */
  realData: boolean;
  asOfDate?: string;
  sourceLabel: string;
  candles: SceneCandle[];
  forecast: SceneCandle | null;
}

export interface SceneAmbient {
  operator: string;
  tier: string;
  binding: string;
  link: HubStatus;
  weather: { label: string; temperature: number | null; posture: string } | null;
  weatherDisabled: boolean;
}

export type SkillState = 'idle' | 'fetch' | 'reason' | 'done' | 'error';

export interface AgentNodeView {
  key: string;
  label: string;
  sub: string;
  state: SkillState;
  score: number | null;
  statusText: string;
}

export interface SceneAgentView {
  nodes: AgentNodeView[];
  consensus: { score: number | null; bias: string } | null;
  logs: Array<[string, string, string]>;
  counts: { ok: number; skipped: number; insufficient: number; error: number };
  latencyMs: number;
  live: boolean;
}

export interface SceneRouteView {
  statuses: Readonly<Record<string, HubRouteStatus>>;
  latencyMs: Readonly<Record<string, number | null>>;
  summary: HubRouteSummary;
  checkedAt: number | null;
  loading: boolean;
  staticMode: boolean;
}

export type HubView = 'routes' | 'agents';

export interface SceneInput {
  /** 连续时钟（秒），不循环、不切场景，只驱动低频巡检动画。 */
  t: number;
  data: SceneData;
  ambient: SceneAmbient;
  agents: SceneAgentView | null;
  routes: SceneRouteView;
  view: HubView;
  /** 当前被巡检高亮的路由下标（由上层按 t 计算）。 */
  focus: number;
  /** 数据变化闪入强度 1→0。 */
  flash: number;
}

/** 环上 9 个 Agent 单元（保留旧版功能：点击节点打开单元详情页）。 */
export interface SkillDef { key: string; label: string; sub: string }

export const SKILLS: SkillDef[] = [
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

export const BIAS_CHAR: Record<string, string> = { bullish: '多', bearish: '空', neutral: '中' };

// ─── 几何 / 命中测试 ─────────────────────────────────────────────────────────

/** 矩阵左区：3 列 × 6 行，18 个路由节点。坐标均为画布虚拟坐标。 */
const GRID = { x: MONITOR.x + 14, y: MONITOR.y + BODY_TOP + 24, w: 456, h: BODY_H - 44 };
const GRID_COLS = 3;
const GRID_GAP = 6;

export interface ChipRect { index: number; key: string; x: number; y: number; w: number; h: number }

export const ROUTE_CHIPS: ChipRect[] = HUB_ROUTES.map((route, index) => {
  const rows = Math.ceil(HUB_ROUTES.length / GRID_COLS);
  const chipW = (GRID.w - GRID_GAP * (GRID_COLS - 1)) / GRID_COLS;
  const chipH = (GRID.h - GRID_GAP * (rows - 1)) / rows;
  const col = index % GRID_COLS;
  const row = Math.floor(index / GRID_COLS);
  return {
    index,
    key: route.key,
    x: GRID.x + col * (chipW + GRID_GAP),
    y: GRID.y + row * (chipH + GRID_GAP),
    w: chipW,
    h: chipH,
  };
});

/** 右区核心与 Agent 环（agents 视图）的圆心。 */
const CORE_X = MONITOR.x + 596;
const CORE_Y = MONITOR.y + BODY_TOP + 104;
const CORE_R = 50;

const AGENT_RING = { x: GRID.x + GRID.w / 2, y: GRID.y + GRID.h / 2, r: 108 };

export const AGENT_NODE_GEOMETRY = SKILLS.map((_, index) => {
  const angle = -Math.PI / 2 + (index * Math.PI * 2) / SKILLS.length;
  return {
    x: AGENT_RING.x + Math.cos(angle) * AGENT_RING.r,
    y: AGENT_RING.y + Math.sin(angle) * AGENT_RING.r * 0.82,
    angle,
  };
});

/** 视图 tab 命中区；导出供集成测试按真实几何点击，避免手写魔法坐标。 */
export const HUB_TAB_RECTS: ReadonlyArray<{ view: HubView; x: number; y: number; w: number; h: number }> = [
  { view: 'routes', x: MONITOR.x + 392, y: MONITOR.y + 9, w: 76, h: 24 },
  { view: 'agents', x: MONITOR.x + 474, y: MONITOR.y + 9, w: 76, h: 24 },
];

/** 把鼠标坐标换算回 1280×560 虚拟坐标。 */
export function clientToVirtual(
  clientX: number,
  clientY: number,
  canvas: HTMLCanvasElement,
): { vx: number; vy: number } | null {
  const rect = canvas.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return null;
  return {
    vx: ((clientX - rect.left) / rect.width) * VW,
    vy: ((clientY - rect.top) / rect.height) * VH,
  };
}

export function hitTestTab(vx: number, vy: number): HubView | null {
  for (const tab of HUB_TAB_RECTS) {
    if (vx >= tab.x && vx <= tab.x + tab.w && vy >= tab.y && vy <= tab.y + tab.h) return tab.view;
  }
  return null;
}

export function hitTestRoute(vx: number, vy: number): number | null {
  for (const chip of ROUTE_CHIPS) {
    if (vx >= chip.x && vx <= chip.x + chip.w && vy >= chip.y && vy <= chip.y + chip.h) {
      return chip.index;
    }
  }
  return null;
}

export function hitTestAgent(vx: number, vy: number): number | null {
  let best: number | null = null;
  let bestDistance = 34;
  AGENT_NODE_GEOMETRY.forEach((geom, index) => {
    const distance = Math.hypot(vx - geom.x, vy - geom.y);
    if (distance <= bestDistance) {
      best = index;
      bestDistance = distance;
    }
  });
  return best;
}

// ─── 小工具 ─────────────────────────────────────────────────────────────────

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function lerp(from: number, to: number, t: number): number {
  return from + (to - from) * t;
}

export function roundRect(
  ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number,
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

function makeRng(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

/** 演示行情序列：真实接口不可用时保留确定性走势，并在页脚如实标注。 */
export function buildDemoCandles(count = 96): SceneCandle[] {
  const rand = makeRng(20261026);
  let price = 3182.4;
  const candles: SceneCandle[] = [];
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

function priceRange(list: SceneCandle[]): { min: number; max: number } {
  let min = Number.POSITIVE_INFINITY;
  let max = Number.NEGATIVE_INFINITY;
  for (const candle of list) {
    if (candle.l < min) min = candle.l;
    if (candle.h > max) max = candle.h;
  }
  if (!Number.isFinite(min) || !Number.isFinite(max)) return { min: 0, max: 1 };
  const pad = Math.max(1.2, (max - min) * 0.08);
  return { min: min - pad, max: max + pad };
}

function lastChangePct(candles: SceneCandle[]): number {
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

function statusColor(status: HubRouteStatus): string {
  if (status === 'ok') return DOWN;
  if (status === 'degraded' || status === 'offline') return DANGER;
  if (status === 'auth') return AMBER;
  if (status === 'registered') return VIOLET;
  return MUTED;
}

// ─── 实体层小工具 ───────────────────────────────────────────────────────────

/** 椭圆形接触软阴影：让物件「落在」桌面上，而不是浮着。 */
function contactShadow(
  ctx: CanvasRenderingContext2D, cx: number, cy: number, rx: number, ry: number, alpha = 1,
): void {
  const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, rx);
  g.addColorStop(0, tint(sf('propShadow'), 0.85 * alpha));
  g.addColorStop(1, tint(sf('propShadow'), 0));
  ctx.save();
  ctx.translate(cx, cy);
  ctx.scale(1, ry / rx);
  ctx.translate(-cx, -cy);
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.arc(cx, cy, rx, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
}

/** 线性渐变快捷构造，减少实体绘制里的模板代码。 */
function linear(
  ctx: CanvasRenderingContext2D,
  x0: number, y0: number, x1: number, y1: number,
  stops: Array<[number, string]>,
): CanvasGradient {
  const g = ctx.createLinearGradient(x0, y0, x1, y1);
  for (const [at, color] of stops) g.addColorStop(at, color);
  return g;
}

/** 低频呼吸/摆动；t=0 也有稳定可见值，reduced-motion 静态帧不丢细节。 */
function breathe(t: number, speed: number, phase = 0): number {
  return Math.sin(t * speed + phase);
}

// ─── 渐变（只建一次） ───────────────────────────────────────────────────────

export function buildGradients(ctx: CanvasRenderingContext2D) {
  const bg = ctx.createLinearGradient(0, 0, VW * 0.35, VH);
  bg.addColorStop(0, sf('bgA'));
  bg.addColorStop(0.55, sf('bgB'));
  bg.addColorStop(1, sf('bgC'));

  const room = ctx.createLinearGradient(0, 0, 0, VH);
  room.addColorStop(0, sf('roomA'));
  room.addColorStop(0.62, sf('roomB'));
  room.addColorStop(1, sf('roomC'));

  const topGlow = ctx.createRadialGradient(VW * 0.5, -60, 0, VW * 0.5, -60, 620);
  topGlow.addColorStop(0, sf('topGlow0'));
  topGlow.addColorStop(0.55, sf('topGlow1'));
  topGlow.addColorStop(1, sf('topGlow2'));

  const screenGlow = ctx.createRadialGradient(
    MONITOR.x + MONITOR.w / 2, MONITOR.y + MONITOR.h / 2, 10,
    MONITOR.x + MONITOR.w / 2, MONITOR.y + MONITOR.h / 2, 620,
  );
  screenGlow.addColorStop(0, sf('screenGlow0'));
  screenGlow.addColorStop(0.45, sf('screenGlow1'));
  screenGlow.addColorStop(1, sf('screenGlow2'));

  const coreGlow = ctx.createRadialGradient(CORE_X, CORE_Y, 4, CORE_X, CORE_Y, CORE_R * 3.2);
  coreGlow.addColorStop(0, sf('coreGlow0'));
  coreGlow.addColorStop(0.45, sf('coreGlow1'));
  coreGlow.addColorStop(1, sf('coreGlow2'));

  const coreFill = ctx.createLinearGradient(-CORE_R, -CORE_R, CORE_R, CORE_R);
  coreFill.addColorStop(0, sf('coreA'));
  coreFill.addColorStop(1, sf('coreB'));

  const scan = ctx.createLinearGradient(0, 0, 52, 0);
  scan.addColorStop(0, tint(ACCENT, 0));
  scan.addColorStop(0.5, wh('rgba(56,225,255,0.20)'));
  scan.addColorStop(1, tint(ACCENT, 0));

  const headerSweep = ctx.createLinearGradient(0, 0, 150, 0);
  headerSweep.addColorStop(0, tint(ACCENT, 0));
  headerSweep.addColorStop(0.5, wh('rgba(56,225,255,0.42)'));
  headerSweep.addColorStop(1, tint(ACCENT, 0));

  const brandGlow = ctx.createRadialGradient(0, 0, 0, 0, 0, 30);
  brandGlow.addColorStop(0, wh('rgba(56,225,255,0.42)'));
  brandGlow.addColorStop(1, tint(ACCENT, 0));

  const plotFill = ctx.createLinearGradient(0, 0, 0, 70);
  plotFill.addColorStop(0, tint(ACCENT, 0.18));
  plotFill.addColorStop(1, tint(ACCENT, 0));

  return { bg, room, topGlow, screenGlow, coreGlow, coreFill, scan, headerSweep, brandGlow, plotFill };
}

export type Gradients = ReturnType<typeof buildGradients>;

// ─── 场景绘制 ───────────────────────────────────────────────────────────────

function drawRoom(ctx: CanvasRenderingContext2D, grads: Gradients, t: number): void {
  ctx.fillStyle = grads.room;
  ctx.fillRect(0, 0, VW, VH);

  // 墙面结构：竖向分缝 + 横向腰线，极淡，只提供空间尺度
  ctx.strokeStyle = sf('wall');
  ctx.lineWidth = 1;
  for (let x = 96; x < VW; x += 152) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, 470);
    ctx.stroke();
  }
  ctx.strokeStyle = wh('rgba(120,160,210,0.05)');
  for (let y = 118; y < 470; y += 118) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(VW, y);
    ctx.stroke();
  }

  // 屏幕溢出的冷光：贴墙的定向椭圆晕 + 原有全屏柔光
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  const wallBloom = ctx.createRadialGradient(
    MONITOR.x + MONITOR.w * 0.52, MONITOR.y + MONITOR.h * 0.42, 30,
    MONITOR.x + MONITOR.w * 0.52, MONITOR.y + MONITOR.h * 0.42, 660,
  );
  wallBloom.addColorStop(0, tint(sf('screenGlow0'), 0.55));
  wallBloom.addColorStop(1, tint(sf('screenGlow2'), 0));
  ctx.fillStyle = wallBloom;
  ctx.fillRect(0, 0, VW, 470);
  ctx.fillStyle = grads.screenGlow;
  ctx.fillRect(0, 0, VW, VH);
  ctx.restore();
  ctx.fillStyle = grads.topGlow;
  ctx.fillRect(0, 0, VW, VH);

  // 空气尘埃：三层景深，缓慢上浮 + 横向摆动；静态帧同样铺满
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  const rng = makeRng(9182);
  for (let i = 0; i < 48; i += 1) {
    const seedX = rng() * VW;
    const seedY = rng() * 430;
    const depth = rng();
    const phase = i * 1.37;
    const px = seedX + Math.sin(t * (0.16 + depth * 0.12) + phase) * (10 + depth * 16);
    const py = (((seedY - t * (3 + depth * 6)) % 430) + 430) % 430 + 8;
    const radius = 0.5 + depth * 1.5;
    ctx.fillStyle = i % 5 === 0 ? sf('dustA') : sf('dustB');
    ctx.globalAlpha = 0.18 + depth * 0.55;
    ctx.beginPath();
    ctx.arc(px, py, radius, 0, Math.PI * 2);
    ctx.fill();
    if (i % 9 === 0) {
      ctx.globalAlpha *= 0.35;
      ctx.beginPath();
      ctx.arc(px, py, radius * 3.2, 0, Math.PI * 2);
      ctx.fill();
    }
  }
  ctx.restore();
}

function drawMonitorFrame(ctx: CanvasRenderingContext2D, t: number): void {
  const { x, y, w, h } = MONITOR;
  const bezel = 9;
  const cx = x + w / 2;
  const bottom = y + h + bezel;

  // 1) 显示器在桌面上的接触阴影
  contactShadow(ctx, cx, bottom + 66, 250, 20, 0.85);

  // 2) 支架：立柱 + 颈部关节 + 透视底盘（画在桌面之上，不再被桌布吞掉）
  const standTop = bottom - 2;
  const standBottom = bottom + 58;
  const standW = 30;
  ctx.fillStyle = linear(ctx, cx - standW / 2, 0, cx + standW / 2, 0, [
    [0, sf('standB')], [0.28, sf('standA')], [0.52, sf('standHi')],
    [0.7, sf('standA')], [1, sf('standB')],
  ]);
  ctx.fillRect(cx - standW / 2, standTop, standW, standBottom - standTop);
  ctx.strokeStyle = wh('rgba(255,255,255,0.10)');
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(cx - 4, standTop + 3);
  ctx.lineTo(cx - 4, standBottom - 3);
  ctx.stroke();
  ctx.fillStyle = sf('bezelInner');
  roundRect(ctx, cx - 26, standTop - 8, 52, 14, 5);
  ctx.fill();
  ctx.fillStyle = sf('standHi');
  ctx.fillRect(cx - 26, standTop - 8, 52, 1.5);
  const baseY = standBottom + 6;
  ctx.fillStyle = sf('baseB');
  ctx.beginPath();
  ctx.ellipse(cx, baseY + 5, 82, 12, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = linear(ctx, cx - 82, baseY - 8, cx + 82, baseY + 8, [
    [0, sf('baseB')], [0.42, sf('baseA')], [1, sf('baseB')],
  ]);
  ctx.beginPath();
  ctx.ellipse(cx, baseY, 82, 12, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = wh('rgba(180,220,255,0.28)');
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.ellipse(cx, baseY - 1, 78, 10, 0, Math.PI * 1.06, Math.PI * 1.94);
  ctx.stroke();

  // 3) 外框：投影 → 金属框 → 顶部高光 → 内凹黑边
  ctx.fillStyle = sf('deskShade');
  roundRect(ctx, x - bezel + 3, y - bezel + 5, w + bezel * 2, h + bezel * 2, 11);
  ctx.fill();
  ctx.fillStyle = linear(ctx, x, y - bezel, x + w, y + h + bezel, [
    [0, sf('bezel')], [0.5, sf('standA')], [1, sf('bezel')],
  ]);
  roundRect(ctx, x - bezel, y - bezel, w + bezel * 2, h + bezel * 2, 10);
  ctx.fill();
  ctx.strokeStyle = sf('bezelHi');
  ctx.lineWidth = 1.2;
  roundRect(ctx, x - bezel, y - bezel, w + bezel * 2, h + bezel * 2, 10);
  ctx.stroke();
  ctx.strokeStyle = wh('rgba(255,255,255,0.22)');
  ctx.beginPath();
  ctx.moveTo(x - 2, y - bezel + 1);
  ctx.lineTo(x + w + 2, y - bezel + 1);
  ctx.stroke();
  ctx.strokeStyle = sf('bezelInner');
  ctx.lineWidth = 3;
  roundRect(ctx, x - 1.5, y - 1.5, w + 3, h + 3, 6);
  ctx.stroke();

  // 4) 下边框品牌条 + 呼吸电源灯（文字状态隔离，避免污染屏幕内容绘制）
  ctx.save();
  ctx.font = `600 7px ${MONO}`;
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'left';
  ctx.fillStyle = wh('rgba(150,185,220,0.55)');
  ctx.fillText('JIAYI · REASONING HUB', x + 8, bottom - 4.5);
  ctx.textAlign = 'right';
  ctx.fillText('DSA / 01', x + w - 26, bottom - 4.5);
  const ledPulse = 0.55 + 0.45 * breathe(t, 1.1);
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.fillStyle = tint(sf('led'), 0.22 * ledPulse);
  ctx.beginPath();
  ctx.arc(x + w - 12, bottom - 4.5, 6, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
  ctx.fillStyle = sf('led');
  ctx.beginPath();
  ctx.arc(x + w - 12, bottom - 4.5, 1.7, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
}

/** 显示器屏幕内容（裁剪在圆角内）。 */
function drawHubScreen(
  ctx: CanvasRenderingContext2D, grads: Gradients, input: SceneInput,
): void {
  const { x, y, w, h } = MONITOR;
  ctx.save();
  roundRect(ctx, x, y, w, h, 6);
  ctx.clip();
  ctx.fillStyle = sf('screenBg');
  ctx.fillRect(x, y, w, h);

  drawScreenHeader(ctx, grads, input);
  if (input.view === 'routes') drawRouteMatrix(ctx, input);
  else drawAgentRing(ctx, input);
  drawCoreColumn(ctx, grads, input);
  drawScreenFooter(ctx, grads, input);

  // 屏幕扫描光带：低频横移，表达「系统在持续巡检」
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.globalAlpha = 0.5;
  ctx.translate(x + ((input.t * 34) % (w + 120)) - 60, y + HEADER_H);
  ctx.fillStyle = grads.scan;
  ctx.fillRect(0, 0, 52, h - HEADER_H - FOOTER_H);
  ctx.restore();

  // 数据变化闪入：一条竖向光束，让「刚更新」被看见
  if (input.flash > 0) {
    ctx.save();
    ctx.globalAlpha = input.flash * 0.4;
    ctx.fillStyle = ACCENT;
    ctx.fillRect(x + w - 4, y + HEADER_H, 2, h - HEADER_H - FOOTER_H);
    ctx.restore();
  }

  // 玻璃面板：斜向反光 + 顶部反射 + 四边内阴影，让「屏幕是一块玻璃」被看见。
  ctx.save();
  ctx.fillStyle = linear(ctx, x, y, x + w * 0.62, y + h, [
    [0, sf('glassA')], [0.45, tint(ACCENT, 0.018)],
    [0.75, sf('glassB')], [1, sf('glassB')],
  ]);
  ctx.beginPath();
  ctx.moveTo(x, y);
  ctx.lineTo(x + w * 0.55, y);
  ctx.lineTo(x + w * 0.16, y + h);
  ctx.lineTo(x, y + h);
  ctx.closePath();
  ctx.fill();
  ctx.fillStyle = linear(ctx, 0, y, 0, y + 22, [
    [0, wh('rgba(255,255,255,0.10)')], [1, wh('rgba(255,255,255,0)')],
  ]);
  ctx.fillRect(x, y, w, 22);
  ctx.strokeStyle = sf('glassEdge');
  ctx.lineWidth = 6;
  roundRect(ctx, x + 3, y + 3, w - 6, h - 6, 4);
  ctx.stroke();
  ctx.restore();

  ctx.restore();
  ctx.strokeStyle = sf('monitorEdge');
  ctx.lineWidth = 1;
  roundRect(ctx, x - 1, y - 1, w + 2, h + 2, 6);
  ctx.stroke();
}

function drawScreenHeader(ctx: CanvasRenderingContext2D, grads: Gradients, input: SceneInput): void {
  const { x, y, w } = MONITOR;
  const headerGrad = ctx.createLinearGradient(x, y, x, y + HEADER_H);
  headerGrad.addColorStop(0, sf('screenHeadA'));
  headerGrad.addColorStop(1, sf('screenHeadB'));
  ctx.fillStyle = headerGrad;
  ctx.fillRect(x, y, w, HEADER_H);
  ctx.strokeStyle = wh('rgba(90,140,200,0.2)');
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(x, y + HEADER_H);
  ctx.lineTo(x + w, y + HEADER_H);
  ctx.stroke();

  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.globalAlpha = 0.5;
  ctx.translate(x + ((input.t * 40) % (w + 300)) - 150, y + HEADER_H - 1);
  ctx.fillStyle = grads.headerSweep;
  ctx.fillRect(0, 0, 150, 2);
  ctx.restore();

  // 品牌菱形
  ctx.save();
  ctx.translate(x + 22, y + HEADER_H / 2);
  ctx.rotate((input.t * 0.3) % (Math.PI * 2));
  ctx.strokeStyle = ACCENT;
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  ctx.moveTo(0, -6); ctx.lineTo(6, 0); ctx.lineTo(0, 6); ctx.lineTo(-6, 0);
  ctx.closePath();
  ctx.stroke();
  ctx.restore();

  ctx.textBaseline = 'middle';
  ctx.font = `600 13px ${FONT}`;
  ctx.fillStyle = TEXT;
  ctx.fillText('AGENT SKILLS · 实时推理中枢', x + 38, y + 15);
  ctx.font = `500 8px ${MONO}`;
  ctx.fillStyle = MUTED;
  ctx.fillText('SYSTEM ROUTE HUB', x + 38, y + 30);

  // 视图切换 tab
  for (const tab of HUB_TAB_RECTS) {
    const active = input.view === tab.view;
    roundRect(ctx, tab.x, tab.y, tab.w, tab.h, 6);
    ctx.fillStyle = active ? tint(ACCENT, 0.16) : sf('chip');
    ctx.fill();
    ctx.strokeStyle = active ? tint(ACCENT, 0.55) : PANEL_BORDER;
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.font = `600 10px ${FONT}`;
    ctx.fillStyle = active ? ACCENT : MUTED;
    ctx.textAlign = 'center';
    ctx.fillText(tab.view === 'routes' ? '路由中枢' : 'Agent 链路', tab.x + tab.w / 2, tab.y + tab.h / 2);
    ctx.textAlign = 'left';
  }

  // LIVE 指示灯：颜色跟随推理中枢长连接状态
  const pulse = 0.55 + 0.45 * Math.sin(input.t * 3.2);
  const online = input.ambient.link === 'online';
  const linkColor = online ? '34,224,161'
    : input.ambient.link === 'offline' ? '248,113,113' : '251,191,36';
  ctx.beginPath();
  ctx.fillStyle = `rgba(${linkColor},${0.45 + pulse * 0.5})`;
  ctx.arc(x + w - 154, y + 16, 3.2 + pulse, 0, Math.PI * 2);
  ctx.fill();
  ctx.font = `600 10px ${FONT}`;
  ctx.fillStyle = `rgba(${linkColor},0.95)`;
  const hubLabel = online ? '在线' : input.ambient.link === 'handshaking' ? '握手中'
    : input.ambient.link === 'connecting' ? '连接中' : '离线';
  ctx.fillText(`中枢 ${hubLabel}`, x + w - 145, y + 16);

  ctx.font = `500 11px ${MONO}`;
  ctx.fillStyle = wh('rgba(150,178,210,0.85)');
  ctx.textAlign = 'right';
  ctx.fillText(formatClock(), x + w - 14, y + 16);
  ctx.font = `500 8px ${MONO}`;
  ctx.fillStyle = MUTED;
  const weather = input.ambient.weather;
  const weatherText = weather
    ? [
        `${weather.label}${weather.temperature != null ? ` ${weather.temperature}°C` : ''}`,
        weather.posture,
      ].filter(Boolean).join(' · ')
    : input.ambient.weatherDisabled ? '天气 · 已停用' : '天气 · 待接入';
  ctx.fillText(weatherText, x + w - 14, y + 31);
  ctx.textAlign = 'left';
}

/** 路由接口矩阵：每个节点 = 一个前端路由 + 它的主接口，颜色由真实探测结果决定。 */
function drawRouteMatrix(ctx: CanvasRenderingContext2D, input: SceneInput): void {
  const { y } = MONITOR;
  ctx.textBaseline = 'middle';
  ctx.font = `600 10px ${FONT}`;
  ctx.fillStyle = TEXT;
  ctx.fillText('路由接口 · ROUTE INTERFACES', GRID.x, y + BODY_TOP + 12);
  ctx.font = `500 8px ${MONO}`;
  ctx.fillStyle = MUTED;
  ctx.textAlign = 'right';
  const summary = input.routes.summary;
  ctx.fillText(
    input.routes.staticMode ? '静态部署 · 接口已登记'
      : input.routes.loading ? '探测中…'
        : summary.hasResult ? `在线 ${summary.online}/${summary.probed} · 异常 ${summary.degraded + summary.offline}`
          : '等待首次探测',
    GRID.x + GRID.w, y + BODY_TOP + 12,
  );
  ctx.textAlign = 'left';

  // 业务域分隔线（每域起始处一根短线），让 18 个节点不糊成一片
  const groupStarts = new Map<number, string>();
  HUB_ROUTE_GROUPS.forEach((group) => {
    const index = HUB_ROUTES.findIndex((route) => route.group === group.key);
    if (index >= 0) groupStarts.set(index, group.short);
  });

  ROUTE_CHIPS.forEach((chip, index) => {
    const route = HUB_ROUTES[index];
    const status = input.routes.statuses[chip.key]
      ?? (route.probe ? 'unknown' : 'registered');
    const color = statusColor(status);
    const isFocus = input.focus === index;
    const latency = input.routes.latencyMs[chip.key];
    const online = isHubRouteOnline(status);

    // 巡检高亮：高亮框按 focus 缓慢移动，只有真实在线的节点才点亮
    if (isFocus) {
      ctx.save();
      ctx.globalCompositeOperation = glowBlend();
      ctx.globalAlpha = 0.16 + 0.1 * Math.sin(input.t * 4);
      ctx.fillStyle = online ? DOWN : ACCENT;
      roundRect(ctx, chip.x - 2, chip.y - 2, chip.w + 4, chip.h + 4, 7);
      ctx.fill();
      ctx.restore();
    }

    roundRect(ctx, chip.x, chip.y, chip.w, chip.h, 6);
    ctx.fillStyle = sf('chip');
    ctx.fill();
    ctx.strokeStyle = isFocus ? tint(ACCENT, 0.7) : status === 'ok' ? tint(DOWN, 0.28) : PANEL_BORDER;
    ctx.lineWidth = isFocus ? 1.4 : 1;
    ctx.stroke();

    // 状态点：真实在线才常亮；异常/离线低频呼吸；未探测保持静态
    const blink = status === 'degraded' || status === 'offline'
      ? 0.45 + 0.55 * Math.sin(input.t * 3 + index)
      : 1;
    ctx.save();
    ctx.globalCompositeOperation = glowBlend();
    ctx.globalAlpha = blink * 0.5;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(chip.x + 12, chip.y + chip.h / 2, 7, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(chip.x + 12, chip.y + chip.h / 2, 2.6, 0, Math.PI * 2);
    ctx.fill();

    ctx.font = `600 10px ${FONT}`;
    ctx.fillStyle = TEXT;
    ctx.fillText(route.label, chip.x + 24, chip.y + 12);
    ctx.font = `500 7.5px ${MONO}`;
    ctx.fillStyle = MUTED;
    ctx.fillText(endpointTail(route.endpoint), chip.x + 24, chip.y + 25);

    ctx.textAlign = 'right';
    ctx.font = `500 8px ${FONT}`;
    ctx.fillStyle = color;
    const statusText = latency != null && status !== 'unknown'
      ? `${hubRouteStatusLabel(status)} ${latency}ms`
      : hubRouteStatusLabel(status);
    ctx.fillText(statusText, chip.x + chip.w - 8, chip.y + 12);
    ctx.font = `500 7px ${MONO}`;
    ctx.fillStyle = MUTED;
    ctx.fillText(route.path, chip.x + chip.w - 8, chip.y + 25);
    ctx.textAlign = 'left';

    if (groupStarts.has(index)) {
      ctx.fillStyle = tint(VIOLET, 0.75);
      ctx.fillRect(chip.x, chip.y - 2, 14, 2);
    }
  });

  ctx.font = `500 8px ${FONT}`;
  ctx.fillStyle = MUTED;
  ctx.fillText('点击节点 → 打开对应路由 · 点「Agent 链路」查看 9 个推理单元', GRID.x, y + BODY_BOTTOM - 7);
}

/** Agent 链路视图：保留旧版 9 单元环 + 共识核心，点击节点打开单元详情页。 */
function drawAgentRing(ctx: CanvasRenderingContext2D, input: SceneInput): void {
  const { y } = MONITOR;
  ctx.textBaseline = 'middle';
  ctx.font = `600 10px ${FONT}`;
  ctx.fillStyle = TEXT;
  ctx.fillText('Agent 链路 · MULTI-FACTOR CONSENSUS', GRID.x, y + BODY_TOP + 12);
  ctx.textAlign = 'right';
  ctx.font = `500 8px ${MONO}`;
  ctx.fillStyle = MUTED;
  const counts = input.agents?.counts;
  ctx.fillText(
    counts ? `正常 ${counts.ok} · 停用 ${counts.skipped + counts.insufficient} · 异常 ${counts.error}` : '演示序列 · 待链路结果',
    GRID.x + GRID.w, y + BODY_TOP + 12,
  );
  ctx.textAlign = 'left';

  // 连线
  AGENT_NODE_GEOMETRY.forEach((geom, index) => {
    ctx.strokeStyle = wh('rgba(80,130,190,0.18)');
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(geom.x, geom.y);
    ctx.lineTo(AGENT_RING.x, AGENT_RING.y);
    ctx.stroke();
    const state = input.agents?.nodes[index]?.state ?? 'idle';
    if (state === 'done') {
      ctx.save();
      ctx.globalCompositeOperation = glowBlend();
      ctx.globalAlpha = 0.35;
      ctx.strokeStyle = tint(DOWN, 0.6);
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(geom.x, geom.y);
      ctx.lineTo(AGENT_RING.x, AGENT_RING.y);
      ctx.stroke();
      ctx.restore();
    }
  });

  // 中心共识
  const breathe = 1 + 0.03 * Math.sin(input.t * 2.1);
  ctx.save();
  ctx.translate(AGENT_RING.x, AGENT_RING.y);
  ctx.scale(breathe, breathe);
  ctx.fillStyle = sf('panelSolid');
  ctx.beginPath();
  ctx.arc(0, 0, 42, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = tint(VIOLET, 0.5);
  ctx.lineWidth = 1.4;
  ctx.stroke();
  ctx.textAlign = 'center';
  if (input.agents?.consensus) {
    ctx.font = `700 20px ${MONO}`;
    ctx.fillStyle = TEXT;
    ctx.fillText(input.agents.consensus.score != null ? input.agents.consensus.score.toFixed(0) : '—', 0, -8);
    ctx.font = `600 8px ${FONT}`;
    ctx.fillStyle = VIOLET;
    ctx.fillText(`共识 · ${BIAS_CHAR[input.agents.consensus.bias] ?? '中'}`, 0, 11);
  } else {
    ctx.font = `600 12px ${FONT}`;
    ctx.fillStyle = TEXT;
    ctx.fillText('共识', 0, -4);
    ctx.font = `500 7px ${MONO}`;
    ctx.fillStyle = MUTED;
    ctx.fillText('CONSENSUS', 0, 10);
  }
  ctx.textAlign = 'left';
  ctx.restore();

  // 9 个节点
  AGENT_NODE_GEOMETRY.forEach((geom, index) => {
    const skill = SKILLS[index];
    const node = input.agents?.nodes[index] ?? null;
    const state = node?.state ?? 'idle';
    const color = state === 'done' ? DOWN : state === 'error' ? DANGER
      : state === 'fetch' ? ACCENT : state === 'reason' ? VIOLET : MUTED;
    ctx.save();
    ctx.globalCompositeOperation = glowBlend();
    ctx.globalAlpha = state === 'idle' ? 0 : 0.28;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(geom.x, geom.y, 26, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    ctx.fillStyle = sf('panelSolid');
    ctx.beginPath();
    ctx.arc(geom.x, geom.y, 21, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = tint(color, state === 'idle' ? 0.4 : 0.9);
    ctx.lineWidth = 1.3;
    ctx.stroke();

    ctx.textAlign = 'center';
    ctx.font = `600 10px ${FONT}`;
    ctx.fillStyle = TEXT;
    ctx.fillText(skill.label, geom.x, geom.y - 3);
    ctx.font = `500 7px ${MONO}`;
    ctx.fillStyle = MUTED;
    ctx.fillText(node?.score != null ? `分 ${node.score.toFixed(0)}` : skill.sub, geom.x, geom.y + 9);
    ctx.textAlign = 'left';
  });
}

/** 右区：系统核心（在线率）+ KPI + 迷你行情。 */
function drawCoreColumn(ctx: CanvasRenderingContext2D, grads: Gradients, input: SceneInput): void {
  const { x, y, w } = MONITOR;
  const panelX = x + 486;
  const panelW = w - 486 - 14;
  const panelY = y + BODY_TOP + 8;
  const panelH = BODY_H - 16;

  roundRect(ctx, panelX, panelY, panelW, panelH, 8);
  ctx.fillStyle = sf('panel');
  ctx.fill();
  ctx.strokeStyle = PANEL_BORDER;
  ctx.lineWidth = 1;
  ctx.stroke();

  ctx.textBaseline = 'middle';
  ctx.font = `600 10px ${FONT}`;
  ctx.fillStyle = TEXT;
  ctx.fillText('系统核心 · CORE', panelX + 12, panelY + 14);

  // 核心圆：在线率 = 中枢的「总状态」
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.fillStyle = grads.coreGlow;
  ctx.fillRect(CORE_X - CORE_R * 3.2, CORE_Y - CORE_R * 3.2, CORE_R * 6.4, CORE_R * 6.4);
  ctx.restore();

  const breathe = 1 + 0.025 * Math.sin(input.t * 2);
  ctx.save();
  ctx.translate(CORE_X, CORE_Y);
  ctx.rotate(input.t * 0.35);
  ctx.strokeStyle = tint(ACCENT, 0.45);
  ctx.lineWidth = 1.2;
  ctx.setLineDash([6, 10]);
  ctx.beginPath();
  ctx.arc(0, 0, CORE_R + 10, 0, Math.PI * 2);
  ctx.stroke();
  ctx.setLineDash([]);
  ctx.restore();

  ctx.save();
  ctx.translate(CORE_X, CORE_Y);
  ctx.scale(breathe, breathe);
  ctx.fillStyle = grads.coreFill;
  ctx.beginPath();
  ctx.arc(0, 0, CORE_R, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = tint(VIOLET, 0.55);
  ctx.lineWidth = 1.4;
  ctx.stroke();
  ctx.textAlign = 'center';
  const summary = input.routes.summary;
  const ratioPct = Math.round(summary.ratio * 100);
  ctx.font = `700 21px ${MONO}`;
  ctx.fillStyle = summary.hasResult ? (ratioPct >= 80 ? DOWN : ratioPct >= 50 ? AMBER : DANGER) : TEXT;
  ctx.fillText(summary.hasResult ? `${summary.online}/${summary.probed}` : '—', 0, -8);
  ctx.font = `600 8px ${FONT}`;
  ctx.fillStyle = MUTED;
  ctx.fillText(input.routes.staticMode ? '接口已登记' : '路由在线', 0, 12);
  ctx.textAlign = 'left';
  ctx.restore();

  // KPI 四行
  const kpiTop = CORE_Y + CORE_R + 22;
  const counts = input.agents?.counts;
  const kpis: Array<[string, string, string]> = [
    ['中枢连接', input.ambient.link === 'online' ? '在线' : input.ambient.link === 'offline' ? '离线' : '握手中',
      input.ambient.link === 'online' ? DOWN : AMBER],
    ['Agent 单元', counts ? `${counts.ok}/${counts.ok + counts.skipped + counts.insufficient + counts.error}` : '待结果',
      counts && counts.error > 0 ? DANGER : DOWN],
    ['行情数据', input.data.realData ? '日线' : '演示', input.data.realData ? DOWN : MUTED],
    ['共识分数', input.agents?.consensus?.score != null ? String(Math.round(input.agents.consensus.score)) : '—', VIOLET],
  ];
  ctx.font = `500 9px ${FONT}`;
  kpis.forEach(([label, value, color], index) => {
    const rowY = kpiTop + index * 18;
    ctx.fillStyle = MUTED;
    ctx.fillText(label, panelX + 12, rowY);
    ctx.textAlign = 'right';
    ctx.fillStyle = color;
    ctx.font = `600 9px ${MONO}`;
    ctx.fillText(value, panelX + panelW - 12, rowY);
    ctx.textAlign = 'left';
    ctx.font = `500 9px ${FONT}`;
    ctx.strokeStyle = GRID_LINE;
    ctx.beginPath();
    ctx.moveTo(panelX + 12, rowY + 9);
    ctx.lineTo(panelX + panelW - 12, rowY + 9);
    ctx.stroke();
  });

  // 迷你 K 线：真实日线或演示序列，锚定最新一段
  const sparkTop = kpiTop + 18 * kpis.length + 14;
  const sparkH = Math.max(24, panelY + panelH - sparkTop - 14);
  const sparkW = panelW - 24;
  const sparkX = panelX + 12;
  if (sparkH > 20) {
    const all = input.data.candles;
    const list = all.slice(-Math.min(28, all.length));
    const forecast = input.data.realData ? input.data.forecast : null;
    if (list.length > 1 || (list.length > 0 && forecast)) {
      const chartCandles = forecast ? [...list, forecast] : list;
      const { min, max } = priceRange(chartCandles);
      const range = max - min || 1;
      const yOf = (value: number) => sparkTop + sparkH - ((value - min) / range) * sparkH;
      const barW = sparkW / chartCandles.length;
      // 收盘能量带
      ctx.save();
      ctx.beginPath();
      ctx.moveTo(sparkX, sparkTop + sparkH);
      list.forEach((candle, index) => ctx.lineTo(sparkX + barW * (index + 0.5), yOf(candle.c)));
      ctx.lineTo(sparkX + barW * list.length, sparkTop + sparkH);
      ctx.closePath();
      ctx.fillStyle = grads.plotFill;
      ctx.fill();
      ctx.restore();
      list.forEach((candle, index) => {
        const up = candle.c >= candle.o;
        const cx = sparkX + barW * (index + 0.5);
        ctx.strokeStyle = up ? UP : DOWN;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(cx, yOf(candle.h));
        ctx.lineTo(cx, yOf(candle.l));
        ctx.stroke();
        const bodyW = Math.max(1.5, barW * 0.5);
        ctx.fillStyle = up ? UP : DOWN;
        ctx.fillRect(cx - bodyW / 2, yOf(Math.max(candle.o, candle.c)), bodyW,
          Math.max(1, Math.abs(yOf(candle.o) - yOf(candle.c))));
      });
      if (forecast) {
        const cx = sparkX + barW * (list.length + 0.5);
        const bodyW = Math.max(1.5, barW * 0.5);
        const bodyTop = yOf(Math.max(forecast.o, forecast.c));
        const bodyHeight = Math.max(2, Math.abs(yOf(forecast.o) - yOf(forecast.c)));
        ctx.save();
        ctx.strokeStyle = ACCENT;
        ctx.fillStyle = tint(ACCENT, 0.16);
        ctx.lineWidth = 1.25;
        ctx.setLineDash([2, 2]);
        ctx.beginPath();
        ctx.moveTo(cx, yOf(forecast.h));
        ctx.lineTo(cx, yOf(forecast.l));
        ctx.stroke();
        ctx.fillRect(cx - bodyW / 2, bodyTop, bodyW, bodyHeight);
        ctx.strokeRect(cx - bodyW / 2, bodyTop, bodyW, bodyHeight);
        ctx.restore();
      }
      const last = list[list.length - 1];
      ctx.save();
      ctx.globalAlpha = 0.25 + 0.15 * Math.sin(input.t * 3.2);
      ctx.fillStyle = last.c >= last.o ? UP : DOWN;
      ctx.beginPath();
      ctx.arc(sparkX + barW * (list.length - 0.5), yOf(last.c), 5, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
    const change = lastChangePct(list);
    const finalPrice = list.length ? list[list.length - 1].c : 0;
    ctx.font = `600 9px ${MONO}`;
    ctx.fillStyle = TEXT;
    ctx.fillText(`${input.data.code} ${finalPrice.toFixed(2)}`, sparkX, sparkTop - 6);
    ctx.textAlign = 'right';
    ctx.fillStyle = change >= 0 ? UP : DOWN;
    ctx.fillText(`${change >= 0 ? '+' : ''}${change.toFixed(2)}%`, sparkX + sparkW, sparkTop - 6);
    ctx.textAlign = 'left';
  }
}

/** 屏幕底部：真实推理流水 + 数据来源 + 探测时间。 */
function drawScreenFooter(ctx: CanvasRenderingContext2D, grads: Gradients, input: SceneInput): void {
  const { x, y, w, h } = MONITOR;
  const fy = y + h - FOOTER_H;
  ctx.fillStyle = sf('cardHead');
  ctx.fillRect(x, fy, w, FOOTER_H);
  ctx.strokeStyle = PANEL_BORDER;
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(x, fy);
  ctx.lineTo(x + w, fy);
  ctx.stroke();

  const fallbackLogs: Array<[string, string, string]> = [
    ['--:--:--', 'route.hub', '等待路由接口探测结果'],
  ];
  const rows = input.agents?.logs.length ? input.agents.logs : fallbackLogs;
  const offset = Math.floor(input.t / 3) % rows.length;
  const entry = rows[offset];
  ctx.textBaseline = 'middle';
  ctx.font = `500 8px ${MONO}`;
  ctx.fillStyle = wh('rgba(120,150,185,0.9)');
  ctx.fillText(entry[0], x + 14, fy + 15);
  ctx.fillStyle = ACCENT;
  ctx.fillText(entry[1], x + 76, fy + 15);
  ctx.fillStyle = wh('rgba(200,215,235,0.9)');
  const note = entry[2].length > 52 ? `${entry[2].slice(0, 51)}…` : entry[2];
  ctx.fillText(note, x + 176, fy + 15);

  ctx.textAlign = 'right';
  ctx.font = `500 8px ${MONO}`;
  ctx.fillStyle = MUTED;
  const stamp = input.routes.checkedAt
    ? `探测 ${new Date(input.routes.checkedAt).toLocaleTimeString('zh-CN', { hour12: false })}`
    : '尚未探测';
  ctx.fillText(`${input.data.sourceLabel} · ${stamp}`, x + w - 14, fy + 15);
  ctx.textAlign = 'left';

  // 页脚分隔线流动高光
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.globalAlpha = 0.4;
  ctx.translate(x + ((input.t * 40) % (w + 300)) - 150, fy);
  ctx.fillStyle = grads.headerSweep;
  ctx.fillRect(0, 0, 150, 1);
  ctx.restore();
}

function drawDeskSurface(ctx: CanvasRenderingContext2D, t: number): void {
  const top = 470;
  ctx.fillStyle = linear(ctx, 0, top, 0, VH, [
    [0, sf('deskA')], [1, sf('deskB')],
  ]);
  ctx.fillRect(0, top, VW, VH - top);

  // 桌面拉丝纹理：确定性细线，静态帧与动态帧一致
  const rng = makeRng(4471);
  ctx.lineWidth = 1;
  for (let i = 0; i < 26; i += 1) {
    const gy = top + 4 + rng() * (VH - top - 8);
    const gx = rng() * VW;
    const len = 60 + rng() * 260;
    ctx.strokeStyle = sf('deskGrain');
    ctx.beginPath();
    ctx.moveTo(gx, gy);
    ctx.lineTo(gx + len, gy);
    ctx.stroke();
  }

  // 后缘：墙面投下的接触阴影 + 一道高光；前缘：桌板厚度
  ctx.fillStyle = linear(ctx, 0, top, 0, top + 10, [
    [0, sf('deskShade')], [1, tint(sf('deskShade'), 0)],
  ]);
  ctx.fillRect(0, top, VW, 10);
  ctx.fillStyle = sf('deskEdge');
  ctx.fillRect(0, top, VW, 1);
  ctx.fillStyle = wh('rgba(255,255,255,0.06)');
  ctx.fillRect(0, top + 1, VW, 1);
  ctx.fillStyle = linear(ctx, 0, VH - 12, 0, VH, [
    [0, tint(sf('deskShade'), 0)], [1, sf('deskShade')],
  ]);
  ctx.fillRect(0, VH - 12, VW, 12);

  // 屏幕在桌面上的反射：椭圆光晕 + 五条模糊镜像色带，随内容轻微呼吸
  const flicker = 0.94 + 0.06 * breathe(t, 0.7);
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  const cx = MONITOR.x + MONITOR.w / 2;
  const glow = ctx.createRadialGradient(cx, top + 2, 8, cx, top + 2, 420);
  glow.addColorStop(0, sf('deskGlow0'));
  glow.addColorStop(1, sf('deskGlow1'));
  ctx.fillStyle = glow;
  ctx.fillRect(MONITOR.x - 260, top, MONITOR.w + 520, VH - top);
  for (let i = 0; i < 5; i += 1) {
    ctx.fillStyle = tint(ACCENT, 0.045 * (1 - i / 5) * flicker);
    ctx.fillRect(MONITOR.x + 40 + i * 18, top + 6 + i * 15, MONITOR.w - 80 - i * 36, 3);
  }
  ctx.restore();
}

/** 桌面物件：立体键盘 / 鼠标垫与鼠标 / 马克杯与缓升热气 / 便签。 */
function drawDeskProps(ctx: CanvasRenderingContext2D, t: number): void {
  // ── 键盘：斜面底座 + 4 行立体键帽 + 线缆
  const kx = 470, ky = 486, kw = 232, kh = 30;
  contactShadow(ctx, kx + kw / 2, ky + kh + 5, kw * 0.62, 9, 0.9);
  ctx.fillStyle = sf('keySide');
  ctx.beginPath();
  ctx.moveTo(kx - 6, ky + kh);
  ctx.lineTo(kx + kw + 6, ky + kh);
  ctx.lineTo(kx + kw, ky + kh + 6);
  ctx.lineTo(kx, ky + kh + 6);
  ctx.closePath();
  ctx.fill();
  ctx.fillStyle = sf('keyboard');
  roundRect(ctx, kx, ky, kw, kh, 5);
  ctx.fill();
  ctx.strokeStyle = wh('rgba(90,140,200,0.28)');
  ctx.lineWidth = 1;
  ctx.stroke();
  ctx.fillStyle = sf('keyHi');
  ctx.fillRect(kx + 4, ky + 1, kw - 8, 1);
  const rows = 4, cols = 14, padX = 6, padY = 4;
  const capW = (kw - padX * 2 - (cols - 1) * 2) / cols;
  const capH = (kh - padY * 2 - (rows - 1) * 1.5) / rows;
  for (let row = 0; row < rows; row += 1) {
    for (let col = 0; col < cols; col += 1) {
      if (row === rows - 1 && col > 4 && col <= 9) continue; // 空格键占位
      const isSpace = row === rows - 1 && col === 4;
      const capX = kx + padX + col * (capW + 2);
      const capY = ky + padY + row * (capH + 1.5);
      const cw = isSpace ? capW * 6 + 10 : capW;
      ctx.fillStyle = sf('keySide');
      roundRect(ctx, capX, capY + 1.5, cw, capH, 1.5);
      ctx.fill();
      ctx.fillStyle = sf('keyTop');
      roundRect(ctx, capX, capY, cw, capH - 1, 1.5);
      ctx.fill();
      ctx.fillStyle = sf('keyHi');
      ctx.fillRect(capX + 1, capY + 0.5, cw - 2, 0.8);
      if ((row * 7 + col * 3) % 23 === 0) {
        ctx.fillStyle = tint(ACCENT, 0.55);
        ctx.fillRect(capX + 2, capY + capH - 3.5, 2, 1.2);
      }
    }
  }
  ctx.strokeStyle = sf('keySide');
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  ctx.moveTo(kx + kw, ky + 6);
  ctx.quadraticCurveTo(kx + kw + 22, ky + 10, MONITOR.x + 4, 474);
  ctx.stroke();

  // ── 鼠标垫 + 鼠标
  const mx = 724, my = 484, mw = 92, mh = 46;
  contactShadow(ctx, mx + mw / 2, my + mh + 4, mw * 0.55, 7, 0.7);
  ctx.fillStyle = sf('keySide');
  roundRect(ctx, mx, my, mw, mh, 6);
  ctx.fill();
  ctx.strokeStyle = wh('rgba(120,170,220,0.22)');
  ctx.lineWidth = 1;
  ctx.stroke();
  const mouseX = mx + mw / 2, mouseY = my + mh / 2;
  ctx.fillStyle = sf('keyboard');
  ctx.beginPath();
  ctx.ellipse(mouseX, mouseY, 17, 21, -0.12, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = sf('keyHi');
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.ellipse(mouseX, mouseY, 16, 20, -0.12, 0, Math.PI * 2);
  ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(mouseX, mouseY - 18);
  ctx.lineTo(mouseX - 1, mouseY - 2);
  ctx.stroke();
  ctx.fillStyle = tint(ACCENT, 0.8);
  ctx.fillRect(mouseX - 1.2, mouseY - 13, 2.4, 6);

  // ── 马克杯 + 缓升热气（左侧空白桌面，不与屏幕 / 人物重叠）
  const cupX = 104, cupY = 494, cupW = 46, cupH = 44;
  contactShadow(ctx, cupX + cupW / 2, cupY + cupH + 4, 34, 8, 0.8);
  ctx.strokeStyle = sf('mugB');
  ctx.lineWidth = 5;
  ctx.beginPath();
  ctx.ellipse(cupX + cupW + 3, cupY + cupH * 0.52, 10, 12, 0, -Math.PI * 0.45, Math.PI * 0.45);
  ctx.stroke();
  ctx.fillStyle = linear(ctx, cupX, 0, cupX + cupW, 0, [
    [0, sf('mugB')], [0.35, sf('mugA')], [0.72, sf('mugA')], [1, sf('mugB')],
  ]);
  ctx.beginPath();
  ctx.moveTo(cupX, cupY);
  ctx.lineTo(cupX + cupW, cupY);
  ctx.lineTo(cupX + cupW - 4, cupY + cupH);
  ctx.quadraticCurveTo(cupX + cupW / 2, cupY + cupH + 4, cupX + 4, cupY + cupH);
  ctx.closePath();
  ctx.fill();
  ctx.fillStyle = sf('mugRim');
  ctx.beginPath();
  ctx.ellipse(cupX + cupW / 2, cupY, cupW / 2, 5, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = sf('mugShade');
  ctx.beginPath();
  ctx.ellipse(cupX + cupW / 2, cupY + 0.5, cupW / 2 - 4, 3.4, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = wh('rgba(255,255,255,0.18)');
  ctx.fillRect(cupX + 8, cupY + 8, 4, cupH - 16);
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  for (let i = 0; i < 3; i += 1) {
    const phase = (t * 0.22 + i * 0.33) % 1;
    const sx = cupX + 12 + i * 11;
    const sy = cupY - 6 - phase * 62;
    const sway = Math.sin(t * 0.9 + i * 2.1) * 5;
    ctx.strokeStyle = tint(sf('steam'), 0.5 * (1 - phase));
    ctx.lineWidth = 1.6 + i * 0.3;
    ctx.beginPath();
    ctx.moveTo(sx, cupY - 4);
    ctx.bezierCurveTo(sx + sway, sy + 18, sx - sway, sy + 34, sx + sway * 0.6, sy);
    ctx.stroke();
  }
  ctx.restore();

  // ── 便签：桌面右侧，给「一桌一电脑一人」一点生活感
  const nx = 1000, ny = 498;
  contactShadow(ctx, nx + 26, ny + 34, 30, 6, 0.55);
  ctx.save();
  ctx.translate(nx + 26, ny + 20);
  ctx.rotate(-0.06);
  ctx.fillStyle = sf('paper');
  ctx.fillRect(-26, -20, 52, 40);
  ctx.fillStyle = sf('paperInk');
  for (let i = 0; i < 3; i += 1) ctx.fillRect(-20, -12 + i * 9, 34 - i * 6, 1.4);
  ctx.restore();
}

/** 人物背影：坐姿体积、衣料层次、发丝与耳机、双臂、屏幕轮廓光与低频呼吸。 */
function drawPerson(ctx: CanvasRenderingContext2D, t: number): void {
  const bob = breathe(t, 0.9) * 1.4;
  const headTurn = breathe(t, 0.33, 1.1) * 0.02;
  const headNod = breathe(t, 0.47) * 1.2;
  const rim = linear(ctx, 300, 200, 430, 420, [
    [0, sf('rim0')], [0.55, sf('rim1')], [1, sf('rim2')],
  ]);

  // ── 椅子：头枕 + 网布 + 侧翼 + 扶手（在人物身后）
  ctx.save();
  ctx.fillStyle = sf('chair');
  roundRect(ctx, 196, 292, 258, 246, 26);
  ctx.fill();
  // 椅背顶端只留一道淡弧：独立头枕会像一条黑杠横过人物后颈
  ctx.strokeStyle = sf('chairHi');
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  ctx.moveTo(214, 302);
  ctx.quadraticCurveTo(322, 286, 430, 302);
  ctx.stroke();
  ctx.save();
  roundRect(ctx, 206, 300, 238, 230, 22);
  ctx.clip();
  ctx.strokeStyle = sf('chairMesh');
  ctx.lineWidth = 1;
  for (let gx = 212; gx < 444; gx += 10) {
    ctx.beginPath();
    ctx.moveTo(gx, 300);
    ctx.lineTo(gx, 530);
    ctx.stroke();
  }
  for (let gy = 306; gy < 530; gy += 12) {
    ctx.beginPath();
    ctx.moveTo(206, gy);
    ctx.lineTo(444, gy);
    ctx.stroke();
  }
  ctx.fillStyle = linear(ctx, 330, 0, 444, 0, [
    [0, tint(ACCENT, 0)], [1, tint(ACCENT, 0.055)],
  ]);
  ctx.fillRect(330, 300, 114, 230);
  ctx.restore();
  ctx.strokeStyle = sf('chairHi');
  ctx.lineWidth = 2;
  roundRect(ctx, 196, 292, 258, 246, 26);
  ctx.stroke();
  ctx.strokeStyle = sf('monitorEdge');
  ctx.lineWidth = 1.6;
  ctx.beginPath();
  ctx.moveTo(452, 316);
  ctx.bezierCurveTo(458, 380, 458, 470, 450, 528);
  ctx.stroke();
  ctx.fillStyle = sf('chair');
  roundRect(ctx, 188, 418, 44, 16, 8);
  ctx.fill();
  roundRect(ctx, 418, 418, 44, 16, 8);
  ctx.fill();
  ctx.fillStyle = sf('standHi');
  ctx.fillRect(192, 418, 36, 1.5);
  ctx.fillRect(422, 418, 36, 1.5);
  ctx.restore();

  ctx.save();
  ctx.translate(0, bob);

  // 远侧手臂先画，被身体自然遮住大半（背影透视）
  ctx.strokeStyle = sf('silhouette');
  ctx.lineWidth = 22;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.moveTo(252, 340);
  ctx.quadraticCurveTo(268, 388, 316, 424);
  ctx.stroke();

  // ── 身体：左暗右亮（屏幕在右侧）
  ctx.fillStyle = linear(ctx, 224, 306, 420, 472, [
    [0, sf('fabricB')], [0.6, sf('fabricA')], [1, sf('fabricA')],
  ]);
  ctx.beginPath();
  ctx.moveTo(224, 472);
  ctx.bezierCurveTo(226, 392, 240, 330, 286, 312);
  ctx.quadraticCurveTo(322, 300, 358, 312);
  ctx.bezierCurveTo(404, 330, 418, 392, 420, 472);
  ctx.closePath();
  ctx.fill();
  ctx.strokeStyle = tint(sf('hairHi'), 0.30);
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  ctx.moveTo(224, 472);
  ctx.bezierCurveTo(226, 392, 240, 330, 286, 312);
  ctx.quadraticCurveTo(322, 300, 358, 312);
  ctx.bezierCurveTo(404, 330, 418, 392, 420, 472);
  ctx.stroke();
  // 背中线 / 衣褶 / 领口
  ctx.strokeStyle = wh('rgba(0,0,0,0.20)');
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  ctx.moveTo(322, 316);
  ctx.bezierCurveTo(320, 370, 322, 420, 322, 470);
  ctx.stroke();
  ctx.strokeStyle = sf('fabricHi');
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  ctx.moveTo(258, 344);
  ctx.bezierCurveTo(276, 372, 280, 420, 276, 466);
  ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(386, 344);
  ctx.bezierCurveTo(370, 372, 366, 420, 370, 466);
  ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(246, 400);
  ctx.quadraticCurveTo(322, 414, 398, 400);
  ctx.stroke();
  ctx.strokeStyle = tint(sf('hairHi'), 0.55);
  ctx.lineWidth = 1.6;
  ctx.beginPath();
  ctx.arc(322, 298, 25, Math.PI * 0.2, Math.PI * 0.8);
  ctx.stroke();
  // 肩到腰的屏幕侧轮廓光
  ctx.strokeStyle = rim;
  ctx.lineWidth = 2.2;
  ctx.beginPath();
  ctx.moveTo(352, 300);
  ctx.bezierCurveTo(392, 330, 412, 370, 420, 470);
  ctx.stroke();
  // 屏幕光斑落在右肩
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  const shoulder = ctx.createRadialGradient(410, 344, 4, 410, 344, 110);
  shoulder.addColorStop(0, sf('shoulder0'));
  shoulder.addColorStop(1, sf('shoulder1'));
  ctx.fillStyle = shoulder;
  ctx.beginPath();
  ctx.arc(410, 344, 110, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  // ── 头部：独立微转 / 微点头
  ctx.save();
  ctx.translate(322, 252 + headNod);
  ctx.rotate(headTurn);
  ctx.translate(-322, -252);
  // 原 skinHint 并非合法 surface key（sf() 会返回 undefined 导致该块沿用上一笔填充色）；
  // 头部下巴区域改用最接近的肤色微光 shoulder0。
  ctx.fillStyle = sf('shoulder0');
  ctx.beginPath();
  ctx.moveTo(308, 280);
  ctx.lineTo(336, 280);
  ctx.lineTo(340, 306);
  ctx.lineTo(304, 306);
  ctx.closePath();
  ctx.fill();
  ctx.fillStyle = linear(ctx, 284, 214, 360, 290, [
    [0, sf('hairB')], [0.6, sf('hairA')], [1, sf('hairA')],
  ]);
  ctx.beginPath();
  ctx.ellipse(322, 252, 39, 40, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = tint(sf('hairHi'), 0.32);
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  ctx.ellipse(322, 252, 39, 40, 0, 0, Math.PI * 2);
  ctx.stroke();
  // 发型分层
  ctx.strokeStyle = sf('hairB');
  ctx.lineWidth = 3;
  ctx.beginPath();
  ctx.arc(322, 248, 36, Math.PI * 0.92, Math.PI * 2.08);
  ctx.stroke();
  ctx.beginPath();
  ctx.arc(316, 244, 30, Math.PI * 1.02, Math.PI * 1.92);
  ctx.stroke();
  ctx.strokeStyle = sf('hairHi');
  ctx.lineWidth = 1.3;
  for (let i = 0; i < 4; i += 1) {
    ctx.beginPath();
    ctx.arc(322, 252, 32 - i * 3, -Math.PI * 0.62, Math.PI * 0.08);
    ctx.stroke();
  }
  // 耳廓（屏幕侧）
  ctx.fillStyle = sf('hairA');
  ctx.beginPath();
  ctx.ellipse(358, 258, 6, 10, 0.2, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = sf('hairHi');
  ctx.lineWidth = 0.9;
  ctx.beginPath();
  ctx.ellipse(358, 258, 3.4, 6, 0.2, 0, Math.PI * 2);
  ctx.stroke();
  // 头戴耳机：头梁 + 双侧耳罩 + 状态灯
  ctx.strokeStyle = sf('phoneA');
  ctx.lineWidth = 6;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.arc(322, 250, 43, Math.PI * 1.05, Math.PI * 1.95);
  ctx.stroke();
  ctx.strokeStyle = sf('phoneHi');
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  ctx.arc(322, 250, 45, Math.PI * 1.1, Math.PI * 1.9);
  ctx.stroke();
  ctx.fillStyle = sf('phoneA');
  roundRect(ctx, 274, 244, 12, 26, 6);
  ctx.fill();
  roundRect(ctx, 358, 244, 12, 26, 6);
  ctx.fill();
  ctx.fillStyle = sf('phoneHi');
  ctx.fillRect(360, 248, 8, 1.4);
  ctx.fillStyle = tint(DOWN, 0.85);
  ctx.beginPath();
  ctx.arc(364, 264, 1.5, 0, Math.PI * 2);
  ctx.fill();
  // 轮廓光：右缘强（屏幕）、左缘弱（环境补光）
  ctx.strokeStyle = rim;
  ctx.lineWidth = 2.6;
  ctx.beginPath();
  ctx.arc(322, 252, 40, -Math.PI * 0.44, Math.PI * 0.36);
  ctx.stroke();
  ctx.strokeStyle = sf('hairHi');
  ctx.lineWidth = 1.1;
  ctx.beginPath();
  ctx.arc(322, 252, 38, Math.PI * 0.62, Math.PI * 0.92);
  ctx.stroke();
  ctx.restore(); // 头部微动

  // ── 近侧手臂：袖子高光 / 袖口 / 手背与手指（压在键盘左缘）
  const sx = 392, sy = 348, ex = 486, ey = 486;
  ctx.fillStyle = sf('silhouette');
  ctx.beginPath();
  ctx.ellipse(sx, sy + 4, 18, 15, -0.3, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = sf('silhouette');
  ctx.lineWidth = 26;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.moveTo(sx, sy);
  ctx.quadraticCurveTo((sx + ex) / 2 + 26, sy + 52, ex, ey);
  ctx.stroke();
  ctx.strokeStyle = sf('fabricHi');
  ctx.lineWidth = 8;
  ctx.beginPath();
  ctx.moveTo(sx + 4, sy + 4);
  ctx.quadraticCurveTo((sx + ex) / 2 + 30, sy + 54, ex + 2, ey - 2);
  ctx.stroke();
  ctx.strokeStyle = sf('chair');
  ctx.lineWidth = 22;
  ctx.beginPath();
  ctx.moveTo(ex - 14, ey - 9);
  ctx.lineTo(ex - 4, ey - 16);
  ctx.stroke();
  ctx.fillStyle = sf('silhouette');
  ctx.beginPath();
  ctx.ellipse(ex + 3, ey + 2, 11, 6, -0.35, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = sf('standHi');
  ctx.lineWidth = 0.8;
  for (let f = 0; f < 3; f += 1) {
    ctx.beginPath();
    ctx.moveTo(ex + 2 + f * 3, ey + 4);
    ctx.lineTo(ex + 10 + f * 2, ey + 7);
    ctx.stroke();
  }
  ctx.restore(); // 呼吸位移
}

function drawOperatorBadge(ctx: CanvasRenderingContext2D, ambient: SceneAmbient, t: number): void {
  const rawName = ambient.operator || '访客';
  const label = rawName.length > 14 ? `${rawName.slice(0, 13)}…` : rawName;
  const tier = ambient.tier || '本地账户';
  const padX = 13;
  const avatarR = 10;
  const gap = 9;
  const nameW = Math.max(label.length * 9.6, 120);
  const w = padX + avatarR * 2 + gap + nameW + padX;
  const h = 48;
  const bx = 322 - w / 2;
  const by = 151 + breathe(t, 0.7) * 2;
  const linkColor = ambient.link === 'online' ? DOWN
    : ambient.link === 'offline' ? DANGER : AMBER;

  // 引线：短虚线段 + 端点光晕（不用 setLineDash，兼容任意 2D 实现）
  ctx.strokeStyle = wh('rgba(96,180,255,0.42)');
  ctx.lineWidth = 1;
  for (let dy = 0; dy < 14; dy += 5) {
    ctx.beginPath();
    ctx.moveTo(322, by + h + dy);
    ctx.lineTo(322, by + h + dy + 2.5);
    ctx.stroke();
  }
  ctx.fillStyle = wh('rgba(120,200,255,0.9)');
  ctx.beginPath();
  ctx.arc(322, by + h + 15, 1.6, 0, Math.PI * 2);
  ctx.fill();

  // 玻璃面板：主体渐变 + 顶部内高光 + 边界光
  const plate = ctx.createLinearGradient(bx, by, bx, by + h);
  plate.addColorStop(0, sf('badgeA'));
  plate.addColorStop(1, sf('badgeB'));
  ctx.fillStyle = plate;
  roundRect(ctx, bx, by, w, h, 10);
  ctx.fill();
  ctx.strokeStyle = wh('rgba(96,180,255,0.44)');
  ctx.lineWidth = 1;
  ctx.stroke();
  ctx.fillStyle = wh('rgba(255,255,255,0.10)');
  ctx.fillRect(bx + 6, by + 1, w - 12, 1);
  // 在线状态点（右上角），颜色由中枢链路真实状态驱动
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  ctx.fillStyle = tint(linkColor, 0.30);
  ctx.beginPath();
  ctx.arc(bx + w - 9, by + 9, 5, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
  ctx.fillStyle = linkColor;
  ctx.beginPath();
  ctx.arc(bx + w - 9, by + 9, 2.2, 0, Math.PI * 2);
  ctx.fill();
  // 底部流动状态线
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  const sweepX = bx + 8 + ((t * 22) % Math.max(1, w - 42));
  ctx.fillStyle = tint(ACCENT, 0.35);
  ctx.fillRect(sweepX, by + h - 3, 26, 1.4);
  ctx.restore();

  const ax = bx + padX + avatarR;
  const ay = by + h / 2;
  ctx.strokeStyle = wh('rgba(160,220,255,0.5)');
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.arc(ax, ay, avatarR + 2.5, 0, Math.PI * 2);
  ctx.stroke();
  const face = ctx.createRadialGradient(ax - 3, ay - 4, 1, ax, ay, avatarR);
  face.addColorStop(0, wh('rgba(160,225,255,0.95)'));
  face.addColorStop(1, wh('rgba(38,108,190,0.9)'));
  ctx.fillStyle = face;
  ctx.beginPath();
  ctx.arc(ax, ay, avatarR, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = wh(palette('blue-03'));
  ctx.font = `700 11px ${MONO}`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(label.slice(0, 1).toUpperCase(), ax, ay + 0.5);

  ctx.textAlign = 'left';
  const textX = ax + avatarR + gap;
  ctx.font = `700 17px ${MONO}`;
  ctx.fillStyle = TEXT;
  ctx.fillText(label, textX, ay - 9);
  const tierColor = tier === '授权用户' || tier === '管理员' ? AMBER : MUTED;
  ctx.font = `500 9px ${MONO}`;
  ctx.fillStyle = tierColor;
  ctx.fillText(`${tier} · ${ambient.binding || '未绑定设备'}`, textX, ay + 11);
}

/** 数据粒子：从屏幕流向人物，在线率越高越密，表达「系统把结论交给人」。 */
function drawDataFlow(ctx: CanvasRenderingContext2D, input: SceneInput): void {
  const ratio = input.routes.summary.hasResult ? clamp(input.routes.summary.ratio, 0.15, 1) : 0.3;
  const count = Math.round(6 + ratio * 10);
  ctx.save();
  ctx.globalCompositeOperation = glowBlend();
  // 极淡连接光带：把「屏幕 → 人」的关系画出来，但不抢主体
  ctx.fillStyle = linear(ctx, MONITOR.x + 20, 0, 402, 0, [
    [0, tint(ACCENT, 0.10 * ratio)], [1, tint(VIOLET, 0)],
  ]);
  ctx.beginPath();
  ctx.moveTo(MONITOR.x + 20, MONITOR.y + 80);
  ctx.quadraticCurveTo(470, 210, 402, 292);
  ctx.lineTo(402, 344);
  ctx.quadraticCurveTo(470, 262, MONITOR.x + 20, MONITOR.y + 296);
  ctx.closePath();
  ctx.fill();
  for (let i = 0; i < count; i += 1) {
    const phase = (input.t * 0.32 + i * 0.29) % 1;
    const startX = MONITOR.x + 30;
    const startY = MONITOR.y + 50 + ((i * 41) % 250);
    const endX = 402;
    const endY = 300 + ((i * 19) % 90);
    const px = lerp(startX, endX, phase);
    const py = lerp(startY, endY, phase) - Math.sin(phase * Math.PI) * 22;
    const fade = Math.sin(phase * Math.PI);
    const color = i % 3 === 0 ? VIOLET : ACCENT;
    ctx.globalAlpha = fade * (0.35 + ratio * 0.3);
    ctx.strokeStyle = color;
    ctx.lineWidth = 1 + fade;
    ctx.beginPath();
    ctx.moveTo(px + (endX - startX) * 0.035, py + 3);
    ctx.lineTo(px, py);
    ctx.stroke();
    ctx.globalAlpha *= 0.35;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(px, py, (1.4 + fade * 1.3) * 2.4, 0, Math.PI * 2);
    ctx.fill();
    ctx.globalAlpha = fade * (0.35 + ratio * 0.3);
    ctx.beginPath();
    ctx.arc(px, py, 1.4 + fade * 1.3, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.globalAlpha = 1;
  ctx.restore();
}

/** 总绘制入口：唯一常驻的「一人一桌一电脑」场景。
 *
 * 层次（从后往前）：房间 → 桌面 → 显示器支架与外框 → 屏幕内容 → 桌面物件
 * → 人物 → 操作员徽标 → 数据粒子。支架必须画在桌面之后，否则会被桌布吞掉。
 */
export function drawScene(ctx: CanvasRenderingContext2D, grads: Gradients, input: SceneInput): void {
  // 极缓镜头微推：幅度 0.6%，只用来消除完全静止的贴图感，不做场景切换
  const drift = 1.004 + 0.004 * Math.sin(input.t * 0.22);
  ctx.save();
  ctx.translate(VW / 2, VH / 2);
  ctx.scale(drift, drift);
  ctx.translate(-VW / 2, -VH / 2);

  drawRoom(ctx, grads, input.t);
  drawDeskSurface(ctx, input.t);
  drawMonitorFrame(ctx, input.t);
  drawHubScreen(ctx, grads, input);
  drawDeskProps(ctx, input.t);
  drawPerson(ctx, input.t);
  drawOperatorBadge(ctx, input.ambient, input.t);
  drawDataFlow(ctx, input);
  ctx.restore();
}

/** 上层在 resize / 清屏后叠加的暗角，使用物理像素坐标。 */
export function paintVignette(ctx: CanvasRenderingContext2D, canvas: HTMLCanvasElement): void {
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  const vignette = ctx.createRadialGradient(
    canvas.width / 2, canvas.height / 2, canvas.height * 0.28,
    canvas.width / 2, canvas.height / 2, canvas.height * 0.92,
  );
  vignette.addColorStop(0, tint(sf('vignette'), 0));
  vignette.addColorStop(1, sf('vignette'));
  ctx.fillStyle = vignette;
  ctx.fillRect(0, 0, canvas.width, canvas.height);
}
