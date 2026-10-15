import type React from 'react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Activity,
  ArrowLeftRight,
  BarChart3,
  Bot,
  FlaskConical,
  Gauge,
  ListChecks,
  ScrollText,
  ShieldCheck,
  WalletCards,
} from 'lucide-react';
import { simApi } from '../api/sim';
import { AppPage } from '../components/common';
import { DesktopDownloadButton } from '../components/dashboard';
import { Badge, Tag } from '../components/common';
import { EmptyState } from '../components/common/EmptyState';
import { InlineAlert } from '../components/common/InlineAlert';
import { Button } from '../components/common/Button';
import { SimAnalysisPanel } from '../components/sim/SimAnalysisPanel';
import { SimAutoPanel } from '../components/sim/SimAutoPanel';
import { SimBacktestPanel } from '../components/sim/SimBacktestPanel';
import { SimCapitalPanel } from '../components/sim/SimCapitalPanel';
import { SimFollowPanel } from '../components/sim/SimFollowPanel';
import { SimExecutionPanel } from '../components/sim/SimExecutionPanel';
import { SimLogsPanel } from '../components/sim/SimLogsPanel';
import { SimPerformancePanel } from '../components/sim/SimPerformancePanel';
import { SimTradingPanel } from '../components/sim/SimTradingPanel';
import { SimMetricStrip } from '../components/sim/shared';
import type { SimAccount } from '../types/sim';

/**
 * 模拟量化交易台。
 *
 * 资金账户直接使用当前登录（注册）账号：进入页面时后端会按该账号自动开通并返回，
 * 不提供「新建/切换账户」，避免与注册登录体系重复。
 */
export const SimTradingPage: React.FC = () => {
  const [account, setAccount] = useState<SimAccount | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);
  const [activeTab, setActiveTab] = useState('capital');
  /** 「人机执行对比」→「台帐与绩效」钻取用的标的过滤 */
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

  const refreshAccount = useCallback(async () => {
    await loadAccount();
    setRefreshToken((value) => value + 1);
  }, [loadAccount]);

  const accountId = account?.id ?? null;

  const tabs = useMemo(
    () => [
      {
        key: 'capital',
        label: '资金管理',
        hint: '入金与流水',
        icon: WalletCards,
        children: account ? (
          <SimCapitalPanel account={account} onRefresh={refreshAccount} />
        ) : null,
      },
      {
        key: 'trading',
        label: '人工交易台',
        hint: '下单与成交',
        icon: ArrowLeftRight,
        children: (
          <SimTradingPanel
            accountId={accountId}
            accountName={account?.name ?? ''}
            onChanged={refreshAccount}
          />
        ),
      },
      {
        key: 'follow',
        label: '跟随交易',
        hint: '预设清单与一键跟随',
        icon: ListChecks,
        children: <SimFollowPanel accountId={accountId} onChanged={refreshAccount} />,
      },
      {
        key: 'auto',
        label: '自动量化操盘',
        hint: '选股与执行',
        icon: Bot,
        children: <SimAutoPanel accountId={accountId} onChanged={refreshAccount} />,
      },
      {
        key: 'logs',
        label: '自动操盘日志',
        hint: '逐轮回放',
        icon: ScrollText,
        children: <SimLogsPanel accountId={accountId} refreshToken={refreshToken} />,
      },
      {
        key: 'performance',
        label: '台帐与绩效',
        hint: '权益与盈亏',
        icon: Gauge,
        children: (
          <SimPerformancePanel
            accountId={accountId}
            refreshToken={refreshToken}
            focusSymbol={focusSymbol}
            onClearFocusSymbol={() => setFocusSymbol(null)}
            onOpenExecution={() => setActiveTab('execution')}
          />
        ),
      },
      {
        key: 'execution',
        label: '人机执行对比',
        hint: '效率与滑点',
        icon: Activity,
        children: (
          <SimExecutionPanel
            accountId={accountId}
            refreshToken={refreshToken}
            onOpenPerformance={(symbol) => {
              setFocusSymbol(symbol ?? null);
              setActiveTab('performance');
            }}
          />
        ),
      },
      {
        key: 'analysis',
        label: '量化分析',
        hint: '研判与预测',
        icon: FlaskConical,
        children: <SimAnalysisPanel accountId={accountId} onChanged={refreshAccount} />,
      },
      {
        key: 'backtest',
        label: '策略回测',
        hint: '历史验证',
        icon: FlaskConical,
        children: <SimBacktestPanel accountId={accountId} />,
      },
    ],
    [account, accountId, focusSymbol, refreshAccount, refreshToken],
  );
  const active = tabs.find((item) => item.key === activeTab) ?? tabs[0];
  const equity = account?.equity;

  return (
    <AppPage>
      <header className="overflow-hidden rounded-lg border border-border/60 bg-card/72">
        <div className="flex items-start gap-3 px-4 py-4 md:px-5">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-cyan/10 text-cyan ring-1 ring-cyan/20">
            <BarChart3 className="h-5 w-5" />
          </span>
          <div className="min-w-0">
            <span className="text-labelToken uppercase tracking-[0.16em] text-cyan">量化模拟交易</span>
            <h1 className="mt-1 text-xl font-semibold text-foreground md:text-2xl">
              股票量化分析与模拟操盘系统
            </h1>
            <p className="mt-1 max-w-3xl text-xs leading-5 text-secondary-text sm:text-sm">
              选股研判、人工操盘、自动执行、台账绩效与回测共用同一模拟账户和撮合口径。
            </p>
          </div>
          <div className="ml-auto hidden shrink-0 items-center gap-2 sm:flex">
            <DesktopDownloadButton />
            <Tag color="processing">
              <ShieldCheck className="mr-1 h-3.5 w-3.5" />
              模拟资金
            </Tag>
            {account ? <Badge variant="success">{account.name}</Badge> : null}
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
        {loading ? (
          <InlineAlert variant="info" message="正在开通并加载你的模拟账户…" />
        ) : account ? (
          <>
            {equity ? (
              <SimMetricStrip
                metrics={[
                  {
                    label: '总资产',
                    value: equity.equity.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
                    hint: `净入金 ${equity.netDeposit.toLocaleString('zh-CN')}`,
                    tone: 'primary',
                  },
                  {
                    label: '可用资金',
                    value: equity.cashAvailable.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
                    hint: `冻结 ${equity.cashFrozen.toLocaleString('zh-CN')}`,
                  },
                  {
                    label: '累计盈亏',
                    value: equity.totalPnl.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
                    hint: `收益率 ${equity.totalReturnPct.toFixed(2)}%`,
                    tone: equity.totalPnl >= 0 ? 'danger' : 'success',
                  },
                  {
                    label: '持仓市值',
                    value: equity.marketValue.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
                    hint: `浮盈 ${equity.unrealizedPnl.toLocaleString('zh-CN')}`,
                    tone: equity.unrealizedPnl >= 0 ? 'danger' : 'success',
                  },
                ]}
              />
            ) : null}

            <nav
              className="sticky top-0 z-20 flex gap-1 overflow-x-auto rounded-lg border border-border/60 bg-card/92 p-1.5 backdrop-blur [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
              aria-label="模拟量化交易页签"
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
                    className={`flex min-w-[104px] flex-1 items-center justify-center gap-2 rounded-md px-3 py-2 transition-colors ${
                      selected
                        ? 'bg-cyan/10 text-cyan ring-1 ring-cyan/20'
                        : 'text-secondary-text hover:bg-hover hover:text-foreground'
                    }`}
                  >
                    <Icon className="h-4 w-4 shrink-0" />
                    <span className="truncate text-xs font-semibold">{item.label}</span>
                  </button>
                );
              })}
            </nav>

            <div>{active?.children}</div>
          </>
        ) : (
          <EmptyState
            title="模拟账户暂不可用"
            description="账户会跟随登录账号自动开通，请稍后重试或重新登录。"
            action={<Button onClick={() => void loadAccount()}>重新加载</Button>}
          />
        )}
      </div>
    </AppPage>
  );
};

export default SimTradingPage;
