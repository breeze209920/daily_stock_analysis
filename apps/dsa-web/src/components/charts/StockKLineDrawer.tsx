import React, { Suspense, useEffect, useState } from 'react';
import { ChevronDown, ChevronUp, Sparkles, Target } from 'lucide-react';
import { useKLineExplore } from '../../hooks/useKLineExplore';
import { useT0Store } from '../../stores/t0Store';
import { ALL_KLINE_PERIODS, KLINE_PERIOD_LABELS } from '../../utils/klineChartShared';
import { Drawer, Loading } from '../common';
import { uiText } from '../../i18n/translate';

const MultiPeriodKLineChart = React.lazy(() =>
  import('./MultiPeriodKLineChart').then((module) => ({
    default: module.MultiPeriodKLineChart,
  })));

const PredictionPanel = React.lazy(() =>
  import('../common/PredictionPanel').then((module) => ({
    default: module.PredictionPanel,
  })));

const StockLockActionModal = React.lazy(() =>
  import('../lockedStocks/StockLockActionModal').then((module) => ({
    default: module.StockLockActionModal,
  })));

interface StockKLineDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  stockCode: string | null;
  stockName: string | null;
}

export const StockKLineDrawer: React.FC<StockKLineDrawerProps> = ({
  isOpen,
  onClose,
  stockCode,
  stockName,
}) => {
  const {
    periods, chip, latestAction, activePeriod, loading, error, costPrice, stockName: resolvedName, loadPeriod,
  } = useKLineExplore({ stockCode, enabled: isOpen });
  const [showForecast, setShowForecast] = useState(false);
  const [lockModalVisible, setLockModalVisible] = useState(false);

  const isT0Enabled = useT0Store((s) => (stockCode ? s.isT0(stockCode) : false));
  const toggleT0 = useT0Store((s) => s.toggleT0);
  const activePeriodLoaded = periods.some((period) => period.period === activePeriod);

  // 小屏高度分配：图表框不再写死 600px，而是按视口高度算（桌面仍为 600 上限），
  // 让「工具条 + 图表 + 未来预测入口」在手机上一屏内可见，无需先滚动
  const [viewportHeight, setViewportHeight] = useState(() =>
    typeof window === 'undefined' ? 900 : window.innerHeight,
  );
  useEffect(() => {
    const handleResize = () => setViewportHeight(window.innerHeight);
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);
  // 抽屉头部 + 内边距 + 工具条 + 预测入口 ≈ 240px，其余给图表；下限 280 保证可读
  const chartBoxHeight = Math.max(280, Math.min(600, viewportHeight - 240));

  return (
    <Drawer
      isOpen={isOpen}
      onClose={onClose}
      title={stockName || resolvedName ? `${stockName || resolvedName} (${stockCode}) 走势分析` : uiText('auto.components.2475')}
      width="max-w-4xl"
    >
      <div className="p-4 flex flex-col gap-3">
        {/* 周期切换标签 + 快捷操作（做T盯盘 / 标记买入） */}
        <div className="flex flex-wrap items-center gap-1">
          <button
            type="button"
            onClick={() => { if (stockCode) toggleT0(stockCode); }}
            aria-pressed={isT0Enabled}
            className={`flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium ring-1 transition-all ${
              isT0Enabled
                ? 'bg-emerald-500/15 text-emerald-400 ring-emerald-500/40'
                : 'text-secondary-text ring-border/40 hover:ring-border hover:text-foreground'
            }`}
          >
            <Target className="h-3.5 w-3.5" />
            {isT0Enabled ? uiText('auto.components.171') : uiText('auto.components.172')}
          </button>
          {stockCode && (
            <button
              type="button"
              onClick={() => setLockModalVisible(true)}
              className="flex items-center gap-1 rounded-lg bg-amber-500/15 text-amber-400 ring-1 ring-amber-500/40 px-2.5 py-1 text-xs font-medium transition-all hover:bg-amber-500/25"
            >
              {uiText('auto.components.173')}
            </button>
          )}
          <span className="mx-1 h-4 w-px bg-border/50" />
          {ALL_KLINE_PERIODS.map((p) => (
            <button
              key={p} type="button"
              onClick={() => loadPeriod(p)}
              className={`rounded-lg px-3 py-1 text-xs font-medium transition-all ${
                activePeriod === p
                  ? 'bg-primary/15 text-primary ring-1 ring-primary/40'
                  : 'text-secondary-text hover:bg-hover hover:text-foreground'
              }`}
            >
              {KLINE_PERIOD_LABELS[p] ?? p}
            </button>
          ))}
          {loading && (
            <span className="ml-2 text-xs text-secondary-text animate-pulse">{uiText('auto.components.174')}</span>
          )}
        </div>

        {/*
          这里用 minHeight 而不是 height：MultiPeriodKLineChart 是 flex 纵向堆叠
          （主图 + 成交量 + MACD/RSI/KDJ + 做T面板），固定高度会让子元素溢出容器，
          把下面的「未来预测 · 做T计划」折叠头盖住（实测点击处 elementFromPoint 命中
          canvas，折叠区永远打不开）。改为最小高度后由内容撑开，后续区块回到正常文档流。
        */}
        <div style={{ minHeight: chartBoxHeight }} className="relative">
          {loading && periods.length === 0 ? (
            <div
              style={{ minHeight: chartBoxHeight }}
              className="flex flex-col items-center justify-center gap-3"
            >
              <Loading />
              <span className="text-sm text-secondary-text">{uiText('auto.components.175')}</span>
            </div>
          ) : error ? (
            <div
              style={{ minHeight: chartBoxHeight }}
              className="flex items-center justify-center text-red-500"
            >
              {error}
            </div>
          ) : periods.length > 0 ? (
            <>
              <Suspense
                fallback={(
                  <div
                    style={{ minHeight: chartBoxHeight }}
                    className="flex items-center justify-center"
                  >
                    <Loading />
                  </div>
                )}
              >
                <MultiPeriodKLineChart
                  stockCode={stockCode!}
                  stockName={stockName || undefined}
                  periods={periods}
                  activePeriod={activePeriod}
                  height={Math.max(220, chartBoxHeight - 40)}
                  chip={chip}
                  latestAction={latestAction}
                  costPrice={costPrice}
                />
              </Suspense>
              {loading && !activePeriodLoaded ? (
                <div className="absolute inset-0 z-20 flex items-center justify-center rounded-xl bg-background/75 backdrop-blur-sm">
                  <div className="flex flex-col items-center gap-2">
                    <Loading />
                    <span className="text-xs text-secondary-text">
                      {uiText('auto.components.176')}{KLINE_PERIOD_LABELS[activePeriod] ?? activePeriod}...
                    </span>
                  </div>
                </div>
              ) : null}
            </>
          ) : (
            <div
              style={{ minHeight: chartBoxHeight }}
              className="flex items-center justify-center text-muted-text"
            >
              {uiText('auto.components.177')}
            </div>
          )}
        </div>

        {/* 未来预测（K线 → 预测未来 → 做T 闭环） */}
        {stockCode && (
          <div className="rounded-xl border border-primary/20 bg-primary/5 overflow-hidden">
            <button
              type="button"
              onClick={() => setShowForecast((v) => !v)}
              aria-expanded={showForecast}
              className="flex w-full items-center justify-between px-3 py-2.5 text-left transition-colors hover:bg-primary/10"
            >
              <span className="flex items-center gap-2 text-sm font-bold text-primary">
                <Sparkles className="h-4 w-4" />
                {uiText('auto.components.178')}
              </span>
              <span className="flex items-center gap-2 text-xs text-secondary-text">
                <span className="hidden sm:inline">{uiText('auto.components.179')}</span>
                {showForecast ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
              </span>
            </button>
            {showForecast && (
              <div className="border-t border-primary/15 px-2 py-3 sm:px-3">
                <Suspense fallback={<div className="h-20 animate-pulse rounded-lg bg-background/60" />}>
                  <PredictionPanel stockCode={stockCode} stockName={stockName || resolvedName || undefined} />
                </Suspense>
              </div>
            )}
          </div>
        )}
      </div>

      {lockModalVisible && stockCode ? (
        <Suspense fallback={null}>
          <StockLockActionModal
            visible
            stockCode={stockCode}
            stockName={stockName || resolvedName || stockCode}
            currentPrice={null}
            onClose={() => setLockModalVisible(false)}
            onChanged={() => undefined}
          />
        </Suspense>
      ) : null}
    </Drawer>
  );
};
