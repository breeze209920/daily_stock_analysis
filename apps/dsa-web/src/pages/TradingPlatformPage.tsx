import type React from 'react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Activity,
  ArrowDownToLine,
  BarChart3,
  Bot,
  KeyRound,
  LogOut,
  Play,
  RefreshCw,
  Save,
  ShieldCheck,
  SlidersHorizontal,
  Square,
  Trash2,
  TrendingUp,
  Users,
  WalletCards,
} from 'lucide-react';
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip as ChartTooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  platformApi,
  type PlatformAuthStatus,
  type PlatformBacktestDetail,
  type PlatformBacktestRun,
  type PlatformBrokerCredential,
  type PlatformBrokerPosition,
  type PlatformBrokerSnapshot,
  type PlatformCashLedgerEntry,
  type PlatformEquityCurve,
  type PlatformInterventionReport,
  type PlatformMarket,
  type PlatformOrder,
  type PlatformQuote,
  type PlatformReconciliation,
  type PlatformRole,
  type PlatformRuntimeHealth,
  type PlatformStrategy,
  type PlatformStrategyAccount,
  type PlatformStrategyPosition,
  type PlatformStrategyTrade,
  type PlatformUser,
} from '../api/platform';
import { getParsedApiError } from '../api/error';
import {
  PlatformStockCockpitDrawer,
  PlatformSymbolButton,
  type PlatformStockTarget,
} from '../components/platform/PlatformStockCockpitDrawer';
import { PlatformTrendSwingChart } from '../components/platform/PlatformTrendSwingChart';
import {
  AppPage,
  Badge,
  Button,
  Card,
  EmptyState,
  Input,
  InlineAlert,
  Loading,
  Modal,
  PageHeader,
  Select,
} from '../components/common';
import { cn } from '../utils/cn';
import { formatLocalDateTime, formatNumberGrouped } from '../utils/format';
import { uiText } from '../i18n/translate';

type PlatformTab = 'overview' | 'strategies' | 'orders' | 'brokers' | 'settings' | 'users';

const DEFAULT_STRATEGY_CODE = `def initialize(context):
    context.set_universe(["USStock:AAPL"])
    context.subscribe(frequency="1d")
    context.set_warmup(20)

def handle_data(context, data):
    position = get_position()
    if position.quantity == 0 and len(data.bars) >= 20:
        order_target_percent("USStock:AAPL", 1.0, reason="entry")
    elif position.quantity > 0 and data.close < data.bars[-2]["close"]:
        order_target_percent("USStock:AAPL", 0.0, reason="exit")
`;

const formatNumber = (value?: number | null, digits = 2): string =>
  formatNumberGrouped(value, { digits, locale: 'zh-CN', empty: '--' });

const formatDateTime = (value?: string | null): string => formatLocalDateTime(value, { empty: '--' });

function statusVariant(status: string): 'default' | 'success' | 'warning' | 'danger' | 'info' {
  if (['active', 'running', 'ok', 'completed', 'filled'].includes(status)) return 'success';
  if (['pending', 'submitted', 'partially_filled', 'degraded', 'starting'].includes(status)) return 'warning';
  if (['failed', 'disabled', 'locked', 'drift'].includes(status)) return 'danger';
  if (['stopped'].includes(status)) return 'default';
  return 'info';
}

const EMPTY_SOURCE_SUMMARY = {
  source: '',
  order_count: 0,
  filled_count: 0,
  filled_quantity: 0,
  notional: 0,
  realized_pnl: 0,
  fee: 0,
};

const normalizeInterventionReport = (
  value?: PlatformInterventionReport | null,
): PlatformInterventionReport => ({
  auto: {
    ...EMPTY_SOURCE_SUMMARY,
    source: 'strategy',
    ...(value?.auto ?? {}),
  },
  manual: {
    ...EMPTY_SOURCE_SUMMARY,
    source: 'manual',
    ...(value?.manual ?? {}),
  },
  items: Array.isArray(value?.items) ? value.items : [],
});

const CASH_EVENT_LABELS: Record<string, string> = {
  initial: '初始入账',
  freeze: '买入冻结',
  unfreeze: '冻结释放',
  buy: '买入结算',
  sell: '卖出回款',
};

const cashEventLabel = (eventType: string): string => CASH_EVENT_LABELS[eventType] ?? eventType;

const EquitySparkline: React.FC<{ values: number[] }> = ({ values }) => {
  if (values.length < 2) {
    return (
      <p className="mt-3 text-xs text-muted-text">
        {uiText('auto.pages.460')}
      </p>
    );
  }
  const width = 320;
  const height = 72;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const points = values
    .map((value, index) => {
      const x = (index / (values.length - 1)) * width;
      const y = height - ((value - min) / span) * height;
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    })
    .join(' ');
  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className="mt-3 h-20 w-full text-cyan"
      role="img"
      aria-label={uiText('auto.pages.461')}
    >
      <polyline points={points} fill="none" stroke="currentColor" strokeWidth="1.5" />
    </svg>
  );
};

const toPlatformMarket = (market: string): PlatformMarket => {
  const normalized = (market || 'cn').toLowerCase();
  return normalized === 'hk' || normalized === 'us' ? normalized : 'cn';
};

const StrategyTrendPanel: React.FC<{
  symbol: string;
  market: string;
  name?: string;
  onOpenCockpit: (target: PlatformStockTarget) => void;
}> = ({ symbol, market, name, onOpenCockpit }) => {
  const [bars, setBars] = useState<Awaited<ReturnType<typeof platformApi.kline>>['bars']>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    void platformApi.kline(toPlatformMarket(market), symbol, '1D', 132)
      .then((response) => {
        if (!active) return;
        setBars(response.bars);
      })
      .catch((loadError) => {
        if (!active) return;
        setBars([]);
        setError(getParsedApiError(loadError).message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [market, symbol]);

  return (
    <div className="rounded-2xl border border-border/60 bg-card/60 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <BarChart3 className="h-4 w-4 text-cyan" />
            <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.462')}</h2>
          </div>
          <p className="mt-1 text-xs text-secondary-text">
            {uiText('auto.pages.463')}
          </p>
        </div>
        <PlatformSymbolButton
          target={{ market: toPlatformMarket(market), symbol, name }}
          onOpen={onOpenCockpit}
          className="bg-background/50"
          label={uiText('auto.pages.464')}
        />
      </div>
      <div className="mt-4">
        {loading ? (
          <div className="flex h-[300px] items-center justify-center">
            <Loading />
          </div>
        ) : error ? (
          <InlineAlert variant="danger" title={uiText('auto.pages.465')} message={error} />
        ) : bars.length > 0 ? (
          <PlatformTrendSwingChart
            bars={bars}
            market={toPlatformMarket(market)}
            symbol={symbol}
            height={300}
          />
        ) : (
          <EmptyState
            title={uiText('auto.components.1736')}
            description={uiText('auto.pages.466')}
          />
        )}
      </div>
    </div>
  );
};

const BacktestEquityPanel: React.FC<{ detail: PlatformBacktestDetail }> = ({ detail }) => {
  const metrics = detail.metrics ?? {};
  const chartData = detail.equity.map((point) => ({
    date: new Date(point.timestamp_utc * 1000).toLocaleDateString('zh-CN', {
      month: '2-digit',
      day: '2-digit',
      timeZone: 'Asia/Shanghai',
    }),
    equity: point.equity,
  }));
  const positive = Number(metrics.total_return ?? 0) >= 0;

  return (
    <section className="mt-5 rounded-xl border border-border/60 bg-background/25 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <TrendingUp className="h-4 w-4 text-cyan" />
            <h3 className="text-sm font-semibold text-foreground">{uiText('auto.pages.467')}</h3>
          </div>
          <p className="mt-1 text-xs text-muted-text">
            {detail.equity.length} {uiText('auto.pages.468')} {Number(metrics.closed_trade_count ?? metrics.trade_count ?? 0)} {uiText('auto.pages.469')}
          </p>
        </div>
        <div className="flex flex-wrap gap-3 text-right">
          <div>
            <div className="text-[10px] text-muted-text">{uiText('auto.pages.470')}</div>
            <div className={cn('font-mono text-sm font-semibold', positive ? 'text-danger' : 'text-success')}>
              {formatNumber(Number(metrics.total_return ?? 0) * 100)}%
            </div>
          </div>
          <div>
            <div className="text-[10px] text-muted-text">{uiText('auto.components.67')}</div>
            <div className="font-mono text-sm font-semibold text-warning">
              {formatNumber(Number(metrics.max_drawdown ?? 0) * 100)}%
            </div>
          </div>
          <div>
            <div className="text-[10px] text-muted-text">Sharpe</div>
            <div className="font-mono text-sm font-semibold text-foreground">
              {formatNumber(Number(metrics.sharpe_ratio ?? 0), 3)}
            </div>
          </div>
          <div>
            <div className="text-[10px] text-muted-text">{uiText('auto.components.514')}</div>
            <div className="font-mono text-sm font-semibold text-foreground">
              {metrics.win_rate == null ? '--' : `${formatNumber(Number(metrics.win_rate) * 100)}%`}
            </div>
          </div>
        </div>
      </div>
      {chartData.length >= 2 ? (
        <div className="mt-3 h-[220px] w-full">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={chartData} margin={{ top: 8, right: 6, left: 0, bottom: 0 }}>
              <defs>
                <linearGradient id="backtestEquityFill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#22d3ee" stopOpacity={0.28} />
                  <stop offset="95%" stopColor="#22d3ee" stopOpacity={0.02} />
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="3 5" stroke="hsl(var(--border))" opacity={0.65} />
              <XAxis
                dataKey="date"
                tick={{ fill: 'hsl(var(--muted-foreground))', fontSize: 10 }}
                tickLine={false}
                axisLine={false}
                minTickGap={24}
              />
              <YAxis
                width={66}
                tick={{ fill: 'hsl(var(--muted-foreground))', fontSize: 10 }}
                tickLine={false}
                axisLine={false}
                tickFormatter={(value) => formatNumber(Number(value), 0)}
                domain={['auto', 'auto']}
              />
              <ChartTooltip
                contentStyle={{
                  background: 'hsl(var(--card))',
                  border: '1px solid hsl(var(--border))',
                  borderRadius: 8,
                  fontSize: 12,
                }}
                formatter={(value) => [formatNumber(Number(value)), '权益']}
              />
              <Area
                type="monotone"
                dataKey="equity"
                stroke="#22d3ee"
                strokeWidth={1.8}
                fill="url(#backtestEquityFill)"
                isAnimationActive={false}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      ) : (
        <p className="mt-4 text-xs text-muted-text">{uiText('auto.pages.471')}</p>
      )}
    </section>
  );
};

const PlatformAuthPanel: React.FC<{
  status: PlatformAuthStatus;
  onSuccess: () => void;
}> = ({ status, onSuccess }) => {
  const [username, setUsername] = useState(status.bootstrap_required ? 'admin' : '');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (status.bootstrap_required) {
        await platformApi.bootstrap(username, password, displayName);
      } else {
        await platformApi.login(username, password);
      }
      onSuccess();
    } catch (err) {
      setError(getParsedApiError(err).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <AppPage className="max-w-2xl">
      <PageHeader
        eyebrow="Trading Platform"
        title={status.bootstrap_required ? uiText('auto.pages.692') : uiText('auto.pages.693')}
        description={uiText('auto.pages.472')}
      />
      <Card className="mt-5">
        <form className="space-y-4" onSubmit={submit}>
          <Input
            label={uiText('auto.pages.473')}
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            autoComplete="username"
            disabled={busy}
          />
          {status.bootstrap_required ? (
            <Input
              label={uiText('auto.pages.474')}
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
              disabled={busy}
            />
          ) : null}
          <Input
            label={uiText('auto.pages.475')}
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete={status.bootstrap_required ? 'new-password' : 'current-password'}
            disabled={busy}
          />
          {error ? <InlineAlert variant="danger" message={error} /> : null}
          <Button type="submit" isLoading={busy} disabled={!username || !password}>
            <ShieldCheck className="h-4 w-4" />
            {status.bootstrap_required ? uiText('auto.pages.476') : uiText('auto.pages.477')}
          </Button>
        </form>
      </Card>
    </AppPage>
  );
};

const OverviewTab: React.FC<{
  onOpenCockpit: (target: PlatformStockTarget) => void;
}> = ({ onOpenCockpit }) => {
  const [health, setHealth] = useState<PlatformRuntimeHealth | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [market, setMarket] = useState<PlatformMarket>('us');
  const [symbol, setSymbol] = useState('AAPL');
  const [quote, setQuote] = useState<PlatformQuote | null>(null);
  const [quoteError, setQuoteError] = useState<string | null>(null);
  const [quoteBusy, setQuoteBusy] = useState(false);

  const loadHealth = useCallback(async () => {
    try {
      setHealth(await platformApi.runtimeHealth());
      setHealthError(null);
    } catch (err) {
      setHealthError(getParsedApiError(err).message);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadHealth();
  }, [loadHealth]);

  const loadQuote = async () => {
    setQuoteBusy(true);
    setQuoteError(null);
    try {
      setQuote(await platformApi.quote(market, symbol));
    } catch (err) {
      setQuote(null);
      setQuoteError(getParsedApiError(err).message);
    } finally {
      setQuoteBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      <section className="rounded-2xl border border-cyan/20 bg-cyan/5 p-4 md:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.478')}</h2>
            <p className="mt-1 max-w-3xl text-sm text-secondary-text">
              {uiText('auto.pages.479')}
            </p>
          </div>
          <Badge variant="info">{uiText('auto.pages.480')}</Badge>
        </div>
        <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {[
            {
              icon: Users,
              title: '账号与权限',
              text: '管理交易账号、角色、停用状态和设备会话。',
            },
            {
              icon: Bot,
              title: '策略与回测',
              text: '保存策略版本、运行回测并下发启停与对账命令。',
            },
            {
              icon: ArrowDownToLine,
              title: '订单与成交',
              text: '承接人工和自动订单，记录冻结、成交、费用与状态。',
            },
            {
              icon: WalletCards,
              title: '券商与绩效',
              text: '同步模拟或真实券商账户，核对持仓并汇总净值绩效。',
            },
          ].map(({ icon: Icon, title, text }) => (
            <div key={title} className="rounded-xl border border-border/60 bg-background/35 p-3">
              <div className="flex items-center gap-2 text-sm font-semibold text-foreground">
                <Icon className="h-4 w-4 text-cyan" />
                {title}
              </div>
              <p className="mt-1.5 text-xs leading-relaxed text-secondary-text">{text}</p>
            </div>
          ))}
        </div>
      </section>

      <div className="grid gap-4 lg:grid-cols-[1.15fr_0.85fr]">
        <section className="rounded-2xl border border-border/60 bg-card/60 p-5">
          <div className="flex items-center justify-between gap-3">
            <div>
              <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.481')}</h2>
              <p className="mt-1 text-sm text-secondary-text">{uiText('auto.pages.482')}</p>
            </div>
            <Button variant="ghost" size="sm" aria-label={uiText('auto.components.547')} onClick={() => void loadHealth()}>
              <RefreshCw className="h-4 w-4" />
              <span className="hidden sm:inline">{uiText('auto.components.547')}</span>
            </Button>
          </div>
          {healthError ? <InlineAlert className="mt-4" variant="danger" message={healthError} /> : null}
          {health ? (
            <>
              <div className="mt-5 grid grid-cols-3 gap-3">
                <div>
                  <span className="label-uppercase">{uiText('auto.components.15')}</span>
                  <div className="mt-2">
                    <Badge variant={statusVariant(health.status)}>{health.status}</Badge>
                  </div>
                </div>
                <div>
                  <span className="label-uppercase">{uiText('auto.pages.483')}</span>
                  <p className="mt-2 text-sm font-semibold text-foreground">{health.process_role}</p>
                </div>
                <div>
                  <span className="label-uppercase">{uiText('auto.pages.484')}</span>
                  <p className="mt-2 text-sm font-semibold text-foreground">{health.database_backend}</p>
                </div>
              </div>
              <div className="mt-5 overflow-x-auto">
                <table className="w-full min-w-[560px] text-left text-sm">
                  <thead className="border-b border-border/60 text-xs uppercase text-muted-text">
                    <tr>
                      <th className="px-2 py-2">Worker</th>
                      <th className="px-2 py-2">{uiText('auto.pages.485')}</th>
                      <th className="px-2 py-2">{uiText('auto.components.15')}</th>
                      <th className="px-2 py-2">{uiText('auto.components.1986')}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/40">
                    {health.workers.map((worker) => (
                      <tr key={worker.worker_id}>
                        <td className="px-2 py-3 font-mono text-xs text-foreground">{worker.worker_id}</td>
                        <td className="px-2 py-3">{worker.role}</td>
                        <td className="px-2 py-3">
                          <Badge variant={statusVariant(worker.status)}>{worker.status}</Badge>
                        </td>
                        <td className="px-2 py-3 text-secondary-text">{formatDateTime(worker.heartbeat_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {health.workers.length === 0 ? (
                  <EmptyState
                    title={uiText('auto.pages.486')}
                    description={uiText('auto.pages.487')}
                  />
                ) : null}
              </div>
            </>
          ) : !healthError ? (
            <Loading className="mt-5" />
          ) : null}
        </section>

        <section className="rounded-2xl border border-border/60 bg-card/60 p-5">
          <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.488')}</h2>
          <div className="mt-4 grid grid-cols-[110px_1fr] gap-3">
            <Select
              value={market}
              onChange={(value) => setMarket(value as PlatformMarket)}
              options={[
                { value: 'cn', label: 'A 股' },
                { value: 'hk', label: '港股' },
                { value: 'us', label: '美股' },
              ]}
            />
            <Input value={symbol} onChange={(event) => setSymbol(event.target.value.toUpperCase())} />
          </div>
          <Button className="mt-3" onClick={() => void loadQuote()} isLoading={quoteBusy} disabled={!symbol}>
            <ArrowDownToLine className="h-4 w-4" />
            {uiText('auto.pages.489')}
          </Button>
          {quoteError ? <InlineAlert className="mt-4" variant="danger" message={quoteError} /> : null}
          {quote ? (
            <div className="mt-5 grid grid-cols-2 gap-4">
              <div>
                <span className="label-uppercase">{uiText('auto.components.884')}</span>
                <p className="mt-1 text-2xl font-semibold text-foreground">{formatNumber(quote.price, 4)}</p>
              </div>
              <div>
                <span className="label-uppercase">{uiText('auto.components.704')}</span>
                <p className={cn('mt-1 text-xl font-semibold', (quote.change_percent ?? 0) >= 0 ? 'text-success' : 'text-danger')}>
                  {quote.change_percent == null ? '--' : `${formatNumber(quote.change_percent, 2)}%`}
                </p>
              </div>
              <div>
                <span className="label-uppercase">{uiText('auto.pages.490')}</span>
                <p className="mt-1 text-sm text-foreground">
                  {formatNumber(quote.open)} / {formatNumber(quote.high)}
                </p>
              </div>
              <div>
                <span className="label-uppercase">{uiText('auto.pages.491')}</span>
                <p className="mt-1 text-sm text-foreground">
                  {formatNumber(quote.low)} / {formatNumber(quote.previous_close)}
                </p>
              </div>
              <div className="col-span-2 flex items-center justify-between border-t border-border/40 pt-3">
                <div className="flex items-center gap-2 text-xs text-secondary-text">
                  <PlatformSymbolButton
                    target={{ market, symbol: quote.symbol, name: quote.symbol }}
                    onOpen={onOpenCockpit}
                    label={uiText('auto.pages.492')}
                  />
                  <span>{uiText('auto.pages.493')}{quote.source}</span>
                </div>
                <Badge variant="info">{quote.currency || market.toUpperCase()}</Badge>
              </div>
            </div>
          ) : null}
        </section>
      </div>
    </div>
  );
};

const StrategiesTab: React.FC<{
  onOpenCockpit: (target: PlatformStockTarget) => void;
  onOpenConsole: (symbol: string, name?: string) => void;
}> = ({ onOpenCockpit, onOpenConsole }) => {
  const [strategies, setStrategies] = useState<PlatformStrategy[]>([]);
  const [backtests, setBacktests] = useState<PlatformBacktestRun[]>([]);
  const [backtestDetail, setBacktestDetail] = useState<PlatformBacktestDetail | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [createForm, setCreateForm] = useState({
    name: '',
    market: 'us' as PlatformMarket,
    symbol: 'AAPL',
    broker_id: 'paper' as 'paper' | 'alpaca' | 'ibkr',
    initial_capital: 100000,
  });
  const [code, setCode] = useState(DEFAULT_STRATEGY_CODE);
  const [account, setAccount] = useState<PlatformStrategyAccount | null>(null);
  const [ledger, setLedger] = useState<PlatformCashLedgerEntry[]>([]);
  const [positions, setPositions] = useState<PlatformStrategyPosition[]>([]);
  const [trades, setTrades] = useState<PlatformStrategyTrade[]>([]);
  const [equity, setEquity] = useState<PlatformEquityCurve | null>(null);
  const [interventions, setInterventions] = useState<PlatformInterventionReport | null>(null);
  const [confirmCreate, setConfirmCreate] = useState(false);

  const selected = useMemo(
    () => strategies.find((item) => item.id === selectedId) ?? null,
    [selectedId, strategies],
  );

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const items = await platformApi.strategies();
      setStrategies(items);
      if (!selectedId && items.length > 0) setSelectedId(items[0].id);
      setError(null);
    } catch (err) {
      setError(getParsedApiError(err).message);
    } finally {
      setLoading(false);
    }
  }, [selectedId]);

  const loadBacktests = useCallback(async (strategyId: number | null) => {
    if (!strategyId) {
      setBacktests([]);
      setBacktestDetail(null);
      return;
    }
    try {
      const items = await platformApi.backtests(strategyId);
      setBacktests(items);
      const latest = items.find((item) => item.status === 'completed') ?? items[0];
      if (!latest) {
        setBacktestDetail(null);
        return;
      }
      try {
        const detail = await platformApi.backtestDetail(latest.id);
        setBacktestDetail(
          Array.isArray(detail?.equity) && Array.isArray(detail?.trades)
            ? detail
            : null,
        );
      } catch {
        setBacktestDetail(null);
      }
    } catch {
      setBacktests([]);
      setBacktestDetail(null);
    }
  }, []);

  const loadCash = useCallback(async (strategyId: number | null) => {
    if (!strategyId) {
      setAccount(null);
      setLedger([]);
      return;
    }
    try {
      const [snapshot, rows] = await Promise.all([
        platformApi.strategyAccount(strategyId),
        platformApi.strategyCashLedger(strategyId, 8),
      ]);
      setAccount(snapshot?.strategy_id ? snapshot : null);
      setLedger(Array.isArray(rows) ? rows : []);
    } catch {
      setAccount(null);
      setLedger([]);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const loadPerformance = useCallback(async (strategyId: number | null) => {
    if (!strategyId) {
      setPositions([]);
      setTrades([]);
      setEquity(null);
      setInterventions(null);
      return;
    }
    try {
      const [positionRows, tradeRows, curve, interventionReport] = await Promise.all([
        platformApi.strategyPositions(strategyId),
        platformApi.strategyTrades(strategyId, 10),
        platformApi.strategyEquity(strategyId, 500),
        platformApi.strategyInterventions(strategyId, 10),
      ]);
      setPositions(Array.isArray(positionRows) ? positionRows : []);
      setTrades(Array.isArray(tradeRows) ? tradeRows : []);
      setEquity(curve?.metrics && Array.isArray(curve.items) ? curve : null);
      setInterventions(normalizeInterventionReport(interventionReport));
    } catch {
      setPositions([]);
      setTrades([]);
      setEquity(null);
      setInterventions(null);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadBacktests(selectedId);
  }, [loadBacktests, selectedId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadCash(selectedId);
  }, [loadCash, selectedId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadPerformance(selectedId);
  }, [loadPerformance, selectedId]);

  const runAction = async (key: string, action: () => Promise<unknown>) => {
    setBusy(key);
    setError(null);
    try {
      await action();
      await load();
      await loadBacktests(selectedId);
      await loadCash(selectedId);
      await loadPerformance(selectedId);
    } catch (err) {
      setError(getParsedApiError(err).message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="grid min-w-0 gap-5 xl:grid-cols-[0.8fr_1.2fr]">
      <section className="min-w-0 space-y-4">
        <div className="rounded-2xl border border-border/60 bg-card/60 p-5">
          <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.494')}</h2>
          <div className="mt-4 space-y-3">
            <Input
              label={uiText('auto.pages.107')}
              value={createForm.name}
              onChange={(event) => setCreateForm((current) => ({ ...current, name: event.target.value }))}
            />
            <div className="grid grid-cols-[110px_1fr] gap-3">
              <Select
                value={createForm.market}
                onChange={(value) => setCreateForm((current) => ({ ...current, market: value as PlatformMarket }))}
                options={[
                  { value: 'cn', label: 'A 股' },
                  { value: 'hk', label: '港股' },
                  { value: 'us', label: '美股' },
                ]}
              />
              <Input
                value={createForm.symbol}
                onChange={(event) => setCreateForm((current) => ({ ...current, symbol: event.target.value.toUpperCase() }))}
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <Select
                label={uiText('auto.pages.495')}
                value={createForm.broker_id}
                onChange={(value) => setCreateForm((current) => ({
                  ...current,
                  broker_id: value as 'paper' | 'alpaca' | 'ibkr',
                }))}
                options={[
                  { value: 'paper', label: 'Paper' },
                  { value: 'alpaca', label: 'Alpaca' },
                  { value: 'ibkr', label: 'IBKR' },
                ]}
              />
              <Input
                label={uiText('auto.pages.496')}
                type="number"
                min={1000}
                step={1000}
                value={createForm.initial_capital}
                onChange={(event) => setCreateForm((current) => ({
                  ...current,
                  initial_capital: Number(event.target.value),
                }))}
              />
            </div>
            <Button
              isLoading={busy === 'create'}
              disabled={!createForm.name || !createForm.symbol || !(createForm.initial_capital > 0)}
              onClick={() => setConfirmCreate(true)}
            >
              <Play className="h-4 w-4" />
              {uiText('auto.pages.497')}
            </Button>
          </div>
        </div>

        <Modal
          title={uiText('auto.pages.498')}
          open={confirmCreate}
          confirmLoading={busy === 'create'}
          onCancel={() => setConfirmCreate(false)}
          onOk={() => {
            setConfirmCreate(false);
            void runAction('create', async () => {
              const strategy = await platformApi.createStrategy({
                ...createForm,
                execution_mode: createForm.broker_id === 'paper' ? 'paper' : 'live',
              });
              setSelectedId(strategy.id);
            });
          }}
        >
          <div className="space-y-3 text-sm">
            <p className="text-secondary-text">
              {uiText('auto.pages.499')}
            </p>
            <dl className="grid grid-cols-[96px_1fr] gap-y-2 rounded-xl border border-border/50 bg-background/30 p-3">
              <dt className="text-secondary-text">{uiText('auto.pages.107')}</dt>
              <dd className="font-medium text-foreground">{createForm.name || '--'}</dd>
              <dt className="text-secondary-text">{uiText('auto.pages.500')}</dt>
              <dd className="font-medium text-foreground">
                {createForm.market.toUpperCase()} · {createForm.symbol}
              </dd>
              <dt className="text-secondary-text">{uiText('auto.pages.495')}</dt>
              <dd className="font-medium text-foreground">{createForm.broker_id}</dd>
              <dt className="text-secondary-text">{uiText('auto.components.2233')}</dt>
              <dd className="text-base font-semibold text-cyan">
                {formatNumber(createForm.initial_capital)}
              </dd>
            </dl>
            <p className="text-xs text-muted-text">
              {uiText('auto.pages.501')}
            </p>
          </div>
        </Modal>

        <div className="rounded-2xl border border-border/60 bg-card/60 p-5">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.502')}</h2>
            <Button variant="ghost" size="sm" aria-label={uiText('auto.pages.503')} onClick={() => void load()}>
              <RefreshCw className="h-4 w-4" />
            </Button>
          </div>
          {loading ? <Loading className="mt-4" /> : null}
          <div className="mt-3 space-y-2">
            {strategies.map((strategy) => (
              <div
                key={strategy.id}
                className={cn(
                  'w-full rounded-xl border px-3 py-3 transition-colors',
                  selectedId === strategy.id
                    ? 'border-cyan/40 bg-cyan/10'
                    : 'border-border/50 bg-background/20 hover:bg-hover',
                )}
              >
                <button
                  type="button"
                  onClick={() => setSelectedId(strategy.id)}
                  className="flex w-full items-center justify-between gap-3 text-left"
                >
                  <span className="font-medium text-foreground">{strategy.name}</span>
                  <Badge variant={statusVariant(strategy.status)}>{strategy.status}</Badge>
                </button>
                <div className="mt-1 flex gap-2 text-xs text-secondary-text">
                  <span>{strategy.market.toUpperCase()}</span>
                  <PlatformSymbolButton
                    target={{
                      market: toPlatformMarket(strategy.market),
                      symbol: strategy.symbol,
                      name: strategy.name,
                    }}
                    onOpen={onOpenCockpit}
                    label={uiText('auto.pages.504')}
                  />
                  <span>{strategy.broker_id}</span>
                </div>
              </div>
            ))}
          </div>
          {!loading && strategies.length === 0 ? (
            <EmptyState title={uiText('auto.pages.505')} description={uiText('auto.pages.506')} />
          ) : null}
        </div>
      </section>

      <section className="min-w-0 space-y-4">
        {error ? <InlineAlert variant="danger" message={error} /> : null}
        {selected ? (
          <>
            <div className="rounded-2xl border border-border/60 bg-card/60 p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-lg font-semibold text-foreground">{selected.name}</h2>
                  <div className="mt-1 flex flex-wrap items-center gap-2 text-sm text-secondary-text">
                    <span>{selected.market.toUpperCase()}</span>
                    <PlatformSymbolButton
                      target={{
                        market: toPlatformMarket(selected.market),
                        symbol: selected.symbol,
                        name: selected.name,
                      }}
                      onOpen={onOpenCockpit}
                      label={uiText('auto.pages.507')}
                    />
                    <span>{selected.broker_id}</span>
                  </div>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button
                    size="sm"
                    variant="secondary"
                    isLoading={busy === 'start'}
                    onClick={() => void runAction('start', () => platformApi.strategyCommand(selected.id, 'start'))}
                  >
                    <Play className="h-4 w-4" />
                    {uiText('auto.components.158')}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    isLoading={busy === 'stop'}
                    onClick={() => void runAction('stop', () => platformApi.strategyCommand(selected.id, 'stop'))}
                  >
                    <Square className="h-4 w-4" />
                    {uiText('auto.pages.13')}
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    isLoading={busy === 'reconcile'}
                    onClick={() => void runAction('reconcile', () => platformApi.strategyCommand(selected.id, 'reconcile'))}
                  >
                    <RefreshCw className="h-4 w-4" />
                    {uiText('auto.pages.508')}
                  </Button>
                </div>
              </div>
              <label className="mt-5 block text-sm font-medium text-foreground" htmlFor="platform-strategy-code">
                {uiText('auto.pages.509')}
              </label>
              <textarea
                id="platform-strategy-code"
                value={code}
                onChange={(event) => setCode(event.target.value)}
                spellCheck={false}
                className="mt-2 min-h-[340px] w-full min-w-0 max-w-full resize-y rounded-xl border border-border/60 bg-background/40 p-4 font-mono text-xs text-foreground outline-none focus:border-cyan/40"
              />
              <div className="mt-3 flex flex-wrap gap-2">
                <Button
                  isLoading={busy === 'version'}
                  onClick={() => void runAction(
                    'version',
                    () => platformApi.createStrategyVersion(selected.id, code),
                  )}
                >
                  <Save className="h-4 w-4" />
                  {uiText('auto.pages.510')}
                </Button>
                <Button
                  variant="gradient"
                  isLoading={busy === 'backtest'}
                  onClick={() => void runAction(
                    'backtest',
                    () => platformApi.runBacktest(selected.id, selected.initial_capital),
                  )}
                >
                  <BarChart3 className="h-4 w-4" />
                  {uiText('auto.components.2234')}
                </Button>
              </div>
            </div>

            <StrategyTrendPanel
              symbol={selected.symbol}
              market={selected.market}
              name={selected.name}
              onOpenCockpit={onOpenCockpit}
            />

            {interventions ? (
              <div className="rounded-2xl border border-border/60 bg-card/60 p-5">
                <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.511')}</h2>
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full min-w-[520px] text-left text-xs">
                    <thead className="border-b border-border/60 text-muted-text">
                      <tr>
                        <th className="px-2 py-2">{uiText('auto.components.703')}</th>
                        <th className="px-2 py-2">{uiText('auto.pages.512')}</th>
                        <th className="px-2 py-2">{uiText('auto.components.695')}</th>
                        <th className="px-2 py-2">{uiText('auto.components.696')}</th>
                        <th className="px-2 py-2">{uiText('auto.components.697')}</th>
                        <th className="px-2 py-2">{uiText('auto.components.1698')}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border/40">
                      <tr>
                        <td className="px-2 py-2">
                          <Badge variant="info">{uiText('auto.pages.513')}</Badge>
                        </td>
                        <td className="px-2 py-2">{formatNumber(interventions.auto.order_count, 0)}</td>
                        <td className="px-2 py-2">{formatNumber(interventions.auto.filled_count, 0)}</td>
                        <td className="px-2 py-2">{formatNumber(interventions.auto.notional)}</td>
                        <td
                          className={cn(
                            'px-2 py-2 font-medium',
                            interventions.auto.realized_pnl < 0 ? 'text-danger' : 'text-success',
                          )}
                        >
                          {formatNumber(interventions.auto.realized_pnl)}
                        </td>
                        <td className="px-2 py-2">{formatNumber(interventions.auto.fee)}</td>
                      </tr>
                      <tr>
                        <td className="px-2 py-2">
                          <Badge variant="warning">{uiText('auto.components.2417')}</Badge>
                        </td>
                        <td className="px-2 py-2">{formatNumber(interventions.manual.order_count, 0)}</td>
                        <td className="px-2 py-2">{formatNumber(interventions.manual.filled_count, 0)}</td>
                        <td className="px-2 py-2">{formatNumber(interventions.manual.notional)}</td>
                        <td
                          className={cn(
                            'px-2 py-2 font-medium',
                            interventions.manual.realized_pnl < 0 ? 'text-danger' : 'text-success',
                          )}
                        >
                          {formatNumber(interventions.manual.realized_pnl)}
                        </td>
                        <td className="px-2 py-2">{formatNumber(interventions.manual.fee)}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
                {interventions.items.length === 0 ? (
                  <p className="mt-3 text-xs text-muted-text">
                    {uiText('auto.pages.514')}
                  </p>
                ) : (
                  <ul className="mt-3 divide-y divide-border/40">
                    {interventions.items.map((item) => (
                      <li
                        key={item.order_id}
                        className="flex items-center justify-between gap-3 py-2 text-xs"
                      >
                        <span className="text-secondary-text">
                          <Badge variant={item.side === 'buy' ? 'success' : 'warning'}>
                            {item.side === 'buy' ? uiText('auto.components.721') : uiText('auto.components.722')}
                          </Badge>
                          <PlatformSymbolButton
                            target={{
                              market: toPlatformMarket(item.market),
                              symbol: item.symbol,
                              name: item.name,
                            }}
                            onOpen={onOpenCockpit}
                            className="ml-1"
                            label={uiText('auto.pages.515')}
                          />
                          <span className="ml-2">
                            {formatNumber(item.quantity, 4)} @{' '}
                            {formatNumber(item.avg_fill_price || item.reference_price)}
                          </span>
                          <span className="ml-2 text-muted-text">{item.status}</span>
                        </span>
                        <span className="text-muted-text">{formatDateTime(item.created_at)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ) : null}

            <div className="rounded-2xl border border-border/60 bg-card/60 p-5">
              <div className="flex items-center justify-between">
                <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.516')}</h2>
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label={uiText('auto.pages.517')}
                  onClick={() => void loadPerformance(selected.id)}
                >
                  <RefreshCw className="h-4 w-4" />
                </Button>
              </div>
              {equity ? (
                <>
                  <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
                    <div className="rounded-xl border border-border/50 bg-background/30 p-3">
                      <p className="text-xs text-secondary-text">{uiText('auto.pages.518')}</p>
                      <p className="mt-1 text-base font-semibold text-foreground">
                        {formatNumber(equity.metrics.current_equity)}
                      </p>
                    </div>
                    <div className="rounded-xl border border-border/50 bg-background/30 p-3">
                      <p className="text-xs text-secondary-text">{uiText('auto.pages.470')}</p>
                      <p
                        className={cn(
                          'mt-1 text-base font-semibold',
                          equity.metrics.total_return < 0 ? 'text-danger' : 'text-success',
                        )}
                      >
                        {formatNumber(equity.metrics.total_return * 100)}%
                      </p>
                    </div>
                    <div className="rounded-xl border border-border/50 bg-background/30 p-3">
                      <p className="text-xs text-secondary-text">{uiText('auto.components.67')}</p>
                      <p className="mt-1 text-base font-semibold text-warning">
                        {formatNumber(equity.metrics.max_drawdown * 100)}%
                      </p>
                    </div>
                    <div className="rounded-xl border border-border/50 bg-background/30 p-3">
                      <p className="text-xs text-secondary-text">{uiText('auto.pages.519')}</p>
                      <p
                        className={cn(
                          'mt-1 text-base font-semibold',
                          equity.metrics.total_pnl < 0 ? 'text-danger' : 'text-success',
                        )}
                      >
                        {formatNumber(equity.metrics.total_pnl)}
                      </p>
                    </div>
                  </div>
                  <EquitySparkline values={equity.items.map((point) => point.equity)} />
                  <p className="mt-1 text-xs text-muted-text">
                    {uiText('auto.components.541')} {formatNumber(equity.metrics.point_count, 0)} {uiText('auto.pages.520')}{' '}
                    {formatDateTime(equity.metrics.updated_at)}
                  </p>
                </>
              ) : (
                <p className="mt-3 text-xs text-muted-text">{uiText('auto.pages.521')}</p>
              )}

              <div className="mt-4">
                <h3 className="text-sm font-medium text-foreground">{uiText('auto.components.2419')}</h3>
                {positions.length === 0 ? (
                  <p className="mt-2 text-xs text-muted-text">{uiText('auto.pages.522')}</p>
                ) : (
                  <div className="mt-2 overflow-x-auto">
                    <table className="w-full min-w-[520px] text-left text-xs">
                      <thead className="border-b border-border/60 text-muted-text">
                        <tr>
                          <th className="px-2 py-2">{uiText('auto.components.336')}</th>
                          <th className="px-2 py-2">{uiText('auto.components.756')}</th>
                          <th className="px-2 py-2">{uiText('auto.components.706')}</th>
                          <th className="px-2 py-2">{uiText('auto.components.25')}</th>
                          <th className="px-2 py-2">{uiText('auto.components.707')}</th>
                          <th className="px-2 py-2">{uiText('auto.components.682')}</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border/40">
                        {positions.map((position) => (
                          <tr key={position.id}>
                            <td className="px-2 py-2">
                              <button
                                type="button"
                                onClick={() => onOpenConsole(position.symbol, position.name)}
                                className="text-left font-medium text-cyan hover:underline"
                                title={`进入 ${position.name || position.symbol} 中控台`}
                              >
                                {position.name || position.symbol}
                              </button>
                              <span className="ml-1 text-muted-text">{position.market.toUpperCase()}</span>
                            </td>
                            <td className="px-2 py-2">{formatNumber(position.quantity, 4)}</td>
                            <td className="px-2 py-2">{formatNumber(position.avg_entry_price)}</td>
                            <td className="px-2 py-2">{formatNumber(position.current_price)}</td>
                            <td className="px-2 py-2">{formatNumber(position.market_value)}</td>
                            <td
                              className={cn(
                                'px-2 py-2 font-medium',
                                position.unrealized_pnl < 0 ? 'text-danger' : 'text-success',
                              )}
                            >
                              {formatNumber(position.unrealized_pnl)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              <div className="mt-4">
                <h3 className="text-sm font-medium text-foreground">{uiText('auto.pages.524')}</h3>
                {trades.length === 0 ? (
                  <p className="mt-2 text-xs text-muted-text">{uiText('auto.pages.525')}</p>
                ) : (
                  <ul className="mt-2 divide-y divide-border/40">
                    {trades.map((trade) => (
                      <li key={trade.id} className="flex items-center justify-between gap-3 py-2 text-xs">
                        <span className="text-secondary-text">
                          <Badge variant={trade.side === 'buy' ? 'success' : 'warning'}>
                            {trade.side === 'buy' ? uiText('auto.components.721') : uiText('auto.components.722')}
                          </Badge>
                          <PlatformSymbolButton
                            target={{
                              market: toPlatformMarket(trade.market),
                              symbol: trade.symbol,
                              name: trade.name,
                            }}
                            onOpen={onOpenCockpit}
                            className="ml-1"
                            label={uiText('auto.pages.526')}
                          />
                          <span className="ml-2">
                            {formatNumber(trade.quantity, 4)} @ {formatNumber(trade.price)}
                          </span>
                          <span className="ml-2 text-muted-text">
                            {formatDateTime(trade.created_at)}
                          </span>
                        </span>
                        <span className="text-secondary-text">
                          {uiText('auto.components.1698')} {formatNumber(trade.fee)}
                          {trade.side === 'sell' ? (
                            <span
                              className={cn(
                                'ml-2 font-medium',
                                trade.realized_pnl < 0 ? 'text-danger' : 'text-success',
                              )}
                            >
                              {formatNumber(trade.realized_pnl)}
                            </span>
                          ) : null}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>

            <div className="rounded-2xl border border-border/60 bg-card/60 p-5">
              <div className="flex items-center justify-between">
                <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.527')}</h2>
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label={uiText('auto.pages.528')}
                  onClick={() => void loadCash(selected.id)}
                >
                  <RefreshCw className="h-4 w-4" />
                </Button>
              </div>
              {account ? (
                <>
                  <div className="mt-3 grid grid-cols-3 gap-3">
                    <div className="rounded-xl border border-border/50 bg-background/30 p-3">
                      <p className="text-xs text-secondary-text">{uiText('auto.pages.529')}</p>
                      <p className="mt-1 text-base font-semibold text-foreground">
                        {formatNumber(account.initial_capital)}
                      </p>
                    </div>
                    <div className="rounded-xl border border-border/50 bg-background/30 p-3">
                      <p className="text-xs text-secondary-text">{uiText('auto.components.680')}</p>
                      <p className="mt-1 text-base font-semibold text-cyan">
                        {formatNumber(account.cash_available)}
                      </p>
                    </div>
                    <div className="rounded-xl border border-border/50 bg-background/30 p-3">
                      <p className="text-xs text-secondary-text">{uiText('auto.components.2243')}</p>
                      <p className="mt-1 text-base font-semibold text-warning">
                        {formatNumber(account.cash_frozen)}
                      </p>
                    </div>
                  </div>
                  <div className="mt-4">
                    <h3 className="text-sm font-medium text-foreground">{uiText('auto.pages.530')}</h3>
                    {ledger.length === 0 ? (
                      <p className="mt-2 text-xs text-muted-text">{uiText('auto.pages.531')}</p>
                    ) : (
                      <ul className="mt-2 divide-y divide-border/40">
                        {ledger.map((entry) => (
                          <li key={entry.id} className="flex items-center justify-between gap-3 py-2 text-xs">
                            <span className="text-secondary-text">
                              {cashEventLabel(entry.event_type)}
                              <span className="ml-2 text-muted-text">
                                {formatDateTime(entry.created_at)}
                              </span>
                            </span>
                            <span
                              className={cn(
                                'font-medium',
                                entry.amount < 0 ? 'text-danger' : 'text-success',
                              )}
                            >
                              {entry.amount > 0 ? '+' : ''}
                              {formatNumber(entry.amount)}
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </>
              ) : (
                <p className="mt-3 text-xs text-muted-text">{uiText('auto.pages.532')}</p>
              )}
            </div>

            <div className="rounded-2xl border border-border/60 bg-card/60 p-5">
              <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.533')}</h2>
              <div className="mt-3 overflow-x-auto">
                <table className="w-full min-w-[620px] text-left text-sm">
                  <thead className="border-b border-border/60 text-xs uppercase text-muted-text">
                    <tr>
                      <th className="px-2 py-2">{uiText('auto.components.15')}</th>
                      <th className="px-2 py-2">{uiText('auto.pages.534')}</th>
                      <th className="px-2 py-2">{uiText('auto.pages.535')}</th>
                      <th className="px-2 py-2">Sharpe</th>
                      <th className="px-2 py-2">{uiText('auto.components.695')}</th>
                      <th className="px-2 py-2">{uiText('auto.pages.536')}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/40">
                    {backtests.map((run) => (
                      <tr key={run.id}>
                        <td className="px-2 py-3">
                          <Badge variant={statusVariant(run.status)}>{run.status}</Badge>
                        </td>
                        <td className="px-2 py-3">{formatNumber(Number(run.metrics.total_return ?? 0) * 100, 2)}%</td>
                        <td className="px-2 py-3">{formatNumber(Number(run.metrics.max_drawdown ?? 0) * 100, 2)}%</td>
                        <td className="px-2 py-3">{formatNumber(Number(run.metrics.sharpe_ratio ?? 0), 3)}</td>
                        <td className="px-2 py-3">{String(run.metrics.trade_count ?? 0)}</td>
                        <td className="px-2 py-3 text-secondary-text">{formatDateTime(run.finished_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {backtests.length === 0 ? (
                  <EmptyState title={uiText('auto.pages.537')} description={uiText('auto.pages.538')} />
                ) : null}
              </div>
              {backtestDetail ? <BacktestEquityPanel detail={backtestDetail} /> : null}
            </div>
          </>
        ) : (
          <EmptyState title={uiText('auto.pages.410')} description={uiText('auto.pages.539')} />
        )}
      </section>
    </div>
  );
};

const OrdersTab: React.FC<{
  onOpenCockpit: (target: PlatformStockTarget) => void;
}> = ({ onOpenCockpit }) => {
  const [orders, setOrders] = useState<PlatformOrder[]>([]);
  const [strategies, setStrategies] = useState<PlatformStrategy[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [form, setForm] = useState({
    market: 'us' as PlatformMarket,
    symbol: 'AAPL',
    side: 'buy' as 'buy' | 'sell',
    quantity: 1,
    strategy_id: '',
    broker_id: 'paper' as 'paper' | 'alpaca' | 'ibkr',
    order_type: 'market' as 'market' | 'limit',
    limit_price: 0,
    reference_price: 100,
  });

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [orderRows, strategyRows] = await Promise.all([
        platformApi.orders(),
        platformApi.strategies(),
      ]);
      setOrders(Array.isArray(orderRows) ? orderRows : []);
      setStrategies(Array.isArray(strategyRows) ? strategyRows : []);
      setError(null);
    } catch (err) {
      setError(getParsedApiError(err).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const createOrder = async () => {
    setBusy('create');
    setError(null);
    try {
      await platformApi.createOrder({
        ...form,
        strategy_id: form.strategy_id ? Number(form.strategy_id) : undefined,
        limit_price: form.order_type === 'limit' ? form.limit_price : undefined,
      });
      await load();
    } catch (err) {
      setError(getParsedApiError(err).message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="grid gap-5 xl:grid-cols-[0.72fr_1.28fr]">
      <section className="rounded-2xl border border-border/60 bg-card/60 p-5">
        <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.540')}</h2>
        <div className="mt-4 space-y-3">
          <Select
            label={uiText('auto.pages.541')}
            value={form.strategy_id}
            onChange={(value) => {
              const strategy = strategies.find((item) => String(item.id) === value);
              setForm((current) => ({
                ...current,
                strategy_id: value,
                market: (strategy?.market as PlatformMarket) || current.market,
                symbol: strategy?.symbol || current.symbol,
                broker_id: (strategy?.broker_id as 'paper' | 'alpaca' | 'ibkr') || current.broker_id,
              }));
            }}
            options={[
              { value: '', label: '独立订单' },
              ...strategies.map((strategy) => ({
                value: String(strategy.id),
                label: `${strategy.name} · ${strategy.symbol}`,
              })),
            ]}
          />
          <div className="grid grid-cols-[105px_1fr] gap-3">
            <Select
              value={form.market}
              onChange={(value) => setForm((current) => ({ ...current, market: value as PlatformMarket }))}
              options={[
                { value: 'cn', label: 'A 股' },
                { value: 'hk', label: '港股' },
                { value: 'us', label: '美股' },
              ]}
            />
            <Input
              value={form.symbol}
              onChange={(event) => setForm((current) => ({ ...current, symbol: event.target.value.toUpperCase() }))}
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <Select
              value={form.side}
              onChange={(value) => setForm((current) => ({ ...current, side: value as 'buy' | 'sell' }))}
              options={[
                { value: 'buy', label: '买入' },
                { value: 'sell', label: '卖出' },
              ]}
            />
            <Select
              value={form.order_type}
              onChange={(value) => setForm((current) => ({
                ...current,
                order_type: value as 'market' | 'limit',
              }))}
              options={[
                { value: 'market', label: '市价' },
                { value: 'limit', label: '限价' },
              ]}
            />
          </div>
          <div className="grid grid-cols-2 gap-3">
            <Input
              label={uiText('auto.components.756')}
              type="number"
              min="0"
              step="0.01"
              value={form.quantity}
              onChange={(event) => setForm((current) => ({ ...current, quantity: Number(event.target.value) }))}
            />
            <Input
              label={uiText('auto.components.2363')}
              type="number"
              min="0"
              value={form.reference_price}
              onChange={(event) => setForm((current) => ({ ...current, reference_price: Number(event.target.value) }))}
            />
          </div>
          {form.order_type === 'limit' ? (
            <Input
              label={uiText('auto.components.2341')}
              type="number"
              min="0"
              value={form.limit_price}
              onChange={(event) => setForm((current) => ({ ...current, limit_price: Number(event.target.value) }))}
            />
          ) : null}
          <Button
            className="w-full"
            isLoading={busy === 'create'}
            disabled={!form.symbol || form.quantity <= 0 || form.reference_price <= 0}
            onClick={() => void createOrder()}
          >
            <ArrowDownToLine className="h-4 w-4" />
            {uiText('auto.pages.542')}
          </Button>
        </div>
      </section>

      <section className="rounded-2xl border border-border/60 bg-card/60 p-5">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.543')}</h2>
            <p className="mt-1 text-sm text-secondary-text">{uiText('auto.pages.544')}</p>
          </div>
          <Button variant="ghost" size="sm" aria-label={uiText('auto.pages.545')} onClick={() => void load()}>
            <RefreshCw className="h-4 w-4" />
          </Button>
        </div>
        {error ? <InlineAlert className="mt-4" variant="danger" message={error} /> : null}
        {loading ? <Loading className="mt-4" /> : null}
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[760px] text-left text-sm">
            <thead className="border-b border-border/60 text-xs uppercase text-muted-text">
              <tr>
                <th className="px-2 py-2">{uiText('auto.components.336')}</th>
                <th className="px-2 py-2">{uiText('auto.components.764')}</th>
                <th className="px-2 py-2">{uiText('auto.components.756')}</th>
                <th className="px-2 py-2">{uiText('auto.components.695')}</th>
                <th className="px-2 py-2">{uiText('auto.components.125')}</th>
                <th className="px-2 py-2">{uiText('auto.components.15')}</th>
                <th className="px-2 py-2">{uiText('auto.pages.546')}</th>
                <th className="px-2 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-border/40">
              {orders.map((order) => (
                <tr key={order.id}>
                  <td className="px-2 py-3">
                    {order.symbol ? (
                      <PlatformSymbolButton
                        target={{
                          market: toPlatformMarket(order.market),
                          symbol: order.symbol,
                          name: order.name,
                        }}
                        onOpen={onOpenCockpit}
                        showName
                        label={uiText('auto.pages.547')}
                      />
                    ) : (
                      <span className="font-mono text-xs text-muted-text">#{order.instrument_id}</span>
                    )}
                    <div className="mt-1">
                      <Badge variant={order.source === 'strategy' ? 'info' : 'warning'}>
                        {order.source === 'strategy' ? uiText('auto.components.511') : uiText('auto.components.2388')}
                      </Badge>
                    </div>
                  </td>
                  <td className="px-2 py-3">{order.side}</td>
                  <td className="px-2 py-3">{formatNumber(order.quantity, 4)}</td>
                  <td className="px-2 py-3">{formatNumber(order.quantity_filled, 4)}</td>
                  <td className="px-2 py-3">{formatNumber(order.avg_fill_price, 4)}</td>
                  <td className="px-2 py-3">
                    <Badge variant={statusVariant(order.status)}>{order.status}</Badge>
                  </td>
                  <td className="px-2 py-3">{order.broker_id}</td>
                  <td className="px-2 py-3 text-right">
                    {['pending', 'submitted', 'partially_filled'].includes(order.status) ? (
                      <Button
                        size="sm"
                        variant="danger-subtle"
                        isLoading={busy === `cancel-${order.id}`}
                        onClick={() => void (async () => {
                          setBusy(`cancel-${order.id}`);
                          try {
                            await platformApi.cancelOrder(order.id);
                            await load();
                          } finally {
                            setBusy(null);
                          }
                        })()}
                      >
                        {uiText('auto.components.295')}
                      </Button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!loading && orders.length === 0 ? (
            <EmptyState title={uiText('auto.pages.548')} description={uiText('auto.pages.549')} />
          ) : null}
        </div>
      </section>
    </div>
  );
};

const BrokersTab: React.FC<{
  onOpenConsole: (symbol: string, name?: string) => void;
}> = ({ onOpenConsole }) => {
  const [credentials, setCredentials] = useState<PlatformBrokerCredential[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [snapshot, setSnapshot] = useState<PlatformBrokerSnapshot | null>(null);
  const [positions, setPositions] = useState<PlatformBrokerPosition[]>([]);
  const [reconciliation, setReconciliation] = useState<PlatformReconciliation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [form, setForm] = useState({
    name: '',
    broker_id: 'alpaca' as 'alpaca' | 'ibkr',
    environment: 'paper' as 'paper' | 'live',
    api_key: '',
    secret_key: '',
    ibkr_host: '127.0.0.1',
    ibkr_port: 7497,
    ibkr_client_id: 7,
    ibkr_account: '',
  });

  const load = useCallback(async () => {
    try {
      const items = await platformApi.credentials();
      setCredentials(items);
      if (!selectedId && items.length > 0) setSelectedId(items[0].id);
      setError(null);
    } catch (err) {
      setError(getParsedApiError(err).message);
    }
  }, [selectedId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const sync = async () => {
    if (!selectedId) return;
    setBusy('sync');
    setError(null);
    try {
      const result = await platformApi.syncBroker(selectedId);
      setSnapshot(result.snapshot);
      setPositions(result.positions);
      setReconciliation(await platformApi.brokerReconciliation(selectedId));
    } catch (err) {
      setError(getParsedApiError(err).message);
    } finally {
      setBusy(null);
    }
  };

  const createCredential = async () => {
    setBusy('create');
    setError(null);
    try {
      const config = form.broker_id === 'alpaca'
        ? { api_key: form.api_key, secret_key: form.secret_key }
        : {
          ibkr_host: form.ibkr_host,
          ibkr_port: form.ibkr_port,
          ibkr_client_id: form.ibkr_client_id,
          ibkr_account: form.ibkr_account,
        };
      await platformApi.createCredential({
        name: form.name,
        broker_id: form.broker_id,
        environment: form.environment,
        config,
      });
      setForm((current) => ({ ...current, name: '', api_key: '', secret_key: '' }));
      await load();
    } catch (err) {
      setError(getParsedApiError(err).message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-5">
      <div className="grid gap-5 xl:grid-cols-[0.8fr_1.2fr]">
        <section className="rounded-2xl border border-border/60 bg-card/60 p-5">
          <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.550')}</h2>
          <div className="mt-4 space-y-3">
            <Input
              label={uiText('auto.pages.551')}
              value={form.name}
              onChange={(event) => setForm((current) => ({ ...current, name: event.target.value }))}
            />
            <div className="grid grid-cols-2 gap-3">
              <Select
                value={form.broker_id}
                onChange={(value) => setForm((current) => ({
                  ...current,
                  broker_id: value as 'alpaca' | 'ibkr',
                }))}
                options={[
                  { value: 'alpaca', label: 'Alpaca' },
                  { value: 'ibkr', label: 'IBKR' },
                ]}
              />
              <Select
                value={form.environment}
                onChange={(value) => setForm((current) => ({
                  ...current,
                  environment: value as 'paper' | 'live',
                }))}
                options={[
                  { value: 'paper', label: 'Paper' },
                  { value: 'live', label: 'Live' },
                ]}
              />
            </div>
            {form.broker_id === 'alpaca' ? (
              <>
                <Input
                  label="API Key"
                  value={form.api_key}
                  onChange={(event) => setForm((current) => ({ ...current, api_key: event.target.value }))}
                />
                <Input
                  label="Secret Key"
                  type="password"
                  value={form.secret_key}
                  onChange={(event) => setForm((current) => ({ ...current, secret_key: event.target.value }))}
                />
              </>
            ) : (
              <div className="grid grid-cols-2 gap-3">
                <Input
                  label="Host"
                  value={form.ibkr_host}
                  onChange={(event) => setForm((current) => ({ ...current, ibkr_host: event.target.value }))}
                />
                <Input
                  label="Port"
                  type="number"
                  value={form.ibkr_port}
                  onChange={(event) => setForm((current) => ({ ...current, ibkr_port: Number(event.target.value) }))}
                />
                <Input
                  label="Client ID"
                  type="number"
                  value={form.ibkr_client_id}
                  onChange={(event) => setForm((current) => ({ ...current, ibkr_client_id: Number(event.target.value) }))}
                />
                <Input
                  label="Account"
                  value={form.ibkr_account}
                  onChange={(event) => setForm((current) => ({ ...current, ibkr_account: event.target.value }))}
                />
              </div>
            )}
            <Button
              className="w-full"
              isLoading={busy === 'create'}
              disabled={!form.name || (form.broker_id === 'alpaca' && (!form.api_key || !form.secret_key))}
              onClick={() => void createCredential()}
            >
              <KeyRound className="h-4 w-4" />
              {uiText('auto.pages.552')}
            </Button>
          </div>
        </section>

        <section className="rounded-2xl border border-border/60 bg-card/60 p-5">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.553')}</h2>
            <Button variant="ghost" size="sm" aria-label={uiText('auto.pages.554')} onClick={() => void load()}>
              <RefreshCw className="h-4 w-4" />
            </Button>
          </div>
          {error ? <InlineAlert className="mt-4" variant="danger" message={error} /> : null}
          <div className="mt-4 space-y-2">
            {credentials.map((credential) => (
              <div
                key={credential.id}
                className={cn(
                  'flex w-full items-center gap-2 rounded-xl border px-3 py-3',
                  selectedId === credential.id
                    ? 'border-cyan/40 bg-cyan/10'
                    : 'border-border/50 hover:bg-hover',
                )}
              >
                <button
                  type="button"
                  onClick={() => setSelectedId(credential.id)}
                  className="min-w-0 flex-1 text-left"
                >
                  <div className="font-medium text-foreground">{credential.name}</div>
                  <div className="mt-1 text-xs text-secondary-text">
                    {credential.broker_id.toUpperCase()} · {credential.environment} · {credential.key_hint || '--'}
                  </div>
                </button>
                <button
                  type="button"
                  aria-label={`删除券商凭证 ${credential.name}`}
                  onClick={() => {
                    Modal.confirm?.({
                      title: '删除券商凭证',
                      content: `确定删除「${credential.name}」吗？删除后需重新添加才能同步账户。`,
                      onOk: () => {
                        void (async () => {
                          await platformApi.deleteCredential(credential.id);
                          await load();
                        })();
                      },
                    });
                  }}
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-danger transition-colors hover:bg-danger/10 focus:outline-none focus-visible:ring-2 focus-visible:ring-danger/40"
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            ))}
            {credentials.length === 0 ? (
              <EmptyState title={uiText('auto.pages.555')} description={uiText('auto.pages.556')} />
            ) : null}
          </div>
          <Button
            className="mt-4"
            variant="gradient"
            disabled={!selectedId}
            isLoading={busy === 'sync'}
            onClick={() => void sync()}
          >
            <RefreshCw className="h-4 w-4" />
            {uiText('auto.pages.557')}
          </Button>
        </section>
      </div>

      <div className="grid gap-5 lg:grid-cols-3">
        <section className="rounded-2xl border border-border/60 bg-card/60 p-5">
          <h3 className="font-semibold text-foreground">{uiText('auto.pages.558')}</h3>
          {snapshot ? (
            <div className="mt-4 space-y-3 text-sm">
              <div className="flex justify-between"><span className="text-secondary-text">{uiText('auto.pages.559')}</span><span>{snapshot.account_id}</span></div>
              <div className="flex justify-between"><span className="text-secondary-text">{uiText('auto.pages.560')}</span><span>{formatNumber(snapshot.cash)}</span></div>
              <div className="flex justify-between"><span className="text-secondary-text">{uiText('auto.pages.561')}</span><span>{formatNumber(snapshot.equity)}</span></div>
              <div className="flex justify-between"><span className="text-secondary-text">{uiText('auto.pages.562')}</span><span>{formatNumber(snapshot.buying_power)}</span></div>
            </div>
          ) : <p className="mt-4 text-sm text-secondary-text">{uiText('auto.pages.563')}</p>}
        </section>
        <section className="rounded-2xl border border-border/60 bg-card/60 p-5 lg:col-span-2">
          <div className="flex items-center justify-between">
            <h3 className="font-semibold text-foreground">{uiText('auto.pages.564')}</h3>
            {reconciliation ? (
              <Badge variant={statusVariant(reconciliation.status)}>{reconciliation.status}</Badge>
            ) : null}
          </div>
          <div className="mt-3 overflow-x-auto">
            <table className="w-full min-w-[620px] text-left text-sm">
              <thead className="border-b border-border/60 text-xs uppercase text-muted-text">
                <tr>
                  <th className="px-2 py-2">{uiText('auto.pages.565')}</th>
                  <th className="px-2 py-2">{uiText('auto.components.764')}</th>
                  <th className="px-2 py-2">{uiText('auto.pages.566')}</th>
                  <th className="px-2 py-2">{uiText('auto.pages.567')}</th>
                  <th className="px-2 py-2">{uiText('auto.pages.568')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/40">
                {(reconciliation?.items ?? positions.map((position) => ({
                  instrument_id: position.instrument_id,
                  market: position.market,
                  symbol: position.symbol,
                  name: position.name,
                  broker_quantity: position.quantity,
                  strategy_quantity: 0,
                  drift: -position.quantity,
                  status: 'drift',
                }))).map((item) => (
                  <tr key={item.instrument_id}>
                    <td className="px-2 py-3">
                      {item.symbol ? (
                        <button
                          type="button"
                          onClick={() => onOpenConsole(item.symbol || '', item.name)}
                          className="text-left font-medium text-cyan hover:underline"
                          title={`进入 ${item.name || item.symbol} 中控台`}
                        >
                          {item.name || item.symbol}
                        </button>
                      ) : (
                        item.instrument_id
                      )}
                    </td>
                    <td className="px-2 py-3">long</td>
                    <td className="px-2 py-3">{formatNumber(item.broker_quantity, 4)}</td>
                    <td className="px-2 py-3">{formatNumber(item.strategy_quantity, 4)}</td>
                    <td className={cn('px-2 py-3', item.drift === 0 ? 'text-success' : 'text-danger')}>
                      {formatNumber(item.drift, 4)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {(reconciliation?.items.length ?? positions.length) === 0 ? (
              <EmptyState title={uiText('auto.pages.569')} description={uiText('auto.pages.570')} />
            ) : null}
          </div>
        </section>
      </div>
    </div>
  );
};

const UsersTab: React.FC = () => {
  const [users, setUsers] = useState<PlatformUser[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [form, setForm] = useState({
    username: '',
    password: '',
    role: 'trader' as PlatformRole,
    display_name: '',
    email: '',
  });

  const load = useCallback(async () => {
    try {
      setUsers(await platformApi.users());
      setError(null);
    } catch (err) {
      setError(getParsedApiError(err).message);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const createUser = async () => {
    setBusy('create');
    setError(null);
    try {
      await platformApi.createUser(form);
      setForm({ username: '', password: '', role: 'trader', display_name: '', email: '' });
      await load();
    } catch (err) {
      setError(getParsedApiError(err).message);
    } finally {
      setBusy(null);
    }
  };

  const updateUser = async (
    userId: number,
    payload: Partial<Pick<PlatformUser, 'role' | 'status'>>,
  ) => {
    setBusy(`user-${userId}`);
    try {
      await platformApi.updateUser(userId, payload);
      await load();
    } catch (err) {
      setError(getParsedApiError(err).message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="grid gap-5 xl:grid-cols-[0.72fr_1.28fr]">
      <section className="rounded-2xl border border-border/60 bg-card/60 p-5">
        <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.571')}</h2>
        <div className="mt-4 space-y-3">
          <Input
            label={uiText('auto.pages.473')}
            value={form.username}
            onChange={(event) => setForm((current) => ({ ...current, username: event.target.value }))}
          />
          <Input
            label={uiText('auto.pages.572')}
            type="password"
            value={form.password}
            onChange={(event) => setForm((current) => ({ ...current, password: event.target.value }))}
          />
          <div className="grid grid-cols-2 gap-3">
            <Input
              label={uiText('auto.pages.474')}
              value={form.display_name}
              onChange={(event) => setForm((current) => ({ ...current, display_name: event.target.value }))}
            />
            <Select
              label={uiText('auto.pages.485')}
              value={form.role}
              onChange={(value) => setForm((current) => ({ ...current, role: value as PlatformRole }))}
              options={[
                { value: 'viewer', label: 'Viewer' },
                { value: 'trader', label: 'Trader' },
                { value: 'manager', label: 'Manager' },
                { value: 'admin', label: 'Admin' },
              ]}
            />
          </div>
          <Input
            label={uiText('auto.pages.573')}
            value={form.email}
            onChange={(event) => setForm((current) => ({ ...current, email: event.target.value }))}
          />
          <Button
            className="w-full"
            isLoading={busy === 'create'}
            disabled={!form.username || form.password.length < 8}
            onClick={() => void createUser()}
          >
            <Users className="h-4 w-4" />
            {uiText('auto.pages.571')}
          </Button>
        </div>
      </section>

      <section className="rounded-2xl border border-border/60 bg-card/60 p-5">
        <div className="flex items-center justify-between">
          <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.574')}</h2>
          <Button variant="ghost" size="sm" aria-label={uiText('auto.pages.575')} onClick={() => void load()}>
            <RefreshCw className="h-4 w-4" />
          </Button>
        </div>
        {error ? <InlineAlert className="mt-4" variant="danger" message={error} /> : null}
        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[720px] text-left text-sm">
            <thead className="border-b border-border/60 text-xs uppercase text-muted-text">
              <tr>
                <th className="px-2 py-2">{uiText('auto.pages.576')}</th>
                <th className="px-2 py-2">{uiText('auto.pages.485')}</th>
                <th className="px-2 py-2">{uiText('auto.components.15')}</th>
                <th className="px-2 py-2">{uiText('auto.pages.577')}</th>
                <th className="px-2 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-border/40">
              {users.map((user) => (
                <tr key={user.id}>
                  <td className="px-2 py-3">
                    <div className="font-medium text-foreground">{user.display_name || user.username}</div>
                    <div className="text-xs text-secondary-text">{user.username}</div>
                  </td>
                  <td className="px-2 py-3">
                    <select
                      className="input-surface h-9 rounded-lg border bg-transparent px-2 text-sm"
                      value={user.role}
                      onChange={(event) => void updateUser(user.id, {
                        role: event.target.value as PlatformRole,
                      })}
                    >
                      {['viewer', 'trader', 'manager', 'admin'].map((role) => (
                        <option key={role} value={role}>{role}</option>
                      ))}
                    </select>
                  </td>
                  <td className="px-2 py-3">
                    <Badge variant={statusVariant(user.status)}>{user.status}</Badge>
                  </td>
                  <td className="px-2 py-3 text-secondary-text">{formatDateTime(user.last_login_at)}</td>
                  <td className="px-2 py-3 text-right">
                    <Button
                      size="sm"
                      variant={user.status === 'active' ? 'danger-subtle' : 'outline'}
                      isLoading={busy === `user-${user.id}`}
                      onClick={() => void updateUser(user.id, {
                        status: user.status === 'active' ? 'disabled' : 'active',
                      })}
                    >
                      {user.status === 'active' ? uiText('auto.components.1579') : uiText('auto.components.1580')}
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
};

type PersonalLlmField = {
  key: string;
  label: string;
  placeholder?: string;
  secret?: boolean;
};

const PERSONAL_LLM_FIELDS: readonly PersonalLlmField[] = [
  { key: 'LITELLM_MODEL', label: '主模型', placeholder: 'openai/gpt-5.5' },
  { key: 'OPENAI_BASE_URL', label: 'OpenAI 兼容地址', placeholder: 'https://api.example.com/v1' },
  { key: 'OPENAI_API_KEY', label: 'OpenAI / 兼容 Key', secret: true },
  { key: 'ANTHROPIC_API_KEY', label: 'Anthropic Key', secret: true },
  { key: 'GEMINI_API_KEY', label: 'Gemini Key', secret: true },
  { key: 'DEEPSEEK_API_KEY', label: 'DeepSeek Key', secret: true },
  { key: 'LLM_CHANNELS', label: '渠道列表', placeholder: 'openai,anthropic' },
];

const SettingsTab: React.FC = () => {
  const [configVersion, setConfigVersion] = useState('');
  const [values, setValues] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const response = await platformApi.settings();
      setConfigVersion(response.config_version);
      setValues(Object.fromEntries(response.items.map((item) => [item.key, item.value])));
      setError(null);
    } catch (err) {
      setError(getParsedApiError(err).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const save = async () => {
    setSaving(true);
    setSaved(false);
    setError(null);
    try {
      const response = await platformApi.updateSettings(
        configVersion,
        PERSONAL_LLM_FIELDS.map((field) => ({
          key: field.key,
          value: values[field.key] ?? '',
        })),
      );
      setConfigVersion(response.config_version);
      setValues(Object.fromEntries(response.items.map((item) => [item.key, item.value])));
      setSaved(true);
    } catch (err) {
      setError(getParsedApiError(err).message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="grid gap-5 xl:grid-cols-[0.9fr_1.1fr]">
      <section className="rounded-2xl border border-border/60 bg-card/60 p-5">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.578')}</h2>
            <p className="mt-1 text-sm text-secondary-text">{uiText('auto.pages.579')}</p>
          </div>
          <Button variant="ghost" size="sm" aria-label={uiText('auto.pages.580')} onClick={() => void load()}>
            <RefreshCw className="h-4 w-4" />
          </Button>
        </div>
        {loading ? <Loading className="mt-5" /> : null}
        {error ? <InlineAlert className="mt-4" variant="danger" message={error} /> : null}
        {saved ? <InlineAlert className="mt-4" variant="success" message="个人配置已保存。" /> : null}
        <div className="mt-5 space-y-4">
          {PERSONAL_LLM_FIELDS.map((field) => (
            <Input
              key={field.key}
              label={field.label}
              placeholder={'placeholder' in field ? field.placeholder : undefined}
              type={field.secret ? 'password' : 'text'}
              allowTogglePassword={field.secret}
              autoComplete="off"
              value={values[field.key] ?? ''}
              onChange={(event) => {
                setSaved(false);
                const value = event.target.value;
                setValues((current) => ({ ...current, [field.key]: value }));
              }}
            />
          ))}
        </div>
        <Button className="mt-5 w-full" isLoading={saving} onClick={() => void save()}>
          <Save className="h-4 w-4" />
          {uiText('auto.pages.581')}
        </Button>
      </section>

      <section className="rounded-2xl border border-border/60 bg-card/60 p-5">
        <h2 className="text-lg font-semibold text-foreground">{uiText('auto.pages.582')}</h2>
        <div className="mt-4 space-y-3 text-sm">
          <div className="flex justify-between gap-4">
            <span className="text-secondary-text">{uiText('auto.components.2046')}</span>
            <span className="text-right text-foreground">{values.LITELLM_MODEL || '--'}</span>
          </div>
          <div className="flex justify-between gap-4">
            <span className="text-secondary-text">{uiText('auto.pages.583')}</span>
            <span className="truncate text-right text-foreground">{values.OPENAI_BASE_URL || '--'}</span>
          </div>
          <div className="flex justify-between gap-4">
            <span className="text-secondary-text">{uiText('auto.pages.130')}</span>
            <span className="text-right text-foreground">{values.LLM_CHANNELS || '--'}</span>
          </div>
          <div className="flex justify-between gap-4">
            <span className="text-secondary-text">{uiText('auto.pages.584')}</span>
            <span className="text-right text-foreground">
              {['OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'GEMINI_API_KEY', 'DEEPSEEK_API_KEY']
                .filter((key) => Boolean(values[key]))
                .length}
            </span>
          </div>
        </div>
      </section>
    </div>
  );
};

const PlatformDashboard: React.FC<{
  user: PlatformUser;
  onLogout: () => void;
}> = ({ user, onLogout }) => {
  const [activeTab, setActiveTab] = useState<PlatformTab>('overview');
  const [cockpitTarget, setCockpitTarget] = useState<PlatformStockTarget | null>(null);
  const navigate = useNavigate();
  const openCockpit = useCallback((target: PlatformStockTarget) => {
    setCockpitTarget(target);
  }, []);
  /** 持仓点击股票 → 回到首页并打开该股中控台（首页自行按池优先加载报告） */
  const openHomeConsole = useCallback((symbol: string, name?: string) => {
    const code = (symbol || '').trim();
    if (!code) return;
    navigate('/', {
      state: { stockCode: code, stockName: (name || '').trim(), openConsole: true },
    });
  }, [navigate]);
  const tabs: Array<{ key: PlatformTab; label: string; icon: React.ComponentType<{ className?: string }> }> = [
    { key: 'overview', label: '概览', icon: Activity },
    { key: 'strategies', label: '策略与回测', icon: Bot },
    { key: 'orders', label: '订单', icon: ArrowDownToLine },
    { key: 'brokers', label: '券商账户', icon: WalletCards },
    { key: 'settings', label: '个人设置', icon: SlidersHorizontal },
    { key: 'users', label: '用户与权限', icon: Users },
  ];

  return (
    <AppPage>
      <PageHeader
        eyebrow="Multi-user Trading"
        title={uiText('auto.pages.585')}
        description={uiText('auto.pages.586')}
        actions={(
          <>
            <Badge variant="success">{user.role}</Badge>
            <span className="text-sm text-secondary-text">{user.display_name || user.username}</span>
            <Button variant="ghost" size="sm" onClick={onLogout}>
              <LogOut className="h-4 w-4" />
              退出
            </Button>
          </>
        )}
      />

      <nav className="mt-5 flex flex-wrap gap-2 rounded-2xl border border-border/60 bg-card/60 p-2" aria-label={uiText('auto.pages.587')}>
        {tabs.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            type="button"
            onClick={() => setActiveTab(key)}
            className={cn(
              'inline-flex h-9 items-center gap-2 rounded-xl border px-3 text-sm font-medium transition-colors',
              activeTab === key
                ? 'border-cyan/40 bg-cyan/10 text-cyan'
                : 'border-transparent text-secondary-text hover:bg-hover hover:text-foreground',
            )}
          >
            <Icon className="h-4 w-4" />
            {label}
          </button>
        ))}
      </nav>

      <div className="mt-5">
        {activeTab === 'overview' ? <OverviewTab onOpenCockpit={openCockpit} /> : null}
        {activeTab === 'strategies' ? <StrategiesTab onOpenCockpit={openCockpit} onOpenConsole={openHomeConsole} /> : null}
        {activeTab === 'orders' ? <OrdersTab onOpenCockpit={openCockpit} /> : null}
        {activeTab === 'brokers' ? <BrokersTab onOpenConsole={openHomeConsole} /> : null}
        {activeTab === 'settings' ? <SettingsTab /> : null}
        {activeTab === 'users' ? <UsersTab /> : null}
      </div>
      <PlatformStockCockpitDrawer
        isOpen={cockpitTarget !== null}
        onClose={() => setCockpitTarget(null)}
        target={cockpitTarget}
      />
    </AppPage>
  );
};

const TradingPlatformPage: React.FC<{ embedded?: boolean }> = ({ embedded = false }) => {
  const [status, setStatus] = useState<PlatformAuthStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadStatus = useCallback(async () => {
    setLoading(true);
    try {
      setStatus(await platformApi.authStatus());
      setError(null);
    } catch (err) {
      setError(getParsedApiError(err).message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadStatus();
    if (embedded) return undefined;
    const previousTitle = document.title;
    document.title = '交易平台 - JiaYi Daily Stock';
    return () => {
      document.title = previousTitle;
    };
  }, [embedded, loadStatus]);

  if (loading) return <Loading className="min-h-[60vh]" />;
  if (error) {
    return (
      <AppPage className="max-w-2xl">
        <InlineAlert
          variant="danger"
          title={uiText('auto.pages.588')}
          message={error}
          action={<Button onClick={() => void loadStatus()}>重试</Button>}
        />
      </AppPage>
    );
  }
  if (!status?.authenticated || !status.user) {
    return status ? <PlatformAuthPanel status={status} onSuccess={() => void loadStatus()} /> : null;
  }

  return (
    <PlatformDashboard
      user={status.user}
      onLogout={() => void (async () => {
        await platformApi.logout();
        await loadStatus();
      })()}
    />
  );
};

export default TradingPlatformPage;
