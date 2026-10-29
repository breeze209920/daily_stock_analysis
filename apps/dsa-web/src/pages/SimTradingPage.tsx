import type React from 'react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Activity,
  ArrowLeftRight,
  Bot,
  FlaskConical,
  Gauge,
  ListChecks,
  MonitorUp,
  ScrollText,
  ShieldCheck,
  WalletCards,
} from 'lucide-react';
import { simApi } from '../api/sim';
import { AppPage } from '../components/common';
import { Badge, Tag } from '../components/common';
import { Button } from '../components/common/Button';
import { EmptyState } from '../components/common/EmptyState';
import { InlineAlert } from '../components/common/InlineAlert';
import { SimAnalysisPanel } from '../components/sim/SimAnalysisPanel';
import { SimAutoPanel } from '../components/sim/SimAutoPanel';
import { SimBacktestPanel } from '../components/sim/SimBacktestPanel';
import { SimCapitalPanel } from '../components/sim/SimCapitalPanel';
import { SimExecutionPanel } from '../components/sim/SimExecutionPanel';
import { SimFollowPanel } from '../components/sim/SimFollowPanel';
import { SimLogsPanel } from '../components/sim/SimLogsPanel';
import { MultiStockMonitorPanel } from '../components/sim/MultiStockMonitorPanel';
import { SimPerformancePanel } from '../components/sim/SimPerformancePanel';
import { SimTradingDesk } from '../components/sim/SimTradingDesk';
import type { SimAccount } from '../types/sim';
import { uiText } from '../i18n/translate';

type PrimaryTab = 'desk' | 'follow' | 'monitor' | 'auto' | 'research' | 'performance' | 'capital';
type ResearchTab = 'analysis' | 'backtest';
type PerformanceTab = 'performance' | 'execution' | 'logs';
const PRIMARY_TABS: PrimaryTab[] = [
  'desk',
  'follow',
  'monitor',
  'auto',
  'research',
  'performance',
  'capital',
];

/**
 * 模拟交易主工作台。
 *
 * 交易与跟随默认同屏，账户、持仓、委托、成交和下单共用 /api/v1/sim 口径；
 * 自动策略、研究回测、绩效复盘与资金维护作为二级能力收纳，避免首页式长列表。
 */
export const SimTradingPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const requestedTab = searchParams.get('tab') as PrimaryTab | null;
  const [account, setAccount] = useState<SimAccount | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);
  const [activeTab, setActiveTab] = useState<PrimaryTab>(
    requestedTab && PRIMARY_TABS.includes(requestedTab) ? requestedTab : 'desk',
  );
  const [researchTab, setResearchTab] = useState<ResearchTab>('analysis');
  const [performanceTab, setPerformanceTab] = useState<PerformanceTab>('performance');
  const [focusSymbol, setFocusSymbol] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const loadAccount = useCallback(async () => {
    try {
      setAccount(await simApi.getAccount());
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : '模拟账户加载失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAccount();
  }, [loadAccount]);

  useEffect(() => {
    if (requestedTab && PRIMARY_TABS.includes(requestedTab)) {
      setActiveTab(requestedTab);
    }
  }, [requestedTab]);

  const refreshAccount = useCallback(async () => {
    await loadAccount();
    setRefreshToken((value) => value + 1);
  }, [loadAccount]);

  const accountId = account?.id ?? null;

  const tabs = useMemo(
    () => [
      { key: 'desk' as const, label: '交易台', icon: ArrowLeftRight },
      { key: 'follow' as const, label: '跟随交易', icon: ListChecks },
      { key: 'monitor' as const, label: '多股盯盘', icon: MonitorUp },
      { key: 'auto' as const, label: '自动操盘', icon: Bot },
      { key: 'research' as const, label: '研究分析', icon: FlaskConical },
      { key: 'performance' as const, label: '绩效复盘', icon: Gauge },
      { key: 'capital' as const, label: '资金账户', icon: WalletCards },
    ],
    [],
  );

  const renderResearch = () => (
    <div className="space-y-3">
      <div className="flex w-fit gap-1 rounded-lg border border-border/60 bg-card/70 p-1">
        {[
          { key: 'analysis' as const, label: '量化分析', icon: FlaskConical },
          { key: 'backtest' as const, label: '策略回测', icon: Activity },
        ].map((item) => {
          const Icon = item.icon;
          const selected = researchTab === item.key;
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => setResearchTab(item.key)}
              className={`inline-flex h-8 items-center gap-1.5 rounded-md px-3 text-xs font-medium transition-colors ${
                selected
                  ? 'bg-background text-foreground shadow-sm ring-1 ring-border/70'
                  : 'text-muted-text hover:text-foreground'
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {item.label}
            </button>
          );
        })}
      </div>
      {researchTab === 'analysis' ? (
        <SimAnalysisPanel accountId={accountId} onChanged={refreshAccount} />
      ) : (
        <SimBacktestPanel accountId={accountId} />
      )}
    </div>
  );

  const renderPerformance = () => (
    <div className="space-y-3">
      <div className="flex w-full gap-1 overflow-x-auto rounded-lg border border-border/60 bg-card/70 p-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        {[
          { key: 'performance' as const, label: '台账与绩效', icon: Gauge },
          { key: 'execution' as const, label: '人机执行对比', icon: Activity },
          { key: 'logs' as const, label: '自动操盘日志', icon: ScrollText },
        ].map((item) => {
          const Icon = item.icon;
          const selected = performanceTab === item.key;
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => setPerformanceTab(item.key)}
              className={`inline-flex h-8 min-w-max items-center gap-1.5 rounded-md px-3 text-xs font-medium transition-colors ${
                selected
                  ? 'bg-background text-foreground shadow-sm ring-1 ring-border/70'
                  : 'text-muted-text hover:text-foreground'
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {item.label}
            </button>
          );
        })}
      </div>
      {performanceTab === 'performance' ? (
        <SimPerformancePanel
          accountId={accountId}
          refreshToken={refreshToken}
          focusSymbol={focusSymbol}
          onClearFocusSymbol={() => setFocusSymbol(null)}
          onOpenExecution={() => setPerformanceTab('execution')}
        />
      ) : performanceTab === 'execution' ? (
        <SimExecutionPanel
          accountId={accountId}
          refreshToken={refreshToken}
          onOpenPerformance={(nextSymbol) => {
            setFocusSymbol(nextSymbol ?? null);
            setPerformanceTab('performance');
          }}
        />
      ) : (
        <SimLogsPanel accountId={accountId} refreshToken={refreshToken} />
      )}
    </div>
  );

  const renderActive = () => {
    if (activeTab === 'desk') {
      return <SimTradingDesk mode="page" />;
    }
    if (activeTab === 'follow') {
      return <SimFollowPanel accountId={accountId} onChanged={refreshAccount} />;
    }
    if (activeTab === 'monitor') {
      return <MultiStockMonitorPanel accountId={accountId} />;
    }
    if (activeTab === 'auto') {
      return <SimAutoPanel accountId={accountId} onChanged={refreshAccount} />;
    }
    if (activeTab === 'research') return renderResearch();
    if (activeTab === 'performance') return renderPerformance();
    return account ? (
      <SimCapitalPanel account={account} onRefresh={refreshAccount} />
    ) : (
      <EmptyState
        title={uiText('auto.pages.372')}
        description={uiText('auto.pages.373')}
        action={<Button onClick={() => void loadAccount()}>重新加载</Button>}
      />
    );
  };

  return (
    <AppPage>
      <header className="border-b border-border/60 pb-3">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex min-w-0 items-center gap-2.5">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-cyan/10 text-cyan ring-1 ring-cyan/20">
              <ArrowLeftRight className="h-4 w-4" />
            </span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-lg font-semibold text-foreground sm:text-xl">{uiText('auto.pages.374')}</h1>
                <Tag color="processing">
                  <ShieldCheck className="mr-1 h-3.5 w-3.5" />
                  {uiText('auto.pages.375')}
                </Tag>
                {account ? <Badge variant="success">{account.name}</Badge> : null}
              </div>
              <p className="mt-0.5 text-[11px] text-muted-text">
                {uiText('auto.pages.376')}
              </p>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <Button
              size="sm"
              variant="secondary"
              isLoading={loading}
              loadingText={uiText('auto.components.1550')}
              onClick={() => void refreshAccount()}
            >
              {uiText('auto.pages.377')}
            </Button>
          </div>
        </div>
      </header>

      <div className="mt-3 flex flex-col gap-3">
        {error ? (
          <InlineAlert
            variant="danger"
            message={error}
            action={<Button size="sm" variant="outline" onClick={() => void loadAccount()}>重试</Button>}
          />
        ) : null}
        {loading && !account ? (
          <InlineAlert variant="info" message="正在加载模拟账户…" />
        ) : null}

        <nav
          className="sticky top-0 z-20 flex gap-1 overflow-x-auto rounded-lg border border-border/60 bg-card/92 p-1.5 backdrop-blur [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
          aria-label={uiText('auto.pages.378')}
        >
          {tabs.map((item) => {
            const Icon = item.icon;
            const selected = item.key === activeTab;
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => setActiveTab(item.key)}
                aria-current={selected ? 'page' : undefined}
                className={`flex h-9 min-w-[94px] flex-1 items-center justify-center gap-1.5 rounded-md px-3 text-xs font-semibold transition-colors ${
                  selected
                    ? 'bg-cyan/10 text-cyan ring-1 ring-cyan/20'
                    : 'text-secondary-text hover:bg-hover hover:text-foreground'
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" />
                <span className="truncate">{item.label}</span>
              </button>
            );
          })}
        </nav>

        <div>{renderActive()}</div>
      </div>
    </AppPage>
  );
};

export default SimTradingPage;
