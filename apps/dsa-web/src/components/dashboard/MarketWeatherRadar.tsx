import React, { useEffect, useRef, useState } from 'react';
import { motion } from 'motion/react';
import { TrendingUp, TrendingDown, Minus, Sparkles, Pin, PinOff, Globe } from 'lucide-react';

import type { VisibilityMode } from '../../hooks/useSmartVisibility';
import { analysisApi } from '../../api/analysis';
import { weatherApi, type MarketWeather, type NextDayForecast } from '../../api/weather';
import { systemApi } from '../../api/system';
import type { ForecastResponse } from '../../types/analysis';
import { NextDayMarketForecast } from './NextDayMarketForecast';

interface MarketWeatherRadarProps {
  score?: number;       // 0 to 100
  trend?: 'up' | 'down' | 'flat';
  historyScores?: number[];  // 最近 N 次复盘情绪分数（用于迷你折线）
  children?: React.ReactNode;
  /** 显隐模式（auto/pinned-open/pinned-closed），不传则不显示控制按钮 */
  visibilityMode?: VisibilityMode;
  /** 点击显隐模式按钮：智能→锁定隐藏→锁定显示→智能 循环 */
  onToggleVisibility?: () => void;
  /** 外部触发刷新信号（如首页系统控制中心刷新按钮）：值变化时清缓存并重新拉取天气/预测 */
  refreshKey?: number;
}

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

/** 情绪描述文字 */
function getSentimentText(score: number | undefined): string {
  if (score === undefined) return '暂无数据，请运行复盘';
  if (score >= 75) return '市场极度乐观，注意高位风险';
  if (score >= 60) return '市场情绪偏向乐观，适合持股或寻找机会';
  if (score <= 25) return '市场极度悲观，可关注超跌反弹';
  if (score <= 40) return '市场情绪低迷，建议防守为主';
  return '市场震荡，观望情绪浓厚';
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

/** 迷你折线图 SVG */
const MiniSparkline: React.FC<{
  scores: number[];
  color: string;
}> = ({ scores, color }) => {
  const gradId = React.useId();
  if (scores.length < 2) return null;
  const w = 80, h = 28, pad = 2;
  const min = Math.min(...scores);
  const max = Math.max(...scores);
  const range = max - min || 1;
  const pts = scores.map((v, i) => {
    const x = pad + (i / (scores.length - 1)) * (w - pad * 2);
    const y = h - pad - ((v - min) / range) * (h - pad * 2);
    return `${x},${y}`;
  });
  const polyline = pts.join(' ');
  // 填充区域
  const fillPts = `${pad},${h - pad} ${polyline} ${w - pad},${h - pad}`;
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true" style={{ overflow: 'visible' }}>
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.22" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      <polygon points={fillPts} fill={`url(#${gradId})`} />
      <polyline
        points={polyline}
        fill="none"
        stroke={color}
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {/* 最新点高亮 */}
      {pts.length > 0 && (() => {
        const last = pts[pts.length - 1].split(',');
        return (
          <circle
            cx={parseFloat(last[0])}
            cy={parseFloat(last[1])}
            r="2.5"
            fill={color}
            fillOpacity="0.9"
          />
        );
      })()}
    </svg>
  );
};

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

export const MarketWeatherRadar: React.FC<MarketWeatherRadarProps> = ({
  score,
  trend,
  historyScores = [],
  children,
  visibilityMode = 'auto',
  onToggleVisibility,
  refreshKey,
}) => {
  const [prediction, setPrediction] = useState<ForecastResponse | null>(null);
  const [weather, setWeather] = useState<MarketWeather | null>(null);
  const [nextDayForecast, setNextDayForecast] = useState<NextDayForecast | null>(null);
  const [isRefreshing, setIsRefreshing] = useState(false);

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
    try {
      const targetIndex = import.meta.env.VITE_MARKET_INDEX || 'sh000001';
      const predLen = Number(import.meta.env.VITE_MARKET_PRED_LEN || 3);
      const lookback = Number(import.meta.env.VITE_MARKET_LOOKBACK || 60);
      const modelType = import.meta.env.VITE_FORECAST_MODEL || 'kronos-mini';
      const sampleCount = Number(import.meta.env.VITE_FORECAST_SAMPLES || 1);

      const res = await analysisApi.forecast({
        stockCode: targetIndex,
        predLen: predLen,
        lookback: lookback,
        modelType: modelType,
        sampleCount: sampleCount,
      });
      if (res.success) {
        setPrediction(res);
      }
    } catch (err) {
      console.error('Failed to fetch market forecast', err);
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

    // 原先只在挂载时取一次数：页面开着就一直显示那一刻的值（隔夜更离谱），
    // 而服务端数据本身会变。这里按后端天气缓存同样的节奏（5 分钟）轮询天气与次日预报；
    // Kronos 预测较重（模型推理），不参与轮询，只随手动刷新更新。
    const pollId = window.setInterval(() => {
      void fetchWeatherData();
      void fetchPredictionData();
    }, 5 * 60 * 1000);

    // 标签页隔夜挂着再切回来时先补一次，避免看到昨天的数字
    const onVisible = () => {
      if (document.visibilityState === 'visible') {
        void fetchWeatherData();
        void fetchPredictionData();
      }
    };
    document.addEventListener('visibilitychange', onVisible);

    // 每天两个关键时点再各刷新一次（5 分钟轮询只保证「不过期」，这两个点保证「拿到新口径」）：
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

  // 信号灯数据
  const signals = [
    {
      key: 'sentiment',
      label: '情绪',
      state: sentiment === 'greed' ? 'bullish' : sentiment === 'fear' ? 'bearish' : 'neutral',
      desc: sentiment === 'greed' ? '偏多' : sentiment === 'fear' ? '偏空' : '中性',
    },
    {
      key: 'trend',
      label: '趋势',
      state: trend === 'up' ? 'bullish' : trend === 'down' ? 'bearish' : score !== undefined ? 'neutral' : 'inactive',
      desc: trend === 'up' ? '向上' : trend === 'down' ? '向下' : score !== undefined ? '震荡' : '--',
    },
    {
      key: 'momentum',
      label: '动能评分',
      state: score === undefined ? 'inactive'
        : (score > 50 ? 'bullish' : score < 50 ? 'bearish' : 'neutral'),
      desc: score === undefined ? '--'
        : (score > 50 ? '强势' : score < 50 ? '弱势' : '平衡'),
    },
  ];

  const trendIcon = trend === 'up'
    ? <TrendingUp  className="w-3.5 h-3.5" />
    : trend === 'down'
    ? <TrendingDown className="w-3.5 h-3.5" />
    : <Minus        className="w-3.5 h-3.5" />;

  const trendColor = trend === 'up'
    ? 'text-red-500'
    : trend === 'down'
    ? 'text-green-500'
    : 'text-muted-text';

  const trendText = trend === 'up' ? '情绪回暖' : trend === 'down' ? '情绪降温' : '情绪平稳';

  return (
    <motion.div
      initial={{ opacity: 0, y: -6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, ease: 'easeOut' }}
      className="relative flex flex-col p-3 sm:p-4 mb-4 overflow-hidden border shadow-xl backdrop-blur-xl bg-card/70 border-border/30 rounded-2xl transition-all duration-300 hover:shadow-2xl hover:border-border/50"
      style={{ background: theme.bg !== 'transparent' ? `color-mix(in srgb, ${theme.bg} 80%, transparent)` : undefined }}
    >
      {/* 极光背景光晕 */}
      <div
        className="animate-aurora pointer-events-none absolute top-0 right-0 w-40 h-40 rounded-full blur-3xl -translate-y-1/2 translate-x-1/3"
        style={{ background: theme.glow }}
        aria-hidden="true"
      />

      {/* ── 主内容区：始终单行 flex ── */}
      <div className="flex items-center gap-2.5 sm:gap-4">

        {/* 仪表盘 SVG：手机 46px，桌面 72px */}
        <div className="relative w-[46px] h-[46px] sm:w-[72px] sm:h-[72px] flex-shrink-0">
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

        {/* ── 中间内容区 ── */}
        <div className="flex-1 min-w-0 flex flex-col gap-1">

          {/* 行1：天气标签 + 全球风向 + 趋势 + 右侧控制按钮 */}
          <div className="flex items-center gap-1.5 flex-wrap">
            {/* 大盘天气标签（桌面显示文字，手机仅图标） */}
            <span className="hidden sm:inline text-[10px] font-semibold tracking-widest uppercase text-muted-text/60 mr-0.5">
              大盘天气
            </span>
            {weather && (
              <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md bg-surface/40 border border-border/30 text-[10px] sm:text-[11px] font-semibold text-foreground backdrop-blur-sm">
                {weather.status === 'sunny' ? '☀️ 晴' : weather.status === 'cloudy' ? '⛅ 多云' : weather.status === 'rain' ? '🌧️ 雨' : '⛈️ 暴风雨'}
              </span>
            )}
            {/* 全球风向胶囊 */}
            {weather?.global_context && (
              <span
                aria-label={weather.global_context.transmission_summary}
                className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md border text-[10px] sm:text-[11px] font-semibold backdrop-blur-sm ${
                  weather.global_context.risk_posture === 'risk_on'
                    ? 'bg-red-500/10 text-red-500 border-red-500/25'
                    : weather.global_context.risk_posture === 'risk_off'
                    ? 'bg-green-500/10 text-green-500 border-green-500/25'
                    : 'bg-amber-500/10 text-amber-400 border-amber-500/25'
                }`}
              >
                <Globe className="w-2.5 h-2.5 sm:w-3 sm:h-3" />
                <span>{weather.global_context.posture_label}</span>
                <span className="font-mono text-[9px] opacity-80">
                  {weather.global_context.global_score > 0 ? '+' : ''}{weather.global_context.global_score.toFixed(2)}
                </span>
              </span>
            )}
            {/* 趋势 */}
            <span className={`flex items-center gap-0.5 text-[10px] font-medium ${trendColor}`}>
              {trend !== undefined && trendIcon}
              <span>{trendText}</span>
            </span>

            {/* 右侧控制按钮组 */}
            <div className="ml-auto flex items-center gap-0.5">
              {onToggleVisibility && (
                <button
                  type="button"
                  onClick={onToggleVisibility}
                  aria-label={
                    visibilityMode === 'auto'
                      ? '随页面滚动浏览（点击改为收起并固定）'
                      : visibilityMode === 'pinned-closed'
                        ? '已收起：滚动到页面顶部自动展开（点击改为固定显示）'
                        : '已固定显示（点击恢复智能跟随）'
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
                    {visibilityMode === 'auto' ? '智能' : visibilityMode === 'pinned-open' ? '固定显示' : '固定隐藏'}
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
                  aria-label="刷新大盘天气"
                >
                  <svg className={`w-3.5 h-3.5 ${isRefreshing ? 'animate-spin text-primary' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                  </svg>
                </button>
              </div>
            </div>
          </div>

          {/* 行2：描述文字 — 手机单行，桌面双行 */}
          <p className="text-[11px] sm:text-[13px] font-semibold text-foreground leading-snug line-clamp-1 sm:line-clamp-2">
            {weather ? weather.description : getSentimentText(score)}
          </p>

          {/* 行3：信号灯 横向 pill 行 + 外围核心驱动 */}
          <div className="flex items-center gap-1.5 flex-wrap">
            {signals.map((sig) => (
              <span
                key={sig.key}
                className="flex items-center gap-1 px-1.5 py-[2px] rounded-full bg-surface/30 border border-border/20 text-[9px] sm:text-[10px] font-medium text-foreground"
                aria-label={`${sig.label}：${sig.desc}`}
              >
                <span className={`market-signal-dot ${sig.state} flex-shrink-0`} aria-hidden="true" />
                {sig.desc}
              </span>
            ))}
            {/* 迷你折线（仅桌面内联） */}
            {historyScores.length >= 2 && (
              <span className="hidden sm:inline-flex items-center gap-1 ml-1 opacity-60">
                <span className="text-[9px] text-muted-text">近期</span>
                <MiniSparkline scores={historyScores} color={theme.arc} />
              </span>
            )}
            {/* 外围核心驱动微标签 */}
            {weather?.global_context?.drivers && weather.global_context.drivers.length > 0 && (
              <div className="hidden md:flex items-center gap-1 flex-wrap pl-1 border-l border-border/20">
                <span className="text-[9px] text-muted-text/70">外围:</span>
                {weather.global_context.drivers.slice(0, 3).map((d) => (
                  <span key={d.code} className="inline-flex items-center gap-0.5 px-1 py-px rounded bg-surface/40 border border-border/20 text-[9px] font-mono">
                    <span className="text-muted-text">{d.name}</span>
                    <span className={d.change_pct > 0 ? 'text-red-500 font-semibold' : d.change_pct < 0 ? 'text-green-500 font-semibold' : 'text-muted-text'}>
                      {d.change_pct > 0 ? '+' : ''}{d.change_pct.toFixed(2)}%
                    </span>
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>


        {/* ── 桌面右侧 children 系统控制区 ── */}
        {children && (
          <div className="hidden sm:flex border-l border-border/20 pl-4 ml-1 items-center justify-end flex-shrink-0">
            {children}
          </div>
        )}
      </div>

      {/* ── 手机端 children 系统控制区（折叠到卡片底部） ── */}
      {children && (
        <div className="flex sm:hidden border-t border-border/20 pt-2 mt-2 items-center justify-center">
          {children}
        </div>
      )}

      {/* ── AI 大盘走势预测提示 ── */}
      <NextDayMarketForecast forecast={nextDayForecast} loading={isRefreshing} />

      {prediction?.summary && (
        <div className="w-full mt-4 pt-3 border-t border-border/20">
          <div className="flex items-center justify-between text-[11px] sm:text-xs">
            <span className="font-semibold text-muted-text flex items-center gap-1.5">
              <svg className="w-3.5 h-3.5 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M13 10V3L4 14h7v7l9-11h-7z" />
              </svg>
              AI 大盘 3个交易日走势预测
            </span>
            <div className="flex items-center gap-3">
              <span className={
                (prediction.summary.predChangePct ?? 0) > 0 ? 'text-red-500' :
                (prediction.summary.predChangePct ?? 0) < 0 ? 'text-green-500' : 'text-muted-text'
              }>
                预期变动: {prediction.summary.predChangePct > 0 ? '+' : ''}{prediction.summary.predChangePct?.toFixed(2)}%
              </span>
              <span className="font-mono font-medium text-foreground">
                目标: {prediction.summary.predFinalClose?.toFixed(2)}
              </span>
            </div>
          </div>
        </div>
      )}
    </motion.div>
  );
};
// CACHE_BUST=1784621000
