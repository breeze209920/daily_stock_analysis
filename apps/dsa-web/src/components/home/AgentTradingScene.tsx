import { useEffect, useMemo, useRef, useState, type ChangeEvent, type MouseEvent, type ReactNode } from 'react';
import { useTheme } from 'next-themes';

import { klineApi, type KLineBar } from '../../api/kline';
import type { AgentStatus, MonitorAgentRun } from '../../api/monitorAgents';
import { useMonitorAgents } from '../../hooks/useMonitorAgents';
import { AcceptanceConsole } from './AcceptanceConsole';
import { AgentSkillConsole } from './AgentSkillConsole';
import { formatForecastTextFromRun, forecastFromRun } from './agentSceneData';

export { forecastFromRun } from './agentSceneData';
import {
  reasoningHubStatusLabel,
  useOptionalReasoningHub,
} from '../../contexts/ReasoningHubContext';
import { useInViewport } from '../../hooks/useInViewport';
import { uiText } from '../../i18n/translate';
import {
  HUB_ROUTES,
  HUB_ROUTE_GROUPS,
  hubRouteStatusLabel,
  type HubRouteStatus,
} from './hubRoutes';
import { useHubRouteStatus, type HubRouteStatusValue } from './useHubRouteStatus';
import {
  BIAS_CHAR,
  SKILLS,
  VH,
  VW,
  applySceneTheme,
  buildDemoCandles,
  buildGradients,
  clientToVirtual,
  drawScene,
  hitTestAgent,
  hitTestRoute,
  hitTestTab,
  paintVignette,
  type Gradients,
  type HubView,
  type SceneAgentView,
  type SceneAmbient,
  type SceneData,
  type SceneInput,
  type SceneRouteView,
  type SkillState,
} from './agentSceneRenderer';

/**
 * 首页常驻「AGENT SKILLS · 实时推理中枢」大屏。
 *
 * 重构后的形态（一人一桌一电脑 = 唯一原型）：
 * - 桌子 / 人物 / 一台显示器常驻，不再有 27s 的「全屏大屏 ↔ 房间」镜头推拉。
 * - 显示器本身就是中枢：左侧是**系统真实路由接口矩阵**（点击跳转对应前端路由），
 *   右侧是系统核心（在线率 / 中枢 WS / Agent / 行情 / 共识分数）+ 迷你行情；
 *   顶部 tab 可切到 9 个 Agent 推理单元环（点击节点打开单元详情页）。
 * - 「总动画」是一条连续、低频、语义化的巡检：呼吸、扫描光带、逐节点点亮、
 *   数据粒子从屏幕汇向操作员、数据变化闪入；不产生 React 每帧 setState。
 *
 * 数据：K 线优先真实上证指数日线；Agent 链路走 useMonitorAgents；中枢长连接走
 * ReasoningHubContext；路由接口连通性走 useHubRouteStatus。任一上游失败都静默降级，
 * 不阻塞首页其它模块，也不把演示数据冒充真实行情。
 *
 * 性能 / 兼容：单 rAF、渐变只建一次、DPR≤2、主题双色板、reduced-motion 只画静态帧、
 * 离开视口 / 隐藏标签页显式停帧、jsdom 无 2D 上下文直接返回。
 */

const INDEX_CODE = 'SH000001';
const INDEX_NAME = '上证指数';
const INDEX_REFRESH_MS = 60_000;
const OPERATOR_FALLBACK = '访客';
const TIER_FALLBACK = '本地账户';
const BINDING_FALLBACK = '未绑定设备';

const WEATHER_LABELS: Record<string, string> = {
  sunny: '晴', cloudy: '多云', rain: '雨', storm: '风暴',
};

const DEMO_SCENE: SceneData = {
  code: INDEX_CODE,
  name: INDEX_NAME,
  subtitle: '1D · 演示合成',
  realData: false,
  sourceLabel: '演示数据 · SIMULATED STREAM',
  candles: buildDemoCandles(96),
  forecast: null,
};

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

const AGENT_STATUS_DOT: Record<AgentStatus, string> = {
  ok: 'bg-emerald-500',
  insufficient: 'bg-amber-500',
  skipped: 'bg-slate-400',
  error: 'bg-rose-500',
  timeout: 'bg-orange-500',
  tripped: 'bg-fuchsia-500',
};

function logNoteOf(
  key: string, status: AgentStatus, score: number | null, notes: string[], elapsedMs: number,
): string {
  const head = notes.find((note) => Boolean(note?.trim()));
  if (head) return head.length > 46 ? `${head.slice(0, 45)}…` : head;
  return `${key} · ${statusTextOf(status)} · 分数 ${score == null ? '—' : score.toFixed(0)} · ${elapsedMs.toFixed(0)}ms`;
}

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
    consensus: run.consensus ? { score: run.consensus.score, bias: run.consensus.bias } : null,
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

/** 把接口返回的 KLineBar[] 映射成画布 Candle[]，成交量按区间最大值归一。 */
export function barsToScene(
  bars: KLineBar[],
  stockCode?: string,
  stockName?: string,
  dataSource?: string,
): SceneData | null {
  const raw: Array<{ candle: SceneData['candles'][number]; date: string; order: number }> = [];
  let asOfDate = '';
  for (const [order, bar] of bars.entries()) {
    if (
      typeof bar.open !== 'number' || !Number.isFinite(bar.open)
      || typeof bar.high !== 'number' || !Number.isFinite(bar.high)
      || typeof bar.low !== 'number' || !Number.isFinite(bar.low)
      || typeof bar.close !== 'number' || !Number.isFinite(bar.close)
    ) continue;
    if (
      Math.min(bar.open, bar.high, bar.low, bar.close) <= 0
      || bar.high < Math.max(bar.open, bar.close)
      || bar.low > Math.min(bar.open, bar.close)
      || bar.high < bar.low
    ) continue;

    const date = String(bar.date || '').slice(0, 10);
    const parsedDate = /^\d{4}-\d{2}-\d{2}$/.test(date) ? Date.parse(`${date}T00:00:00Z`) : NaN;
    const validDate = Number.isFinite(parsedDate) && new Date(parsedDate).toISOString().slice(0, 10) === date
      ? date : '';
    if (validDate) asOfDate = validDate > asOfDate ? validDate : asOfDate;
    const volume = typeof bar.volume === 'number' && Number.isFinite(bar.volume) && bar.volume > 0
      ? bar.volume : 0;
    raw.push({ candle: { o: bar.open, h: bar.high, l: bar.low, c: bar.close, v: volume }, date: validDate, order });
  }
  if (raw.length === 0) return null;
  // The canvas has no date axis, so preserve the same chronological contract as the K-line chart.
  // Keep undated legacy bars after dated data, retaining their input order.
  raw.sort((a, b) => Number(!a.date) - Number(!b.date)
    || (a.date && b.date ? a.date.localeCompare(b.date) : a.order - b.order));
  const maxVolume = Math.max(...raw.map(({ candle }) => candle.v), 1);
  return {
    code: stockCode || INDEX_CODE,
    name: stockName || INDEX_NAME,
    subtitle: '1D · 日线',
    realData: true,
    asOfDate: asOfDate || undefined,
    sourceLabel: `日线来源 · ${dataSource?.trim() || '未标注'} · 截至 ${asOfDate || '日期未知'}`,
    candles: raw.map(({ candle }) => ({ ...candle, v: candle.v / maxVolume })),
    forecast: null,
  };
}

function toRouteView(value: HubRouteStatusValue): SceneRouteView {
  return {
    statuses: value.statuses,
    latencyMs: value.latencyMs,
    summary: value.summary,
    checkedAt: value.checkedAt,
    loading: value.loading,
    staticMode: value.staticMode,
  };
}

const STATUS_TONE: Record<HubRouteStatus, string> = {
  ok: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-300',
  degraded: 'border-rose-500/40 bg-rose-500/10 text-rose-600 dark:text-rose-300',
  offline: 'border-rose-500/40 bg-rose-500/10 text-rose-600 dark:text-rose-300',
  auth: 'border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-300',
  registered: 'border-violet-500/40 bg-violet-500/10 text-violet-600 dark:text-violet-300',
  unknown: 'border-border/50 bg-background/50 text-muted-foreground',
};

/** 工作台中的 DOM 路由矩阵：和画布同源数据，键盘可达，点击行查看接口探测详情。 */
function HubRouteMatrix({
  value,
  selectedKey,
  onSelectRoute,
}: {
  value: HubRouteStatusValue;
  selectedKey: string | null;
  onSelectRoute: (key: string | null) => void;
}) {
  const summary = value.summary;
  return (
    <section data-testid="scene-hub-route-matrix" className="rounded-lg border border-border/50 bg-card/40 p-2">
      <div className="mb-1.5 flex flex-wrap items-center gap-x-3 gap-y-1">
        <h3 className="text-labelToken font-semibold text-foreground">路由接口 · 中枢打通状态</h3>
        <span className="text-caption text-muted-foreground">
          {value.staticMode ? '静态部署 · 仅登记接口'
            : value.loading ? '正在探测…'
              : summary.hasResult
                ? `${summary.total} 条路由 · 探测 ${summary.probed} · 在线 ${summary.online} · 异常 ${summary.degraded + summary.offline}`
                : '等待首次探测'}
        </span>
        <button
          type="button"
          data-testid="scene-hub-route-refresh"
          disabled={value.staticMode || value.loading}
          onClick={value.refresh}
          className="ml-auto rounded border border-border/60 px-1.5 py-0.5 text-caption text-muted-foreground transition-colors hover:text-foreground disabled:opacity-40"
        >
          重新探测
        </button>
      </div>
      <div className="space-y-1">
        {HUB_ROUTE_GROUPS.map((group) => (
          <div key={group.key}>
            <p className="mb-0.5 text-caption font-semibold text-muted-foreground">{group.label}</p>
            <div className="grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
              {HUB_ROUTES.filter((route) => route.group === group.key).map((route) => {
                const status = value.statuses[route.key] ?? (route.probe ? 'unknown' : 'registered');
                const latency = value.latencyMs[route.key];
                return (
                  <div
                    key={route.key}
                    data-testid={`scene-hub-route-${route.key}`}
                    data-hub-route-row=""
                    className="flex items-center gap-1.5 rounded border border-border/40 bg-background/40 px-1.5 py-1"
                  >
                    <button
                      type="button"
                      onClick={() => onSelectRoute(selectedKey === route.key ? null : route.key)}
                      title={`${route.hint} · ${route.endpoint}`}
                      className="min-w-0 shrink-0 truncate text-left text-labelToken font-semibold text-foreground underline-offset-2 hover:underline"
                    >
                      {route.label}
                    </button>
                    <span className="min-w-0 flex-1 truncate font-mono text-microToken text-muted-foreground" data-tooltip={route.endpoint}>
                      {route.endpoint}
                    </span>
                    <span className={`shrink-0 rounded border px-1 py-0.5 text-microToken ${STATUS_TONE[status]}`}>
                      {hubRouteStatusLabel(status)}{latency != null && status !== 'unknown' ? ` ${latency}ms` : ''}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        ))}
      </div>
      {selectedKey ? (() => {
        const detail = HUB_ROUTES.find((route) => route.key === selectedKey);
        if (!detail) return null;
        const status = value.statuses[detail.key] ?? (detail.probe ? 'unknown' : 'registered');
        const latency = value.latencyMs[detail.key];
        return (
          <div data-testid="scene-hub-route-detail" className="mt-1.5 rounded border border-primary/30 bg-background/60 px-2 py-1.5 text-microToken text-muted-foreground">
            <span className="font-semibold text-foreground">{detail.label}</span>
            <span className="mx-1.5">·</span>
            <span>{detail.hint}</span>
            <span className="mx-1.5">·</span>
            <span className="font-mono">{detail.path}</span>
            <span className="mx-1.5">·</span>
            <span className="font-mono">{detail.endpoint}</span>
            {detail.probe ? <><span className="mx-1.5">·</span><span>探测 {detail.probe}</span></> : null}
            <span className="mx-1.5">·</span>
            <span>{hubRouteStatusLabel(status)}{latency != null && status !== 'unknown' ? ` ${latency}ms` : ''}</span>
          </div>
        );
      })() : null}
      <p className="mt-1.5 text-microToken text-muted-foreground">
        节点颜色来自对应主接口的轻量 GET 探测；「已登记」表示该路由无轻量 GET，只登记不探测。
        点击名称查看接口与探测详情；功能入口统一由左侧主导航与工具台提供。
      </p>
    </section>
  );
}

export interface AgentTradingSceneProps {
  className?: string;
  /** 当前登录账号名；缺省显示「访客」。 */
  operatorName?: string;
  /** 权益等级；缺省「本地账户」。 */
  operatorTier?: string;
  /** 一人一电脑绑定状态。 */
  operatorBinding?: string;
  /** 折叠工作台内容（中枢/天气、系统控制等）。 */
  workbench?: ReactNode;
  /** 工作台展开态；由页面持有。缺省组件内部管理。 */
  workbenchOpen?: boolean;
  onToggleWorkbench?: () => void;
}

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
  const [dockerOpen, setDockerOpen] = useState(false);
  const [agentPage, setAgentPage] = useState<string | null>(null);
  /** 工作台中选中的路由详情键：中枢只做接口状态监视，不与主导航/工具台重复承担页面跳转。 */
  const [selectedRouteKey, setSelectedRouteKey] = useState<string | null>(null);
  /** 显示器当前视图：路由中枢（默认）/ Agent 链路。只切内容，不切整个场景。 */
  const [hubView, setHubView] = useState<HubView>('routes');
  const { resolvedTheme } = useTheme();
  const isLight = resolvedTheme === 'light';
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const agents = useMonitorAgents(INDEX_CODE);
  const hub = useOptionalReasoningHub();
  const routeStatus = useHubRouteStatus();

  const sceneDataRef = useRef<SceneData>(DEMO_SCENE);
  const agentViewRef = useRef<SceneAgentView | null>(null);
  const routeViewRef = useRef<SceneRouteView>(toRouteView(routeStatus));
  const hubViewRef = useRef<HubView>(hubView);
  const redrawRef = useRef<(() => void) | null>(null);

  const ambient: SceneAmbient = useMemo(() => ({
    operator: operatorName?.trim() || OPERATOR_FALLBACK,
    tier: operatorTier?.trim() || TIER_FALLBACK,
    binding: operatorBinding?.trim() || BINDING_FALLBACK,
    link: hub?.status ?? 'offline',
    // 后端 / 静态兜底可能返回一个空对象；字段全空时按「无天气」处理，
    // 否则画布会渲染出 `undefined · ` 这种脏文案。
    weather: (() => {
      const snapshot = hub?.weather;
      if (!snapshot) return null;
      const label = WEATHER_LABELS[snapshot.status] ?? snapshot.status ?? '';
      const posture = snapshot.global_context?.posture_label ?? snapshot.description ?? '';
      const temperature = snapshot.temperature ?? null;
      if (!label && !posture && temperature == null) return null;
      return { label: label || '天气', temperature, posture };
    })(),
    weatherDisabled: hub?.capabilities?.weatherEnabled === false,
  }), [hub, operatorName, operatorTier, operatorBinding]);
  const ambientRef = useRef<SceneAmbient>(ambient);

  useEffect(() => {
    ambientRef.current = ambient;
    redrawRef.current?.();
  }, [ambient]);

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
    routeViewRef.current = toRouteView(routeStatus);
    // 静态降级下补一帧；动态模式由 rAF 自然取到，不产生 React 每帧 setState。
    redrawRef.current?.();
  }, [routeStatus]);

  useEffect(() => {
    hubViewRef.current = hubView;
    redrawRef.current?.();
  }, [hubView]);

  /**
   * 单一 rAF 引擎：连续时钟，不循环切场景。
   * 数据签名变化才闪入一次；巡检高亮按真实路由数量轮转。
   */
  useEffect(() => {
    const canvas = canvasRef.current;
    const wrap = wrapRef.current;
    if (!canvas || !wrap) return undefined;
    const ctx = canvas.getContext('2d');
    if (!ctx) return undefined;

    applySceneTheme(isLight);
    const grads: Gradients = buildGradients(ctx);
    const layout = { scale: 1, offsetX: 0, offsetY: 0, dpr: 1 };
    let staticMode = false;
    let clock = 0;
    let lastFrameTs = 0;
    let lastDataSig = '';
    let flash = 0;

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

    const composeInput = (t: number): SceneInput => {
      const data = sceneDataRef.current;
      const routes = routeViewRef.current;
      const sig = [
        data.code, data.realData ? 'real' : 'demo', data.candles.length,
        data.candles[data.candles.length - 1]?.c ?? 0, data.forecast?.c ?? 0,
        routes.checkedAt ?? 0, routes.summary.online,
        hubViewRef.current,
      ].join('|');
      if (sig !== lastDataSig) {
        lastDataSig = sig;
        flash = 1;
      }
      return {
        t,
        data,
        ambient: ambientRef.current,
        agents: agentViewRef.current,
        routes,
        view: hubViewRef.current,
        focus: Math.floor(t / 1.8) % HUB_ROUTES.length,
        flash,
      };
    };

    const drawStaticFrame = () => {
      clearCanvas();
      applyBaseTransform();
      drawScene(ctx, grads, composeInput(clock));
      paintVignette(ctx, canvas);
    };
    redrawRef.current = () => {
      if (staticMode) drawStaticFrame();
    };

    const resize = () => {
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

    const motionQuery = window.matchMedia?.('(prefers-reduced-motion: reduce)') ?? null;
    let reducedMotion = motionQuery?.matches ?? false;

    const render = (timestamp: number) => {
      const elapsed = lastFrameTs ? (timestamp - lastFrameTs) / 1000 : 0.016;
      lastFrameTs = timestamp;
      const dt = Math.min(0.06, Math.max(0, elapsed));
      clock += dt;
      flash = Math.max(0, flash - dt * 1.4);

      clearCanvas();
      applyBaseTransform();
      drawScene(ctx, grads, composeInput(clock));
      paintVignette(ctx, canvas);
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
      if (!running) return;
      render(timestamp);
      frame = window.requestAnimationFrame(tick);
    };
    const startLoop = () => {
      if (running || staticMode || reducedMotion || !inView) return;
      if (document.visibilityState === 'hidden') return;
      running = true;
      lastFrameTs = 0;
      frame = window.requestAnimationFrame(tick);
    };
    const syncPlayback = () => {
      if (staticMode || reducedMotion || !inView || document.visibilityState === 'hidden') stopLoop();
      else startLoop();
    };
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
        const daily = response.periods.find((item) => item.period === 'day');
        const scene = barsToScene(
          daily?.bars ?? [],
          response.stockCode,
          response.stockName,
          daily?.dataSource,
        );
        if (!scene) return;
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
    : ambient.link === 'offline' ? 'bg-rose-400' : 'bg-amber-400';

  const agentSummary = agents.run?.summary ?? null;
  const forecastText = formatForecastTextFromRun(agents.run);
  const agentHeadline = agents.disabled
    ? 'Agent 已停用'
    : agentSummary ? `Agent ${agentSummary.ok}/${agentSummary.total} 正常`
      : agents.loading ? 'Agent 加载中…' : 'Agent 暂无结果';
  const workbenchVisible = workbenchOpen ?? dockerOpen;
  const toggleWorkbench = () => {
    if (onToggleWorkbench) onToggleWorkbench();
    else setDockerOpen((prev) => !prev);
  };
  const openWorkbench = () => {
    if (workbenchVisible) return;
    toggleWorkbench();
  };

  const focusedSkill = agentPage ? SKILLS.find((skill) => skill.key === agentPage) ?? null : null;
  const focusedOutput = agentPage
    ? agents.run?.agents.find((output) => output.key === agentPage) ?? null : null;
  const focusedDescriptor = agentPage
    ? agents.run?.registry.find((item) => item.key === agentPage) ?? null : null;
  const focusedEnabled = focusedDescriptor?.enabled ?? focusedOutput?.status !== 'skipped';
  const focusedFeatures = focusedOutput
    ? Object.entries(focusedOutput.features).filter(([, value]) => (
        typeof value === 'number' || typeof value === 'string' || typeof value === 'boolean'
      ))
    : [];

  /** 点击命中：tab 切视图 / 路由节点打开工作台接口详情 / Agent 节点开单元页。 */
  const handleCanvasClick = (event: MouseEvent<HTMLCanvasElement>) => {
    const point = clientToVirtual(event.clientX, event.clientY, event.currentTarget);
    if (!point) return;
    const tab = hitTestTab(point.vx, point.vy);
    if (tab) {
      setHubView(tab);
      return;
    }
    if (hubViewRef.current === 'routes') {
      const index = hitTestRoute(point.vx, point.vy);
      if (index != null) {
        setSelectedRouteKey(HUB_ROUTES[index].key);
        openWorkbench();
      }
      return;
    }
    const index = hitTestAgent(point.vx, point.vy);
    if (index != null) setAgentPage(SKILLS[index].key);
  };

  /** 键盘等价入口：选择路由 = 画布点击路由节点（选中详情并展开工作台） */
  const handleKeyboardRouteSelect = (event: ChangeEvent<HTMLSelectElement>) => {
    const key = event.target.value;
    if (!key) return;
    setSelectedRouteKey(key);
    openWorkbench();
  };
  /** 键盘等价入口：选择 Agent 单元 = 画布点击 Agent 节点（打开单元详情） */
  const handleKeyboardAgentSelect = (event: ChangeEvent<HTMLSelectElement>) => {
    const key = event.target.value;
    if (!key) return;
    setAgentPage(key);
  };

  const handleCanvasMove = (event: MouseEvent<HTMLCanvasElement>) => {
    const point = clientToVirtual(event.clientX, event.clientY, event.currentTarget);
    let hit = false;
    if (point) {
      hit = hitTestTab(point.vx, point.vy) != null
        || (hubViewRef.current === 'routes'
          ? hitTestRoute(point.vx, point.vy) != null
          : hitTestAgent(point.vx, point.vy) != null);
    }
    event.currentTarget.style.cursor = hit ? 'pointer' : '';
  };

  const routeSummaryText = routeStatus.staticMode
    ? '静态部署'
    : routeStatus.summary.hasResult
      ? `路由 ${routeStatus.summary.online}/${routeStatus.summary.probed} 在线`
      : routeStatus.loading ? '路由探测中' : '路由待探测';

  /**
   * 右上角状态条的「需要关注」态：中枢链路非在线，或路由探测出异常节点。
   * 这样用户不展开工作台也能在余光里看到系统是否带病运行（截图里 15/16 即为此态）。
   */
  const routeIssueCount = (routeStatus.summary.degraded ?? 0) + (routeStatus.summary.offline ?? 0);
  const attention = !routeStatus.staticMode
    && routeStatus.summary.hasResult
    && (ambient.link !== 'online' || routeIssueCount > 0);
  const attentionText = ambient.link !== 'online' ? hubStatusText : `异常 ${routeIssueCount}`;
  const hudTone = attention ? 'border-amber-500/45' : 'border-primary/30';
  const fullStatusText = `${hubStatusText} · ${agentHeadline} · ${routeSummaryText}`;
  // 单一状态表达：异常/离线只在同一枚胶囊右侧显示一次，避免窄屏下多枚徽标并列挤压。
  const hudStatusText = attention ? attentionText : hubStatusText;
  return (
    <div
      ref={wrapRef}
      className={`mb-3 w-full overflow-hidden rounded-xl border border-border/45 bg-background/40 ${className ?? ''}`}
    >
      <div className="relative">
        <canvas
          ref={canvasRef}
          role="img"
          aria-label={`${uiText('auto.components.1583')}${forecastText ? `。预测 ${forecastText}` : ''}`}
          className="block aspect-[1280/560] max-h-[560px] w-full"
          onClick={handleCanvasClick}
          onMouseMove={handleCanvasMove}
          onMouseLeave={(event) => { event.currentTarget.style.cursor = ''; }}
        />

        {/* 画布内交互区（视图 tab / 路由节点 / Agent 节点）的键盘等价入口：
            默认仅读屏可达，Tab 聚焦后在画布左上角显形，不干扰鼠标用户。 */}
        <div className="absolute left-2 top-2 z-40">
          <div
            data-testid="scene-keyboard-controls"
            className="sr-only focus-within:not-sr-only focus-within:flex focus-within:flex-wrap focus-within:items-center focus-within:gap-1.5 focus-within:rounded-lg focus-within:border focus-within:border-border/60 focus-within:bg-background/95 focus-within:p-2 focus-within:text-caption focus-within:shadow-lg"
          >
            <span className="font-semibold text-foreground">画布键盘操作</span>
            <button
              type="button"
              data-testid="scene-keyboard-view-routes"
              aria-pressed={hubView === 'routes'}
              onClick={() => setHubView('routes')}
              className={`rounded border px-1.5 py-0.5 transition-colors ${
                hubView === 'routes'
                  ? 'border-primary/50 bg-primary/10 text-primary'
                  : 'border-border/60 text-muted-foreground hover:text-foreground'
              }`}
            >
              路由接口视图
            </button>
            <button
              type="button"
              data-testid="scene-keyboard-view-agents"
              aria-pressed={hubView === 'agents'}
              onClick={() => setHubView('agents')}
              className={`rounded border px-1.5 py-0.5 transition-colors ${
                hubView === 'agents'
                  ? 'border-primary/50 bg-primary/10 text-primary'
                  : 'border-border/60 text-muted-foreground hover:text-foreground'
              }`}
            >
              Agent 链路视图
            </button>
            {hubView === 'routes' ? (
              <label className="flex items-center gap-1 text-muted-foreground">
                <span>查看路由</span>
                <select
                  data-testid="scene-keyboard-route-select"
                  aria-label="选择路由接口并打开探测详情"
                  value={selectedRouteKey ?? ''}
                  onChange={handleKeyboardRouteSelect}
                  className="rounded border border-border/60 bg-background px-1 py-0.5 text-caption text-foreground"
                >
                  <option value="">选择路由接口…</option>
                  {HUB_ROUTES.map((route) => (
                    <option key={route.key} value={route.key}>{route.label} · {route.path}</option>
                  ))}
                </select>
              </label>
            ) : (
              <label className="flex items-center gap-1 text-muted-foreground">
                <span>打开单元</span>
                <select
                  data-testid="scene-keyboard-agent-select"
                  aria-label="选择 Agent 单元并打开详情"
                  value={agentPage ?? ''}
                  onChange={handleKeyboardAgentSelect}
                  className="rounded border border-border/60 bg-background px-1 py-0.5 text-caption text-foreground"
                >
                  <option value="">选择 Agent 单元…</option>
                  {SKILLS.map((skill) => (
                    <option key={skill.key} value={skill.key}>{skill.label} · {skill.sub}</option>
                  ))}
                </select>
              </label>
            )}
          </div>
        </div>

        {/*
         * 右上角统一状态条：锚在画布顶部留白（显示器上沿之上的平滑背景带），
         * 与人物 / 显示器 / 键盘 / 巡检粒子完全无交集。
         * 「盯盘工作台」与「推理中枢 · 在线」合并进同一枚玻璃胶囊：少一层边框与圆角，
         * 状态点共用一组语义；异常时整条转琥珀并给出「异常 N」徽标，不必展开工作台。
         */}
        <div
          data-testid="scene-status-hud"
          className="pointer-events-none absolute right-3 top-2 z-10 flex max-w-[calc(100%-1.5rem)] items-center"
        >
          <div
            data-testid="scene-status-pill"
            className={`flex min-w-0 max-w-full items-center gap-2 rounded-full border bg-background/85 px-2.5 py-1 text-labelToken backdrop-blur-md transition-opacity duration-200 ${hudTone} ${
              workbenchVisible ? 'pointer-events-none invisible opacity-0' : 'pointer-events-auto opacity-100'
            }`}
          >
            <button
              type="button"
              data-testid="scene-workbench-open"
              aria-expanded={false}
              aria-label={`${uiText('auto.components.2629')} · ${fullStatusText}`}
              data-tooltip={fullStatusText}
              onClick={toggleWorkbench}
              className="group inline-flex min-w-0 items-center gap-1.5 text-left"
            >
              <span className="relative flex h-1.5 w-1.5 shrink-0">
                <span className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-60 ${hubDotClass}`} />
                <span className={`relative inline-flex h-1.5 w-1.5 rounded-full ${hubDotClass}`} />
              </span>
              <span className="shrink-0 font-semibold text-foreground">{uiText('auto.components.2629')}</span>
              <span className="hidden min-w-0 truncate text-muted-foreground sm:inline" data-tooltip={fullStatusText}>
                {agentHeadline} · {routeSummaryText}
              </span>
              <span className="inline-flex shrink-0 items-center gap-0.5 text-caption text-muted-foreground">
                {uiText('auto.components.1936')}
                <span aria-hidden className="transition-transform duration-300 group-hover:-translate-y-0.5">▲</span>
              </span>
            </button>

            <span aria-hidden className="h-3 w-px shrink-0 bg-border/50" />

            <button
              type="button"
              data-testid={attention ? 'scene-status-attention' : undefined}
              data-tooltip="点击展开工作台查看路由状态"
              onClick={toggleWorkbench}
              className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap text-caption text-muted-foreground transition-colors hover:text-foreground"
            >
              <span className={`h-1.5 w-1.5 rounded-full ${hubDotClass}`} />
              <span>{uiText('auto.components.1584')} {hudStatusText}</span>
            </button>
          </div>
        </div>

        {/* 工作台展开态：就地铺满同一块画布区域，不往下撑开页面 */}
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
                {hubStatusText} · {agentHeadline} · {routeSummaryText}
              </span>
              <span aria-hidden className="text-caption text-muted-foreground transition-transform duration-300 group-hover:-translate-y-0.5">▲</span>
              <span className="text-caption font-normal text-muted-foreground">{uiText('auto.components.2630')}</span>
            </button>
            <span className="ml-auto hidden text-caption text-muted-foreground sm:inline">
              {uiText('auto.components.2631')}
            </span>
          </div>

          <div className="min-h-0 flex-1 space-y-2 overflow-y-auto overscroll-contain px-3 py-2">
            {workbench ? <div>{workbench}</div> : null}

            <HubRouteMatrix
              value={routeStatus}
              selectedKey={selectedRouteKey}
              onSelectRoute={setSelectedRouteKey}
            />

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

            <AcceptanceConsole />
          </div>
        </div>

        {/* Agent 单元页：点中画布 Agent 节点后在同一块画布内切换 */}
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
                className="rounded border border-border/60 px-1.5 py-0.5 text-caption text-muted-foreground transition-colors hover:text-foreground"
              >
                {uiText('auto.components.2632')}
              </button>
              <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
                <span className={`h-1.5 w-1.5 rounded-full ${
                  focusedOutput ? AGENT_STATUS_DOT[focusedOutput.status] : 'bg-slate-400'
                }`} />
                {focusedSkill?.label ?? agentPage}
                <span className="font-mono text-caption text-muted-foreground">{agentPage}</span>
              </span>
              <span className="text-caption text-muted-foreground">
                {focusedSkill?.sub ?? ''} · {focusedOutput ? statusTextOf(focusedOutput.status) : uiText('auto.pages.433')}
              </span>
              <span className="ml-auto inline-flex items-center gap-1.5">
                <button
                  type="button"
                  data-testid="scene-agent-run"
                  disabled={agents.disabled || agents.loading}
                  onClick={() => void agents.debugAgent(agentPage)}
                  className="rounded border border-border/60 px-1.5 py-0.5 text-caption text-muted-foreground transition-colors hover:text-foreground disabled:opacity-40"
                >
                  {uiText('auto.components.2633')}
                </button>
                <button
                  type="button"
                  disabled={agents.disabled}
                  onClick={() => void agents.toggleAgent(agentPage, !focusedEnabled)}
                  className={`rounded px-1.5 py-0.5 text-caption transition-colors disabled:opacity-40 ${
                    focusedEnabled
                      ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                      : 'bg-slate-500/15 text-slate-600 dark:text-slate-300'
                  }`}
                >
                  {focusedEnabled ? '点击停用' : '点击启用'}
                </button>
              </span>
            </div>

            <div className="min-h-0 flex-1 space-y-2 overflow-y-auto overscroll-contain px-3 py-2">
              {focusedOutput ? (
                <>
                  <p className="text-caption text-muted-foreground">
                    {focusedDescriptor?.description ?? focusedSkill?.sub ?? ''}
                  </p>
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                    <div className="rounded-lg border border-border/50 bg-card/40 px-2 py-1.5">
                      <p className="text-caption text-muted-foreground">{uiText('auto.components.2634')}</p>
                      <p className="font-mono text-sm font-semibold text-foreground">
                        {focusedOutput.score == null ? '—' : focusedOutput.score.toFixed(0)}
                      </p>
                    </div>
                    <div className="rounded-lg border border-border/50 bg-card/40 px-2 py-1.5">
                      <p className="text-caption text-muted-foreground">{uiText('auto.components.764')}</p>
                      <p className="text-sm font-semibold text-foreground">
                        {BIAS_CHAR[focusedOutput.bias] ?? focusedOutput.bias}
                      </p>
                    </div>
                    <div className="rounded-lg border border-border/50 bg-card/40 px-2 py-1.5">
                      <p className="text-caption text-muted-foreground">{uiText('auto.components.270')}</p>
                      <p className="font-mono text-sm font-semibold text-foreground">
                        {focusedOutput.confidence.toFixed(2)}
                      </p>
                    </div>
                    <div className="rounded-lg border border-border/50 bg-card/40 px-2 py-1.5">
                      <p className="text-caption text-muted-foreground">{uiText('auto.pages.132')}</p>
                      <p className="font-mono text-sm font-semibold text-foreground">
                        {focusedOutput.elapsedMs.toFixed(0)}ms
                      </p>
                    </div>
                  </div>
                  {focusedOutput.notes.filter(Boolean).length > 0 ? (
                    <ul className="space-y-0.5 text-caption text-muted-foreground">
                      {focusedOutput.notes.filter(Boolean).slice(0, 5).map((note) => (
                        <li key={note}>· {note}</li>
                      ))}
                    </ul>
                  ) : null}
                  {focusedOutput.error ? (
                    <p className="text-caption text-rose-500">{uiText('auto.components.2635')}{focusedOutput.error}</p>
                  ) : null}
                  {focusedFeatures.length > 0 ? (
                    <div>
                      <p className="mb-1 text-caption font-semibold text-muted-foreground">{uiText('auto.components.2636')}</p>
                      <dl className="grid grid-cols-2 gap-x-3 gap-y-1 sm:grid-cols-3">
                        {focusedFeatures.map(([key, value]) => (
                          <div key={key} className="flex items-baseline justify-between gap-2 border-b border-border/40 pb-0.5">
                            <dt className="truncate text-caption text-muted-foreground">{key}</dt>
                            <dd className="font-mono text-caption text-foreground">
                              {typeof value === 'number' ? Number(value.toFixed(4)) : String(value)}
                            </dd>
                          </div>
                        ))}
                      </dl>
                    </div>
                  ) : null}
                </>
              ) : (
                <p className="text-labelToken text-muted-foreground">{uiText('auto.components.2637')}</p>
              )}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
