import type React from 'react';
import { motion } from 'motion/react';
import { BarChart3, FileText, MessageSquare, RefreshCw } from 'lucide-react';
import { Tooltip } from '../../components/common/Tooltip';
import { MarketForceContextHeader } from '../../components/dashboard/MarketForceContextHeader';
import { ReportMetaChips } from '../../components/report/ReportMetaChips';
import type { useUiLanguage } from '../../contexts/UiLanguageContext';
import type { AnalysisReport, StockHistoryRange } from '../../types/analysis';
import {
  ReportSummary,
  StockHistoryTrendDrawer,
} from './lazyHomePanels';
import { ConsoleIconAction, formatPoolAge } from './homeConsoleUi';
import { uiText } from '../../i18n/translate';
import type { ConsoleWatermarkSettings } from '../../stores/uiStore';
import {
  buildWatermarkContainerStyle,
  buildWatermarkFitFontSize,
  buildWatermarkItemWidthStyle,
  buildWatermarkJitterStyle,
  watermarkItemCount,
} from '../../utils/watermarkLayout';

type HistoryDrawerProps = React.ComponentProps<typeof StockHistoryTrendDrawer>;
type SummaryProps = React.ComponentProps<typeof ReportSummary>;
type Translate = ReturnType<typeof useUiLanguage>['t'];

export interface SelectedReportWorkspaceProps {
  selectedReport: AnalysisReport;
  sectionRef: React.RefObject<HTMLDivElement | null>;
  poolReport: {
    generatedAt?: string | null;
    stale?: boolean;
  } | null;
  watermark: ConsoleWatermarkSettings;
  watermarkText: string;
  consoleStockLabel: string;
  consoleStockName: string;
  consoleStockCode: string;
  consoleStockPrice?: number | null;
  consoleStockChangePct?: number | null;
  isMarketReviewHistoryReport: boolean;
  isAnalyzing: boolean;
  isMarketReviewRunning: boolean;
  isHistoryTrendOpen: boolean;
  isHistoryTrendUnavailable: boolean;
  onReanalyze: () => void;
  onAskFollowUp: () => void;
  onRerunMarketReview: () => void;
  onOpenMarkdown: () => void;
  onOpenHistoryTrend: () => void | Promise<void>;
  onCloseHistoryTrend: () => void;
  stockHistoryItems: HistoryDrawerProps['items'];
  stockHistoryTotal: number;
  stockHistoryHasMore: boolean;
  isLoadingStockHistory: boolean;
  isLoadingMoreStockHistory: boolean;
  stockHistoryError: HistoryDrawerProps['error'];
  stockHistoryFilters: HistoryDrawerProps['filters'];
  onStockHistoryRangeChange: (range: StockHistoryRange) => void;
  onLoadMoreStockHistory: () => void;
  onSelectHistoryRecord: (recordId: number) => void;
  onRetryStockHistory: () => void;
  onOpenRunFlow: SummaryProps['onOpenRunFlow'];
  t: Translate;
}

/**
 * Focused stock-report workspace. It is intentionally independent from tab
 * routing and report fetching, so the parent page remains an orchestrator.
 */
export const SelectedReportWorkspace: React.FC<SelectedReportWorkspaceProps> = ({
  selectedReport,
  sectionRef,
  poolReport,
  watermark,
  watermarkText,
  consoleStockLabel,
  consoleStockName,
  consoleStockCode,
  consoleStockPrice,
  consoleStockChangePct,
  isMarketReviewHistoryReport,
  isAnalyzing,
  isMarketReviewRunning,
  isHistoryTrendOpen,
  isHistoryTrendUnavailable,
  onReanalyze,
  onAskFollowUp,
  onRerunMarketReview,
  onOpenMarkdown,
  onOpenHistoryTrend,
  onCloseHistoryTrend,
  stockHistoryItems,
  stockHistoryTotal,
  stockHistoryHasMore,
  isLoadingStockHistory,
  isLoadingMoreStockHistory,
  stockHistoryError,
  stockHistoryFilters,
  onStockHistoryRangeChange,
  onLoadMoreStockHistory,
  onSelectHistoryRecord,
  onRetryStockHistory,
  onOpenRunFlow,
  t,
}) => (
  <div
    ref={sectionRef}
    data-testid="console-section"
    className={`relative isolate ${isHistoryTrendOpen ? 'max-w-none space-y-3 pb-0 transition-all' : 'space-y-2 pb-0 transition-all'}`}
  >
    {poolReport ? (
      <div
        data-testid="console-pool-hint"
        className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-amber-500/25 bg-amber-500/[0.06] px-2.5 py-1 text-[10px] text-muted-text"
      >
        <span className="font-semibold text-amber-400">{uiText('auto.components.1515')}</span>
        <span>{uiText('auto.pages.675')} {formatPoolAge(poolReport.generatedAt)}</span>
        {poolReport.stale ? (
          <span className="text-amber-400">{uiText('auto.pages.676')}</span>
        ) : (
          <span>{uiText('auto.pages.677')}</span>
        )}
      </div>
    ) : null}

    {consoleStockLabel && watermark.enabled ? (
      <div
        aria-hidden="true"
        data-testid="console-stock-watermark"
        data-repeat={watermark.repeat ? 'true' : 'false'}
        data-density={watermark.density}
        data-irregular={watermark.irregular ? 'true' : 'false'}
        data-size-jitter={watermark.sizeJitter ? 'true' : 'false'}
        className="pointer-events-none absolute inset-0 z-40 flex select-none flex-wrap overflow-hidden"
        style={
          {
            ...buildWatermarkContainerStyle(watermark),
            '--console-wm-size': `${watermark.size}px`,
          } as React.CSSProperties
        }
      >
        {Array.from({ length: watermarkItemCount(watermark) }).map((_, index) => (
          <span
            key={index}
            data-testid="console-stock-watermark-item"
            className="whitespace-nowrap font-black leading-none tracking-tighter text-foreground text-[length:calc(var(--console-wm-size)*0.45)] sm:text-[length:calc(var(--console-wm-size)*0.7)] lg:text-[length:var(--console-wm-size)]"
            style={{
              ...buildWatermarkItemWidthStyle(watermark),
              ...buildWatermarkJitterStyle(watermark, index),
              // 铺满时按格子收缩字号，避免相邻/上下瓦片互相压字
              fontSize: buildWatermarkFitFontSize(watermark, watermarkText),
            }}
          >
            {watermarkText}
          </span>
        ))}
      </div>
    ) : null}

    <div className="flex min-w-0 flex-1 flex-col gap-1.5">
      <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1.5">
        {/* 移动端：正在浏览 + 四个功能按钮独占一行，meta chips 换行到下一行，
            避免窄屏时名称/代码与按钮挤压重叠。 */}
        <div className="flex min-w-0 flex-1 items-center gap-2 sm:flex-none">
          <div className="flex min-w-0 items-baseline gap-1.5">
            {consoleStockLabel ? (
              <Tooltip content={`正在浏览：${consoleStockLabel}`} className="min-w-0">
                <span
                  data-testid="console-current-stock"
                  className="flex min-w-0 items-baseline gap-1.5"
                >
                  <span className="shrink-0 text-[10px] font-medium text-muted-text">{uiText('auto.pages.661')}</span>
                  {consoleStockName ? (
                    <span className="truncate text-sm font-bold leading-none text-foreground">
                      {consoleStockName}
                    </span>
                  ) : null}
                  {consoleStockCode ? (
                    <span className="shrink-0 font-mono text-[11px] leading-none text-secondary-text">
                      {consoleStockCode}
                    </span>
                  ) : null}
                </span>
              </Tooltip>
            ) : null}
          </div>

          <div className="flex shrink-0 items-center gap-0.5 rounded-lg border border-border/50 bg-elevated/50 p-0.5">
            {!isMarketReviewHistoryReport ? (
              <>
                <ConsoleIconAction
                  label={t('home.reanalyze')}
                  disabled={isAnalyzing || selectedReport.meta.id === undefined}
                  onClick={onReanalyze}
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                </ConsoleIconAction>
                <ConsoleIconAction
                  label={t('home.askAi')}
                  disabled={selectedReport.meta.id === undefined}
                  onClick={onAskFollowUp}
                >
                  <MessageSquare className="h-3.5 w-3.5" />
                </ConsoleIconAction>
              </>
            ) : (
              <ConsoleIconAction
                label={t('home.rerunMarketReview')}
                disabled={isMarketReviewRunning}
                loading={isMarketReviewRunning}
                onClick={onRerunMarketReview}
              >
                <RefreshCw className="h-3.5 w-3.5" />
              </ConsoleIconAction>
            )}
            <ConsoleIconAction
              label={t('home.historyTrend')}
              disabled={selectedReport.meta.id === undefined || isHistoryTrendUnavailable}
              active={isHistoryTrendOpen}
              onClick={() => {
                if (isHistoryTrendOpen) {
                  onCloseHistoryTrend();
                  return;
                }
                void onOpenHistoryTrend();
              }}
            >
              <BarChart3 className="h-3.5 w-3.5" />
            </ConsoleIconAction>
            <ConsoleIconAction
              label={t('home.fullReport')}
              disabled={selectedReport.meta.id === undefined}
              onClick={onOpenMarkdown}
            >
              <FileText className="h-3.5 w-3.5" />
            </ConsoleIconAction>
          </div>
        </div>

        <ReportMetaChips
          meta={selectedReport.meta}
          className="min-w-0 basis-full sm:flex-1"
        />
      </div>
      <MarketForceContextHeader
        stockCode={consoleStockCode}
        stockName={consoleStockName}
        currentPrice={consoleStockPrice}
        changePct={consoleStockChangePct}
      />
    </div>

    {isHistoryTrendOpen ? (
      <StockHistoryTrendDrawer
        key={`stock-history-${selectedReport.meta.id}`}
        report={selectedReport}
        items={stockHistoryItems}
        total={stockHistoryTotal}
        hasMore={stockHistoryHasMore}
        isLoading={isLoadingStockHistory}
        isLoadingMore={isLoadingMoreStockHistory}
        error={stockHistoryError}
        filters={stockHistoryFilters}
        onClose={onCloseHistoryTrend}
        onRangeChange={onStockHistoryRangeChange}
        onLoadMore={onLoadMoreStockHistory}
        onSelectRecord={onSelectHistoryRecord}
        onRetry={onRetryStockHistory}
      />
    ) : (
      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.4 }}
      >
        <ReportSummary
          data={selectedReport}
          isHistory
          onOpenRunFlow={onOpenRunFlow}
        />
      </motion.div>
    )}
  </div>
);
