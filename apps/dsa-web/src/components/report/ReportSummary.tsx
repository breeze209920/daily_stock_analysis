import React, { useState, useCallback } from 'react';
import type { AnalysisResult, AnalysisReport } from '../../types/analysis';
import { ReportOverview } from './ReportOverview';
import { ReportStrategy } from './ReportStrategy';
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
  /** 自选相关 */
  watchlist?: {
    isInWatchlist: (code: string) => boolean;
    onToggle: (code: string) => void;
    isActioning: boolean;
    actionMessage: string | null;
  };
  onOpenRunFlow?: (recordId: number) => void;
}

/**
 * 完整报告展示组件
 * 按主体内容优先、透明度信息后置的顺序展示报告。
 */
export const ReportSummary: React.FC<ReportSummaryProps> = ({
  data,
  isHistory = false,
  watchlist,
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

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const rawResult = details?.rawResult as any;
  const kronosPrediction = (rawResult?.dashboard?.data_perspective?.kronos_prediction ?? rawResult?.dashboard?.dataPerspective?.kronosPrediction) as Record<string, unknown> | undefined;
  const aiForecast = rawResult?.dashboard?.data_perspective?.ai_forecast || rawResult?.dashboard?.dataPerspective?.aiForecast;

  // ── Kronos 价格同步 ───────────────────────────────────────────────────────
  // 必须在所有 early return 之前声明（React Hook 规则）
  // 当 PredictionPanel 完成预测或实时行情更新时，通过回调接收最新价格，
  // 并传递给 ReportOverview 覆盖历史分析快照中的价格，实现两处价格显示同步。
  const [kronosPrice, setKronosPrice] = useState<number | undefined>(undefined);
  const [kronosChangePct, setKronosChangePct] = useState<number | undefined>(undefined);

  const handlePriceUpdate = useCallback((price: number, changePct?: number) => {
    setKronosPrice(price);
    if (changePct !== undefined) {
      setKronosChangePct(changePct);
    }
  }, []);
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
    <div className="space-y-5 pb-8 animate-fade-in">
      {/* 概览区（首屏） */}
      <ReportOverview
        meta={meta}
        summary={summary}
        details={details}
        isHistory={isHistory}
        watchlist={watchlist}
        overridePrice={kronosPrice}
        overrideChangePct={kronosChangePct}
      />

      {/* 走势预测面板（放在狙击点位上方） */}
      {meta.stockCode && (
        <div className="space-y-3">
          <PredictionPanel 
            stockCode={meta.stockCode} 
            initialData={kronosPrediction}
            onPriceUpdate={handlePriceUpdate}
          />
          {aiForecast && (
            <div className="px-1">
              <div className="rounded-xl bg-dsa-accent/5 border border-dsa-accent/20 p-4 relative overflow-hidden group">
                <div className="absolute top-0 left-0 w-1 h-full bg-dsa-accent/60"></div>
                <div className="flex items-start gap-3">
                  <div className="mt-0.5 text-dsa-accent shrink-0">
                    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M13 10V3L4 14h7v7l9-11h-7z" />
                    </svg>
                  </div>
                  <div>
                    <h4 className="text-xs font-semibold text-dsa-accent uppercase tracking-wider mb-1.5 opacity-80">AI 综合趋势判定</h4>
                    <p className="text-sm text-dsa-text-primary leading-relaxed">
                      {aiForecast}
                    </p>
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* 策略点位区 */}
      <ReportStrategy strategy={strategy} language={reportLanguage} />

      {/* 关联板块（狙击点位下方，等宽） */}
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
