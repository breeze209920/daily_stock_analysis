/**
 * 持仓卡片内联分时图（卡片下方「分时图」开关展开后显示）。
 *
 * 目的：在同一张持仓卡里直接看走势，免去在「我的持仓」与 K 线抽屉之间来回切换。
 * 数据口径完全复用 useKLineExplore（K 线抽屉 / 历史趋势共用的单一事实源），
 * 不另造数据链路、不改预测数值、不改 K 线引擎。
 *
 * 默认周期为「分时」(1min)；周期切换与抽屉一致走 ALL_KLINE_PERIODS。
 * 图表 React.lazy 懒加载：未展开的卡片不加载图表库、不发 K 线请求。
 */
import React, { lazy, Suspense } from 'react';
import { useKLineExplore } from '../../hooks/useKLineExplore';
import { KLINE_PERIOD_LABELS } from '../../utils/klineChartShared';
import type { KLinePeriod } from '../../api/kline';
import { Loading } from '../common';

const MultiPeriodKLineChart = lazy(() =>
  import('../charts/MultiPeriodKLineChart').then((module) => ({
    default: module.MultiPeriodKLineChart,
  })),
);

interface HoldingIntradayChartProps {
  /** 股票代码（A 股 6 位数字）；非 A 股由调用方不渲染本组件 */
  stockCode: string;
  /** 已知股票名称，透传给图表标题 */
  stockName?: string | null;
}

/** 卡片内联图高度：比抽屉略矮，保证卡片展开后仍在一屏可读范围内 */
const INLINE_CHART_HEIGHT = 300;

export const HoldingIntradayChart: React.FC<HoldingIntradayChartProps> = ({
  stockCode,
  stockName,
}) => {
  const {
    periods,
    chip,
    latestAction,
    activePeriod,
    loading,
    error,
    costPrice,
    loadPeriod,
  } = useKLineExplore({ stockCode, enabled: true, skipMarket: true });

  const activeLoaded = periods.some((period) => period.period === activePeriod);

  return (
    <div
      className="mt-1.5 overflow-hidden rounded-lg border border-border/40 bg-holding-inset/40"
      data-testid={`holding-intraday-chart-${stockCode}`}
    >
      {/* 周期切换：与 K 线抽屉完全一致的口径，默认停在「分时」 */}
      <div className="flex flex-wrap items-center gap-1 border-b border-border/40 px-2 py-1.5">
        {(['1min', '5min', '15min', '60min', 'day'] as KLinePeriod[]).map((period) => (
          <button
            key={period}
            type="button"
            onClick={() => loadPeriod(period)}
            aria-pressed={activePeriod === period}
            data-testid={`holding-intraday-period-${stockCode}-${period}`}
            className={`rounded-md px-2 py-0.5 text-xs font-medium transition-colors ${
              activePeriod === period
                ? 'bg-primary/15 text-primary ring-1 ring-primary/40'
                : 'text-secondary-text hover:bg-hover hover:text-foreground'
            }`}
          >
            {KLINE_PERIOD_LABELS[period] ?? period}
          </button>
        ))}
        {loading ? (
          <span className="ml-1 text-xs text-secondary-text animate-pulse">加载中...</span>
        ) : null}
      </div>

      <div className="relative" style={{ minHeight: INLINE_CHART_HEIGHT }}>
        {loading && periods.length === 0 ? (
          <div
            className="flex flex-col items-center justify-center gap-2"
            style={{ minHeight: INLINE_CHART_HEIGHT }}
          >
            <Loading />
            <span className="text-xs text-secondary-text">K 线数据加载中...</span>
          </div>
        ) : error ? (
          <div
            className="flex items-center justify-center text-danger text-xs"
            style={{ minHeight: INLINE_CHART_HEIGHT }}
          >
            {error}
          </div>
        ) : periods.length > 0 ? (
          <>
            <Suspense
              fallback={(
                <div
                  className="flex items-center justify-center"
                  style={{ minHeight: INLINE_CHART_HEIGHT }}
                >
                  <Loading />
                </div>
              )}
            >
              <MultiPeriodKLineChart
                stockCode={stockCode}
                stockName={stockName || undefined}
                periods={periods}
                activePeriod={activePeriod}
                height={INLINE_CHART_HEIGHT}
                chip={chip}
                latestAction={latestAction}
                costPrice={costPrice}
              />
            </Suspense>
            {loading && !activeLoaded ? (
              <div className="absolute inset-0 z-20 flex items-center justify-center rounded-lg bg-background/75 backdrop-blur-sm">
                <div className="flex flex-col items-center gap-2">
                  <Loading />
                  <span className="text-xs text-secondary-text">
                    加载{KLINE_PERIOD_LABELS[activePeriod] ?? activePeriod}...
                  </span>
                </div>
              </div>
            ) : null}
          </>
        ) : (
          <div
            className="flex items-center justify-center text-muted-text text-xs"
            style={{ minHeight: INLINE_CHART_HEIGHT }}
          >
            暂无 K 线数据
          </div>
        )}
      </div>
    </div>
  );
};

export default HoldingIntradayChart;
