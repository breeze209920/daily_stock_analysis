import type React from 'react';
import { useEffect, useMemo, useState } from 'react';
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
  buildWatermarkItemWidthStyle,
  buildWatermarkJitterStyle,
  computeWatermarkLayout,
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
  /**
   * 当前激活的中控台页签名称。
   * 报告区在非「大盘复盘」页签下常驻显示，传入后顶部会标注「报告区独立于页签」，
   * 避免用户切到其它页签后误以为报告属于当前页签。
   */
  activeTabLabel?: string;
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
 * 水印层：按中控台区块的实测尺寸决定「字号 + 能平铺几份」。
 * 单独抽出来是为了把测量逻辑关在水印内部，不影响主工作区的渲染分支。
 */
const ConsoleWatermarkLayer: React.FC<{
  settings: ConsoleWatermarkSettings;
  text: string;
  targetRef: React.RefObject<HTMLDivElement | null>;
}> = ({ settings, text, targetRef }) => {
  const [box, setBox] = useState({ width: 0, height: 0 });

  useEffect(() => {
    const node = targetRef.current;
    if (!node || !settings.repeat) {
      setBox((prev) => (prev.width || prev.height ? { width: 0, height: 0 } : prev));
      return undefined;
    }
    const update = () => {
      const rect = node.getBoundingClientRect();
      setBox((prev) =>
        Math.abs(prev.width - rect.width) < 1 && Math.abs(prev.height - rect.height) < 1
          ? prev
          : { width: rect.width, height: rect.height },
      );
    };
    update();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update);
    observer?.observe(node);
    window.addEventListener('resize', update);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', update);
    };
  }, [targetRef, settings.repeat]);

  const layout = useMemo(() => computeWatermarkLayout(settings, text, box), [settings, text, box]);
  const itemCount = settings.repeat ? layout.columns * layout.rows : 1;

  return (
    <div
      aria-hidden="true"
      data-testid="console-stock-watermark"
      data-repeat={settings.repeat ? 'true' : 'false'}
      data-density={settings.density}
      data-irregular={settings.irregular ? 'true' : 'false'}
      data-size-jitter={settings.sizeJitter ? 'true' : 'false'}
      className="pointer-events-none absolute inset-0 z-40 flex select-none flex-wrap overflow-hidden"
      style={
        {
          ...buildWatermarkContainerStyle(settings, layout),
          '--console-wm-size': `${settings.size}px`,
        } as React.CSSProperties
      }
    >
      {Array.from({ length: itemCount }).map((_, index) => (
        <span
          key={index}
          data-testid="console-stock-watermark-item"
          className="whitespace-nowrap font-black leading-none tracking-tighter text-foreground text-[length:calc(var(--console-wm-size)*0.45)] sm:text-[length:calc(var(--console-wm-size)*0.7)] lg:text-[length:var(--console-wm-size)]"
          style={{
            ...buildWatermarkItemWidthStyle(settings),
            ...buildWatermarkJitterStyle(settings, index),
            // 铺满时字号严格跟滑杆；只有一份放不下（窄屏）才收缩
            fontSize: layout.fontSize ? `${layout.fontSize}px` : undefined,
          }}
        >
          {text}
        </span>
      ))}
    </div>
  );
};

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
  activeTabLabel,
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
    {activeTabLabel ? (
      <div
        data-testid="console-report-context"
        className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-border/60 bg-surface/40 px-2.5 py-1 text-caption text-muted-text"
      >
        <span className="font-semibold text-foreground">
          当前报告：{isMarketReviewHistoryReport
            ? '大盘复盘（历史）'
            : consoleStockName || consoleStockCode
              ? `${consoleStockName || consoleStockCode} 个股报告`
              : '已选报告'}
        </span>
        <span>
          报告区独立于页签常驻显示，下方为「{activeTabLabel}」模块
        </span>
      </div>
    ) : null}

    {poolReport ? (
      <div
        data-testid="console-pool-hint"
        className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-amber-500/25 bg-amber-500/[0.06] px-2.5 py-1 text-caption text-muted-text"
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
      <ConsoleWatermarkLayer settings={watermark} text={watermarkText} targetRef={sectionRef} />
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
                  <span className="shrink-0 text-caption font-medium text-muted-text">{uiText('auto.pages.661')}</span>
                  {consoleStockName ? (
                    <span className="truncate text-sm font-bold leading-none text-foreground">
                      {consoleStockName}
                    </span>
                  ) : null}
                  {consoleStockCode ? (
                    <span className="shrink-0 font-mono text-labelToken leading-none text-secondary-text">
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
