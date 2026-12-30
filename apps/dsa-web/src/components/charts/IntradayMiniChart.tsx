import React, { useEffect, useState } from 'react';
import { klineApi, type KLineBar } from '../../api/kline';
import { normalizeStockCode } from '../../utils/stockCode';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

/** 迷你分时数据缓存：同一代码 60s 内不重复请求（盯盘多卡片共享） */
const cache = new Map<string, { bars: KLineBar[]; ts: number }>();
const CACHE_TTL_MS = 60_000;

function isCacheEntryFresh(entry: { ts: number }): boolean {
  return Date.now() - entry.ts < CACHE_TTL_MS;
}

interface IntradayMiniChartProps {
  stockCode: string;
  /** 渲染高度（px），默认 64 */
  height?: number;
}

/**
 * 迷你分时图：拉取当日 1min K 线，绘制分时折线 + 成交量加权均价线（VWAP），
 * 涨红跌绿（A 股习惯）。供盯盘卡片等小尺寸场景内嵌使用，与主 K 线图同一条
 * klineApi 数据链路，仅轻量只读。
 */
export const IntradayMiniChart: React.FC<IntradayMiniChartProps> = ({ stockCode, height = 64 }) => {
  const normalized = normalizeStockCode(stockCode || '');
  const isAShare = /^\d{6}$/.test(normalized);
  const [barState, setBarState] = useState<{ code: string; bars: KLineBar[] } | null>(null);
  const [failedCode, setFailedCode] = useState<string | null>(null);
  const failed = failedCode === normalized;
  const loadedBars = barState && barState.code === normalized ? barState.bars : null;

  // 缓存命中：渲染期直接派生，避免 effect 内同步 setState（react-hooks/set-state-in-effect）
  const cacheHit = cache.get(normalized);
  const displayBars = cacheHit ? cacheHit.bars : loadedBars;
  const [isDark, setIsDark] = useState<boolean>(
    () => typeof document !== 'undefined' && document.documentElement.classList.contains('dark')
  );

  // 监听主题切换：浅色主题下均线需用深琥珀色，否则看不清
  useEffect(() => {
    const el = document.documentElement;
    const observer = new MutationObserver(() => {
      setIsDark(el.classList.contains('dark'));
    });
    observer.observe(el, { attributes: true, attributeFilter: ['class'] });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!isAShare) return;
    const cached = cache.get(normalized);
    if (cached && isCacheEntryFresh(cached)) return;
    let mounted = true;

    klineApi
      .getMultiPeriodKLine(normalized, { periods: ['1min'], withAnnotations: false })
      .then((res) => {
        const period = res.periods?.find((p) => p.period === '1min');
        const list = (period?.bars ?? []).filter((b) => b.close != null && b.close > 0);
        if (!mounted) return;
        cache.set(normalized, { bars: list, ts: Date.now() });
        setBarState({ code: normalized, bars: list });
        setFailedCode((prev) => (prev === normalized ? null : prev));
      })
      .catch(() => {
        if (mounted) setFailedCode(normalized);
      });

    return () => {
      mounted = false;
    };
  }, [isAShare, normalized]);

  if (!isAShare) return null;
  if (failed) return <div className="text-caption text-muted-text">{uiText('auto.components.109')}</div>;
  if (!displayBars || displayBars.length === 0) {
    return <div className="w-full animate-pulse rounded bg-surface/50" style={{ height }} />;
  }

  const closes = displayBars.map((b) => b.close as number);
  const first = closes[0];
  const last = closes[closes.length - 1];
  const min = Math.min(...closes);
  const max = Math.max(...closes);
  const range = max - min || 1;
  const isUp = last >= first;
  const color = isUp ? palette('red-09') : palette('green-05'); // 涨红跌绿（A 股）

  // 成交量加权均价（VWAP）：累计 close*volume / 累计 volume
  let currentDay = '';
  let cumVol = 0;
  let cumPv = 0;
  const vwapPoints: number[] = [];
  for (const b of displayBars) {
    // 每日重置 VWAP 均价累积（防止多日数据导致均线失真）
    const day = (b.date || '').substring(0, 10);
    if (day && day !== currentDay) {
      currentDay = day;
      cumVol = 0;
      cumPv = 0;
    }

    const vol = b.volume && b.volume > 0 ? b.volume : 0;
    cumVol += vol;
    cumPv += (b.close as number) * vol;
    vwapPoints.push(cumVol > 0 ? cumPv / cumVol : (b.close as number));
  }

  const toY = (value: number) => 40 - ((value - min) / range) * 36 - 2;
  const n = closes.length;
  const linePoints = closes.map((v, i) => `${((i / (n - 1)) * 100).toFixed(2)},${toY(v).toFixed(2)}`).join(' ');
  const vwapPointsStr = vwapPoints.map((v, i) => `${((i / (n - 1)) * 100).toFixed(2)},${toY(v).toFixed(2)}`).join(' ');
  const lastY = toY(last);

  return (
    <svg
      className="w-full"
      style={{ height }}
      viewBox="0 0 100 40"
      preserveAspectRatio="none"
      role="img"
      aria-label={`${normalized} 当日分时`}
    >
      {/* 现价虚线 */}
      <line x1="0" y1={lastY} x2="100" y2={lastY} stroke={color} strokeOpacity="0.35" strokeWidth="0.5" strokeDasharray="2 2" />
      {/* 分时线 */}
      <polyline points={linePoints} fill="none" stroke={color} strokeWidth="1.1" strokeLinejoin="round" strokeLinecap="round" />
      {/* VWAP 均价线（深色亮金 / 浅色深琥珀，加粗保证可读性） */}
      <polyline points={vwapPointsStr} fill="none" stroke={isDark ? palette('orange-10') : palette('orange-03')} strokeWidth="1.3" strokeLinejoin="round" strokeOpacity="0.95" />
      {/* 尾点 */}
      <circle cx="100" cy={lastY} r="1.4" fill={color} />
    </svg>
  );
};

export default IntradayMiniChart;
