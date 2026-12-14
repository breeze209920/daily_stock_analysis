import React, { Suspense, lazy } from 'react';
import { MarketForceContextHeader } from '../../components/dashboard/MarketForceContextHeader';
import { HomePanelSkeleton } from './lazyHomePanels';
import { uiText } from '../../i18n/translate';

const PredictionPanel = lazy(() =>
  import('../../components/common/PredictionPanel').then((module) => ({
    default: module.PredictionPanel,
  })),
);

export interface ConsoleBrowseWorkspaceProps {
  stockCode: string;
  stockName: string;
  currentPrice?: number | null;
  changePct?: number | null;
  /** 深度分析任务是否在跑；false 表示只浏览、尚未提交分析 */
  analyzing: boolean;
  /** 任务进度（0 表示还没拿到进度，显示「启动中」） */
  progress: number;
  /** 任务阶段文案，例如「航发科技：正在聚合基本面与趋势数据」 */
  message?: string | null;
}

/**
 * 未分析个股的「浏览态」中控台。
 *
 * 为什么要有这块：点一只没有报告的个股时，中控台原先被一张「正在分析」占位卡独占，
 * 报告回来之前行情 / 凯利 / 引擎信号全都看不到（用户反馈「没分析过的个股很难打开中控台」）。
 * 这里把占位卡换成真面板：行情取自父页面的实时报价，四价预测 / 凯利 / 引擎信号由
 * `PredictionPanel` 按代码自取；深度分析继续在后台跑，报告到达后父页面自动切到
 * `SelectedReportWorkspace`，这块随之卸载。
 */
export const ConsoleBrowseWorkspace: React.FC<ConsoleBrowseWorkspaceProps> = ({
  stockCode,
  stockName,
  currentPrice,
  changePct,
  analyzing,
  progress,
  message,
}) => {
  const displayName = (stockName || stockCode || '').trim();
  return (
    <section
      data-testid="console-browse-workspace"
      className="rounded-xl border border-border/45 bg-background/25 p-3 md:p-4 backdrop-blur-sm"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="flex min-w-0 items-baseline gap-1.5">
          <span className="shrink-0 text-caption font-medium text-muted-text">{uiText('auto.pages.661')}</span>
          <span
            data-testid="console-browse-stock-name"
            className="truncate text-lg font-bold text-foreground"
          >
            {displayName}
          </span>
          {stockCode ? (
            <span
              data-testid="console-browse-stock-code"
              className="shrink-0 font-mono text-sm text-secondary-text"
            >
              {stockCode}
            </span>
          ) : null}
        </div>
        <span className="rounded-md bg-primary/15 px-2 py-0.5 text-xs font-bold text-primary ring-1 ring-primary/30">
          {analyzing ? uiText('auto.pages.222') : uiText('auto.pages.662')}
        </span>
        {analyzing && message ? (
          <span className="min-w-0 truncate text-xs text-secondary-text">{message}</span>
        ) : null}
      </div>

      {analyzing ? (
        <>
          <div className="mt-3 h-1 w-full overflow-hidden rounded-full bg-primary/15">
            <div
              className={`h-full rounded-full bg-gradient-to-r from-primary/80 to-primary ${
                progress > 0 ? 'transition-all duration-500' : 'animate-pulse'
              }`}
              style={{ width: `${progress > 0 ? progress : 30}%` }}
            />
          </div>
          <p className="mt-1.5 text-xs text-secondary-text">
            {uiText('auto.pages.224')} {progress > 0 ? `${progress}%` : uiText('auto.pages.225')}
            <span className="mx-1.5 text-muted-text">·</span>
            {uiText('auto.pages.663')}
          </p>
        </>
      ) : null}

      <MarketForceContextHeader
        stockCode={stockCode}
        stockName={stockName}
        currentPrice={currentPrice}
        changePct={changePct}
      />

      <div className="mt-2">
        <Suspense fallback={<HomePanelSkeleton minHeight={260} />}>
          <PredictionPanel stockCode={stockCode} stockName={stockName} quickOnly />
        </Suspense>
      </div>
    </section>
  );
};
