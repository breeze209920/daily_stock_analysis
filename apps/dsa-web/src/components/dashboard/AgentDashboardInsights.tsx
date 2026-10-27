import React, { useEffect, useState } from 'react';
import { Loader2, Radar } from 'lucide-react';

import { dashboardApi, type DashboardCapabilities } from '../../api/dashboard';
import { useOptionalReasoningHub } from '../../contexts/ReasoningHubContext';
import { useInViewport } from '../../hooks/useInViewport';
import { useCrawlerStore } from '../../stores/crawlerStore';
import { DashboardCrawlerConsole } from './DashboardCrawlerConsole';
import { DashboardOhlcForecastPanel } from './DashboardOhlcForecastPanel';
import { DashboardWeeklyReportPanel } from './DashboardWeeklyReportPanel';

const DEFAULT_CODE = 'SH000001';

export interface AgentDashboardInsightsProps {
  className?: string;
}

/**
 * 大屏下方的一体化研判面板：个股周报 + OHLC 四价预测 + 蜘蛛爬虫调度。
 *
 * - 三块共用同一个标的输入，避免各自重复取数口径；
 * - 能力开关由 `GET /dashboard/capabilities` 下发，停用的模块只显示停用说明；
 * - 手动刷新 / 采集动作登记到推理中枢流水（`pushEvent`），便于和其它模块对齐。
 */
export const AgentDashboardInsights: React.FC<AgentDashboardInsightsProps> = ({ className }) => {
  const activeStock = useCrawlerStore((state) => state.activeStock);
  const hub = useOptionalReasoningHub();
  const [code, setCode] = useState(activeStock || DEFAULT_CODE);
  const [draft, setDraft] = useState(activeStock || DEFAULT_CODE);
  const [capabilities, setCapabilities] = useState<DashboardCapabilities | null>(null);
  const [capsError, setCapsError] = useState(false);
  /** 首屏不抢带宽：滚到面板附近（200px 预取）后再挂载三个数据面板。 */
  const [wrapRef, inView] = useInViewport<HTMLDivElement>({ rootMargin: '200px' });

  useEffect(() => {
    let disposed = false;
    void dashboardApi.getCapabilities()
      .then((data) => {
        if (!disposed) setCapabilities(data);
      })
      .catch(() => {
        // 能力清单读取失败时按「全部启用」降级，接口自身仍会按配置返回 404
        if (!disposed) setCapsError(true);
      });
    return () => {
      disposed = true;
    };
  }, []);

  const weatherEnabled = capabilities?.weatherEnabled ?? true;
  const weeklyEnabled = capabilities?.weeklyReportEnabled ?? true;
  const forecastEnabled = capabilities?.ohlcForecastEnabled ?? true;
  const crawlerEnabled = capabilities?.crawlerEnabled ?? true;
  const pushEvent = hub?.pushEvent;

  const onActivity = (title: string, detail: string) => {
    pushEvent?.(title, detail);
  };

  return (
    <div
      ref={wrapRef}
      data-testid="agent-dashboard-insights"
      className={`mb-2 w-full ${className ?? ''}`}
    >
      <div className="mb-1.5 flex flex-wrap items-center gap-2">
        <Radar className="h-4 w-4 text-primary" />
        <h2 className="text-sm font-semibold text-foreground">智能体研判面板</h2>
        <form
          className="flex items-center gap-1.5"
          onSubmit={(event) => {
            event.preventDefault();
            const next = draft.trim().toUpperCase();
            if (next) setCode(next);
          }}
        >
          <input
            data-testid="agent-dashboard-code-input"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            aria-label="研判标的代码"
            placeholder="如 600519 / hk00700 / AAPL"
            className="w-36 rounded-md border border-border/50 bg-background/40 px-2 py-1 font-mono text-[11px] text-foreground outline-none focus:border-primary/50"
          />
          <button
            type="submit"
            className="rounded-md border border-border/50 px-2 py-1 text-[10px] text-muted-foreground hover:border-primary/50 hover:text-foreground"
          >
            切换
          </button>
        </form>
        <span className="text-[10px] text-muted-foreground">
          当前标的 <b className="font-mono text-foreground/80">{code}</b>
          {capsError ? ' · 能力清单读取失败，按默认启用' : ''}
        </span>
        {!capabilities && !capsError ? (
          <Loader2 className="h-3 w-3 animate-spin text-muted-foreground" />
        ) : null}
      </div>

      {inView ? (
        <div className="grid grid-cols-1 gap-2 xl:grid-cols-3">
          <DashboardWeeklyReportPanel
            code={code}
            enabled={weeklyEnabled}
            onActivity={onActivity}
          />
          <DashboardOhlcForecastPanel
            code={code}
            enabled={forecastEnabled}
            onActivity={onActivity}
          />
          <DashboardCrawlerConsole
            code={code}
            enabled={crawlerEnabled}
            onActivity={onActivity}
          />
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-2 xl:grid-cols-3">
          {[0, 1, 2].map((index) => (
            <div
              key={index}
              className="h-28 animate-pulse rounded-xl border border-border/45 bg-background/25"
            />
          ))}
        </div>
      )}

      {!weatherEnabled ? (
        <p className="mt-1 text-[10px] text-muted-foreground">
          天气预测已按配置停用（DSA_WEATHER_ENABLED=false），不影响 K 线与四价数据链路。
        </p>
      ) : null}
    </div>
  );
};
