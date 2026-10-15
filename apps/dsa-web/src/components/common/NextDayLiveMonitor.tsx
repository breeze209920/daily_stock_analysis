/**
 * 「实时动态」行 —— 甲乙K线分析预测卡片的下半行。
 *
 * 与上方固定预测的分工（必须一眼分清，这是本组件存在的意义）：
 *   · 固定预测：收盘后生成、目标交易日 = 下一交易日，当次不再变化；
 *   · 实时动态：**当前交易日**的运行高 / 运行低 / 最新价，随实时行情高频刷新。
 *
 * 只有「预测目标日 == 实时行情所属交易日」时，后端才给出偏差与区间对照；
 * 其余情况并列展示 + 口径提示，绝不拿明天的预测去比今天的实时价。
 */
import React from 'react';
import useSWR from 'swr';
import { Activity, ArrowDownRight, ArrowUpRight, Minus, RefreshCw, ShieldAlert } from 'lucide-react';
import { jiayiScoreApi, type JiayiLiveMonitorItem } from '../../api/jiayiScore';
import { klineApi } from '../../api/kline';
import type { ForecastSummary } from '../../types/analysis';
import { IntradayBandChart } from './IntradayBandChart';
import { Tooltip } from './Tooltip';

interface NextDayLiveMonitorProps {
  stockCode?: string;
  /** 固定预测四价：用于在前端标注「对照哪一份预测」（数值以后端返回的同一份为准） */
  summary?: ForecastSummary;
  className?: string;
}

const formatPrice = (value?: number | null): string => (
  Number.isFinite(Number(value)) ? Number(value).toFixed(2) : '--'
);

const pctText = (value?: number | null): string => (
  Number.isFinite(Number(value)) ? `${Number(value) > 0 ? '+' : ''}${Number(value).toFixed(2)}%` : '--'
);

const toneOf = (value?: number | null): 'up' | 'down' | 'flat' => {
  if (!Number.isFinite(Number(value))) return 'flat';
  const num = Number(value);
  if (num > 0) return 'up';
  if (num < 0) return 'down';
  return 'flat';
};

// A 股口径：涨=红、跌=绿（与卡片其余部分一致）
const toneClass: Record<'up' | 'down' | 'flat', string> = {
  up: 'text-danger',
  down: 'text-success',
  flat: 'text-muted-text',
};

const warningClass: Record<string, string> = {
  danger: 'border-danger/40 bg-danger/10 text-danger',
  warn: 'border-amber-500/30 bg-amber-500/10 text-amber-500',
  info: 'border-border/50 bg-background/60 text-muted-text',
};

const SESSION_LABEL: Record<string, string> = {
  intraday: '盘中',
  premarket: '盘前',
  postmarket: '已收盘',
  non_trading: '非交易时段',
  unknown: '时段未知',
};

/** 「今日预估」横幅配色：A 股口径涨红跌绿，震荡中性。 */
const BIAS_STYLE: Record<string, { box: string; text: string; label: string }> = {
  up: { box: 'border-danger/40 bg-danger/10', text: 'text-danger', label: '预估上涨' },
  down: { box: 'border-success/40 bg-success/10', text: 'text-success', label: '预估下跌' },
  flat: { box: 'border-border/50 bg-background/60', text: 'text-muted-text', label: '预估震荡' },
  unknown: { box: 'border-border/50 bg-background/60', text: 'text-muted-text', label: '预估待定' },
};

const timeOf = (value?: string | null): string => {
  if (!value) return '--';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return '--';
  return parsed.toLocaleTimeString('zh-CN', {
    timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  });
};

/** 取当日 1min 分时收盘序列（只保留最新交易日，供波动曲线使用）。 */
const latestSessionPoints = (
  bars: Array<{ date?: string; close?: number }>,
): Array<{ date: string; close: number }> => {
  const cleaned = bars
    .map((bar) => ({ date: String(bar.date ?? ''), close: Number(bar.close) }))
    .filter((bar) => bar.date && Number.isFinite(bar.close) && bar.close > 0);
  if (cleaned.length === 0) return [];
  // 取「最新交易日」而不是「数组最后一根」：不假设上游一定按时间升序，
  // 并显式按时间升序返回，保证曲线从左到右是时间顺序。
  const lastDay = cleaned
    .map((bar) => bar.date.slice(0, 10))
    .reduce((a, b) => (a > b ? a : b));
  return cleaned
    .filter((bar) => bar.date.slice(0, 10) === lastDay)
    .sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
};

export const NextDayLiveMonitor: React.FC<NextDayLiveMonitorProps> = ({
  stockCode,
  className = '',
}) => {
  // 没有标的代码就没有可刷新的对象：直接不渲染，避免留一条「时段未知」的空壳。
  const enabled = Boolean(stockCode);
  const key = enabled ? ['jiayi-live', stockCode] : null;
  const { data, error, isLoading, mutate } = useSWR(
    key,
    () => jiayiScoreApi.getLiveMonitor([String(stockCode)]),
    {
      // 盘中 8 秒一刷（行情接口本身有 10s 缓存，再密不产生新数据）；
      // 非交易时段降到 2 分钟，避免收盘后无意义轮询。
      refreshInterval: (latest) => (latest?.items?.[0]?.monitor?.isTrading === false ? 120000 : 8000),
      revalidateOnFocus: true,
      shouldRetryOnError: false,
    },
  );

  // 分时曲线（1min）：盘中 60s 重拉（与 K 线抽屉同一节奏），收盘后降低频率；
  // 拉不到就退化为占位，不影响实时三价的展示。
  // 注意：两个 useSWR 都必须在任何提前 return 之前调用（hooks 规则）。
  const { data: intraday } = useSWR(
    enabled ? ['jiayi-live-intraday', stockCode] : null,
    () => klineApi.getMultiPeriodKLine(String(stockCode), {
      periods: ['1min'], withAnnotations: false, fast: true,
    }),
    {
      refreshInterval: data?.items?.[0]?.monitor?.isTrading ? 60000 : 300000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
    },
  );

  if (!enabled) {
    return null;
  }

  const bars = intraday?.periods?.find((p) => p.period === '1min')?.bars ?? [];
  const points = latestSessionPoints(bars);

  const item: JiayiLiveMonitorItem | undefined = data?.items?.[0];
  const monitor = item?.monitor;
  const dynamic = monitor?.dynamic;
  const compare = monitor?.compare;
  const warnings = monitor?.warnings ?? [];
  const prediction = item?.prediction ?? null;
  const predictionTargetDateText = monitor?.predictionTargetDate
    ?? item?.predictionTradeDate
    ?? null;
  const predictedHigh = Number((prediction as Record<string, unknown> | null)?.high);
  const predictedLow = Number((prediction as Record<string, unknown> | null)?.low);
  const bias = monitor?.todayBias;
  const biasStyle = BIAS_STYLE[String(bias?.label ?? 'unknown')] ?? BIAS_STYLE.unknown;

  const sessionLabel = monitor?.isTrading
    ? '盘中'
    : SESSION_LABEL[String(monitor?.session ?? 'unknown')] ?? '非交易时段';

  return (
    <div
      data-testid="next-day-live-monitor"
      className={`mt-2 rounded-lg border border-dashed border-primary/45 bg-primary/[0.07] px-3 py-2 ${className}`}
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="inline-flex items-center gap-1 rounded-md border border-primary/30 bg-primary/10 px-1.5 py-0.5 text-[9px] font-bold text-primary">
          <Activity className={`h-3 w-3 ${monitor?.isTrading ? 'animate-pulse' : ''}`} />
          实时动态
        </span>
        <span className="text-[10px] font-medium text-foreground/80">当前交易日运行高 / 低 / 最新</span>
        <span className="text-[10px] text-muted-text">每 8 秒刷新</span>
        <span
          data-testid="next-day-live-session"
          className={`rounded-md border px-1.5 py-0.5 text-[9px] font-bold ${
            monitor?.isTrading
              ? 'border-danger/30 bg-danger/10 text-danger'
              : 'border-border/50 bg-background/60 text-muted-text'
          }`}
        >
          {sessionLabel}
        </span>
        <span className="ml-auto flex items-center gap-1 text-[10px] text-muted-text">
          <span className="font-mono">{timeOf(dynamic?.updatedAt)}</span>
          <button
            type="button"
            onClick={() => void mutate()}
            aria-label="立即刷新实时行情"
            className="rounded-md border border-border/50 bg-background/60 p-0.5 text-muted-text transition-colors hover:text-foreground"
          >
            <RefreshCw className={`h-3 w-3 ${isLoading ? 'animate-spin' : ''}`} />
          </button>
        </span>
      </div>

      {error ? (
        <div className="mt-1.5 text-[10px] text-muted-text">实时行情获取失败，稍后自动重试（固定预测不受影响）</div>
      ) : !monitor || !monitor.liveAvailable ? (
        <div className="mt-1.5 text-[10px] text-muted-text">
          {isLoading ? '正在获取实时行情…' : '实时行情暂不可用，动态值将在行情恢复后自动刷新'}
        </div>
      ) : (
        <>
          {/* 今日预估横幅：当天涨/跌/震荡的最醒目位置（口径=动态预估收盘，非固定预测） */}
          {bias ? (
            <div
              data-testid="next-day-today-bias"
              data-bias={bias.label}
              className={`mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border px-2 py-1.5 ${biasStyle.box}`}
            >
              {bias.label === 'up' ? <ArrowUpRight className={`h-5 w-5 ${biasStyle.text}`} /> : null}
              {bias.label === 'down' ? <ArrowDownRight className={`h-5 w-5 ${biasStyle.text}`} /> : null}
              {bias.label !== 'up' && bias.label !== 'down' ? (
                <Minus className={`h-5 w-5 ${biasStyle.text}`} />
              ) : null}
              <span className={`text-base font-extrabold tracking-wide ${biasStyle.text}`}>
                {biasStyle.label}
              </span>
              {bias.changePct != null ? (
                <span className={`font-mono text-xl font-extrabold tabular-nums ${biasStyle.text}`}>
                  {bias.changePct > 0 ? '+' : ''}{bias.changePct.toFixed(2)}%
                </span>
              ) : null}
              {dynamic?.closeEstimate != null ? (
                <span className="font-mono text-[11px] text-muted-text">
                  预估收盘 <span className="font-bold text-foreground">{formatPrice(dynamic.closeEstimate)}</span>
                  {dynamic.prevClose != null ? (
                    <span className="ml-1">（昨收 {formatPrice(dynamic.prevClose)}）</span>
                  ) : null}
                </span>
              ) : null}
              {bias.strength ? (
                <span className={`rounded border px-1 py-px text-[9px] font-bold ${biasStyle.box} ${biasStyle.text}`}>
                  {bias.strength === 'strong' ? '强' : '弱'}
                </span>
              ) : null}
              <Tooltip
                content={dynamic?.closeEstimateNote ?? '动态预估收盘：随时间推进在「当日均价」与「最新价」之间切换权重，属盘中评估值，不是收盘后生成的固定预测。'}
                className="ml-auto"
              >
                <span className="cursor-help text-[9px] underline decoration-dotted underline-offset-2 text-muted-text">
                  预估口径
                </span>
              </Tooltip>
            </div>
          ) : null}

          <div className="mt-2 grid grid-cols-4 divide-x divide-border/40" aria-live="polite">
            {([
              { label: '动态开盘', value: dynamic?.open, delta: null,
                testid: 'live-open', ref: Number((prediction as Record<string, unknown> | null)?.open),
                refLabel: '预测开盘' },
              { label: '动态最高', value: dynamic?.high, delta: compare?.highPct,
                testid: 'live-high', ref: predictedHigh, refLabel: '预测最高' },
              { label: '动态最低', value: dynamic?.low, delta: compare?.lowPct,
                testid: 'live-low', ref: predictedLow, refLabel: '预测最低' },
              { label: '动态最新', value: dynamic?.last, delta: compare?.lastPct,
                testid: 'live-last', ref: Number((prediction as Record<string, unknown> | null)?.close),
                refLabel: '预测收盘' },
            ] as const).map((cell, index) => (
              <div key={cell.testid} className={`min-w-0 ${index === 0 ? 'pr-2' : 'px-2'}`}>
                <div className="truncate text-[10px] font-bold tracking-wider text-muted-text">{cell.label}</div>
                <div
                  data-testid={`next-day-${cell.testid}`}
                  className={`font-mono text-2xl font-extrabold leading-tight tabular-nums ${toneClass[toneOf(cell.delta)]}`}
                >
                  {formatPrice(cell.value)}
                </div>
                {/* 醒目对照：固定预测值就写在动态值下面，读者无需来回对照两处数字 */}
                <div
                  data-testid={`next-day-${cell.testid}-ref`}
                  className="font-mono text-[10px] tabular-nums text-muted-text"
                >
                  {Number.isFinite(Number(cell.ref)) && Number(cell.ref) > 0
                    ? `${cell.refLabel} ${formatPrice(Number(cell.ref))}`
                    : '—'}
                  {compare?.comparable ? ` · ${pctText(cell.delta)}` : ''}
                </div>
              </div>
            ))}
          </div>

      {/* 波动曲线：实时走势 × 固定预测区间。两条标签各自带交易日，
          收盘后（预测下一交易日 vs 当日实时）不会被误读成"正在预测区间内运行"。 */}
      <IntradayBandChart
        points={points}
        predictedHigh={Number.isFinite(predictedHigh) && predictedHigh > 0 ? predictedHigh : null}
        predictedLow={Number.isFinite(predictedLow) && predictedLow > 0 ? predictedLow : null}
        pathLabel={`实时走势${dynamic?.tradeDate ? ` ${dynamic.tradeDate.slice(5)}` : ''}`}
        bandLabel={`固定预测区间${predictionTargetDateText ? ` ${predictionTargetDateText.slice(5)}` : ''}`}
      />

      {compare?.comparable && compare.rangePositionPct != null ? (
            <div data-testid="next-day-live-range-bar" className="mt-2">
              <div className="flex items-center justify-between text-[9px] text-muted-text">
                <span>预测区间内位置</span>
                <span className="font-mono">{compare.rangePositionPct.toFixed(0)}%</span>
              </div>
              <div className="relative mt-1 h-1.5 rounded-full bg-gradient-to-r from-success/35 via-border/50 to-danger/35">
                <span
                  className="absolute top-1/2 h-3 w-[3px] -translate-y-1/2 rounded-full bg-foreground shadow-sm"
                  style={{ left: `calc(${Math.min(100, Math.max(0, compare.rangePositionPct)).toFixed(1)}% - 1.5px)` }}
                />
              </div>
            </div>
          ) : null}
        </>
      )}

      {warnings.length > 0 ? (
        <div className="mt-2 space-y-1">
          {warnings.map((warning) => (
            <div
              key={warning.code}
              data-testid={`next-day-live-warning-${warning.code}`}
              className={`flex items-start gap-1 rounded-md border px-1.5 py-1 text-[10px] leading-snug ${
                warningClass[warning.level] ?? warningClass.info
              }`}
            >
              {warning.level === 'danger' || warning.level === 'warn' ? (
                <ShieldAlert className="mt-px h-3 w-3 shrink-0" />
              ) : null}
              <span>{warning.text}</span>
            </div>
          ))}
        </div>
      ) : null}

      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 text-[9px] text-muted-text">
        <span>
          实时值＝当前交易日实际走势（含影线），非重新预测
        </span>
        <Tooltip content="固定预测由收盘后评分快照生成、目标交易日为下一交易日，生成后不再变化；实时动态随当前交易日行情刷新。两者只有落在同一交易日时才给出偏差与区间对照。">
          <span className="cursor-help underline decoration-dotted underline-offset-2">口径</span>
        </Tooltip>
        {dynamic?.dataSource ? <span className="font-mono">{dynamic.dataSource}</span> : null}
      </div>
    </div>
  );
};

export default NextDayLiveMonitor;
