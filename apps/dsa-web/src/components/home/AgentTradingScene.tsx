import { useEffect, useMemo, useRef } from 'react';
import { useTheme } from 'next-themes';

import { klineApi, type KLineBar } from '../../api/kline';
import {
  reasoningHubStatusLabel,
  useOptionalReasoningHub,
  type HubStatus,
  type SpiderStage,
} from '../../contexts/ReasoningHubContext';
import { useInViewport } from '../../hooks/useInViewport';
import { formatOhlc, summarizeOhlc } from '../../types/ohlc';

/**
 * 首页常驻「智能体盯盘大屏」场景。
 *
 * 视觉结构（一条 27s 循环的镜头时间线）：
 *   0–12s   场景 A：全屏交易大屏 —— 实时 K 线 + 8 个 agent skill 节点 + 粒子/脉冲联动；
 *   12–15.5s 镜头拉远：大屏内容收进显示器，房间 / 桌面 / 人物淡入；
 *   15.5–24s 场景 B：一人一屏，屏幕内呈现完整 K 线界面，数据粒子从屏幕流向人物；
 *   24–27s  推回全屏，无缝接回场景 A。
 *
 * 性能约定：
 *   - 全部动画在一张 canvas 上用单个 rAF 驱动，不产生 React 每帧 setState；
 *   - 所有渐变按 1280×560 虚拟坐标**只创建一次**，每帧只做 transform + draw；
 *   - DPR 上限 2，离屏 / 后台标签页自动停帧，`prefers-reduced-motion` 只画静态帧。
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
  text: 'rgba(17,30,48,0.92)',
  muted: 'rgba(64,88,120,0.78)',
  grid: 'rgba(120,150,190,0.22)',
  panelBorder: 'rgba(120,150,190,0.3)',
};

let lightMode = false;
let UP = DARK_PALETTE.up;
let DOWN = DARK_PALETTE.down;
let ACCENT = DARK_PALETTE.accent;
let VIOLET = DARK_PALETTE.violet;
let AMBER = DARK_PALETTE.amber;
let TEXT = DARK_PALETTE.text;
let MUTED = DARK_PALETTE.muted;
let GRID = DARK_PALETTE.grid;
let PANEL_BORDER = DARK_PALETTE.panelBorder;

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
  UP = palette.up;
  DOWN = palette.down;
  ACCENT = palette.accent;
  VIOLET = palette.violet;
  AMBER = palette.amber;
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
  label: string;
  sub: string;
}

const SKILLS: SkillDef[] = [
  { label: '大盘', sub: '指数·外围' },
  { label: '资金', sub: '北向·两融' },
  { label: '情绪', sub: '涨跌停·风险' },
  { label: '盘面', sub: '板块·轮动' },
  { label: '因子', sub: 'IC·分层' },
  { label: '情景', sub: '基准·乐观·悲观' },
  { label: '共识', sub: '多空裁决' },
  { label: '校验', sub: '锚点·OHLC' },
];

interface Candle {
  o: number;
  h: number;
  l: number;
  c: number;
  v: number;
}

type SkillState = 'idle' | 'fetch' | 'reason' | 'done';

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
  lastTimestamp: number;
}

const LINK_GEOMETRY = SKILLS.map((_, index) => {
  const angle = -Math.PI / 2 + (index * Math.PI) / 4;
  const x0 = CORE.x + Math.cos(angle) * 188;
  const y0 = CORE.y + Math.sin(angle) * 152;
  const cx = (x0 + CORE.x) / 2 + Math.cos(angle + Math.PI / 2) * 18;
  const cy = (y0 + CORE.y) / 2 + Math.sin(angle + Math.PI / 2) * 18;
  return { x0, y0, cx, cy, x1: CORE.x, y1: CORE.y, angle };
});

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
  weather: { label: string; temperature: number; posture: string } | null;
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
}

const DEMO_SCENE: SceneData = {
  code: INDEX_CODE,
  name: INDEX_NAME,
  subtitle: '1D · 演示合成',
  live: false,
  sourceLabel: '演示数据 · SIMULATED STREAM',
  candles: CANDLES,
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
  };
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
  return wh('rgba(120,150,185,0.7)');
}

function stateLabel(state: SkillState): string {
  if (state === 'fetch') return '取数';
  if (state === 'reason') return '推理';
  if (state === 'done') return '完成';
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

/** 大屏底板渐变：虚拟坐标固定，只在挂载时创建一次。 */
function buildGradients(ctx: CanvasRenderingContext2D) {
  const bg = ctx.createLinearGradient(0, 0, VW * 0.35, VH);
  bg.addColorStop(0, wh('#060c18'));
  bg.addColorStop(0.55, wh('#07101d'));
  bg.addColorStop(1, wh('#040810'));

  const topGlow = ctx.createRadialGradient(VW * 0.5, -60, 0, VW * 0.5, -60, 620);
  topGlow.addColorStop(0, wh('rgba(56,225,255,0.16)'));
  topGlow.addColorStop(0.55, wh('rgba(56,225,255,0.04)'));
  topGlow.addColorStop(1, wh('rgba(56,225,255,0)'));

  const coreGlow = ctx.createRadialGradient(CORE.x, CORE.y, 4, CORE.x, CORE.y, CORE.r * 2.6);
  coreGlow.addColorStop(0, wh('rgba(139,124,255,0.55)'));
  coreGlow.addColorStop(0.45, wh('rgba(56,225,255,0.18)'));
  coreGlow.addColorStop(1, wh('rgba(56,225,255,0)'));

  const room = ctx.createLinearGradient(0, 0, 0, VH);
  room.addColorStop(0, wh('#0d1626'));
  room.addColorStop(0.62, wh('#0a1220'));
  room.addColorStop(1, wh('#05080f'));

  const screenGlow = ctx.createRadialGradient(
    MONITOR.x + MONITOR.w / 2, MONITOR.y + MONITOR.h / 2, 10,
    MONITOR.x + MONITOR.w / 2, MONITOR.y + MONITOR.h / 2, 560,
  );
  screenGlow.addColorStop(0, wh('rgba(96,190,255,0.34)'));
  screenGlow.addColorStop(0.45, wh('rgba(56,160,230,0.14)'));
  screenGlow.addColorStop(1, wh('rgba(56,160,230,0)'));

  return { bg, topGlow, coreGlow, room, screenGlow };
}

type Gradients = ReturnType<typeof buildGradients>;

function drawBackdrop(ctx: CanvasRenderingContext2D, grads: Gradients): void {
  ctx.fillStyle = grads.bg;
  ctx.fillRect(0, 0, VW, VH);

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

  ctx.fillStyle = grads.topGlow;
  ctx.fillRect(0, 0, VW, VH);
}

function drawHeader(ctx: CanvasRenderingContext2D, t: number, ambient: SceneAmbient): void {
  ctx.save();

  // 品牌标记：旋转菱形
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
    ? `${ambient.weather.label} ${ambient.weather.temperature}°C · ${ambient.weather.posture}`
    : ambient.weatherDisabled ? '天气 · 已停用' : '天气 · 待接入';
  ctx.fillText(weatherText, VW - 26, 56);
  ctx.textAlign = 'left';

  ctx.strokeStyle = wh('rgba(90,140,200,0.16)');
  ctx.beginPath();
  ctx.moveTo(26, 66);
  ctx.lineTo(VW - 26, 66);
  ctx.stroke();
}

function drawCandles(
  ctx: CanvasRenderingContext2D,
  plot: { x: number; y: number; w: number; h: number },
  t: number,
  data: SceneData,
): { last: Candle; change: number; list: Candle[] } {
  const { list } = visibleCandles(t, data);
  const { min, max } = priceRange(list);
  const range = max - min;
  const barW = plot.w / Math.max(1, list.length);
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
    ctx.fillStyle = up ? wh('rgba(255,77,94,0.92)') : wh('rgba(34,224,161,0.92)');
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

  // 扫描线
  const scanX = plot.x + ((t * 0.12) % 1) * plot.w;
  const scanGrad = ctx.createLinearGradient(scanX - 26, 0, scanX + 26, 0);
  scanGrad.addColorStop(0, wh('rgba(56,225,255,0)'));
  scanGrad.addColorStop(0.5, wh('rgba(56,225,255,0.16)'));
  scanGrad.addColorStop(1, wh('rgba(56,225,255,0)'));
  ctx.fillStyle = scanGrad;
  ctx.fillRect(scanX - 26, plot.y, 52, plot.h);

  // 最新价标签
  const lastY = yOf(last.c);
  const tagW = 58;
  const tagX = plot.x + plot.w + 4;
  ctx.fillStyle = last.c >= firstClose ? UP : DOWN;
  roundRect(ctx, tagX, lastY - 9, tagW, 18, 3);
  ctx.fill();
  ctx.fillStyle = wh('#08101c');
  ctx.font = `600 10px ${MONO}`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(formatPrice(last.c), tagX + tagW / 2, lastY);
  ctx.textAlign = 'left';

  return {
    last,
    change: data.live ? lastChangePct(data.candles) : ((last.c - firstClose) / firstClose) * 100,
    list,
  };
}

function drawChartCard(
  ctx: CanvasRenderingContext2D,
  t: number,
  grads: Gradients,
  data: SceneData,
): void {
  const card = CHART_CARD;
  const plot = {
    x: card.x + 16,
    y: card.y + 64,
    w: card.w - 16 - 70,
    h: card.h - 64 - 62,
  };
  const { last, change, list } = drawCandles(ctx, plot, t, data);

  // 成交量
  const volumeTop = plot.y + plot.h + 12;
  const volumeHeight = 34;
  const barW = plot.w / Math.max(1, list.length);
  for (let i = 0; i < list.length; i += 1) {
    const candle = list[i];
    const height = candle.v * volumeHeight;
    ctx.fillStyle = candle.c >= candle.o ? wh('rgba(255,77,94,0.30)') : wh('rgba(34,224,161,0.30)');
    ctx.fillRect(plot.x + barW * (i + 0.18), volumeTop + (volumeHeight - height), barW * 0.64, height);
  }

  // 卡片外框
  ctx.strokeStyle = PANEL_BORDER;
  ctx.lineWidth = 1;
  roundRect(ctx, card.x, card.y, card.w, card.h, 12);
  ctx.stroke();

  ctx.fillStyle = wh('rgba(8,14,26,0.55)');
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
  const { min, max } = priceRange(list);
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
): void {
  // 连线（先画，压在节点下层）
  for (const link of LINK_GEOMETRY) {
    ctx.strokeStyle = wh('rgba(80,130,190,0.16)');
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(link.x0, link.y0);
    ctx.quadraticCurveTo(link.cx, link.cy, link.x1, link.y1);
    ctx.stroke();
  }

  // 共识核心
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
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
  ctx.setLineDash([]);
  ctx.restore();

  ctx.save();
  ctx.translate(CORE.x, CORE.y);
  ctx.scale(breathe, breathe);
  const coreFill = ctx.createLinearGradient(-CORE.r, -CORE.r, CORE.r, CORE.r);
  coreFill.addColorStop(0, wh('rgba(28,44,78,0.95)'));
  coreFill.addColorStop(1, wh('rgba(16,26,48,0.95)'));
  ctx.fillStyle = coreFill;
  ctx.beginPath();
  ctx.arc(0, 0, CORE.r, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = wh('rgba(139,124,255,0.55)');
  ctx.lineWidth = 1.4;
  ctx.stroke();
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillStyle = TEXT;
  ctx.font = `600 16px ${FONT}`;
  ctx.fillText('共识', 0, -6);
  ctx.font = `500 8px ${MONO}`;
  ctx.fillStyle = wh('rgba(150,178,215,0.8)');
  ctx.fillText('CONSENSUS', 0, 12);
  ctx.textAlign = 'left';
  ctx.restore();

  // 8 个 skill 节点
  let done = 0;
  let fetching = 0;
  let reasoning = 0;
  for (let i = 0; i < SKILLS.length; i += 1) {
    const geom = LINK_GEOMETRY[i];
    const { state: skillState, progress } = skillStateAt(t, i);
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
    ctx.globalCompositeOperation = 'lighter';
    ctx.fillStyle = color;
    ctx.globalAlpha = glow * 0.35;
    ctx.beginPath();
    ctx.arc(geom.x0, geom.y0, 34, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // 节点底座
    ctx.fillStyle = wh('rgba(10,18,32,0.9)');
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

    // 文字
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.font = `600 13px ${FONT}`;
    ctx.fillStyle = TEXT;
    ctx.fillText(SKILLS[i].label, geom.x0, geom.y0 - 3);
    ctx.font = `500 8px ${FONT}`;
    ctx.fillStyle = MUTED;
    ctx.fillText(SKILLS[i].sub, geom.x0, geom.y0 + 12);

    const labelY = geom.y0 + (Math.sin(geom.angle) > 0.2 ? 44 : -44);
    ctx.font = `600 9px ${FONT}`;
    ctx.fillStyle = color;
    ctx.fillText(`${stateLabel(skillState)}${skillState === 'idle' ? '' : ` ${Math.round(progress * 100)}%`}`, geom.x0, labelY);
    ctx.textAlign = 'left';
  }

  // 底部状态条
  const stats: Array<[string, string, string]> = [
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
    ctx.fillStyle = wh('rgba(10,18,32,0.8)');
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
  ctx.fillText('LATENCY 142ms', CORE.x + 232, chipY + 13.5);
  ctx.textAlign = 'left';

  // 粒子与脉冲
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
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
): void {
  const { x, y, w, h } = LOG_STRIP;
  ctx.fillStyle = wh('rgba(8,14,26,0.55)');
  roundRect(ctx, x, y, w, h, 10);
  ctx.fill();
  ctx.strokeStyle = PANEL_BORDER;
  ctx.lineWidth = 1;
  ctx.stroke();

  ctx.textBaseline = 'middle';
  ctx.font = `600 9px ${FONT}`;
  ctx.fillStyle = wh('rgba(120,155,195,0.75)');
  ctx.fillText('TOOL CALLS / 推理流水', x + 14, y + 15);

  // 蜘蛛爬虫接入状态：空闲 / 抓取中 / OHLC 已推送 / 失败
  const spiderLabel = ambient.spider === 'ready'
    ? 'SPIDER · OHLC 已推送'
    : ambient.spider === 'running'
      ? 'SPIDER · 抓取中'
      : ambient.spider === 'error'
        ? 'SPIDER · 抓取失败'
        : 'SPIDER · 待订阅';
  const spiderColor = ambient.spider === 'ready'
    ? wh('rgba(34,224,161,0.9)')
    : ambient.spider === 'error'
      ? wh('rgba(248,113,113,0.9)')
      : wh('rgba(140,170,205,0.75)');
  ctx.font = `600 8px ${MONO}`;
  ctx.fillStyle = spiderColor;
  ctx.textAlign = 'right';
  ctx.fillText(spiderLabel, x + w - 14, y + 15);
  ctx.textAlign = 'left';

  const offset = Math.floor(t / 2.3) % LOG_ROWS.length;
  for (let row = 0; row < 3; row += 1) {
    const entry = LOG_ROWS[(offset + row) % LOG_ROWS.length];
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
function tickerItems(data: SceneData): Array<[string, string, string]> {
  const total = data.candles.length;
  if (total === 0) return TICKER_ITEMS;
  const last = data.candles[total - 1];
  const pct = lastChangePct(data.candles);
  const live: [string, string, string] = [
    data.name,
    formatPrice(last.c),
    `${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%`,
  ];
  return [live, ...TICKER_ITEMS.slice(1)];
}

function drawTicker(ctx: CanvasRenderingContext2D, t: number, data: SceneData): void {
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
  const items = tickerItems(data);
  const total = items.length * itemW;
  const offset = (t * 30) % total;
  for (let i = 0; i < items.length + 1; i += 1) {
    const [label, value, pct] = items[i % items.length];
    const itemX = left + i * itemW - offset;
    if (itemX > right || itemX < left - itemW) continue;
    ctx.fillStyle = wh('rgba(128,158,195,0.75)');
    ctx.fillText(label, itemX, y + h / 2);
    const rising = !pct.startsWith('-');
    ctx.fillStyle = rising ? UP : DOWN;
    ctx.fillText(value, itemX + 57, y + h / 2);
    ctx.fillStyle = rising ? wh('rgba(255,77,94,0.85)') : wh('rgba(34,224,161,0.85)');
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
): void {
  drawHeader(ctx, t, ambient);
  drawChartCard(ctx, t, grads, data);
  drawAgentGraph(ctx, t, grads, state);
  drawLogStrip(ctx, t, data, ambient);
  drawTicker(ctx, t, data);
}

function drawSceneA(
  ctx: CanvasRenderingContext2D,
  t: number,
  grads: Gradients,
  state: SceneState,
  data: SceneData,
  ambient: SceneAmbient,
): void {
  drawBackdrop(ctx, grads);
  drawSceneAContent(ctx, t, grads, state, data, ambient);
}

/** 场景 B 显示器内的完整 K 线界面（独立排版，保证缩小后仍清晰）。 */
function drawMonitorScreen(
  ctx: CanvasRenderingContext2D,
  rect: { x: number; y: number; w: number; h: number },
  t: number,
  data: SceneData,
): void {
  const { x, y, w, h } = rect;
  ctx.save();
  roundRect(ctx, x, y, w, h, 6);
  ctx.clip();
  ctx.fillStyle = wh('#050b14');
  ctx.fillRect(x, y, w, h);

  const { list } = visibleCandles(t, data);
  const { min, max } = priceRange(list);
  const last = list[list.length - 1];
  const change = data.live ? lastChangePct(data.candles) : ((last.c - list[0].c) / list[0].c) * 100;
  const rising = change >= 0;

  // 标题栏
  const headerH = 38;
  const headerGrad = ctx.createLinearGradient(x, y, x, y + headerH);
  headerGrad.addColorStop(0, wh('rgba(17,29,48,0.98)'));
  headerGrad.addColorStop(1, wh('rgba(8,15,26,0.98)'));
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
  drawMa(20, wh('rgba(255,200,97,0.85)'));

  // 最新价参考线
  const lastY = yOf(last.c);
  ctx.save();
  ctx.strokeStyle = rising ? wh('rgba(255,77,94,0.55)') : wh('rgba(34,224,161,0.55)');
  ctx.setLineDash([4, 5]);
  ctx.beginPath();
  ctx.moveTo(plot.x, lastY);
  ctx.lineTo(plot.x + plot.w, lastY);
  ctx.stroke();
  ctx.restore();
  const tagW = 52;
  roundRect(ctx, x + w - tagW - 6, lastY - 8, tagW, 16, 3);
  ctx.fillStyle = rising ? wh('rgba(255,77,94,0.9)') : wh('rgba(34,224,161,0.9)');
  ctx.fill();
  ctx.fillStyle = wh('#08101a');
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
    ctx.fillStyle = candle.c >= candle.o ? wh('rgba(255,77,94,0.42)') : wh('rgba(34,224,161,0.42)');
    ctx.fillRect(plot.x + barW * (i + 0.24), volumeTop + (volumeH - height), barW * 0.52, height);
  }

  // 底部 agent 状态
  ctx.textBaseline = 'middle';
  const pillY = y + h - 20;
  const pills = ['大盘 ✓', '资金 ✓', '情绪 ✓', '共识 ✓'];
  let pillX = x + 16;
  ctx.font = `600 9px ${FONT}`;
  for (const pill of pills) {
    const width = 56;
    roundRect(ctx, pillX, pillY, width, 15, 4);
    ctx.fillStyle = wh('rgba(34,224,161,0.12)');
    ctx.fill();
    ctx.strokeStyle = wh('rgba(34,224,161,0.35)');
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.fillStyle = wh('rgba(34,224,161,0.9)');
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

function drawPerson(ctx: CanvasRenderingContext2D, alpha: number): void {
  if (alpha <= 0) return;
  ctx.save();
  ctx.globalAlpha = alpha;

  // 椅背
  ctx.fillStyle = wh('#070c14');
  roundRect(ctx, 196, 292, 258, 246, 26);
  ctx.fill();

  // 人体（背影）
  ctx.fillStyle = wh('#05090f');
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
  ctx.strokeStyle = wh('#05090f');
  ctx.lineWidth = 26;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.moveTo(400, 372);
  ctx.quadraticCurveTo(470, 400, 528, 452);
  ctx.stroke();

  // 屏幕方向的轮廓光
  const rim = ctx.createLinearGradient(300, 200, 430, 420);
  rim.addColorStop(0, wh('rgba(120,200,255,0)'));
  rim.addColorStop(0.55, wh('rgba(120,200,255,0.8)'));
  rim.addColorStop(1, wh('rgba(120,200,255,0.12)'));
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
  ctx.globalCompositeOperation = 'lighter';
  const shoulder = ctx.createRadialGradient(414, 340, 4, 414, 340, 96);
  shoulder.addColorStop(0, wh('rgba(90,170,235,0.30)'));
  shoulder.addColorStop(1, wh('rgba(90,170,235,0)'));
  ctx.fillStyle = shoulder;
  ctx.beginPath();
  ctx.arc(410, 344, 96, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  // 头发高光
  ctx.strokeStyle = wh('rgba(150,210,255,0.4)');
  ctx.lineWidth = 1.4;
  ctx.beginPath();
  ctx.arc(322, 252, 33, -Math.PI * 0.6, Math.PI * 0.1);
  ctx.stroke();

  ctx.restore();
}

/**
 * 人物头上的操作员铭牌：「一人一屏」场景需要一眼看到当前登录的是谁。
 * 画成「头像 + 大字号账号名 + 权益等级 / 设备绑定」，悬在头顶上方并用细线指向人物。
 */
function drawOperatorBadge(
  ctx: CanvasRenderingContext2D,
  alpha: number,
  ambient: SceneAmbient,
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
  const y = 151;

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
  plate.addColorStop(0, wh('rgba(18,32,52,0.96)'));
  plate.addColorStop(1, wh('rgba(6,12,22,0.96)'));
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
  const tierColor = tier === '高级用户' || tier === '管理员'
    ? wh('rgba(255,200,97,0.95)')
    : wh('rgba(148,170,200,0.85)');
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
  deskGrad.addColorStop(0, wh('rgba(20,28,42,0.95)'));
  deskGrad.addColorStop(1, wh('rgba(4,7,12,1)'));
  ctx.fillStyle = deskGrad;
  ctx.fillRect(0, 470, VW, VH - 470);

  ctx.strokeStyle = wh('rgba(120,180,240,0.10)');
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(0, 470);
  ctx.lineTo(VW, 470);
  ctx.stroke();

  // 键盘
  ctx.fillStyle = wh('rgba(12,18,28,0.95)');
  roundRect(ctx, 470, 486, 232, 30, 5);
  ctx.fill();
  ctx.strokeStyle = wh('rgba(90,140,200,0.25)');
  ctx.stroke();
  ctx.fillStyle = wh('rgba(120,170,220,0.25)');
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
  ctx.strokeStyle = wh('rgba(90,130,180,0.08)');
  ctx.lineWidth = 1;
  for (let x = 96; x < VW; x += 152) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, 470);
    ctx.stroke();
  }

  // 浮尘光点
  ctx.globalCompositeOperation = 'lighter';
  for (let i = 0; i < 26; i += 1) {
    const phase = i * 1.7;
    const px = 80 + ((i * 173) % 1100) + Math.sin(t * 0.28 + phase) * 18;
    const py = 90 + ((i * 97) % 330) + Math.cos(t * 0.22 + phase) * 14;
    const radius = 0.8 + (i % 3) * 0.7;
    ctx.fillStyle = i % 4 === 0 ? wh('rgba(139,124,255,0.45)') : wh('rgba(120,200,255,0.38)');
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
  ctx.globalCompositeOperation = 'lighter';
  ctx.fillStyle = grads.screenGlow;
  ctx.fillRect(0, 0, VW, VH);
  ctx.restore();

  // 显示器
  const bezel = 9;
  ctx.fillStyle = wh('#0b1119');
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
  ctx.fillStyle = wh('#080d15');
  ctx.fillRect(MONITOR.x + MONITOR.w / 2 - 16, MONITOR.y + MONITOR.h + bezel, 32, 58);
  ctx.beginPath();
  ctx.ellipse(MONITOR.x + MONITOR.w / 2, MONITOR.y + MONITOR.h + bezel + 60, 62, 9, 0, 0, Math.PI * 2);
  ctx.fill();

  ctx.save();
  ctx.globalAlpha = alpha * screenAlpha;
  drawMonitorScreen(ctx, MONITOR, t, data);
  ctx.restore();

  // 屏幕边缘高光
  ctx.strokeStyle = wh('rgba(140,210,255,0.35)');
  ctx.lineWidth = 1;
  roundRect(ctx, MONITOR.x - 1, MONITOR.y - 1, MONITOR.w + 2, MONITOR.h + 2, 6);
  ctx.stroke();

  // 桌面 / 人物
  drawDesk(ctx, alpha);

  // 屏幕在桌面上的反光
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
  const deskGlow = ctx.createRadialGradient(
    MONITOR.x + MONITOR.w / 2, 474, 10,
    MONITOR.x + MONITOR.w / 2, 474, 360,
  );
  deskGlow.addColorStop(0, wh('rgba(80,180,240,0.20)'));
  deskGlow.addColorStop(1, wh('rgba(80,180,240,0)'));
  ctx.fillStyle = deskGlow;
  ctx.fillRect(MONITOR.x - 240, 466, MONITOR.w + 480, VH - 466);
  ctx.restore();

  drawPerson(ctx, alpha);
  drawOperatorBadge(ctx, alpha, ambient);
  drawRoomAtmosphere(ctx, t, alpha);

  // 从屏幕流向人物的数据粒子
  ctx.save();
  ctx.globalCompositeOperation = 'lighter';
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
): void {
  const rect = monitorRectAt(p);

  // 大屏底板淡出
  ctx.save();
  ctx.globalAlpha = 1 - smoothstep(0.05, 0.85, p);
  drawBackdrop(ctx, grads);
  ctx.restore();

  // 房间淡入
  drawSceneB(ctx, t, grads, smoothstep(0.12, 0.75, p), 0, data, ambient);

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
    drawSceneAContent(ctx, t, grads, state, data, ambient);
    ctx.restore();
  }

  // 显示器内逐步换成清晰版 K 线界面
  const screenAlpha = smoothstep(0.5, 0.98, p);
  if (screenAlpha > 0) {
    ctx.save();
    ctx.globalAlpha = screenAlpha;
    drawMonitorScreen(ctx, rect, t, data);
    ctx.restore();
  }
}

export interface AgentTradingSceneProps {
  className?: string;
  /** 当前登录账号名（平台模式取 display_name/username）；缺省显示「访客」。 */
  operatorName?: string;
  /** 权益等级：注册版 → 高级用户、试用版 → 试用用户、管理员；缺省「本地账户」。 */
  operatorTier?: string;
  /** 一人一电脑绑定状态（如「本机已绑定 · A1B2」）。 */
  operatorBinding?: string;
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
}: AgentTradingSceneProps) {
  const [wrapRef, inView] = useInViewport<HTMLDivElement>({ rootMargin: '240px' });
  /** 亮/暗主题：canvas 内所有颜色由 `applySceneTheme` 统一切换。 */
  const { resolvedTheme } = useTheme();
  const isLight = resolvedTheme === 'light';
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  /** 行情快照放在 ref 里：rAF 闭包每帧读取，数据刷新不重建动画循环。 */
  const sceneDataRef = useRef<SceneData>(DEMO_SCENE);
  /** 静态降级（reduced-motion）下，数据更新后主动补画一帧。 */
  const redrawRef = useRef<(() => void) | null>(null);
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
          temperature: hub.weather.temperature,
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
      lastTimestamp: 0,
    };

    const layout = { scale: 1, offsetX: 0, offsetY: 0, dpr: 1 };
    /** 静态降级（reduced-motion / 未进入视口）时，resize 需要重画，否则清屏后留白。 */
    let staticMode = false;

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
      vignette.addColorStop(0, wh('rgba(0,0,0,0)'));
      vignette.addColorStop(1, wh('rgba(0,0,0,0.55)'));
      ctx.fillStyle = vignette;
      ctx.fillRect(0, 0, canvas.width, canvas.height);
    };

    const drawStaticFrame = () => {
      clearCanvas();
      applyBaseTransform();
      drawSceneA(ctx, 6.2, grads, state, sceneDataRef.current, ambientRef.current);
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

    const reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;

    const render = (timestamp: number) => {
      const cycle = (timestamp / 1000) % LOOP_SECONDS;
      const dt = state.lastTimestamp
        ? Math.min(0.06, (timestamp - state.lastTimestamp) / 1000)
        : 0.016;
      state.lastTimestamp = timestamp;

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

      clearCanvas();
      applyBaseTransform();

      const data = sceneDataRef.current;
      if (p <= 0.001) {
        drawSceneA(ctx, cycle, grads, state, data, ambientRef.current);
      } else if (p >= 0.999) {
        drawSceneB(ctx, cycle, grads, 1, 1, data, ambientRef.current);
      } else {
        drawTransition(ctx, cycle, grads, state, p, data, ambientRef.current);
      }

      paintVignette();
    };

    resize();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(resize);
    observer?.observe(canvas);

    if (reducedMotion || !inView) {
      staticMode = true;
      drawStaticFrame();
      return () => {
        redrawRef.current = null;
        observer?.disconnect();
      };
    }

    let frame = 0;
    const tick = (timestamp: number) => {
      if (document.visibilityState === 'visible') render(timestamp);
      frame = window.requestAnimationFrame(tick);
    };
    frame = window.requestAnimationFrame(tick);

    return () => {
      redrawRef.current = null;
      window.cancelAnimationFrame(frame);
      observer?.disconnect();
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
        });
        if (cancelled) return;
        const bars = response.periods.find((item) => item.period === 'day')?.bars ?? [];
        const scene = barsToScene(bars, response.stockCode, response.stockName);
        if (!scene) return;
        sceneDataRef.current = scene;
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

  const displayName = ambient.operator;
  const tier = ambient.tier;
  const hubStatusText = reasoningHubStatusLabel(ambient.link);
  const hubDotClass = ambient.link === 'online'
    ? 'bg-emerald-400'
    : ambient.link === 'offline'
      ? 'bg-rose-400'
      : 'bg-amber-400';
  const weatherText = ambient.weather
    ? `${ambient.weather.label} ${ambient.weather.temperature}°C · ${ambient.weather.posture || '情绪中性'}`
    : ambient.weatherDisabled ? '天气 · 已停用' : '天气 · 待接入';
  const spiderText = ambient.spider === 'ready'
    ? '蜘蛛 · OHLC 已推送'
    : ambient.spider === 'running'
      ? '蜘蛛 · 抓取中'
      : ambient.spider === 'error'
        ? '蜘蛛 · 抓取失败'
        : '蜘蛛 · 待订阅';

  return (
    <div
      ref={wrapRef}
      className={`relative mb-2 w-full overflow-hidden rounded-xl border border-border/45 bg-background/40 ${className ?? ''}`}
    >
      <canvas
        ref={canvasRef}
        role="img"
        aria-label="智能体盯盘大屏：实时 K 线走势与多因子 agent 协同推理过程的可视化动画"
        className="block aspect-[1280/560] max-h-[560px] min-h-[220px] w-full"
      />

      {/* 常驻叠层：账号铭牌 + 中枢/天气/爬虫状态（不遮挡交互，纯展示） */}
      <div className="pointer-events-none absolute bottom-8 right-3 flex flex-col items-end gap-1.5">
        <div className="flex flex-wrap items-center justify-end gap-1.5 text-[10px]">
          <span className="inline-flex items-center gap-1 rounded-full border border-border/40 bg-background/70 px-2 py-0.5 text-muted-foreground backdrop-blur">
            <span className={`h-1.5 w-1.5 rounded-full ${hubDotClass}`} />
            推理中枢 · {hubStatusText}
          </span>
          <span className="rounded-full border border-border/40 bg-background/70 px-2 py-0.5 text-muted-foreground backdrop-blur">
            {weatherText}
          </span>
          <span className="rounded-full border border-border/40 bg-background/70 px-2 py-0.5 text-muted-foreground backdrop-blur">
            {spiderText}
          </span>
        </div>

        <div className="flex items-center gap-2 rounded-xl border border-border/50 bg-background/80 px-2.5 py-1.5 shadow-sm backdrop-blur">
          <span className="flex h-8 w-8 items-center justify-center rounded-full bg-primary/15 text-sm font-bold text-primary">
            {(displayName.slice(0, 1) || '访').toUpperCase()}
          </span>
          <div className="leading-tight">
            <div className="flex items-baseline gap-1.5">
              <span className="text-xl font-bold leading-tight text-foreground">{displayName}</span>
              <span className={`text-sm font-semibold ${
                tier === '高级用户' || tier === '管理员'
                  ? 'text-amber-600 dark:text-amber-300'
                  : 'text-muted-foreground'
              }`}>
                {tier}
              </span>
            </div>
            <div className="text-[10px] text-muted-foreground">{ambient.binding}</div>
          </div>
        </div>
      </div>
    </div>
  );
}
