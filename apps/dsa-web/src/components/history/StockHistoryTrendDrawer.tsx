import React, { useMemo, useState, useEffect, lazy, Suspense } from 'react';
import type { AnalysisReport, HistoryItem, StockHistoryFilters, StockHistoryRange } from '../../types/analysis';
import { getSentimentColor } from '../../types/analysis';
import {
  buildDecisionActionLabelMap,
  getDecisionActionLabel,
  getDecisionActionTone,
  type DecisionActionLabelMap,
} from '../../utils/decisionAction';
import { formatDateTime, formatNumber as formatNumberShared } from '../../utils/format';
import { Badge, Button, Card } from '../common';
import { DashboardStateBlock } from '../dashboard';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import type { UiTextKey } from '../../i18n/uiText';
import type { KLinePeriod } from '../../api/kline';
import { useKLineExplore } from '../../hooks/useKLineExplore';
import { KLINE_PERIOD_LABELS } from '../../utils/klineChartShared';
const PredictionPanel = lazy(() =>
  import('../common/PredictionPanel').then((module) => ({
    default: module.PredictionPanel,
  })));
import { StockLockActionModal } from '../lockedStocks/StockLockActionModal';
import { useT0Store } from '../../stores/t0Store';
import { ChevronDown, ChevronUp, Sparkles, Target } from 'lucide-react';
import { stockCategoryApi } from '../../api/stockCategory';
import type { StockCategoryItem, StockCategoryTag as StockCategoryTagType } from '../../types/stockCategory';
import { StockCategoryTag } from '../category/StockCategoryTag';
import { resolveStockCategoryTag } from '../../utils/stockCategoryHelper';
import { CallAuctionBadge } from '../auction/CallAuctionBadge';
import { callAuctionApi } from '../../api/callAuction';
import type { CallAuctionEvaluation } from '../../types/callAuction';
import { uiText } from '../../i18n/translate';

// K 线图表懒加载，避免影响首屏渲染
const MultiPeriodKLineChart = lazy(() =>
  import('../charts/MultiPeriodKLineChart').then((m) => ({ default: m.MultiPeriodKLineChart })),
);

interface StockHistoryTrendDrawerProps {
  report: AnalysisReport;
  items: HistoryItem[];
  total: number;
  hasMore: boolean;
  isLoading: boolean;
  isLoadingMore: boolean;
  error?: unknown;
  filters: StockHistoryFilters;
  onClose: () => void;
  onRangeChange: (range: StockHistoryRange) => void;
  onLoadMore: () => void;
  onSelectRecord: (recordId: number) => void;
  onRetry: () => void;
}

const RANGE_OPTIONS: Array<{ value: StockHistoryRange; labelKey: UiTextKey }> = [
  { value: 'all', labelKey: 'stockTrend.allHistory' },
  { value: '30d', labelKey: 'stockTrend.window30' },
  { value: '90d', labelKey: 'stockTrend.window90' },
];

const isPresent = <T,>(value: T | null | undefined): value is T =>
  value !== undefined && value !== null && value !== '';

const formatNumber = (value?: number, digits = 2): string =>
  typeof value === 'number' && Number.isFinite(value)
    ? formatNumberShared(value, digits, { empty: '--' })
    : '--';

const formatChangePct = (value?: number): string => {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    return '--';
  }
  const sign = value > 0 ? '+' : '';
  return `${sign}${formatNumberShared(value, 2, { empty: '--', suffix: '%' })}`;
};

const formatHistoryTime = (value?: string | null): string => {
  const formatted = formatDateTime(value);
  return formatted.length > 11 ? formatted.slice(5) : formatted;
};

const getPriceChangeStyle = (value?: number): React.CSSProperties | undefined => {
  if (typeof value !== 'number' || !Number.isFinite(value) || value === 0) {
    return undefined;
  }
  return { color: value > 0 ? 'var(--home-price-up)' : 'var(--home-price-down)' };
};

const formatModelName = (value: string | undefined, t: (key: UiTextKey, params?: Record<string, string | number>) => string): string => {
  const model = value?.trim();
  if (!model) {
    return t('stockTrend.neverRecorded');
  }
  const parts = model.split('/').filter(Boolean);
  return parts[parts.length - 1] || model;
};

type AdviceSource = Pick<HistoryItem, 'operationAdvice' | 'trendPrediction' | 'action' | 'actionLabel'>;

const formatAdviceParts = (item: AdviceSource, actionLabels: DecisionActionLabelMap): string[] => {
  const actionLabel = getDecisionActionLabel(item.action, item.actionLabel, null, null, actionLabels);
  const adviceText = actionLabel || item.operationAdvice?.trim();
  const parts = [actionLabel?.trim(), item.trendPrediction?.trim()]
    .filter((part): part is string => Boolean(part));
  if (!actionLabel && adviceText) {
    return [adviceText, ...(item.trendPrediction?.trim() ? [item.trendPrediction.trim()] : [])];
  }
  return parts.length ? parts : ['--'];
};

const formatAdvice = (item: AdviceSource, actionLabels: DecisionActionLabelMap): string =>
  formatAdviceParts(item, actionLabels)[0];

const summarizeView = (
  items: HistoryItem[],
  report: AnalysisReport,
  t: (key: UiTextKey, params?: Record<string, string | number>) => string,
  actionLabels: DecisionActionLabelMap,
  currentId?: number,
) => {
  const scores = items
    .map((item) => item.sentimentScore)
    .filter((score): score is number => typeof score === 'number' && Number.isFinite(score));
  const current = items.find((item) => item.id === currentId) || items[0];
  const models = new Map<string, number>();
  items.forEach((item) => {
    const model = formatModelName(item.modelUsed, t);
    models.set(model, (models.get(model) || 0) + 1);
  });

  const averageScore = scores.length
    ? scores.reduce((sum, score) => sum + score, 0) / scores.length
    : undefined;
  const modelEntries = Array.from(models.entries()).sort((a, b) => b[1] - a[1]);
  const currentModel = formatModelName(current?.modelUsed || report.meta.modelUsed, t);

  return {
    currentScore: current?.sentimentScore ?? report.summary.sentimentScore,
    currentAdvice: current
      ? formatAdvice(current, actionLabels)
      : formatAdvice({
          operationAdvice: report.summary.operationAdvice,
          action: report.summary.action,
          actionLabel: report.summary.actionLabel,
          trendPrediction: report.summary.trendPrediction,
        }, actionLabels),
    averageScore,
    latestTime: formatDateTime(items[0]?.createdAt || report.meta.createdAt),
    modelSummary: modelEntries
      .map(([model, count]) => `${model} ${t('stockTrend.modelCountSuffix', { count })}`)
      .join(' / ') || t('stockTrend.neverRecorded'),
    currentModel,
    modelCount: modelEntries.length,
  };
};

const MetricCard: React.FC<{ label: string; value: React.ReactNode; hint?: string; title?: string }> = ({
  label,
  value,
  hint,
  title,
}) => (
  <div className="rounded-xl border border-border/70 bg-background/45 px-4 py-3">
    <p className="text-xs text-secondary-text">{label}</p>
    <p className="mt-1 truncate text-lg font-semibold text-foreground" data-tooltip={title}>
      {value}
    </p>
    {hint ? <p className="mt-1 text-xs text-muted-text">{hint}</p> : null}
  </div>
);

const RangeControls: React.FC<{
  filters: StockHistoryFilters;
  onRangeChange: (range: StockHistoryRange) => void;
}> = ({ filters, onRangeChange }) => {
  const { t } = useUiLanguage();

  return (
    <div className="flex flex-wrap items-center gap-2">
      {RANGE_OPTIONS.map((option) => (
        <button
          key={option.value}
          type="button"
          onClick={() => onRangeChange(option.value)}
          className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
            filters.range === option.value
              ? 'border-primary/50 bg-primary/10 text-primary'
              : 'border-border/70 bg-background/50 text-secondary-text hover:bg-hover hover:text-foreground'
          }`}
        >
          {t(option.labelKey)}
        </button>
      ))}
    </div>
  );
};

export const StockHistoryTrendDrawer: React.FC<StockHistoryTrendDrawerProps> = ({
  report,
  items,
  total,
  hasMore,
  isLoading,
  isLoadingMore,
  error,
  filters,
  onClose,
  onRangeChange,
  onLoadMore,
  onSelectRecord,
  onRetry,
}) => {
  const { t } = useUiLanguage();
  const currentRecordId = report.meta.id;
  const [selectedRecordId, setSelectedRecordId] = useState(currentRecordId);
  const [lockModalVisible, setLockModalVisible] = useState(false);
  const actionLabels = useMemo(() => buildDecisionActionLabelMap(t), [t]);
  const summary = useMemo(
    () => summarizeView(items, report, t, actionLabels, currentRecordId),
    [actionLabels, currentRecordId, items, report, t],
  );

  // ── K 线数据（共享数据层 useKLineExplore，与 K 线抽屉同口径）──────────
  const stockCode = report.meta.stockCode;
  const {
    periods: klinePeriods, chip: klineChip, latestAction: klineLatestAction,
    activePeriod: klineActivePeriod, loading: klineLoading, error: klineError,
    costPrice, loadPeriod: handleKlinePeriodChange,
  } = useKLineExplore({ stockCode, skipMarket: true });
  const [showForecast, setShowForecast] = useState(false);

  const isT0Enabled = useT0Store((s) => (stockCode ? s.isT0(stockCode) : false));
  const toggleT0 = useT0Store((s) => s.toggleT0);

  // 最新收盘价：优先日K最后一根，其次当前已加载周期
  const latestClose = useMemo(() => {
    const day = klinePeriods.find((p) => p.period === 'day');
    const src = day || klinePeriods[0];
    const bars = src?.bars ?? [];
    return bars.length > 0 ? Number(bars[bars.length - 1].close ?? 0) : 0;
  }, [klinePeriods]);

  // ── 股票分类标签与早盘竞价形态 ──
  const [categoryTag, setCategoryTag] = useState<StockCategoryTagType | null>(null);
  const [categories, setCategories] = useState<StockCategoryItem[]>([]);
  const [auctionEval, setAuctionEval] = useState<CallAuctionEvaluation | null>(null);

  useEffect(() => {
    if (!stockCode || stockCode === 'MARKET') return;
    stockCategoryApi.getCategories(true).then(setCategories).catch(() => {});
    stockCategoryApi.getBatchTags([stockCode]).then((tags) => {
      if (tags[stockCode]) setCategoryTag(tags[stockCode]);
    }).catch(() => {});
    callAuctionApi.getEvaluation(stockCode).then((res) => {
      if (res) setAuctionEval(res);
    }).catch(() => {});
  }, [stockCode]);

  const reportStockName = report.meta.stockName;
  const reportIndustry = (report.meta as Record<string, any>)?.industry;

  const resolvedCategoryTag = useMemo(() => {
    return resolveStockCategoryTag({
      stockCode: stockCode,
      stockName: reportStockName,
      industry: reportIndustry,
      categoryTag: categoryTag,
      categories: categories,
    });
  }, [stockCode, reportStockName, reportIndustry, categoryTag, categories]);

  return (
    <div className="space-y-4 animate-fade-in">
      <Card variant="gradient" padding="md" className="home-panel-card">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-primary/12 text-primary">
              <svg className="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.8} d="M4 19V5m0 14h16M8 17V9m4 8V7m4 10v-5" />
              </svg>
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-2xl font-bold text-foreground">{t('stockTrend.title')}</h2>
                {resolvedCategoryTag && (
                  <StockCategoryTag
                    tag={resolvedCategoryTag}
                    stockCode={stockCode}
                    stockName={report.meta.stockName}
                    editable={true}
                    categories={categories}
                    onCategoryChanged={setCategoryTag}
                    size="md"
                  />
                )}
                {auctionEval && (
                  <CallAuctionBadge
                    evaluation={auctionEval}
                    stockCode={stockCode}
                    size="sm"
                  />
                )}
              </div>
              <p className="mt-1 text-sm text-secondary-text">
                {report.meta.stockName || report.meta.stockCode} · {report.meta.stockCode}
              </p>
            </div>
          </div>
          <Button variant="secondary" size="sm" onClick={onClose}>
            {t('stockTrend.backToCurrentReport')}
          </Button>
        </div>
      </Card>

      {isLoading ? (
        <DashboardStateBlock loading title={t('stockTrend.loading')} />
      ) : error ? (
        <DashboardStateBlock
          title={t('stockTrend.loadFailed')}
          description={t('common.retry')}
          action={(
            <Button variant="secondary" size="sm" onClick={onRetry}>
              {t('stockTrend.reload')}
            </Button>
          )}
        />
      ) : items.length === 0 ? (
        <Card variant="bordered" padding="md" className="home-panel-card">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-base font-semibold text-foreground">{t('stockTrend.moreEmptyTitle')}</h3>
              <p className="mt-1 text-sm text-secondary-text">
                {t('stockTrend.moreEmptyDescription')}
              </p>
            </div>
            <RangeControls filters={filters} onRangeChange={onRangeChange} />
          </div>
        </Card>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
            <MetricCard
              label={t('stockTrend.records')}
              value={t('stockTrend.modelCountSuffix', { count: total || items.length })}
              hint={t('stockTrend.latestTime', { time: summary.latestTime })}
            />
            <MetricCard label={t('stockTrend.currentAdvice')} value={summary.currentAdvice} />
            <MetricCard
              label={t('stockTrend.currentScore')}
              value={formatNumber(summary.currentScore, 0)}
              hint={t('stockTrend.averageScore', { score: formatNumber(summary.averageScore, 1) })}
            />
            <MetricCard
              label={t('stockTrend.model')}
              value={summary.currentModel}
              hint={t('stockTrend.historyModelCount', { count: summary.modelCount })}
              title={summary.modelSummary}
            />
          </div>

          {/* K 线图表区域 */}
          <Card variant="bordered" padding="md" className="home-panel-card">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <h3 className="text-base font-semibold text-foreground">{uiText('auto.components.1547')}</h3>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    onClick={() => toggleT0(stockCode)}
                    aria-pressed={isT0Enabled}
                    className={`flex items-center gap-1 rounded-lg px-2 py-1 text-labelToken font-medium ring-1 transition-all ${
                      isT0Enabled
                        ? 'bg-emerald-500/15 text-emerald-400 ring-emerald-500/40'
                        : 'text-secondary-text ring-border/40 hover:ring-border hover:text-foreground'
                    }`}
                  >
                    <Target className="h-3 w-3" />
                    {isT0Enabled ? uiText('auto.components.1548') : uiText('auto.components.1549')}
                  </button>
                  <button
                    type="button"
                    onClick={() => setLockModalVisible(true)}
                    className="flex items-center gap-1 rounded-lg bg-amber-500/15 text-amber-400 ring-1 ring-amber-500/40 px-2 py-1 text-labelToken font-medium transition-all hover:bg-amber-500/25"
                  >
                    {uiText('auto.components.173')}
                  </button>
                </div>
              </div>
              <div className="flex flex-wrap gap-1 text-xs">
                {(['1min', '5min', '15min', 'day', 'week', 'month'] as KLinePeriod[]).map((p) => (
                  <button
                    key={p} type="button"
                    onClick={() => handleKlinePeriodChange(p)}
                    className={`rounded-lg px-2.5 py-1 font-medium transition-colors ${
                      klineActivePeriod === p
                        ? 'bg-primary/15 text-primary ring-1 ring-primary/40'
                        : 'text-secondary-text hover:bg-hover hover:text-foreground'
                    }`}
                  >
                    {KLINE_PERIOD_LABELS[p]}
                  </button>
                ))}
                {klineLoading && (
                  <span className="flex items-center gap-1 text-secondary-text animate-pulse ml-1">
                    <svg className="h-3 w-3 animate-spin" fill="none" viewBox="0 0 24 24">
                      <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                      <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                    </svg>
                    {uiText('auto.components.1550')}
                  </span>
                )}
              </div>
            </div>
            {klineLoading ? (
              <div className="flex h-40 items-center justify-center text-sm text-secondary-text">
                <svg className="mr-2 h-4 w-4 animate-spin" fill="none" viewBox="0 0 24 24">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                </svg>
                {uiText('auto.components.175')}
              </div>
            ) : klineError ? (
              <div className="flex h-24 items-center justify-center text-sm text-secondary-text">
                <span className="text-red-400">{uiText('auto.components.1551')}{klineError}</span>
              </div>
            ) : klinePeriods.length > 0 ? (
              <Suspense fallback={<div className="h-40 animate-pulse rounded-lg bg-border/20" />}>
                <MultiPeriodKLineChart
                  stockCode={stockCode}
                  stockName={report.meta.stockName}
                  periods={klinePeriods}
                  activePeriod={klineActivePeriod}
                  showMACD={true}
                  height={380}
                  chip={klineChip}
                  latestAction={klineLatestAction}
                  costPrice={costPrice}
                  onAnnotationClick={(reportId) => {
                    onSelectRecord(reportId);
                    onClose();
                  }}
                />
              </Suspense>
            ) : (
              <div className="flex h-24 items-center justify-center text-sm text-secondary-text">
                {uiText('auto.components.177')}
              </div>
            )}
          </Card>

          {/* 未来预测 · 做T计划（K线 → 预测未来 → 做T 闭环） */}
          {stockCode && stockCode !== 'MARKET' && (
            <Card variant="bordered" padding="md" className="home-panel-card">
              <button
                type="button"
                onClick={() => setShowForecast((v) => !v)}
                aria-expanded={showForecast}
                className="flex w-full items-center justify-between text-left transition-colors"
              >
                <span className="flex items-center gap-2 text-sm font-semibold text-primary">
                  <Sparkles className="h-4 w-4" />
                  {uiText('auto.components.178')}
                </span>
                <span className="flex items-center gap-2 text-xs text-secondary-text">
                  <span className="hidden sm:inline">{uiText('auto.components.179')}</span>
                  {showForecast ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                </span>
              </button>
              {showForecast && (
                <div className="mt-3 border-t border-border/50 pt-3">
                  <Suspense fallback={<div className="h-20 animate-pulse rounded-lg bg-background/60" />}>
                    <PredictionPanel stockCode={stockCode} stockName={report.meta.stockName} />
                  </Suspense>
                </div>
              )}
            </Card>
          )}

          <Card variant="bordered" padding="md" className="home-panel-card">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h3 className="text-base font-semibold text-foreground">{t('stockTrend.records')}</h3>
                <p className="mt-1 text-sm text-secondary-text">
                  {t('stockTrend.loadedSummary', { loaded: items.length, total: total || items.length })}
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <RangeControls filters={filters} onRangeChange={onRangeChange} />
                {hasMore ? (
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={onLoadMore}
                    isLoading={isLoadingMore}
                    loadingText={t('stockTrend.loadingMore')}
                  >
                    {t('stockTrend.loadMore')}
                  </Button>
                ) : null}
              </div>
            </div>

            <div className="mt-4 overflow-x-auto rounded-xl border border-border/60 bg-card/30">
              <table className="w-full table-min-w-lg table-fixed text-left text-sm">
                <colgroup>
                  <col className="w-[15%]" />
                  <col className="w-[11%]" />
                  <col className="w-[7%]" />
                  <col className="w-[9%]" />
                  <col className="w-[9%]" />
                  <col className="w-[7%]" />
                  <col className="w-[9%]" />
                  <col className="w-[22%]" />
                  <col className="w-[11%]" />
                </colgroup>
                <thead className="border-b border-border/60 bg-background/35 text-xs text-secondary-text">
                  <tr>
                    <th className="whitespace-nowrap px-4 py-3 font-medium">{t('stockTrend.time')}</th>
                    <th className="whitespace-nowrap px-4 py-3 font-medium">{t('stockTrend.result')}</th>
                    <th className="whitespace-nowrap px-4 py-3 font-medium">{t('stockTrend.score')}</th>
                    <th className="whitespace-nowrap px-4 py-3 font-medium">{t('stockTrend.stockPrice')}</th>
                    <th className="whitespace-nowrap px-4 py-3 font-medium">{t('stockTrend.changePct')}</th>
                    <th className="whitespace-nowrap px-4 py-3 font-medium">{t('stockTrend.volumeRatio')}</th>
                    <th className="whitespace-nowrap px-4 py-3 font-medium">{t('stockTrend.turnoverRate')}</th>
                    <th className="whitespace-nowrap px-4 py-3 font-medium">{t('stockTrend.model')}</th>
                    <th className="whitespace-nowrap px-4 py-3 font-medium">{t('stockTrend.table.action')}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/55">
                  {items.map((item) => {
                    const isSelected = item.id === selectedRecordId;
                    const sentimentColor = isPresent(item.sentimentScore)
                      ? getSentimentColor(item.sentimentScore)
                      : undefined;
                    return (
                      <tr
                        key={item.id}
                        className={`cursor-pointer transition-colors ${
                          isSelected ? 'bg-primary/10 ring-1 ring-inset ring-primary/35' : 'hover:bg-hover/35'
                        }`}
                        onClick={() => setSelectedRecordId(item.id)}
                      >
                        <td className="whitespace-nowrap px-3 py-3 font-mono text-sm text-secondary-text">
                          {formatHistoryTime(item.createdAt)}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3">
                          <Badge
                            variant={getDecisionActionTone(item.action, item.actionLabel, item.operationAdvice)}
                            size="sm"
                            className="shadow-none"
                          >
                            {formatAdvice(item, actionLabels)}
                          </Badge>
                        </td>
                        <td
                          className="px-3 py-3 font-mono text-lg font-semibold"
                          style={sentimentColor ? { color: sentimentColor } : undefined}
                        >
                          {formatNumber(item.sentimentScore, 0)}
                        </td>
                        <td className="px-3 py-3 font-mono text-secondary-text">
                          {formatNumber(item.currentPrice, 2)}
                        </td>
                        <td className="px-3 py-3 font-mono font-semibold" style={getPriceChangeStyle(item.changePct)}>
                          {formatChangePct(item.changePct)}
                        </td>
                        <td className="px-3 py-3 font-mono text-secondary-text">
                          {formatNumber(item.volumeRatio, 2)}
                        </td>
                        <td className="px-3 py-3 font-mono text-secondary-text">
                          {formatNumber(item.turnoverRate, 2)}{isPresent(item.turnoverRate) ? '%' : ''}
                        </td>
                        <td className="truncate px-3 py-3 text-secondary-text" data-tooltip={item.modelUsed || t('stockTrend.noModelTitle')}>
                          {formatModelName(item.modelUsed, t)}
                        </td>
                        <td className="px-3 py-3">
                          <button
                            type="button"
                            className="rounded-lg border border-primary/35 bg-primary/8 px-2.5 py-1 text-xs font-medium text-primary transition-colors hover:bg-primary/14"
                            onClick={(event) => {
                              event.stopPropagation();
                              onSelectRecord(item.id);
                              onClose();
                            }}
                          >
                            {t('stockTrend.report')}
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}

      <StockLockActionModal
        visible={lockModalVisible && !!stockCode}
        stockCode={stockCode || ''}
        stockName={report.meta.stockName || stockCode || ''}
        currentPrice={latestClose}
        onClose={() => setLockModalVisible(false)}
        onChanged={() => undefined}
      />
    </div>
  );
};
