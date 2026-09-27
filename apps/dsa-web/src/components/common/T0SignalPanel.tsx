import React, { useState } from 'react';
import { Settings2, RotateCcw, TrendingUp, TrendingDown, Bell, BellOff } from 'lucide-react';
import type {
  T0TradeSignal,
  T0BacktestResult,
  T0SignalParams,
  T0LiveStatus,
} from '../../utils/intradayT0Signals';
import type { ForecastSummary } from '../../types/analysis';

interface T0SignalPanelProps {
  /** 当日做T信号（按时间升序） */
  signals: T0TradeSignal[];
  /** 历史回测结果（近 N 日） */
  backtest: T0BacktestResult | null;
  params: T0SignalParams;
  onParamsChange: (p: T0SignalParams) => void;
  /** 实时动态状态（当前是否可 B/S 操作，随行情刷新） */
  liveStatus?: T0LiveStatus | null;
  /** 预测K线上的前瞻信号（预B/预S 点位） */
  predictedSignals?: T0TradeSignal[];
  /** 当前预测摘要，用于把做T面板与甲乙分析周期校准联动 */
  predictionSummary?: ForecastSummary;
  /** 最新实时价（用于计算距预测触发价的百分比） */
  quotePrice?: number | null;
  /** 到价提醒开关 */
  alertEnabled?: boolean;
  onToggleAlert?: (v: boolean) => void;
}

/** Unix 秒 → HH:MM（上海时区） */
function fmtTime(time: number | string): string {
  if (typeof time !== 'number') {
    const m = /(\d{2}):(\d{2})/.exec(String(time));
    return m ? `${m[1]}:${m[2]}` : String(time);
  }
  const d = new Date((time + 8 * 3600) * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}

function fmtStat(label: string, stat: { count: number; winRate: number; avgReturnPct: number } | undefined) {
  if (!stat || stat.count === 0) return null;
  return (
    <span className="flex items-center gap-1">
      <span className="text-muted-text">{label}</span>
      <span className="font-semibold text-foreground">{stat.count}次</span>
      <span className={stat.winRate >= 50 ? 'text-red-400' : 'text-secondary-text'}>胜率{stat.winRate.toFixed(0)}%</span>
      <span className={stat.avgReturnPct >= 0 ? 'text-red-400' : 'text-green-400'}>
        均{stat.avgReturnPct >= 0 ? '+' : ''}{stat.avgReturnPct.toFixed(2)}%
      </span>
    </span>
  );
}

const PARAM_FIELDS: Array<{ key: keyof T0SignalParams; label: string; min: number; max: number; step: number }> = [
  { key: 'rsiPeriod', label: 'RSI周期', min: 2, max: 60, step: 1 },
  { key: 'rsiOversold', label: '超卖阈值', min: 5, max: 50, step: 1 },
  { key: 'rsiOverbought', label: '超买阈值', min: 50, max: 95, step: 1 },
  { key: 'dayPosLowPct', label: '低位区间%', min: 5, max: 50, step: 5 },
  { key: 'dayPosHighPct', label: '高位区间%', min: 50, max: 95, step: 5 },
  { key: 'volSurgeRatio', label: '放量倍数', min: 1, max: 5, step: 0.1 },
  { key: 'minScore', label: '最低评分', min: 1, max: 10, step: 1 },
  { key: 'cooldownBars', label: '冷却根数', min: 0, max: 30, step: 1 },
];

/**
 * 分时做T信号面板：最新信号 + 当日信号列表 + 历史回测 + 自定义参数。
 * 单卡片、不遮挡 K 线图，随分时数据实时刷新。
 */
export const T0SignalPanel: React.FC<T0SignalPanelProps> = React.memo(
  ({
    signals,
    backtest,
    params,
    onParamsChange,
    liveStatus = null,
    predictedSignals = [],
    predictionSummary,
    quotePrice = null,
    alertEnabled = false,
    onToggleAlert,
  }) => {
    const [showParams, setShowParams] = useState(false);
    const latest = signals[signals.length - 1];

    const setField = (key: keyof T0SignalParams, raw: string) => {
      const num = Number(raw);
      if (!Number.isFinite(num)) return;
      onParamsChange({ ...params, [key]: num });
    };

    const liveBuy = liveStatus?.action === 'B';
    const liveSell = liveStatus?.action === 'S';

    return (
      <div className="mx-3 mt-1.5 rounded-lg border border-border/60 bg-card/60 px-2.5 py-1.5 text-[10px] sm:text-[11px]">
        {/* 头部：标题 + 实时状态 + 到价提醒 + 参数按钮 */}
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
          <span className="shrink-0 font-semibold tracking-wide text-muted-text">分时做T信号</span>

          {liveStatus && (
            <span
              className={`shrink-0 inline-flex items-center gap-1 rounded-full border px-1.5 py-px font-bold ${
                liveBuy
                  ? 'border-green-500/40 bg-green-500/10 text-green-400'
                  : liveSell
                    ? 'border-red-500/40 bg-red-500/10 text-red-400'
                    : 'border-border/60 bg-foreground/5 text-muted-text'
              }`}
              aria-label={liveStatus.reasons.join('；')}
            >
              {liveBuy ? <TrendingUp className="w-3 h-3" /> : liveSell ? <TrendingDown className="w-3 h-3" /> : null}
              <span>
                {liveBuy ? `可低吸 B ${liveStatus.score}分` : liveSell ? `可高抛 S ${liveStatus.score}分` : '观望'}
              </span>
            </span>
          )}

          {onToggleAlert && (
            <button
              type="button"
              onClick={() => onToggleAlert(!alertEnabled)}
              className={`shrink-0 inline-flex items-center gap-1 rounded-full border px-1.5 py-px transition-colors ${
                alertEnabled
                  ? 'border-amber-500/40 bg-amber-500/10 text-amber-500'
                  : 'border-border/60 bg-foreground/5 text-muted-text hover:text-foreground'
              }`}
            >
              {alertEnabled ? <Bell className="w-3 h-3" /> : <BellOff className="w-3 h-3" />}
              到价提醒
            </button>
          )}

          {latest && (
            <span
              className={`shrink-0 inline-flex items-center gap-1 rounded-full border px-1.5 py-px font-bold ${
                latest.type === 'BUY'
                  ? 'border-green-500/40 bg-green-500/10 text-green-400'
                  : 'border-red-500/40 bg-red-500/10 text-red-400'
              }`}
              aria-label={latest.reasons.join('；')}
            >
              {latest.type === 'BUY' ? <TrendingUp className="w-3 h-3" /> : <TrendingDown className="w-3 h-3" />}
              <span>{latest.type === 'BUY' ? 'B买' : 'S卖'}</span>
              <span className="opacity-80">{fmtTime(latest.time)}</span>
              <span className="rounded bg-foreground/10 px-1">{latest.score}分</span>
            </span>
          )}

          {backtest && (
            <span className="flex items-center gap-2 min-w-0">
              {fmtStat('B', backtest.buy)}
              {fmtStat('S', backtest.sell)}
              {backtest.total.count > 0 && (
                <span className="text-secondary-text opacity-70">近{backtest.days}日·后{backtest.forwardBars}分</span>
              )}
            </span>
          )}

          <button
            type="button"
            onClick={() => setShowParams((v) => !v)}
            className={`shrink-0 ml-auto flex items-center gap-1 rounded px-1.5 py-0.5 transition-colors ${
              showParams ? 'bg-primary/10 text-primary' : 'text-muted-text hover:text-foreground'
            }`}
          >
            <Settings2 className="w-3 h-3" />
            参数
          </button>
        </div>

        {/* 实时状态依据（动态提示，非事后结果） */}
        {liveStatus && (
          <div className="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-muted-text">
            <span className="shrink-0 font-semibold text-foreground/80">
              {liveBuy ? '当前可操作：低吸（B）' : liveSell ? '当前可操作：高抛（S）' : '当前：观望'}
            </span>
            {liveStatus.refPrice != null && (
              <span className="rounded bg-foreground/5 px-1 py-px">
                {liveStatus.refLabel} {liveStatus.refPrice.toFixed(2)}
              </span>
            )}
            {liveStatus.reasons.map((r) => (
              <span key={r} className="rounded bg-foreground/5 px-1 py-px">{r}</span>
            ))}
          </div>
        )}

        {/* 预测K线前瞻点位（预B/预S，到价前动态提示） */}
        {predictionSummary && (
          <div
            data-testid="t0-prediction-link"
            className="mt-1 flex flex-wrap items-center gap-1.5 text-muted-text"
          >
            <span className="shrink-0 font-semibold tracking-wide text-primary">预测联动</span>
            <span className="rounded bg-primary/10 px-1 py-px text-primary">
              {predictionSummary.nextDayActionLabel || (
                predictionSummary.direction === 'up'
                  ? '偏多'
                  : predictionSummary.direction === 'down'
                    ? '偏空'
                    : '震荡'
              )}
            </span>
            {predictionSummary.confidence != null && (
              <span className="rounded bg-foreground/5 px-1 py-px">
                校准置信度 {predictionSummary.confidence.toFixed(0)}%
              </span>
            )}
            {predictionSummary.nextDayRangeLow != null && predictionSummary.nextDayRangeHigh != null && (
              <span className="rounded bg-foreground/5 px-1 py-px">
                次日区间 {predictionSummary.nextDayRangeLow.toFixed(2)}~{predictionSummary.nextDayRangeHigh.toFixed(2)}
              </span>
            )}
          </div>
        )}
        {predictedSignals.length > 0 && (
          <div className="mt-1 flex flex-wrap items-center gap-1">
            <span className="shrink-0 font-semibold tracking-wide text-cyan-500">预测点位</span>
            {predictedSignals.map((sig) => {
              const isBuy = sig.type === 'BUY';
              const dist = quotePrice && quotePrice > 0
                ? ((sig.price - quotePrice) / quotePrice) * 100
                : null;
              return (
                <span
                  key={`${sig.time}-${sig.type}`}
                  aria-label={sig.reasons.join('；')}
                  className={`rounded px-1 py-px ${
                    isBuy ? 'bg-cyan-500/10 text-cyan-500' : 'bg-orange-500/10 text-orange-500'
                  }`}
                >
                  预{isBuy ? 'B' : 'S'}{' '}{fmtTime(sig.time)}{' '}{sig.price.toFixed(2)}元{' '}{sig.score}分
                  {dist != null && (
                    <span className="opacity-75 ml-0.5">
                      {dist >= 0 ? '↑' : '↓'}{Math.abs(dist).toFixed(2)}%
                    </span>
                  )}
                </span>
              );
            })}
          </div>
        )}

        {/* 最新信号依据 */}
        {latest && latest.reasons.length > 0 && (
          <div className="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-muted-text">
            {latest.reasons.map((r) => (
              <span key={r} className="rounded bg-foreground/5 px-1 py-px">{r}</span>
            ))}
          </div>
        )}

        {/* 当日信号历史（最多 6 条） */}
        {signals.length > 0 && (
          <div className="mt-1 flex flex-wrap gap-1">
            {signals.slice(-6).map((sig) => (
              <span
                key={`${sig.time}-${sig.type}`}
                aria-label={sig.reasons.join('；')}
                className={`rounded px-1 py-px ${
                  sig.type === 'BUY' ? 'bg-green-500/10 text-green-400' : 'bg-red-500/10 text-red-400'
                }`}
              >
                {fmtTime(sig.time)}{' '}{sig.type === 'BUY' ? 'B' : 'S'}{' '}{sig.score}分{' '}{sig.price.toFixed(2)}
              </span>
            ))}
          </div>
        )}

        {/* 参数设置 */}
        {showParams && (
          <div className="mt-2 grid grid-cols-4 gap-x-2 gap-y-1 border-t border-border/40 pt-1.5">
            {PARAM_FIELDS.map((f) => (
              <label key={f.key} className="flex flex-col gap-0.5">
                <span className="text-muted-text">{f.label}</span>
                <input
                  type="number"
                  min={f.min}
                  max={f.max}
                  step={f.step}
                  value={params[f.key]}
                  onChange={(e) => setField(f.key, e.target.value)}
                  className="w-full rounded border border-border/60 bg-background/60 px-1 py-0.5 text-foreground outline-none focus:border-primary/50"
                />
              </label>
            ))}
            <label className="flex flex-col gap-0.5">
              <span className="text-muted-text">&nbsp;</span>
              <button
                type="button"
                onClick={() => onParamsChange({ ...params, rsiPeriod: 6, rsiOversold: 30, rsiOverbought: 70, dayPosLowPct: 40, dayPosHighPct: 60, volSurgeRatio: 1.3, minScore: 6, cooldownBars: 5 })}
                className="flex items-center justify-center gap-1 rounded border border-border/60 bg-background/60 px-1 py-0.5 text-muted-text hover:text-foreground"
              >
                <RotateCcw className="w-3 h-3" />
                恢复默认
              </button>
            </label>
          </div>
        )}
      </div>
    );
  },
);
T0SignalPanel.displayName = 'T0SignalPanel';
