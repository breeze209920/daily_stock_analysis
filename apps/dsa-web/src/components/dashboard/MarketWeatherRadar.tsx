import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Droplets,
  Globe,
  Minus,
  Pin,
  PinOff,
  Sparkles,
  Thermometer,
  TrendingDown,
  TrendingUp,
  Wind,
} from 'lucide-react';

import type { VisibilityMode } from '../../hooks/useSmartVisibility';
import { analysisApi } from '../../api/analysis';
import { weatherApi, type MarketWeather, type NextDayForecast } from '../../api/weather';
import { systemApi } from '../../api/system';
import type { ForecastResponse } from '../../types/analysis';
import { Tooltip } from '../common';
import { NextDayMarketForecast } from './NextDayMarketForecast';
import { MarketInsightTicker } from './MarketInsightTicker';
import { uiText } from '../../i18n/translate';

interface MarketWeatherRadarProps {
  score?: number;       // 0 to 100
  trend?: 'up' | 'down' | 'flat';
  /** 显隐模式（auto/pinned-open/pinned-closed），不传则不显示控制按钮 */
  visibilityMode?: VisibilityMode;
  /** 点击显隐模式按钮：智能→锁定隐藏→锁定显示→智能 循环 */
  onToggleVisibility?: () => void;
  /** 外部触发刷新信号：值变化时清缓存并重新拉取天气/预测 */
  refreshKey?: number;
}

/** 天气数据自动刷新节奏：与页面轮询、详情区文案共用同一个常量 */
const REFRESH_INTERVAL_MS = 10 * 60 * 1000;
const REFRESH_INTERVAL_LABEL = '10 分钟';

/** 根据分数返回情绪类别 */
function getSentiment(score: number | undefined): 'greed' | 'neutral' | 'fear' | 'unknown' {
  if (score === undefined) return 'unknown';
  if (score >= 60) return 'greed';
  if (score <= 40) return 'fear';
  return 'neutral';
}

/** 情绪 → 颜色主题 (红涨绿跌) */
const SENTIMENT_THEME = {
  greed:   { arc: '#ef4444', glow: 'rgba(239,68,68,0.25)',  label: '乐观', bg: 'rgba(239,68,68,0.06)'   },
  neutral: { arc: '#a78bfa', glow: 'rgba(167,139,250,0.25)', label: '中性', bg: 'rgba(167,139,250,0.06)' },
  fear:    { arc: '#22c55e', glow: 'rgba(34,197,94,0.25)',   label: '悲观', bg: 'rgba(34,197,94,0.06)'   },
  unknown: { arc: '#64748b', glow: 'rgba(100,116,139,0.12)', label: '待分析', bg: 'transparent' },
} as const;

/** 天气状况 → 展示文案与色板；文案与后端 status 一一对应，不做猜测 */
const WEATHER_STATUS_META: Record<string, { text: string; tone: string }> = {
  sunny:  { text: '☀️ 晴',     tone: 'bg-red-500/10 text-red-500 border-red-500/25' },
  cloudy: { text: '⛅ 多云',   tone: 'bg-surface/40 text-foreground border-border/30' },
  rain:   { text: '🌧️ 雨',    tone: 'bg-green-500/10 text-green-500 border-green-500/25' },
  storm:  { text: '⛈️ 暴风雨', tone: 'bg-amber-500/10 text-amber-400 border-amber-500/25' },
};

function getWeatherStatusMeta(status?: string | null) {
  if (!status) return null;
  return WEATHER_STATUS_META[status] ?? null;
}

/** 情绪描述文字 */
function getSentimentText(score: number | undefined): string {
  if (score === undefined) return '暂无数据，请运行复盘';
  if (score >= 75) return '市场极度乐观，注意高位风险';
  if (score >= 60) return '市场情绪偏向乐观，适合持股或寻找机会';
  if (score <= 25) return '市场极度悲观，可关注超跌反弹';
  if (score <= 40) return '市场情绪低迷，建议防守为主';
  return '市场震荡，观望情绪浓厚';
}

/** 从后端 ISO 时间戳里取 HH:mm，避免受浏览器时区影响 */
function formatClock(value?: string | null): string | null {
  const match = String(value ?? '').match(/T(\d{2}:\d{2})/);
  return match ? match[1] : null;
}

/**
 * SVG 弧形仪表盘路径计算
 * 半径 r，圆心 (cx, cy)，起始角度 startAngle，终止角度 endAngle（均为角度制）
 */
function arcPath(
  cx: number, cy: number, r: number,
  startAngle: number, endAngle: number,
): string {
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const x1 = cx + r * Math.cos(toRad(startAngle));
  const y1 = cy + r * Math.sin(toRad(startAngle));
  const x2 = cx + r * Math.cos(toRad(endAngle));
  const y2 = cy + r * Math.sin(toRad(endAngle));
  const largeArc = endAngle - startAngle > 180 ? 1 : 0;
  return `M ${x1} ${y1} A ${r} ${r} 0 ${largeArc} 1 ${x2} ${y2}`;
}

/** 数字滚动动画 hook */
function useCountUp(target: number | undefined, duration = 800): number | undefined {
  const [current, setCurrent] = useState<number | undefined>(target);
  const rafRef  = useRef<number | null>(null);
  const fromRef = useRef<number>(0);
  const prevTargetRef = useRef<number | undefined>(target);

  useEffect(() => {
    // target 没变就不启动动画
    if (prevTargetRef.current === target) return;
    prevTargetRef.current = target;

    // target 变为 undefined 时，用 requestAnimationFrame 延迟更新，避免 effect 内同步 setState
    if (target === undefined) {
      const id = requestAnimationFrame(() => setCurrent(undefined));
      return () => cancelAnimationFrame(id);
    }

    const from = fromRef.current;
    if (from === target) return;

    const startTime = performance.now();

    const animate = (now: number) => {
      const elapsed = now - startTime;
      const progress = Math.min(elapsed / duration, 1);
      // easeOutCubic
      const eased = 1 - Math.pow(1 - progress, 3);
      const value = Math.round(from + (target - from) * eased);
      setCurrent(value);
      if (progress < 1) {
        rafRef.current = requestAnimationFrame(animate);
      } else {
        fromRef.current = target;
      }
    };

    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    rafRef.current = requestAnimationFrame(animate);

    return () => {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    };
  }, [target, duration]);

  return current;
}

type MetricTone = 'bullish' | 'bearish' | 'neutral' | 'warn';

const METRIC_TONE_CLASS: Record<MetricTone, string> = {
  bullish: 'text-red-500',
  bearish: 'text-green-500',
  neutral: 'text-foreground',
  warn: 'text-amber-400',
};

/** 单个指标模块：统一「图标 + 标签 + 数值」结构，避免各数据点各自堆胶囊 */
const MetricTile: React.FC<{
  icon: React.ReactNode;
  label: string;
  value: React.ReactNode;
  hint: string;
  tone?: MetricTone;
}> = ({ icon, label, value, hint, tone = 'neutral' }) => (
  <Tooltip content={hint} className="min-w-0">
    <span className="flex min-w-0 flex-col gap-0.5">
      <span className="flex items-center gap-1 text-[10px] font-medium text-muted-text/75">
        {icon}
        <span className="truncate">{label}</span>
      </span>
      <span className={`truncate font-mono text-[12px] font-semibold leading-none ${METRIC_TONE_CLASS[tone]}`}>
        {value}
      </span>
    </span>
  </Tooltip>
);

export const MarketWeatherRadar: React.FC<MarketWeatherRadarProps> = ({
  score,
  trend,
  visibilityMode = 'auto',
  onToggleVisibility,
  refreshKey,
}) => {
  const [prediction, setPrediction] = useState<ForecastResponse | null>(null);
  const [weather, setWeather] = useState<MarketWeather | null>(null);
  const [nextDayForecast, setNextDayForecast] = useState<NextDayForecast | null>(null);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  // Kronos 推理可能持续数十秒：轮询与手动刷新共用同一个在飞标记，避免重复推理
  const kronosInFlightRef = useRef(false);

  const fetchWeatherData = React.useCallback(async () => {
    try {
      const res = await weatherApi.getCurrentWeather();
      setWeather(res);
    } catch (err) {
      console.error('Failed to fetch weather', err);
    }
  }, []);

  const fetchPredictionData = React.useCallback(async () => {
    try {
      const res = await weatherApi.getNextDayForecast();
      setNextDayForecast(res);
    } catch (err) {
      console.error('Failed to fetch next-day forecast', err);
    }
  }, []);

  const fetchKronosPrediction = React.useCallback(async () => {
    if (kronosInFlightRef.current) return;
    kronosInFlightRef.current = true;
    try {
      const targetIndex = import.meta.env.VITE_MARKET_INDEX || 'sh000001';
      const predLen = Number(import.meta.env.VITE_MARKET_PRED_LEN || 3);
      const lookback = Number(import.meta.env.VITE_MARKET_LOOKBACK || 60);
      const modelType = import.meta.env.VITE_FORECAST_MODEL || 'kronos-mini';
      const sampleCount = Number(import.meta.env.VITE_FORECAST_SAMPLES || 1);

      const res = await analysisApi.forecast({
        stockCode: targetIndex,
        predLen,
        lookback,
        modelType,
        sampleCount,
      });
      if (res.success) {
        setPrediction(res);
      }
    } catch (err) {
      console.error('Failed to fetch market forecast', err);
    } finally {
      kronosInFlightRef.current = false;
    }
  }, []);

  const handleRefresh = React.useCallback(async () => {
    if (isRefreshing) return;
    setIsRefreshing(true);
    // 先清系统缓存（后端天气内存缓存），确保拉取的是最新数据而非陈旧缓存
    try { await systemApi.clearCache(); } catch { /* 清缓存失败不阻塞刷新 */ }
    await Promise.all([fetchWeatherData(), fetchPredictionData(), fetchKronosPrediction()]);
    setTimeout(() => setIsRefreshing(false), 500); // 确保动画可见
  }, [isRefreshing, fetchWeatherData, fetchPredictionData, fetchKronosPrediction]);

  const prevRefreshKey = useRef(refreshKey);
  useEffect(() => {
    if (prevRefreshKey.current !== refreshKey) {
      prevRefreshKey.current = refreshKey;
      setTimeout(() => { void handleRefresh(); }, 0);
    }
  }, [refreshKey, handleRefresh]);

  useEffect(() => {
    // 先让轻量天气卡完成首屏，再错峰请求预测与 Kronos。
    void fetchWeatherData();
    const predictionTimerId = window.setTimeout(() => {
      void fetchPredictionData();
    }, 900);
    const kronosTimerId = window.setTimeout(() => {
      void fetchKronosPrediction();
    }, 8000);

    // 大盘天报每 10 分钟自动刷新：天气 / 次日预报 / AI 3 日走势一起更新。
    // Kronos 推理较重，但 10 分钟远大于单次推理耗时，且用 in-flight 标记避免叠加请求。
    const pollId = window.setInterval(() => {
      void fetchWeatherData();
      void fetchPredictionData();
      void fetchKronosPrediction();
    }, REFRESH_INTERVAL_MS);

    // 标签页隔夜挂着再切回来时先补一次，避免看到昨天的数字
    const onVisible = () => {
      if (document.visibilityState === 'visible') {
        void fetchWeatherData();
        void fetchPredictionData();
      }
    };
    document.addEventListener('visibilitychange', onVisible);

    // 每天两个关键时点再各刷新一次（10 分钟轮询只保证「不过期」，这两个点保证「拿到新口径」）：
    //   · 15:10 —— 收盘数据落定，锚点/预测目标日切到下一个交易日
    //   · 09:30 —— 盘前研判（08:05-09:30）跑完并开盘
    const scheduled = { id: 0 };
    const armScheduledRefresh = () => {
      const now = new Date();
      const afterClose = new Date(now);
      afterClose.setHours(15, 10, 0, 0);
      const nextOpen = new Date(now.getTime() + 24 * 3600 * 1000);
      nextOpen.setHours(9, 30, 0, 0);
      const nextAt = [afterClose.getTime(), nextOpen.getTime()]
        .filter((at) => at > now.getTime())
        .sort((a, b) => a - b)[0];
      scheduled.id = window.setTimeout(() => {
        void fetchWeatherData();
        void fetchPredictionData();
        armScheduledRefresh(); // 触发后重新排下一个时点
      }, Math.max(1000, nextAt - now.getTime()));
    };
    armScheduledRefresh();

    return () => {
      window.clearTimeout(predictionTimerId);
      window.clearTimeout(kronosTimerId);
      window.clearInterval(pollId);
      window.clearTimeout(scheduled.id);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [fetchWeatherData, fetchPredictionData, fetchKronosPrediction]);

  const sentiment = getSentiment(score);
  const theme = SENTIMENT_THEME[sentiment];
  const animatedScore = useCountUp(score);

  // SVG 仪表盘参数
  const cx = 56, cy = 56, r = 44;
  const startAngle = 135, endAngle = 405; // 270° 弧度
  const totalArc = endAngle - startAngle;  // 270

  // 轨道路径（灰色底弧）
  const trackPath = arcPath(cx, cy, r, startAngle, endAngle);

  // 进度弧（基于分数）
  const progress = score !== undefined ? Math.max(0, Math.min(100, score)) / 100 : 0;
  const progressEnd = startAngle + totalArc * progress;
  const progressPath = score !== undefined
    ? arcPath(cx, cy, r, startAngle, progressEnd)
    : '';

  // 弧线总周长（用于 stroke-dasharray 动画）
  const arcLen = 2 * Math.PI * r * (totalArc / 360);

  const trendIcon = trend === 'up'
    ? <TrendingUp  className="w-3 h-3" />
    : trend === 'down'
    ? <TrendingDown className="w-3 h-3" />
    : <Minus        className="w-3 h-3" />;

  const trendColor = trend === 'up'
    ? 'text-red-500'
    : trend === 'down'
    ? 'text-green-500'
    : 'text-muted-text';

  const trendText = trend === 'up' ? '情绪回暖' : trend === 'down' ? '情绪降温' : '情绪平稳';

  const statusMeta = getWeatherStatusMeta(weather?.status);
  const globalContext = weather?.global_context ?? null;
  const updatedClock = formatClock(weather?.pool?.updated_at ?? weather?.pool?.data_ts);

  const temperature = weather?.temperature;
  const temperatureTone: MetricTone = temperature === null || temperature === undefined
    ? 'neutral'
    : temperature >= 60
      ? 'bullish'
      : temperature <= 40
        ? 'bearish'
        : 'neutral';

  const upDownRatio = weather?.factors?.up_down_ratio;
  const humidityValue = typeof upDownRatio === 'number' && Number.isFinite(upDownRatio)
    ? upDownRatio.toFixed(2)
    : '--';
  const humidityTone: MetricTone = typeof upDownRatio === 'number' && Number.isFinite(upDownRatio)
    ? (upDownRatio >= 1 ? 'bullish' : 'bearish')
    : 'neutral';

  const netInflow = weather?.factors?.net_inflow ?? null;
  const inflowTone: MetricTone = netInflow === null
    ? 'neutral'
    : netInflow.startsWith('-')
      ? 'bearish'
      : netInflow === '0亿'
        ? 'neutral'
        : 'bullish';

  /** 预警统一从天气状态、外围风险与次日预报的风险项汇总，不额外造数据 */
  const alerts = useMemo(() => {
    const items: string[] = [];
    if (weather?.status === 'storm') {
      items.push('天气：暴风雨，恐慌情绪蔓延，优先防守');
    } else if (weather?.status === 'rain') {
      items.push('天气：雨天，盘面承压，控制仓位');
    }
    if (weather?.global_context?.risk_posture === 'risk_off') {
      items.push(`外围：${weather.global_context.posture_label}，留意开盘传导`);
    }
    const forecastRisks = nextDayForecast?.explain?.risks ?? [];
    items.push(...forecastRisks);
    if (!forecastRisks.length) {
      const missing = nextDayForecast?.data_support?.missing_dimensions ?? [];
      if (missing.length) {
        items.push(`数据缺口：${missing.join('、')}（已从权重中剔除）`);
      }
    }
    return Array.from(new Set(items.filter(Boolean)));
  }, [weather, nextDayForecast]);

  return (
    <div className="relative flex flex-col gap-1.5" data-testid="market-weather-radar">
      {/* ── 顶部：交易五律滚动字幕（单行，不占用主区指标空间） ── */}
      <MarketInsightTicker />

      {/* ── 主区：仪表盘 + 天气摘要 + 指标模块（窄屏指标自动落到下一行） ── */}
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5 sm:flex-nowrap">

        {/* 仪表盘 SVG：手机 48px，桌面 56px */}
        <div className="relative h-[48px] w-[48px] flex-shrink-0 sm:h-[56px] sm:w-[56px]">
          <svg
            viewBox="0 0 112 112"
            className="w-full h-full"
            style={{ overflow: 'visible' }}
            aria-label={`市场情绪 ${animatedScore ?? '--'} / 100`}
          >
            <defs>
              <filter id="arcGlow">
                <feGaussianBlur stdDeviation="2.5" result="blur" />
                <feMerge>
                  <feMergeNode in="blur" />
                  <feMergeNode in="SourceGraphic" />
                </feMerge>
              </filter>
            </defs>
            <path d={trackPath} fill="none" stroke="rgba(128,128,128,0.15)" strokeWidth="7" strokeLinecap="round" />
            {progressPath && (
              <path
                d={progressPath}
                fill="none"
                stroke={theme.arc}
                strokeWidth="7"
                strokeLinecap="round"
                filter="url(#arcGlow)"
                style={{
                  strokeDasharray:  arcLen * progress,
                  strokeDashoffset: 0,
                  transition:       'stroke-dasharray 0.9s cubic-bezier(0.34, 1.56, 0.64, 1)',
                }}
              />
            )}
            <text x="56" y="50" textAnchor="middle" dominantBaseline="middle" fontSize="24" fontWeight="800" fontFamily="monospace" fill={theme.arc}>
              {animatedScore ?? '--'}
            </text>
            <text x="56" y="72" textAnchor="middle" fontSize="11" fontWeight="600" style={{ fill: theme.arc, opacity: 0.75 }}>
              {theme.label}
            </text>
          </svg>
        </div>

        {/* ── 天气摘要 ── */}
        <div className="flex min-w-[170px] flex-1 flex-col gap-1">
          {/* 行1：天气状况 + 外围风向 + 趋势 + 数据新鲜度 + 右侧控制 */}
          <div className="flex items-center gap-1.5 flex-wrap">
            {statusMeta && (
              <span className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-[10px] sm:text-[11px] font-semibold backdrop-blur-sm ${statusMeta.tone}`}>
                {statusMeta.text}
              </span>
            )}
            {globalContext && (
              <Tooltip content={globalContext.transmission_summary || uiText('auto.components.2526')}>
                <span
                  className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[10px] sm:text-[11px] font-semibold backdrop-blur-sm ${
                    globalContext.risk_posture === 'risk_on'
                      ? 'bg-red-500/10 text-red-500 border-red-500/25'
                      : globalContext.risk_posture === 'risk_off'
                      ? 'bg-green-500/10 text-green-500 border-green-500/25'
                      : 'bg-amber-500/10 text-amber-400 border-amber-500/25'
                  }`}
                >
                  <Globe className="h-2.5 w-2.5 sm:h-3 sm:w-3" />
                  <span>{globalContext.posture_label}</span>
                  <span className="font-mono text-[9px] opacity-80">
                    {globalContext.global_score > 0 ? '+' : ''}{globalContext.global_score.toFixed(2)}
                  </span>
                </span>
              </Tooltip>
            )}
            <span className={`flex items-center gap-0.5 text-[10px] font-medium ${trendColor}`}>
              {trend !== undefined && trendIcon}
              <span>{trendText}</span>
            </span>
            {updatedClock && (
              <span className="hidden text-[9px] font-mono text-muted-text/60 sm:inline">
                {uiText('auto.components.304')} {updatedClock}
              </span>
            )}

            {/* 右侧控制按钮组 */}
            <div className="ml-auto flex items-center gap-0.5">
              <button
                type="button"
                onClick={() => setDetailsOpen((prev) => !prev)}
                aria-label={detailsOpen ? uiText('auto.components.2527') : uiText('auto.components.2528')}
                aria-expanded={detailsOpen}
                className="flex items-center gap-0.5 rounded-md px-1 py-0.5 text-[9px] font-medium text-muted-text transition-colors hover:bg-surface/50 hover:text-foreground"
              >
                {detailsOpen ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
                <span className="hidden sm:inline">{uiText('auto.components.257')}</span>
              </button>
              {onToggleVisibility && (
                <button
                  type="button"
                  onClick={onToggleVisibility}
                  aria-label={
                    visibilityMode === 'auto'
                      ? uiText('auto.components.2518')
                      : visibilityMode === 'pinned-closed'
                        ? uiText('auto.components.2519')
                        : uiText('auto.components.2520')
                  }
                  className={`flex items-center gap-0.5 px-1.5 py-0.5 rounded-md text-[9px] font-medium transition-colors ${
                    visibilityMode === 'auto'
                      ? 'bg-primary/10 text-primary hover:bg-primary/20'
                      : visibilityMode === 'pinned-open'
                        ? 'bg-emerald-500/10 text-emerald-400 hover:bg-emerald-500/20'
                        : 'bg-amber-500/10 text-amber-400 hover:bg-amber-500/20'
                  }`}
                >
                  {visibilityMode === 'auto'
                    ? <Sparkles className="w-3 h-3" />
                    : visibilityMode === 'pinned-open'
                      ? <Pin className="w-3 h-3" />
                      : <PinOff className="w-3 h-3" />}
                  <span className="hidden sm:inline ml-0.5">
                    {visibilityMode === 'auto' ? uiText('auto.components.859') : visibilityMode === 'pinned-open' ? uiText('auto.components.860') : uiText('auto.components.861')}
                  </span>
                </button>
              )}
              {/* 刷新 — 半透明，hover 完全显示 */}
              <div className="flex items-center gap-0.5 opacity-40 hover:opacity-90 transition-opacity">
                <button
                  type="button"
                  onClick={handleRefresh}
                  disabled={isRefreshing}
                  className="p-1 rounded-md hover:bg-surface/50 text-muted-text transition-colors"
                  aria-label={uiText('auto.components.1021')}
                >
                  <svg className={`w-3.5 h-3.5 ${isRefreshing ? 'animate-spin text-primary' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                  </svg>
                </button>
              </div>
            </div>
          </div>

          {/* 行2：描述文字 — 手机单行，桌面双行；超长文案统一走 Tooltip，不用原生 title */}
          <Tooltip content={weather ? weather.description : getSentimentText(score)} className="min-w-0">
            <p className="line-clamp-1 text-[11px] font-semibold leading-snug text-foreground sm:line-clamp-2 sm:text-[13px]">
              {weather ? weather.description : getSentimentText(score)}
            </p>
          </Tooltip>
        </div>

        {/* ── 指标模块：桌面在右侧横排，窄屏落到下一行 2×2 ── */}
        <div className="order-3 grid w-full grid-cols-2 gap-x-3 gap-y-1.5 border-t border-border/20 pt-1.5 sm:order-none sm:w-auto sm:shrink-0 sm:grid-cols-4 sm:gap-3 sm:border-l sm:border-t-0 sm:pl-3 sm:pt-0">
          <MetricTile
            icon={<Thermometer className="h-2.5 w-2.5" />}
            label={uiText('auto.components.1022')}
            value={temperature === null || temperature === undefined ? '--' : `${temperature}°`}
            tone={temperatureTone}
            hint={uiText('auto.components.1023')}
          />
          <MetricTile
            icon={<Droplets className="h-2.5 w-2.5" />}
            label={uiText('auto.components.1024')}
            value={humidityValue}
            tone={humidityTone}
            hint={uiText('auto.components.1025')}
          />
          <MetricTile
            icon={<Wind className="h-2.5 w-2.5" />}
            label={uiText('auto.components.1026')}
            value={netInflow ?? '--'}
            tone={inflowTone}
            hint={uiText('auto.components.1027')}
          />
          <MetricTile
            icon={<AlertTriangle className="h-2.5 w-2.5" />}
            label={uiText('auto.components.127')}
            value={alerts.length > 0 ? `${alerts.length} 条` : '无'}
            tone={alerts.length > 0 ? 'warn' : 'neutral'}
            hint={alerts.length > 0 ? alerts.join('；') : uiText('auto.components.2529')}
          />
        </div>
      </div>

      {/* ── 次要信息折叠区：口径、外围驱动、预警明细 ── */}
      {detailsOpen && (
        <div
          className="rounded-lg border border-border/25 bg-surface/15 px-2.5 py-2 text-[10px] leading-relaxed text-muted-text"
          data-testid="market-weather-details"
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span>{uiText('auto.components.1028')}{updatedClock ?? '--'} {uiText('auto.components.1029')} {REFRESH_INTERVAL_LABEL}{uiText('auto.components.1030')}</span>
            <span>{uiText('auto.components.1031')}</span>
          </div>
          {globalContext && (
            <div className="mt-1 flex flex-wrap items-baseline gap-x-2 gap-y-1">
              <span className="font-semibold text-foreground">{uiText('auto.components.1032')}</span>
              {globalContext.drivers.length > 0 ? (
                globalContext.drivers.map((driver) => (
                  <span key={`${driver.code}-${driver.name}`} className="font-mono text-muted-text/80">
                    {driver.name} {driver.change_pct > 0 ? '+' : ''}{driver.change_pct.toFixed(2)}%
                  </span>
                ))
              ) : (
                <span className="text-muted-text/70">{uiText('auto.components.1033')}</span>
              )}
            </div>
          )}
          {globalContext?.transmission_summary && (
            <p className="mt-1 text-muted-text/80">{uiText('auto.components.1034')}{globalContext.transmission_summary}</p>
          )}
          <div className="mt-1 flex flex-wrap items-baseline gap-x-2 gap-y-1">
            <span className="font-semibold text-foreground">{uiText('auto.components.127')}</span>
            {alerts.length > 0 ? (
              alerts.map((alert) => (
                <span key={alert} className="text-amber-400/85">{alert}</span>
              ))
            ) : (
              <span className="text-muted-text/70">{uiText('auto.components.1035')}</span>
            )}
          </div>
        </div>
      )}

      {/* ── 预测区：次日预报与 AI 3 日走势合并为同一块，避免多个独立预测模组堆叠 ── */}
      <div className="mt-0.5 flex flex-col gap-1.5 border-t border-border/20 pt-2">
        <NextDayMarketForecast forecast={nextDayForecast} loading={isRefreshing} />

        {prediction?.summary && (
          <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5 text-[11px] sm:flex-nowrap sm:text-xs">
            <span className="flex items-center gap-1.5 font-semibold text-muted-text">
              <svg className="w-3.5 h-3.5 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M13 10V3L4 14h7v7l9-11h-7z" />
              </svg>
              <span className="sm:hidden">{uiText('auto.components.1036')}</span>
              <span className="hidden sm:inline">{uiText('auto.components.1037')}</span>
            </span>
            <div className="flex shrink-0 items-center gap-3 whitespace-nowrap font-mono">
              <span className={
                (prediction.summary.predChangePct ?? 0) > 0 ? 'text-red-500' :
                (prediction.summary.predChangePct ?? 0) < 0 ? 'text-green-500' : 'text-muted-text'
              }>
                {uiText('auto.components.1038')} {prediction.summary.predChangePct > 0 ? '+' : ''}{prediction.summary.predChangePct?.toFixed(2)}%
              </span>
              <span className="font-medium text-foreground">
                {uiText('auto.components.1039')} {prediction.summary.predFinalClose?.toFixed(2)}
              </span>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
