import type { RealtimeQuote } from '../api/kline';
import type { EngineSignalItem } from '../api/stocks';
import type { T0CardSignal } from './t0WatchlistSignal';

export interface T0LedgerTrack {
  label: '短线台账' | '长线台账';
  state: 'active' | 'inactive';
  direction: string;
  score: number | null;
  entry: string;
  stop: string;
  target: string;
  risk: string;
  detail: string;
}

export interface T0PositionLedger {
  shortTerm: T0LedgerTrack;
  longTerm: T0LedgerTrack;
}

interface BuildT0PositionLedgerInput {
  quote?: RealtimeQuote;
  signal?: T0CardSignal | null;
  engineSignal?: EngineSignalItem;
  locked?: boolean;
  tracked?: boolean;
}

const finitePrice = (value: unknown): number | null => {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
};

const scoreLabel = (score: number | null | undefined): string => {
  if (score == null || !Number.isFinite(Number(score))) return '等待信号';
  const normalized = Number(score);
  if (normalized >= 62) return '偏多';
  if (normalized <= 38) return '偏空';
  return '中性';
};

const weeklyLabel = (trend: string | null | undefined): string => {
  if (trend === 'up') return '周线偏多';
  if (trend === 'down') return '周线偏空';
  if (trend === 'flat') return '周线震荡';
  return '周线待确认';
};

const nearestLevel = (
  levels: number[] | undefined,
  price: number | null,
  side: 'support' | 'resistance',
): number | null => {
  const valid = (levels || [])
    .map(finitePrice)
    .filter((value): value is number => value != null)
    .sort((a, b) => a - b);
  if (valid.length === 0) return null;
  if (price == null) return side === 'support' ? valid[valid.length - 1] : valid[0];

  if (side === 'support') {
    for (let i = valid.length - 1; i >= 0; i -= 1) {
      if (valid[i] <= price) return valid[i];
    }
    return null;
  }

  for (const value of valid) {
    if (value >= price) return value;
  }
  return null;
};

export function buildT0PositionLedger({
  quote,
  signal,
  engineSignal,
  locked = false,
  tracked = false,
}: BuildT0PositionLedgerInput): T0PositionLedger {
  const price = finitePrice(quote?.price) ?? finitePrice(engineSignal?.price);
  const support = nearestLevel(engineSignal?.support_levels, price, 'support');
  const resistance = nearestLevel(engineSignal?.resistance_levels, price, 'resistance');
  const engineStop = finitePrice(engineSignal?.stop_loss);
  const engineTarget = finitePrice(engineSignal?.target_price);
  const hasActiveTPlan = Boolean(signal && signal.action !== 'NO_TRADE');
  const isMarketOpen = Boolean(quote?.isTrading);

  const shortDirection = hasActiveTPlan
    ? signal?.label || '等待做T信号'
    : isMarketOpen
      ? '等待做T信号'
      : quote?.marketPhase === 'premarket'
        ? '盘前准备'
        : '已收盘';
  const shortEntry = hasActiveTPlan
    ? signal?.entryHint || (support != null ? `回踩 ${support.toFixed(2)} 附近企稳再确认` : '等待黄线附近企稳')
    : '';
  const shortStop = hasActiveTPlan
    ? signal?.stopHint || '跌破日内均价且放量转弱则退出T仓'
    : '';
  const shortTarget = hasActiveTPlan
    ? signal?.exitHint || (resistance != null ? `压力 ${resistance.toFixed(2)} 附近先T出` : '反弹均价线上方先T出')
    : '';

  const shortRiskParts: string[] = [];
  if (quote?.turnoverRate != null && quote.turnoverRate > 20) shortRiskParts.push(`换手 ${quote.turnoverRate.toFixed(2)}%`);
  if (signal?.amplitudePct != null && signal.amplitudePct > 8) shortRiskParts.push(`振幅 ${signal.amplitudePct.toFixed(2)}%`);
  if (hasActiveTPlan && signal?.alertLevel === 'ACTION') shortRiskParts.push('触发实时动作级提醒');
  const shortRisk = hasActiveTPlan
    ? shortRiskParts.length > 0
      ? shortRiskParts.join(' · ')
      : '按计划仓位，不追涨杀跌'
    : '';

  const mediumScore = engineSignal?.medium_score ?? null;
  const longDirection = mediumScore != null
    ? `${scoreLabel(mediumScore)} · ${weeklyLabel(engineSignal?.weekly_trend)}`
    : '等待中期引擎信号';
  const longEntry = support != null
    ? `中线支撑 ${support.toFixed(2)}，分批观察承接`
    : locked
      ? '持仓底仓按原计划管理，等待周线确认'
      : '等待周线与中期评分转强后再评估';
  const longStop = engineStop != null
    ? `中线防守 ${engineStop.toFixed(2)}`
    : support != null
      ? `有效跌破 ${(support * 0.98).toFixed(2)} 视为中线转弱`
      : '中线防守待支撑位补全';
  const longTarget = engineTarget != null
    ? `中线目标 ${engineTarget.toFixed(2)}`
    : resistance != null
      ? `阶段压力 ${resistance.toFixed(2)}`
      : '目标位待引擎补全';

  const longRiskParts: string[] = [];
  if (engineSignal?.rr_ratio != null) {
    longRiskParts.push(
      engineSignal.rr_ratio < 1.5
        ? `盈亏比 ${engineSignal.rr_ratio.toFixed(2)} 偏低`
        : `盈亏比 ${engineSignal.rr_ratio.toFixed(2)}`,
    );
  }
  if (engineSignal?.weekly_trend === 'down') longRiskParts.push('周线仍偏空');
  if (quote?.turnoverRate != null && quote.turnoverRate > 20) {
    longRiskParts.push(`换手 ${quote.turnoverRate.toFixed(2)}% 偏高`);
  }
  const longRisk = longRiskParts.length > 0 ? longRiskParts.join(' · ') : '暂无额外中线风险标记';

  return {
    shortTerm: {
      label: '短线台账',
      state: hasActiveTPlan ? 'active' : 'inactive',
      direction: shortDirection,
      score: hasActiveTPlan ? signal?.score ?? null : null,
      entry: shortEntry,
      stop: shortStop,
      target: shortTarget,
      risk: shortRisk,
      detail: hasActiveTPlan
        ? signal?.reason || (tracked ? '跟踪股等待实时做T窗口' : '关注股等待量价确认')
        : isMarketOpen
          ? '盘中暂未形成确定性做T信号，等待黄白线偏离或量价确认'
          : quote?.marketPhase === 'premarket'
            ? '盘前等待开盘后确认分时均价与量价承接'
            : '今日做T窗口关闭，统计结果并等待下一交易日机会',
    },
    longTerm: {
      label: '长线台账',
      state: mediumScore != null || engineSignal?.available ? 'active' : 'inactive',
      direction: longDirection,
      score: mediumScore,
      entry: longEntry,
      stop: longStop,
      target: longTarget,
      risk: longRisk,
      detail: engineSignal?.reason || (locked ? '持仓按中线趋势继续跟踪' : '关注股等待中期趋势确认'),
    },
  };
}
