/**
 * 分钟级动态预测面板（中控台 TAB「分钟预测」）
 *
 * 与「甲乙K线分析预测」卡片的分工（务必一眼分清）：
 *   · 那张卡：**次日固定预测**（收盘后生成、当天不再变）+ 当日实时动态对照；
 *   · 这块面板：**分钟级动态预测**——以该股自身 1m/5m K线为输入，预测未来数根K线方向，
 *     并给出执行纪律（入场区间 / 止损 / 目标 / 建议仓位），随行情变化。
 *
 * 供数走 `GET /api/v1/intraday/watch`：服务端只读、不产生信号，
 * 优先复用盘中调度（引擎圈）刚算完的观测，因此面板轮询不会重复打数据源；
 * 面板只做展示，不在这里复算任何指标。
 */
import React, { useMemo, useState } from 'react';
import useSWR from 'swr';
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  Minus,
  RefreshCw,
  ShieldAlert,
  Timer,
} from 'lucide-react';

import { intradayApi, type IntradaySignalRow, type IntradayStockRow } from '../../api/intraday';
import { DashboardPanelHeader, DashboardStateBlock } from '../dashboard';
import { Tooltip } from '../common';
import { uiText } from '../../i18n/translate';

interface IntradayWatchPanelProps {
  onSelectStock?: (code: string, name?: string) => void;
  /** 面板是否可见：不可见时停轮询（中控台按 TAB 替换显示） */
  visible?: boolean;
  className?: string;
}

/** 引擎动作（与后端 IntradayQuantEngine 的 action 枚举一致） */
const ACTION_LABEL: Record<string, string> = {
  strong_buy: '强买',
  buy: '买入',
  hold: '持有',
  watch: '观望',
  sell: '卖出',
  strong_sell: '强卖',
};

/** 执行信号类型 */
const SIGNAL_LABEL: Record<string, string> = {
  entry_buy: '入场买入',
  exit_stop: '止损离场',
  exit_take_profit: '止盈离场',
  exit_signal: '趋势离场',
  reduce: '减仓',
};

const SIGNAL_TONE: Record<string, string> = {
  entry_buy: 'border-danger/35 bg-danger/10 text-danger',
  exit_take_profit: 'border-danger/35 bg-danger/10 text-danger',
  exit_stop: 'border-success/35 bg-success/10 text-success',
  exit_signal: 'border-success/35 bg-success/10 text-success',
  reduce: 'border-amber-500/35 bg-amber-500/10 text-amber-500',
};

const REGIME_LABEL: Record<string, string> = {
  trend_up: '上行趋势',
  trend_down: '下行趋势',
  range: '区间震荡',
  range_weak: '震荡偏弱',
  range_strong: '震荡偏强',
};

const SENTIMENT_LABEL: Record<string, string> = {
  panic: '恐慌普跌',
  cautious: '偏谨慎',
  neutral: '中性',
  optimistic: '偏乐观',
};

const SESSION_LABEL: Record<string, string> = {
  morning: '早盘',
  afternoon: '午盘',
  intraday: '盘中',
  premarket: '盘前',
  postmarket: '已收盘',
  non_trading: '非交易时段',
  unknown: '时段未知',
};

const num = (value?: number | null, digits = 2): string => (
  typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '--'
);

const price = (value?: number | null): string => num(value, 3);

const timeOf = (value?: string | null): string => {
  if (!value) return '--';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return '--';
  return parsed.toLocaleTimeString('zh-CN', {
    timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  });
};

/** 引擎方向 → 文字与配色（A 股口径：看涨红、看跌绿） */
const toneOfAction = (action?: string | null): 'up' | 'down' | 'flat' => {
  if (action === 'strong_buy' || action === 'buy') return 'up';
  if (action === 'sell' || action === 'strong_sell') return 'down';
  return 'flat';
};

const toneClass: Record<'up' | 'down' | 'flat', string> = {
  up: 'text-danger',
  down: 'text-success',
  flat: 'text-muted-text',
};

export const IntradayWatchPanel: React.FC<IntradayWatchPanelProps> = ({
  onSelectStock,
  visible = true,
  className = '',
}) => {
  const [refreshing, setRefreshing] = useState(false);
  const { data, error, isLoading, mutate } = useSWR(
    visible ? ['intraday-watch'] : null,
    () => intradayApi.getWatch({ includeSignals: true, signalsLimit: 20 }),
    {
      // 盘中 30s（服务端 15s TTL + 单飞，重复请求不会穿透到数据源）；非交易时段拉长
      refreshInterval: (latest) => (latest?.status?.inSession === false ? 300000 : 30000),
      revalidateOnFocus: true,
      shouldRetryOnError: false,
    },
  );

  const snapshot = data?.snapshot ?? null;
  const status = data?.status ?? null;
  const stocks = snapshot?.stocks ?? [];
  const signals = data?.signals ?? [];

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      // refresh=true 绕过服务端 TTL，拿到的是这一刻的值
      const fresh = await intradayApi.getWatch({ refresh: true, includeSignals: true, signalsLimit: 20 });
      if (fresh) await mutate(fresh, { revalidate: false });
    } finally {
      setRefreshing(false);
    }
  };

  const marketChips = useMemo(() => {
    const regime = snapshot?.market?.regime;
    const sentiment = snapshot?.market?.sentiment;
    const chips: Array<{ key: string; text: string; cls: string; tip?: string }> = [];
    if (regime) {
      const label = regime.label || REGIME_LABEL[String(regime.regime)] || regime.regime || '--';
      const tone = regime.regime === 'trend_up' ? 'up' : regime.regime === 'trend_down' ? 'down' : 'flat';
      chips.push({
        key: 'regime',
        text: `环境 ${label}${regime.score != null ? ` ${num(regime.score, 0)}` : ''}`,
        cls: tone === 'up'
          ? 'border-danger/30 bg-danger/10 text-danger'
          : tone === 'down'
            ? 'border-success/30 bg-success/10 text-success'
            : 'border-border/50 bg-background/60 text-muted-text',
        tip: '市场环境决定入场分数门槛：下行趋势禁止新开仓，震荡偏弱门槛上抬。',
      });
    }
    if (sentiment) {
      const label = sentiment.label || SENTIMENT_LABEL[String(sentiment.level)] || sentiment.level || '--';
      const advance = typeof sentiment.advanceRatio === 'number'
        ? ` 涨跌比 ${(sentiment.advanceRatio * 100).toFixed(0)}%`
        : '';
      chips.push({
        key: 'sentiment',
        text: `情绪 ${label}${advance}`,
        cls: sentiment.block
          ? 'border-danger/35 bg-danger/10 text-danger'
          : sentiment.level === 'cautious'
            ? 'border-amber-500/35 bg-amber-500/10 text-amber-500'
            : 'border-border/50 bg-background/60 text-muted-text',
        tip: sentiment.block
          ? '市场情绪恐慌普跌：禁止新开仓，面板仍会照常给出持仓的离场纪律。'
          : '市场情绪仅影响新开仓门槛，不改变止损/止盈纪律。',
      });
    }
    return chips;
  }, [snapshot]);

  const renderRow = (row: IntradayStockRow) => {
    const tone = toneOfAction(row.action);
    const entry = row.entry ?? {};
    const notes = (entry.notes ?? []).filter(Boolean);
    return (
      <tr
        key={row.code}
        data-testid={`intraday-row-${row.code}`}
        className="border-b border-border/30 last:border-0 hover:bg-hover/40"
      >
        <td className="py-1.5 pr-3">
          <button
            type="button"
            onClick={() => onSelectStock?.(row.code, row.name ?? undefined)}
            className="flex min-w-0 flex-col text-left"
          >
            <span className="font-mono text-xs font-semibold text-foreground">{row.code}</span>
            <span className="max-w-[9rem] truncate text-[11px] text-muted-text">{row.name || '--'}</span>
          </button>
        </td>
        <td className="py-1.5 pr-3 font-mono text-xs tabular-nums text-foreground">{price(row.price)}</td>
        <td className="py-1.5 pr-3">
          <span className={`font-mono text-xs font-bold tabular-nums ${toneClass[tone]}`}>
            {num(row.score, 1)}
          </span>
          <span className="ml-1 text-[10px] text-muted-text">{ACTION_LABEL[String(row.action)] || '--'}</span>
        </td>
        <td className="py-1.5 pr-3 font-mono text-xs tabular-nums text-muted-text">{num(row.volRatio, 2)}</td>
        <td className="py-1.5 pr-3 font-mono text-xs tabular-nums text-muted-text">
          {typeof row.probabilityUp === 'number' ? `${(row.probabilityUp * 100).toFixed(0)}%` : '--'}
        </td>
        <td className="py-1.5 pr-3 font-mono text-[11px] tabular-nums text-success">{price(row.stopLoss)}</td>
        <td className="py-1.5 pr-3 font-mono text-[11px] tabular-nums text-danger">{price(row.targetPrice)}</td>
        <td className="py-1.5 pr-3">
          {entry.eligible ? (
            <span className="rounded border border-danger/35 bg-danger/10 px-1.5 py-px font-mono text-[11px] font-bold text-danger">
              {uiText('auto.components.829')} {num(entry.positionPct, 0)}%
            </span>
          ) : (
            <span className="text-[11px] text-muted-text">
              {row.holding ? uiText('auto.components.830') : uiText('auto.components.831')}
              {entry.envFloor != null ? ` · 门槛 ${num(entry.envFloor, 0)}` : ''}
            </span>
          )}
        </td>
        <td className="py-1.5 pr-2 text-[10px] leading-snug text-muted-text">
          <span className="line-clamp-2">
            {row.error ? `取数失败：${row.error}` : (notes.join('；') || row.pattern || '--')}
          </span>
        </td>
      </tr>
    );
  };

  const renderSignal = (sig: IntradaySignalRow) => (
    <div
      key={`${sig.code}-${sig.signalType}-${sig.id ?? sig.createdAt ?? ''}`}
      data-testid={`intraday-signal-${sig.signalType}`}
      className="flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-md border border-border/40 bg-background/40 px-2 py-1 text-[11px]"
    >
      <span className="font-mono text-[10px] text-muted-text">{timeOf(sig.createdAt)}</span>
      <button
        type="button"
        onClick={() => onSelectStock?.(sig.code, sig.name ?? undefined)}
        className="font-mono text-[11px] font-bold text-foreground hover:text-primary"
      >
        {sig.code}
      </button>
      <span className={`rounded border px-1 py-px text-[10px] font-bold ${SIGNAL_TONE[sig.signalType] ?? 'border-border/50 text-muted-text'}`}>
        {SIGNAL_LABEL[sig.signalType] ?? sig.signalType}
      </span>
      <span className="font-mono text-[10px] tabular-nums text-muted-text">{uiText('auto.components.25')} {price(sig.currentPrice)}</span>
      {sig.entryLow != null && sig.entryHigh != null ? (
        <span className="font-mono text-[10px] tabular-nums text-muted-text">
          {uiText('auto.components.452')} {price(sig.entryLow)}~{price(sig.entryHigh)}
        </span>
      ) : null}
      <span className="font-mono text-[10px] tabular-nums text-muted-text">
        {uiText('auto.components.832')} <span className="text-success">{price(sig.stopLoss)}</span>
        {' / '}
        {uiText('auto.components.17')} <span className="text-danger">{price(sig.targetPrice)}</span>
      </span>
      <span className="min-w-0 flex-1 truncate text-[10px] text-muted-text" data-tooltip={sig.reason ?? undefined}>
        {sig.reason || ''}
      </span>
    </div>
  );

  return (
    <section
      data-testid="intraday-watch-panel"
      className={`rounded-2xl border border-border/60 bg-card/70 p-3 shadow-sm md:p-4 ${className}`}
    >
      <DashboardPanelHeader
        eyebrow="分钟级"
        title={uiText('auto.components.833')}
        leading={<Activity className="h-4 w-4 text-primary" />}
        actions={(
          <>
            <span
              data-testid="intraday-session"
              className={`rounded-md border px-1.5 py-0.5 text-[10px] font-bold ${
                status?.inSession
                  ? 'border-danger/35 bg-danger/10 text-danger'
                  : 'border-border/50 bg-background/60 text-muted-text'
              }`}
            >
              {status?.inSession ? (SESSION_LABEL[String(status.session)] ?? '盘中') : '非交易时段'}
            </span>
            <span className="font-mono text-[10px] text-muted-text">
              {snapshot ? `数据 ${timeOf(snapshot.generatedAt)}` : '--'}
            </span>
            <button
              type="button"
              onClick={() => void handleRefresh()}
              aria-label="立即刷新分钟级预测"
              className="rounded-md border border-border/50 bg-background/60 p-1 text-muted-text transition-colors hover:text-foreground"
            >
              <RefreshCw className={`h-3 w-3 ${refreshing || isLoading ? 'animate-spin' : ''}`} />
            </button>
          </>
        )}
      />

      {status && !status.enabled ? (
        <div
          data-testid="intraday-disabled"
          className="mb-2 rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-[11px] leading-snug text-amber-500"
        >
          {uiText('auto.components.834')} <span className="font-mono">INTRADAY_EXECUTION_ENABLED=true</span> {uiText('auto.components.835')}
        </div>
      ) : null}

      {error ? (
        <DashboardStateBlock
          compact
          icon={<ShieldAlert className="h-5 w-5 text-amber-500" />}
          title={uiText('auto.components.836')}
          description={uiText('auto.components.837')}
          action={(
            <button
              type="button"
              onClick={() => void mutate()}
              className="rounded-md border border-border/50 bg-background/60 px-2 py-1 text-[11px] text-muted-text hover:text-foreground"
            >
              重试
            </button>
          )}
        />
      ) : !snapshot && isLoading ? (
        <DashboardStateBlock compact loading title={uiText('auto.components.838')} />
      ) : stocks.length === 0 ? (
        <DashboardStateBlock
          compact
          icon={<Timer className="h-5 w-5" />}
          title={uiText('auto.components.839')}
          description={uiText('auto.components.840')}
        />
      ) : (
        <>
          {marketChips.length > 0 ? (
            <div className="mb-2 flex flex-wrap items-center gap-1.5">
              {marketChips.map((chip) => (
                <Tooltip key={chip.key} content={chip.tip ?? ''}>
                  <span className={`rounded-md border px-1.5 py-0.5 text-[10px] font-medium ${chip.cls}`}>
                    {chip.text}
                  </span>
                </Tooltip>
              ))}
              {status ? (
                <Tooltip
                  content={`最近一轮 ${timeOf(status.lastRunAt)}（用时 ${status.lastDurationMs ?? '--'}ms，覆盖 ${status.lastWatched ?? '--'} 只，信号 ${status.lastSignals ?? '--'} 条）；累计 ${status.cycles} 轮。`}
                >
                  <span className="cursor-help rounded-md border border-border/50 bg-background/60 px-1.5 py-0.5 text-[10px] text-muted-text">
                    {uiText('auto.components.841')} {status.cycles} {uiText('auto.components.842')}
                  </span>
                </Tooltip>
              ) : null}
              {snapshot?.cache?.hit ? (
                <span className="text-[10px] text-muted-text">
                  {uiText('auto.components.565')} {snapshot.cache.ageSeconds.toFixed(0)}s/{snapshot.cache.ttlSeconds}s
                </span>
              ) : null}
            </div>
          ) : null}

          <div className="-mx-1 overflow-x-auto">
            <table className="w-full min-w-[46rem] border-collapse text-left">
              <thead>
                <tr className="border-b border-border/50 text-[10px] uppercase tracking-wide text-muted-text">
                  <th className="py-1 pr-3 font-medium">{uiText('auto.components.336')}</th>
                  <th className="py-1 pr-3 font-medium">{uiText('auto.components.25')}</th>
                  <th className="py-1 pr-3 font-medium">{uiText('auto.components.843')}</th>
                  <th className="py-1 pr-3 font-medium">{uiText('auto.components.136')}</th>
                  <th className="py-1 pr-3 font-medium">{uiText('auto.components.844')}</th>
                  <th className="py-1 pr-3 font-medium">{uiText('auto.components.832')}</th>
                  <th className="py-1 pr-3 font-medium">{uiText('auto.components.17')}</th>
                  <th className="py-1 pr-3 font-medium">{uiText('auto.components.845')}</th>
                  <th className="py-1 pr-2 font-medium">{uiText('auto.components.846')}</th>
                </tr>
              </thead>
              <tbody>{stocks.map(renderRow)}</tbody>
            </table>
          </div>

          <div className="mt-3">
            <div className="mb-1 flex items-center gap-2">
              <span className="text-[10px] font-bold tracking-wide text-muted-text">{uiText('auto.components.847')}</span>
              <span className="font-mono text-[10px] text-muted-text">{signals.length}</span>
            </div>
            {signals.length === 0 ? (
              <div className="text-[11px] text-muted-text">
                {uiText('auto.components.848')}
              </div>
            ) : (
              <div className="max-h-40 space-y-1 overflow-y-auto pr-1">
                {signals.map(renderSignal)}
              </div>
            )}
          </div>

          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-border/30 pt-2 text-[10px] text-muted-text">
            <span className="inline-flex items-center gap-1">
              {toneOfAction(stocks[0]?.action) === 'down'
                ? <ArrowDownRight className="h-3 w-3 text-success" />
                : toneOfAction(stocks[0]?.action) === 'up'
                  ? <ArrowUpRight className="h-3 w-3 text-danger" />
                  : <Minus className="h-3 w-3" />}
              {uiText('auto.components.849')}
            </span>
            <Tooltip content={uiText('auto.components.850')}>
              <span className="cursor-help underline decoration-dotted underline-offset-2">{uiText('auto.components.220')}</span>
            </Tooltip>
            <span>
              {uiText('auto.components.851')}{stocks.some((row) => row.source === 'engine_cycle') ? uiText('auto.components.852') : uiText('auto.components.853')}
            </span>
            {status?.lastError ? (
              <span className="text-amber-500">{uiText('auto.components.854')}{status.lastError.slice(0, 60)}</span>
            ) : null}
          </div>
        </>
      )}
    </section>
  );
};

export default IntradayWatchPanel;
