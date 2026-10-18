import React, { useState, useCallback } from 'react';
import useSWR from 'swr';
import type { AnalysisResult, AnalysisReport, ForecastSummary } from '../../types/analysis';
import { jiayiScoreApi } from '../../api/jiayiScore';
import { ReportOverview } from './ReportOverview';
import { ReportStrategy } from './ReportStrategy';
import { ComprehensiveAnalysisPanel } from './ComprehensiveAnalysisPanel';
import { ReportNews } from './ReportNews';
import { ReportDetails } from './ReportDetails';
import { ReportDiagnostics } from './ReportDiagnostics';
import { AnalysisContextSummary } from './AnalysisContextSummary';
import { MarketReviewReportView } from './MarketReviewReportView';
import { getReportText, normalizeReportLanguage } from '../../utils/reportLanguage';
import { PredictionPanel } from '../common/PredictionPanel';
import { RelatedBoardsSection } from './RelatedBoardsSection';

interface ReportSummaryProps {
  data: AnalysisResult | AnalysisReport;
  isHistory?: boolean;
  onOpenRunFlow?: (recordId: number) => void;
}

export interface KronosHeaderForecast {
  summary: ForecastSummary;
  nextTradingDate?: string;
}

function toFiniteNumber(...values: unknown[]): number | undefined {
  for (const value of values) {
    if (value === null || value === undefined || value === '') continue;
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return undefined;
}

function normalizeKronosHeaderForecast(
  raw: Record<string, unknown> | undefined,
  liveSummary?: ForecastSummary,
  liveNextTradingDate?: string,
): KronosHeaderForecast | undefined {
  if (liveSummary) {
    return { summary: liveSummary, nextTradingDate: liveNextTradingDate };
  }
  const rawSummary = raw?.summary && typeof raw.summary === 'object'
    ? raw.summary as Record<string, unknown>
    : undefined;
  const predicted = Array.isArray(raw?.predicted_data)
    ? raw.predicted_data[0] as Record<string, unknown>
    : Array.isArray(raw?.predictedData)
      ? raw.predictedData[0] as Record<string, unknown>
      : undefined;
  const history = Array.isArray(raw?.historical_data)
    ? raw.historical_data
    : Array.isArray(raw?.historicalData)
      ? raw.historicalData
      : [];
  const lastHistory = history.length > 0
    ? history[history.length - 1] as Record<string, unknown>
    : undefined;

  if (!rawSummary && !predicted) return undefined;

  const lastClose = toFiniteNumber(rawSummary?.last_close, lastHistory?.close);
  const nextDayClose = toFiniteNumber(rawSummary?.next_day_close, predicted?.close);
  const nextDayChangePct = toFiniteNumber(
    rawSummary?.next_day_change_pct,
    lastClose && nextDayClose ? ((nextDayClose / lastClose) - 1) * 100 : undefined,
  );
  return {
    nextTradingDate: liveNextTradingDate
      ?? (typeof raw?.next_trading_date === 'string' ? raw.next_trading_date : undefined)
      ?? (typeof predicted?.date === 'string' ? predicted.date : undefined),
    summary: {
      lastClose: lastClose ?? 0,
      predFinalClose: toFiniteNumber(rawSummary?.pred_final_close, nextDayClose) ?? 0,
      predChangePct: toFiniteNumber(rawSummary?.pred_change_pct, nextDayChangePct) ?? 0,
      predMaxClose: toFiniteNumber(rawSummary?.pred_max_close, nextDayClose) ?? 0,
      predMinClose: toFiniteNumber(rawSummary?.pred_min_close, nextDayClose) ?? 0,
      upDays: toFiniteNumber(rawSummary?.up_days) ?? 0,
      downDays: toFiniteNumber(rawSummary?.down_days) ?? 0,
      upRatio: toFiniteNumber(rawSummary?.up_ratio) ?? 0,
      nextDayOpen: toFiniteNumber(rawSummary?.next_day_open, predicted?.open),
      nextDayHigh: toFiniteNumber(rawSummary?.next_day_high, predicted?.high),
      nextDayLow: toFiniteNumber(rawSummary?.next_day_low, predicted?.low),
      nextDayClose,
      nextDayChangePct,
      nextDayProbUp: toFiniteNumber(rawSummary?.next_day_prob_up, predicted?.prob_up),
      nextDayDirection: rawSummary?.next_day_direction as ForecastSummary['nextDayDirection'],
      nextDayConfidence: toFiniteNumber(rawSummary?.next_day_confidence),
      nextDayAction: rawSummary?.next_day_action as ForecastSummary['nextDayAction'],
      nextDayActionLabel: typeof rawSummary?.next_day_action_label === 'string'
        ? rawSummary.next_day_action_label
        : undefined,
      nextDayActionReason: typeof rawSummary?.next_day_action_reason === 'string'
        ? rawSummary.next_day_action_reason
        : undefined,
      nextDayRangeLow: toFiniteNumber(rawSummary?.next_day_range_low),
      nextDayRangeHigh: toFiniteNumber(rawSummary?.next_day_range_high),
      nextDayConsensusScore: toFiniteNumber(rawSummary?.next_day_consensus_score),
      nextDayDataQualityScore: toFiniteNumber(rawSummary?.next_day_data_quality_score),
    },
  };
}

/**
 * 完整报告展示组件
 * 按主体内容优先、透明度信息后置的顺序展示报告。
 */
export const ReportSummary: React.FC<ReportSummaryProps> = ({
  data,
  isHistory = false,
  onOpenRunFlow,
}) => {
  // 兼容 AnalysisResult 和 AnalysisReport 两种数据格式
  const report: AnalysisReport = 'report' in data ? data.report : data;
  // 使用 report id，因为 queryId 在批量分析时可能重复，且历史报告详情接口需要 recordId 来获取关联资讯和详情数据
  const recordId = report.meta.id;
  const diagnosticSummary = 'diagnosticSummary' in data ? data.diagnosticSummary : undefined;

  const { meta, summary, strategy, details } = report;
  const reportLanguage = normalizeReportLanguage(meta.reportLanguage);
  const text = getReportText(reportLanguage);
  const modelUsed = (meta.modelUsed || '').trim();
  const shouldShowModel = Boolean(
    modelUsed && !['unknown', 'error', 'none', 'null', 'n/a'].includes(modelUsed.toLowerCase()),
  );

   
  const rawResult = details?.rawResult as any;
  const kronosPrediction = (rawResult?.dashboard?.data_perspective?.kronos_prediction ?? rawResult?.dashboard?.dataPerspective?.kronosPrediction) as Record<string, unknown> | undefined;
  const aiForecast = rawResult?.dashboard?.data_perspective?.ai_forecast || rawResult?.dashboard?.dataPerspective?.aiForecast;

  // ── Kronos 价格同步 ───────────────────────────────────────────────────────
  // 必须在所有 early return 之前声明（React Hook 规则）
  // 当 PredictionPanel 完成预测或实时行情更新时，通过回调接收最新价格，
  // 并传递给 ReportOverview 覆盖历史分析快照中的价格，实现两处价格显示同步。
  const [kronosPrice, setKronosPrice] = useState<number | undefined>(undefined);
  const [kronosChangePct, setKronosChangePct] = useState<number | undefined>(undefined);
  const reportScope = `${meta.id ?? meta.queryId}:${meta.stockCode}`;
  const [liveKronosForecast, setLiveKronosForecast] = useState<
    (KronosHeaderForecast & { scope: string }) | undefined
  >();

  const handlePriceUpdate = useCallback((price: number, changePct?: number) => {
    setKronosPrice(price);
    if (changePct !== undefined) {
      setKronosChangePct(changePct);
    }
  }, []);
  const handleForecastUpdate = useCallback(
    (forecastSummary: ForecastSummary, nextTradingDate?: string) => {
      setLiveKronosForecast({
        scope: reportScope,
        summary: forecastSummary,
        nextTradingDate,
      });
    },
    [reportScope],
  );
  const activeLiveKronosForecast = liveKronosForecast?.scope === reportScope
    ? liveKronosForecast
    : undefined;
  const kronosHeaderForecast = normalizeKronosHeaderForecast(
    kronosPrediction,
    activeLiveKronosForecast?.summary,
    activeLiveKronosForecast?.nextTradingDate,
  );
  const { data: fourPriceScoreLookup } = useSWR(
    meta.stockCode && meta.stockCode !== 'MARKET'
      ? ['report-four-price-score', meta.stockCode]
      : null,
    () => jiayiScoreApi.getStocks([meta.stockCode]),
    {
      refreshInterval: 10 * 60 * 1000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
    },
  );
  const storedFourPricePrediction = fourPriceScoreLookup?.items?.[meta.stockCode]?.prediction ?? null;
  const fourPricePrediction = activeLiveKronosForecast
    ? {
      open: activeLiveKronosForecast.summary.nextDayOpen,
      high: activeLiveKronosForecast.summary.nextDayHigh,
      low: activeLiveKronosForecast.summary.nextDayLow,
      close: activeLiveKronosForecast.summary.nextDayClose,
      prevClose: activeLiveKronosForecast.summary.lastClose,
      confidence: activeLiveKronosForecast.summary.nextDayConfidence,
      probUp: activeLiveKronosForecast.summary.nextDayProbUp,
      changePct: activeLiveKronosForecast.summary.nextDayChangePct,
      source: 'panel' as const,
      asOfDate: meta.marketPhaseSummary?.effectiveDailyBarDate
        ?? storedFourPricePrediction?.asOfDate
        ?? null,
      targetDate: activeLiveKronosForecast.nextTradingDate ?? null,
      note: '预测面板同步四价',
    }
    : storedFourPricePrediction;
  const hasCompleteFourPrice = Boolean(
    fourPricePrediction?.open
    && fourPricePrediction?.high
    && fourPricePrediction?.low
    && fourPricePrediction?.close,
  );
  // ─────────────────────────────────────────────────────────────────────────

  if (meta.reportType === 'market_review') {
    return (
      <MarketReviewReportView
        report={report}
        recordId={recordId}
        reportLanguage={reportLanguage}
        onOpenRunFlow={onOpenRunFlow}
      />
    );
  }

  return (
    <div className="space-y-3 pb-2 animate-fade-in">
      {/* 单栏自上而下：结论 → 依据 → 辅助明细；全尺寸统一 12px 块间距。 */}
      {/* 概览区（首屏） */}
      <ReportOverview
        meta={meta}
        summary={summary}
        details={details}
        strategy={strategy}
        isHistory={isHistory}
        overridePrice={kronosPrice}
        overrideChangePct={kronosChangePct}
        kronosForecast={kronosHeaderForecast?.summary}
        fourPricePrediction={fourPricePrediction}
      />

      {!hasCompleteFourPrice ? (
        <>
          <div className="flex items-center gap-3 pt-1">
            <span className="shrink-0 text-[11px] font-semibold tracking-widest text-muted-text">依据</span>
            <span className="h-px flex-1 bg-border/50" />
          </div>
          <ComprehensiveAnalysisPanel
            analysis={report.comprehensiveAnalysis}
            language={reportLanguage}
          />
        </>
      ) : null}

      {/* 走势预测面板（放在狙击点位上方） */}
      {meta.stockCode && meta.stockCode !== 'MARKET' && (meta.reportType as string) !== 'market_review' && (
        <div className="space-y-3">
          <PredictionPanel 
            stockCode={meta.stockCode} 
            initialData={kronosPrediction}
            onPriceUpdate={handlePriceUpdate}
            onForecastUpdate={handleForecastUpdate}
            initialAiJudgment={aiForecast && aiForecast !== '数据缺失，无法判断' ? aiForecast : undefined}
            signalAttribution={rawResult?.dashboard?.signal_attribution || rawResult?.dashboard?.signalAttribution}
          />
        </div>
      )}

      {/* 策略点位区 */}
      <ReportStrategy strategy={strategy} language={reportLanguage} />

      {/* 关联板块（狙击点位下方，等宽） */}
      <div className="flex items-center gap-3 pt-1">
        <span className="shrink-0 text-[11px] font-semibold tracking-widest text-muted-text">明细</span>
        <span className="h-px flex-1 bg-border/50" />
      </div>
      <RelatedBoardsSection details={details} language={reportLanguage} />

      {/* 资讯区 */}
      <ReportNews recordId={recordId} limit={8} language={reportLanguage} />

      {/* 输入数据块低敏摘要 */}
      <AnalysisContextSummary
        overview={details?.analysisContextPackOverview}
        language={reportLanguage}
      />

      {/* 运行诊断摘要 */}
      <ReportDiagnostics
        recordId={recordId}
        summary={diagnosticSummary}
        language={reportLanguage}
        onOpenRunFlow={onOpenRunFlow}
      />

      {/* 透明度与追溯区 */}
      <ReportDetails details={details} recordId={recordId} language={reportLanguage} />

      {/* 分析模型标记（Issue #528）— 报告末尾 */}
      {shouldShowModel && (
        <p className="px-1 text-xs text-muted-text">
          {text.analysisModel}: {modelUsed}
        </p>
      )}
    </div>
  );
};
