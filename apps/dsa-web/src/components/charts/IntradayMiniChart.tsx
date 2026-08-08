import React, { useEffect, useState } from 'react';
import { klineApi, type KLineBar } from '../../api/kline';
import { normalizeStockCode } from '../../utils/stockCode';

/** 迷你分时数据缓存：同一代码 60s 内不重复请求（盯盘多卡片共享） */
const cache = new Map<string, { bars: KLineBar[]; ts: number }>();
const CACHE_TTL_MS = 60_000;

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
  const [bars, setBars] = useState<KLineBar[] | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!isAShare) return;
    let mounted = true;
    setFailed(false);

    const cached = cache.get(normalized);
    if (cached && Date.now() - cached.ts < CACHE_TTL_MS) {
      setBars(cached.bars);
      return;
    }

    klineApi
      .getMultiPeriodKLine(normalized, { periods: ['1min'], withAnnotations: false })
      .then((res) => {
        const period = res.periods?.find((p) => p.period === '1min');
        const list = (period?.bars ?? []).filter((b) => b.close != null && b.close > 0);
        if (!mounted) return;
        cache.set(normalized, { bars: list, ts: Date.now() });
        setBars(list);
      })
      .catch(() => {
        if (mounted) setFailed(true);
      });

    return () => {
      mounted = false;
    };
  }, [isAShare, normalized]);

  if (!isAShare) return null;
  if (failed) return <div className="text-[10px] text-muted-text">分时暂无</div>;
  if (!bars || bars.length === 0) {
    return <div className="w-full animate-pulse rounded bg-surface/50" style={{ height }} />;
  }

  const closes = bars.map((b) => b.close as number);
  const first = closes[0];
  const last = closes[closes.length - 1];
  const min = Math.min(...closes);
  const max = Math.max(...closes);
  const range = max - min || 1;
  const isUp = last >= first;
  const color = isUp ? '#ef4444' : '#10b981'; // 涨红跌绿（A 股）

  // 成交量加权均价（VWAP）：累计 close*volume / 累计 volume
  let cumVol = 0;
  let cumPv = 0;
  const vwapPoints: number[] = bars.map((b) => {
    const vol = b.volume && b.volume > 0 ? b.volume : 0;
    cumVol += vol;
    cumPv += (b.close as number) * vol;
    return cumVol > 0 ? cumPv / cumVol : (b.close as number);
  });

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
      {/* VWAP 均价线 */}
      <polyline points={vwapPointsStr} fill="none" stroke="#f5b93a" strokeWidth="0.8" strokeLinejoin="round" strokeOpacity="0.9" />
      {/* 尾点 */}
      <circle cx="100" cy={lastY} r="1.4" fill={color} />
    </svg>
  );
};

export default IntradayMiniChart;
