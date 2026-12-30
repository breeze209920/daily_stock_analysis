import type React from 'react';
import { useCallback, useEffect, useState } from 'react';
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
type GroupKey = 'trade' | 'follow' | 'auto' | 'review';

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
 * 一级入口收敛为 4 组，二级入口按组展开：
 * 人工交易 / 跟随计划 / 自动策略 / 绩效复盘，全部共用同一个模拟账户与撮合口径。
 */
const TAB_GROUPS: Array<{
  key: GroupKey;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  tabs: Array<{ key: PrimaryTab; label: string; icon: React.ComponentType<{ className?: string }> }>;
}> = [
  {
    key: 'trade',
    label: '交易',
    icon: ArrowLeftRight,
    tabs: [
      { key: 'desk', label: '交易台', icon: ArrowLeftRight },
      { key: 'monitor', label: '多股盯盘', icon: MonitorUp },
    ],
  },
  {
    key: 'follow',
    label: '跟随',
    icon: ListChecks,
    tabs: [{ key: 'follow', label: '跟随计划', icon: ListChecks }],
  },
  {
    key: 'auto',
    label: '自动',
    icon: Bot,
    tabs: [
      { key: 'auto', label: '自动操盘', icon: Bot },
      { key: 'research', label: '研究分析', icon: FlaskConical },
    ],
  },
  {
    key: 'review',
    label: '复盘',
    icon: Gauge,
    tabs: [
      { key: 'performance', label: '绩效复盘', icon: Gauge },
      { key: 'capital', label: '资金账户', icon: WalletCards },
    ],
  },
];

const GROUP_OF_TAB: Record<PrimaryTab, GroupKey> = {
  desk: 'trade',
  monitor: 'trade',
  follow: 'follow',
  auto: 'auto',
  research: 'auto',
  performance: 'review',
  capital: 'review',
};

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

  const activeGroup = TAB_GROUPS.find((group) => group.key === GROUP_OF_TAB[activeTab]) || TAB_GROUPS[0];

  const selectGroup = (key: GroupKey) => {
    const group = TAB_GROUPS.find((item) => item.key === key);
    if (!group) return;
    // 进入分组时优先保留组内当前页；否则落到组内第一个入口。
    if (!group.tabs.some((item) => item.key === activeTab)) {
      setActiveTab(group.tabs[0].key);
    }
  };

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
              <p className="mt-0.5 text-labelToken text-muted-text">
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
          className="sticky top-0 z-20 flex flex-col gap-1 rounded-lg border border-border/60 bg-card/92 p-1.5 backdrop-blur"
          aria-label={uiText('auto.pages.378')}
        >
          <div className="flex gap-1 overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            {TAB_GROUPS.map((group) => {
              const Icon = group.icon;
              const selected = group.key === activeGroup.key;
              return (
                <button
                  key={group.key}
                  type="button"
                  data-compact
                  onClick={() => selectGroup(group.key)}
                  aria-current={selected ? 'page' : undefined}
                  className={`flex h-9 min-w-[86px] flex-1 items-center justify-center gap-1.5 rounded-md px-3 text-xs font-semibold transition-colors ${
                    selected
                      ? 'bg-cyan/10 text-cyan ring-1 ring-cyan/20'
                      : 'text-secondary-text hover:bg-hover hover:text-foreground'
                  }`}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  <span className="truncate">{group.label}</span>
                </button>
              );
            })}
          </div>
          {activeGroup.tabs.length > 1 ? (
            <div className="flex gap-1 overflow-x-auto pl-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
              {activeGroup.tabs.map((item) => {
                const Icon = item.icon;
                const selected = item.key === activeTab;
                return (
                  <button
                    key={item.key}
                    type="button"
                    onClick={() => setActiveTab(item.key)}
                    aria-current={selected ? 'page' : undefined}
                    className={`inline-flex h-7 min-w-max items-center gap-1 rounded px-2.5 text-labelToken font-medium transition-colors ${
                      selected
                        ? 'bg-background text-foreground ring-1 ring-border/70'
                        : 'text-muted-text hover:text-foreground'
                    }`}
                  >
                    <Icon className="h-3 w-3 shrink-0" />
                    {item.label}
                  </button>
                );
              })}
            </div>
          ) : null}
        </nav>

        <div>{renderActive()}</div>
      </div>
    </AppPage>
  );
};

export default SimTradingPage;
