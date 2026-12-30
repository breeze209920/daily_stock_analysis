/**
 * 每日强度前5 · 临时待确认持仓面板（选股决策版）
 *
 * 定位：主打「选股」——每只候选一眼看清：
 *   1) 预测 HLC（高/低/收，来自强度榜台账同口径，随候选落库，零额外请求）；
 *   2) T+2 情景四价 + 入手价值结论（复用 /jiayi-score/decision-assist）；
 *   3) 主力吸筹位置（复用 /capital-accumulation/{code}/zones）；
 *   4) 入手信号：上涨概率 / 低→收可捕获空间 / 挂单成交概率 / 振幅。
 *
 * 交互闭环：候选每日自动生成，填金额/股数确认（仅标记不下单），未确认次日失效重生成。
 *
 * 2026-12 卡片重构：
 *   · 主视觉三价（高/低/收）改为 15~18px 独立数字块，标签与数值分行，不再挤成一行；
 *   · 所有数值统一 tabular-nums + 语义色，辅助文字保持 13px，杜绝 12px 密排导致的"看不清"；
 *   · 单卡压缩为「身份 / 三价+方向 / 信号+强度 / T+2+吸筹 / 操作」五段，分段用细线分隔；
 *   · 长文案（吸筹信号、tooltip）截断保留，不撑高卡片。
 *
 * 2026-12-16 买入信号：实时价到达预测低点 L（触及 ≤L / 接近 L×1.003）时，
 *   整卡复用监控面板的 monitorHlHitLow / monitorHlNearLow 绿色闪烁，并显示「可买入」信号条。
 *   判定容差与 MultiStockMonitorPanel 同源（MONITOR_HL_NEAR_PCT），仅作提示不下单。
 */
import { useMemo, useState } from 'react';
import useSWR from 'swr';
import {
  Activity,
  Check,
  Clock3,
  History,
  RotateCcw,
  Sparkles,
  TrendingUp,
  X,
} from 'lucide-react';
import { cn } from '../../utils/cn';
import {
  tempHoldingsApi,
  type TempCandidate,
  type TodayCandidates,
} from '../../api/tempHoldings';
import { useTempHoldingsT2 } from '../../hooks/useTempHoldingsT2';
import { useMonitorAccumulation } from '../../hooks/useMonitorAccumulation';
import { useRealtimeQuotesBatch } from '../../hooks/useRealtimeQuote';
import { useLowEntrySignal } from '../../hooks/useLowEntrySignal';
import type { RealtimeQuote } from '../../api/kline';
import type { DecisionAssist } from '../../api/jiayiScore';
import type { CapitalAccumulationAnalysis } from '../../api/capitalAccumulation';
import {
  evaluateLowEntrySignal,
  evaluatePricePosition,
  computeEntryDecision,
  type EntryGrade,
} from '../../utils/tempHoldingEntryDecision';
import { fmtPct, fmtPrice, pctToneClass } from './formatters';

const TODAY_KEY = 'temp-holdings:today';

/** 成本异常判定（不依赖实时行情）：成本价低于 1 元，或低于给定现价的一半，视为填错口径 */
function isCostAbnormal(amount: number | null | undefined, quantity: number | null | undefined, price?: number | null): boolean {
  if (!amount || !quantity) return false;
  const avg = amount / quantity;
  return avg < 1 || (price != null && price > 0 && avg < price * 0.5);
}

function fmtNum(value: number | null | undefined, digits = 2): string {
  return typeof value === 'number' && Number.isFinite(value) ? value.toFixed(digits) : '--';
}

function money(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? `¥${value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
    : '--';
}

const TIER_LABEL: Record<string, string> = {
  engine: '引擎', kronos: 'Kronos', random: '随机', fallback: '兜底',
};

const feasibilityTone = (f?: string | null): string =>
  f === 'watch' ? 'border-amber-500/40 bg-amber-500/10 text-amber-400'
    : f === 'neutral' ? 'border-border/50 bg-background/40 text-muted-text'
      : 'border-border/40 bg-background/30 text-muted-text';

/** 入手决策档位 → 徽标样式（红涨绿跌语义：偏多=红，谨慎=绿/灰） */
const entryGradeTone: Record<EntryGrade, string> = {
  priority: 'border-danger/50 bg-danger/15 text-danger',
  candidate: 'border-primary/50 bg-primary/10 text-primary',
  watch: 'border-amber-500/50 bg-amber-500/10 text-amber-400',
  avoid: 'border-border/60 bg-background/40 text-muted-text',
};

function accumGrade(grade?: string | null): { text: string; tone: string } {
  if (grade === 'strong') return { text: '强', tone: 'text-fuchsia-400' };
  if (grade === 'medium') return { text: '中', tone: 'text-amber-400' };
  if (grade === 'weak') return { text: '弱', tone: 'text-muted-text' };
  return { text: '', tone: 'text-muted-text' };
}

// 低点判定与入手决策均为纯函数，已抽到 utils/tempHoldingEntryDecision.ts，
// 这里仅为兼容既有测试保留再导出。
export { evaluateLowEntrySignal };

/** 可复用的数字原子：统一 tabular-nums，标签 13px，数值 15px 起 */
function Metric({
  label, value, tone = 'text-foreground', size = 'text-smToken', suffix, tooltip,
}: {
  label: string; value: string; tone?: string; size?: string; suffix?: string; tooltip?: string;
}) {
  return (
    <span className="inline-flex items-baseline gap-1 whitespace-nowrap" data-tooltip={tooltip}>
      <span className="text-caption text-muted-text">{label}</span>
      <b className={cn('font-mono tabular-nums font-semibold', size, tone)}>{value}</b>
      {suffix ? <span className="text-caption text-muted-text">{suffix}</span> : null}
    </span>
  );
}

/**
 * 现价在预测区间的位置可视化：细条 + 游标。
 * L(0%) ── 收 ── H(100%)，游标落在越左侧越接近低吸点。
 */
function PricePositionBar({
  position,
}: {
  position: ReturnType<typeof evaluatePricePosition>;
}) {
  if (!position) return null;
  return (
    <div className="flex items-center gap-2 text-caption text-muted-text" data-tooltip="现价在预测低点 L 与高点 H 之间的相对位置，越靠左越贴近低吸点">
      <span className="shrink-0">价位</span>
      <div className="relative h-1.5 min-w-[6rem] flex-1 overflow-hidden rounded-full bg-muted/50">
        <div className="absolute inset-y-0 left-0 bg-success/35" style={{ width: `${position.pct}%` }} />
        <span
          className="absolute top-1/2 h-2.5 w-1 -translate-x-1/2 -translate-y-1/2 rounded-sm bg-foreground"
          style={{ left: `${position.pct}%` }}
        />
      </div>
      <span className="shrink-0 font-semibold text-foreground/85">{position.zoneLabel}</span>
    </div>
  );
}

/** T+2 决策辅助行：独立成行，数字放大到 14~15px */
function T2Line({ assist }: { assist?: DecisionAssist }) {
  if (!assist?.available) return null;
  const t = assist.target;
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption">
      <span className="inline-flex shrink-0 items-center gap-1 font-semibold text-sky-400" data-tooltip="短线 T+2：把 T+1 预测喂回模型再迭代一日，情景区间非收益承诺">
        <TrendingUp className="h-3 w-3" /> T+2
      </span>
      {t?.close != null ? (
        <Metric label="收" value={fmtPrice(t.close)} tone={pctToneClass(t.changePct)} size="text-smToken" suffix={fmtPct(t.changePct)} />
      ) : null}
      {t?.high != null && t?.low != null ? (
        <Metric label="区间" value={`${fmtPrice(t.low)}~${fmtPrice(t.high)}`} size="text-caption" />
      ) : null}
      <span className={cn('shrink-0 rounded border px-1.5 py-0.5 font-semibold', feasibilityTone(assist.feasibility))} data-tooltip={assist.feasibilityCn}>
        {assist.feasibility === 'watch' ? '可关注' : assist.feasibility === 'neutral' ? '中性' : '数据不足'}
      </span>
      {assist.upsidePct != null ? (
        <Metric label="空间" value={fmtPct(assist.upsidePct)} tone="text-danger" tooltip="参考情景上行空间，非收益承诺" />
      ) : null}
      {assist.rewardRiskRatio != null ? (
        <Metric label="盈亏比" value={assist.rewardRiskRatio.toFixed(2)} tooltip="参考情景盈亏比，非收益承诺" />
      ) : null}
    </div>
  );
}

/** 吸筹提醒行 */
function AccumLine({ accumulation }: { accumulation?: CapitalAccumulationAnalysis }) {
  const zone = accumulation?.activeZone ?? accumulation?.zones?.[accumulation.zones.length - 1] ?? null;
  const signal = accumulation?.earlySignal;
  if (!zone && !signal) return null;
  const closed = Boolean(zone && zone.status !== 'active');
  const grade = accumGrade(zone?.grade ?? signal?.zonePreview?.grade);
  const signalText = signal?.message || signal?.signal || '';
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-caption">
      <span className="inline-flex shrink-0 items-center gap-1 font-semibold text-fuchsia-400" data-tooltip="主力资金行为：由日线 OHLCV 推导的吸筹区间与早期信号">
        <Activity className="h-3 w-3" /> 吸筹
      </span>
      {grade.text ? <span className={cn('shrink-0 rounded bg-fuchsia-500/10 px-1.5 py-0.5 font-semibold', grade.tone)}>{grade.text}</span> : null}
      {zone ? (
        <>
          <span className={cn('shrink-0 font-semibold', closed ? 'text-muted-text' : 'text-fuchsia-400')}>{closed ? '近段' : '活跃'}</span>
          <Metric label="区间" value={`${fmtPrice(zone.priceLow)}~${fmtPrice(zone.priceHigh)}`} tone="text-foreground" />
          {zone.durationDays > 0 ? <Metric label="持续" value={`${zone.durationDays}`} suffix="天" /> : null}
        </>
      ) : null}
      {signalText ? (
        <span className="min-w-0 text-muted-text" data-tooltip={signalText}>
          信号 <b className="inline-block max-w-[11rem] truncate font-semibold text-fuchsia-400 align-bottom">{signalText}</b>
        </span>
      ) : null}
    </div>
  );
}

/** 单张候选卡（待确认 / 已确认） */
function CandidateCard({
  item,
  busy,
  assist,
  accumulation,
  quote,
  onConfirm,
  onUndo,
  onIgnore,
  onRebook,
  onSelectStock,
}: {
  item: TempCandidate;
  busy: boolean;
  assist?: DecisionAssist;
  accumulation?: CapitalAccumulationAnalysis;
  quote?: RealtimeQuote;
  onConfirm: (code: string, amount: number, quantity: number) => void;
  onUndo: (code: string) => void;
  onIgnore: (code: string) => void;
  onRebook: (code: string, price: number, quantity: number) => void;
  onSelectStock?: (code: string, name?: string) => void;
}) {
  // 输入口径：买入价（单价，元/股）× 股数 = 计划金额。历史上这里填的是「总金额」，
  // 用户参考现价填了单价导致 56.34/100=0.56 的均价 BUG，故改为显式「买入价」口径。
  const [price, setPrice] = useState('');
  const [quantity, setQuantity] = useState('');
  const p = Number(price);
  const q = Number(quantity);
  const priceValid = Number.isFinite(p) && p > 0;
  const qtyValid = Number.isFinite(q) && q > 0;
  const estAmount = priceValid && qtyValid ? p * q : null;
  const confirmed = item.status === 'confirmed';
  const avgCost = item.amount && item.quantity ? item.amount / item.quantity : null;
  const costAbnormal = isCostAbnormal(item.amount, item.quantity, quote?.price);
  const up = (item.expectedPct ?? item.lowToClosePct ?? 0) >= 0;

  // 休市 / 盘前 / 收盘后的行情 price 是「最近交易日收盘价」，不是现价。
  // 只有 isTrading（后端 market_phase=intraday）才允许参与时点判定与触价信号。
  const isLiveQuote = quote?.isTrading === true;
  const activePrice = isLiveQuote ? quote?.price : null;
  const quoteBasisLabel = isLiveQuote ? '现价' : '最新收盘';
  const quoteBasisHint = isLiveQuote
    ? `实时行情 ${quote?.marketPhase ?? ''} · ${quote?.updatedAt ?? ''}`
    : `非交易时段无现价，这里是最近交易日收盘价${quote?.tradeDate ? `（${quote.tradeDate}）` : ''}`;

  // 实时价到达预测低点 L → 买入信号（休市快照不参与，避免拿旧收盘价当成盘中触价）
  const lowEntryState = useLowEntrySignal({
    code: item.code,
    tradeDate: item.tradeDate,
    price: activePrice,
    predLow: item.predLow,
  });
  const lowEntry = lowEntryState.signal;
  const cardStyle = lowEntry && lowEntryState.flashing ? {
    borderColor: `hsl(var(--success)${lowEntry.hit ? '' : ' / 0.8'})`,
    animation: `${lowEntry.hit ? 'monitorHlHitLow' : 'monitorHlNearLow'} ${lowEntry.hit ? '0.9s' : '1.8s'} ease-in-out infinite`,
  } : lowEntry ? {
    borderColor: `hsl(var(--success) / 0.55)`,
  } : undefined;

  // 入手价值决策：把零散信号融合成明确档位与结论
  const decision = computeEntryDecision({
    price: activePrice,
    predLow: item.predLow,
    predClose: item.predClose,
    predHigh: item.predHigh,
    probUp: item.probUp,
    expectedPct: item.expectedPct,
    lowToCloseAdjPct: item.lowToCloseAdjPct,
    lowToClosePct: item.lowToClosePct,
    fillProb: item.fillProb,
    compositeScore: item.compositeScore,
    rewardRiskRatio: assist?.rewardRiskRatio,
    recentAccuratePct: item.recentAccuratePct,
    recentVerified: item.recentVerified,
    accumulationGrade: accumulation?.activeZone?.grade ?? accumulation?.earlySignal?.zonePreview?.grade,
    lowEntryHit: lowEntry?.hit ?? false,
  });
  const position = evaluatePricePosition(activePrice, item.predLow, item.predClose, item.predHigh);
  const snapshotOnly = Boolean(quote && !isLiveQuote);
  const headline = snapshotOnly
    ? `非交易时段 · ${fmtPrice(quote?.price)} 为最近收盘价，开市后再判断价位`
    : decision.headline;
  const reasons = snapshotOnly ? [] : decision.reasons;

  // 三价主视觉：高=红，低=绿，收=按预期方向着色
  const hlc = [
    { label: '高', value: item.predHigh, tone: 'text-danger' },
    { label: '低', value: item.predLow, tone: 'text-success' },
    { label: '收', value: item.predClose, tone: pctToneClass(item.expectedPct) },
  ] as const;

  return (
    <div
      style={cardStyle}
      data-low-entry={lowEntry ? (lowEntry.hit ? 'hit' : 'near') : 'idle'}
      data-quote-state={isLiveQuote ? 'live' : quote ? 'snapshot' : 'none'}
      className={cn(
        'relative overflow-hidden rounded-lg border bg-card/70 pl-4 pr-3 py-2.5 transition-colors',
        confirmed ? 'border-emerald-500/40' : 'border-border/60 hover:border-primary/40',
      )}
    >
      <span className={cn('absolute inset-y-2 left-0 w-[3px] rounded-full', confirmed ? 'bg-emerald-500' : 'bg-amber-400')} />

      {/* ① 身份行：名次 / 名称 / 代码 / 档位 / 状态 */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="rounded bg-primary/15 px-1.5 py-0.5 font-mono text-caption font-bold text-primary">#{item.rank}</span>
        <button
          type="button"
          onClick={() => onSelectStock?.(item.code, item.name)}
          data-testid={`stock-link-${item.code}`}
          className="group inline-flex items-baseline gap-1.5 rounded text-label font-semibold text-foreground transition-colors hover:text-primary"
          data-tooltip="打开个股中控台浏览"
        >
          {item.name}
          <span className="font-mono text-caption text-muted-text group-hover:text-primary">{item.code}</span>
          <span className="text-caption text-muted-text group-hover:text-primary">→</span>
        </button>
        {item.engineTier ? (
          <span className="rounded border border-border/50 px-1.5 py-0.5 font-mono text-caption text-muted-text">{TIER_LABEL[item.engineTier] ?? item.engineTier}</span>
        ) : null}
        {item.accuracyLabel ? (
          <span className="rounded border border-border/50 px-1.5 py-0.5 font-mono text-caption text-muted-text" data-tooltip="近3期精度标签">{item.accuracyLabel}</span>
        ) : null}
        <span
          className={cn(
            'rounded border px-1.5 py-0.5 text-caption font-semibold',
            snapshotOnly ? 'border-border/60 bg-background/40 text-muted-text' : entryGradeTone[decision.grade],
          )}
          data-testid={`entry-grade-${item.code}`}
          data-tooltip={snapshotOnly
            ? quoteBasisHint
            : `入手价值 ${decision.score} 分：${decision.headline}${decision.reasons.length ? ` · ${decision.reasons.join('、')}` : ''}`}
        >
          {snapshotOnly ? '待开盘' : `${decision.label} ${Math.round(decision.score)}`}
        </span>
        <span className={cn(
          'ml-auto flex items-center gap-1 rounded px-2 py-0.5 text-caption font-semibold',
          confirmed ? 'bg-emerald-500/15 text-emerald-400' : 'bg-amber-400/15 text-amber-400',
        )}>
          {confirmed ? <Check className="h-3 w-3" /> : <Clock3 className="h-3 w-3" />}
          {confirmed ? '已确认' : '待确认'}
        </span>
      </div>

      {/* ② 主视觉：预测 HLC 三价 + 预期涨幅 */}
      <div className="mt-2 flex flex-wrap items-end gap-x-4 gap-y-2 rounded-md bg-background/40 px-3 py-2">
        <span
          className="self-center text-caption font-medium text-muted-text"
          data-tooltip={`强度榜台账预测的高/低/收，与榜单同口径 · 目标日 ${item.targetDate || '--'}`}
        >
          预测 HLC
          <span className="ml-1 font-mono text-muted-text/70">目标 {item.targetDate.slice(5) || '--'}</span>
        </span>
        {hlc.map(({ label, value, tone }) => (
          <span key={label} className="flex flex-col items-start leading-tight">
            <span className="text-caption text-muted-text">{label}</span>
            <b className={cn('font-mono tabular-nums text-lgToken font-bold', value != null ? tone : 'text-muted-text')}>{fmtPrice(value)}</b>
          </span>
        ))}
        <span className="flex flex-col items-start leading-tight" data-testid={`quote-basis-${item.code}`} data-tooltip={quote ? quoteBasisHint : '行情尚未到达'}>
          <span className="text-caption text-muted-text">{quoteBasisLabel}</span>
          <b className={cn('font-mono tabular-nums text-lgToken font-bold', quote?.price != null ? pctToneClass(quote.changePct) : 'text-muted-text')}>{fmtPrice(quote?.price)}</b>
          {snapshotOnly && quote?.tradeDate ? (
            <span className="text-microToken text-muted-text">{quote.tradeDate.slice(5)}</span>
          ) : null}
        </span>
        <span className={cn(
          'ml-auto self-center rounded-md px-2.5 py-1 font-mono tabular-nums text-baseToken font-bold',
          up ? 'bg-danger/15 text-danger' : 'bg-success/15 text-success',
        )} data-tooltip="预期收盘相对锚定前收涨幅">
          {up ? '+' : ''}{fmtNum(item.expectedPct ?? item.lowToClosePct)}%
        </span>
      </div>

      {/* 到达 L 临界点：买入信号条（首次触发时间 + 停闪；仅触发时渲染） */}
      {lowEntry ? (
        <div
          className={cn(
            'mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-md border px-2.5 py-1 text-caption font-semibold',
            lowEntry.hit ? 'border-success/60 bg-success/15 text-success' : 'border-success/30 bg-success/5 text-success',
          )}
          data-tooltip="实时价到达预测低点 L：触及或接近仅为数据信号，不构成买入指令；确认仅作标记不下单"
        >
          <span className={cn('inline-block h-1.5 w-1.5 rounded-full bg-success', lowEntryState.flashing && 'animate-pulse')} />
          <span>{lowEntry.hit ? '可买入 · 已触及 L' : '留意买入 · 接近 L'} {fmtPrice(lowEntry.target)}</span>
          {lowEntryState.firstHitAt != null ? (
            <span className="font-mono text-muted-text">首次 {new Date(lowEntryState.firstHitAt).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })}</span>
          ) : null}
          {quote?.price != null ? (
            <span className="font-mono tabular-nums">现价 {fmtPrice(quote.price)}{quote.changePct != null ? ` ${fmtPct(quote.changePct)}` : ''}</span>
          ) : null}
          {lowEntryState.flashing ? (
            <button type="button" onClick={lowEntryState.acknowledge}
              className="ml-auto rounded border border-border/50 px-1.5 py-0.5 text-caption text-muted-text transition-colors hover:text-foreground">
              知道了
            </button>
          ) : null}
        </div>
      ) : null}

      {/* 入手结论 + 现价区间位置：决策引擎输出 */}
      <div className="mt-1.5 flex flex-col gap-1 border-t border-border/40 pt-1.5">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-caption">
          <span className="font-semibold text-foreground/85" data-testid={`entry-headline-${item.code}`}>{headline}</span>
          {reasons.length ? (
            <span className="text-muted-text" data-tooltip="按贡献排序的主要支撑因素">· {reasons.join(' · ')}</span>
          ) : null}
          {decision.risks.length ? (
            <span className="text-amber-400" data-tooltip="需要留意的风险点">⚠ {decision.risks.join(' · ')}</span>
          ) : null}
        </div>
        {snapshotOnly ? (
          <span className="text-caption text-muted-text" data-tooltip={quoteBasisHint}>
            休市期间不做现价定位；{quote?.tradeDate ? `${quote.tradeDate} ` : ''}收盘价仅作参考
          </span>
        ) : (
          <PricePositionBar position={position} />
        )}
      </div>

      {/* ③ 入手信号 + 强度 */}
      <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border/40 pt-1.5 text-caption">
        <Metric label="上涨概率" value={item.probUp != null ? `${fmtNum(item.probUp, 0)}%` : '--'} tone={(item.probUp ?? 0) >= 55 ? 'text-danger' : (item.probUp ?? 50) < 45 ? 'text-success' : 'text-foreground'} />
        <Metric label="可捕获" value={item.lowToCloseAdjPct != null ? `${fmtNum(item.lowToCloseAdjPct)}%` : item.lowToClosePct != null ? `${fmtNum(item.lowToClosePct)}%` : '--'} tooltip="低→收调整后可捕获空间" />
        <Metric label="挂单成交" value={item.fillProb != null ? `${fmtNum(item.fillProb * 100, 0)}%` : '--'} tooltip="预测低点挂单的成交概率" />
        <Metric label="振幅" value={item.amplitudePct != null ? `${fmtNum(item.amplitudePct)}%` : '--'} />
        <span className="ml-auto text-caption text-muted-text">强度 <b className="font-mono tabular-nums text-smToken font-bold text-primary">{fmtNum(item.compositeScore, 1)}</b></span>
      </div>

      {/* ④ T+2 + 吸筹：合并为一个信息带，数据密集但不挤 */}
      {(assist?.available || accumulation) ? (
        <div className="mt-1.5 flex flex-col gap-1 border-t border-border/40 pt-1.5">
          {assist?.available ? <T2Line assist={assist} /> : null}
          {accumulation ? <AccumLine accumulation={accumulation} /> : null}
        </div>
      ) : null}

      {/* ⑤ 操作区 */}
      {confirmed ? (
        <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border/40 pt-1.5 text-caption">
          <Metric label="投入" value={money(item.amount)} tone="text-emerald-400" />
          <Metric label="数量" value={`${item.quantity ?? '--'}`} suffix="股" tone="text-emerald-400" />
          <Metric label="成本价" value={avgCost != null ? fmtNum(avgCost, 3) : '--'}
            tone={costAbnormal ? 'text-amber-400' : undefined}
            tooltip={costAbnormal ? '成本价远低于现价，疑似把买入价误填成总金额；请撤销后按买入价重新确认' : undefined} />
          {item.realLinkStatus === 'linked' ? (
            <span className="rounded border border-emerald-500/40 bg-emerald-500/10 px-1.5 py-0.5 font-semibold text-emerald-400" data-tooltip="已按均价登记到真实持仓（portfolio）账户，撤销时同步删除">
              真实持仓 ✓
            </span>
          ) : item.realLinkStatus === 'failed' ? (
            <span className="rounded border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 font-semibold text-amber-400" data-tooltip="真实持仓登记失败，本次仅作标记；可撤销后重新确认">
              真实持仓未登记
            </span>
          ) : null}
          {costAbnormal && item.amount != null && item.quantity != null ? (
            <button type="button" disabled={busy}
              onClick={() => onRebook(item.code, item.amount as number, item.quantity as number)}
              data-testid={`rebook-${item.code}`}
              className="rounded border border-amber-500/60 bg-amber-500/10 px-2 py-0.5 font-semibold text-amber-400 transition-colors hover:bg-amber-500/20 disabled:opacity-50"
              data-tooltip={`成本价 ${fmtNum(avgCost, 3)} 远低于现价，疑似把买入价误当总金额登记；点击将按买入价 ${fmtNum(item.amount, 2)} × ${item.quantity} 股 重建账本`}>
              ⚠ 修正成本
            </button>
          ) : null}
          <button type="button" disabled={busy} onClick={() => onUndo(item.code)}
            className="ml-auto flex items-center gap-1 rounded border border-border/50 px-2 py-0.5 text-muted-text transition-colors hover:text-foreground disabled:opacity-50">
            <RotateCcw className="h-3 w-3" /> 撤销
          </button>
        </div>
      ) : (
        <div className="mt-1.5 flex flex-wrap items-end gap-2 border-t border-border/40 pt-1.5">
          <label className="flex flex-col gap-0.5">
            <span className="text-caption text-muted-text">买入价（元/股）</span>
            <input type="number" min="0" step="0.01" value={price} onChange={(e) => setPrice(e.target.value)} placeholder="如 56.34"
              className="w-24 rounded border border-border/60 bg-background/60 px-2 py-1 font-mono tabular-nums text-caption text-foreground outline-none focus:border-primary" />
          </label>
          <label className="flex flex-col gap-0.5">
            <span className="text-caption text-muted-text">计划股数</span>
            <input type="number" min="0" step="100" value={quantity} onChange={(e) => setQuantity(e.target.value)} placeholder="100 的倍数"
              className="w-24 rounded border border-border/60 bg-background/60 px-2 py-1 font-mono tabular-nums text-caption text-foreground outline-none focus:border-primary" />
          </label>
          {estAmount != null ? (
            <span className="flex flex-col gap-0.5">
              <span className="text-caption text-muted-text">预计投入</span>
              <b className="font-mono tabular-nums text-caption text-emerald-400">{money(estAmount)}</b>
            </span>
          ) : null}
          <button type="button" disabled={busy || estAmount == null}
            onClick={() => {
              if (estAmount == null) return;
              onConfirm(item.code, estAmount, q);
            }}
            data-testid={`confirm-${item.code}`}
            className="flex items-center gap-1 rounded border border-primary/50 bg-primary/10 px-3 py-1.5 text-caption font-semibold text-primary transition-colors hover:bg-primary/20 disabled:opacity-50">
            <Check className="h-3 w-3" /> 确认
          </button>
          <button type="button" disabled={busy} onClick={() => onIgnore(item.code)}
            className="flex items-center gap-1 rounded border border-border/50 px-2 py-1.5 text-caption text-muted-text transition-colors hover:text-foreground disabled:opacity-50">
            <X className="h-3 w-3" /> 忽略
          </button>
        </div>
      )}
    </div>
  );
}

export function TempHoldingsPanel({
  onSelectStock,
}: {
  onSelectStock?: (code: string, name?: string) => void;
} = {}) {
  const { data, error, isLoading, isValidating, mutate } = useSWR<TodayCandidates>(
    TODAY_KEY,
    () => tempHoldingsApi.today(),
    { revalidateOnFocus: false, keepPreviousData: true },
  );
  const [busyCode, setBusyCode] = useState<string | null>(null);
  const [tab, setTab] = useState<'today' | 'confirmed' | 'history'>('today');

  const confirmedList = useSWR(
    tab === 'confirmed' ? 'temp-holdings:confirmed' : null,
    () => tempHoldingsApi.confirmed(),
    { revalidateOnFocus: false },
  );
  const historyList = useSWR(
    tab === 'history' ? 'temp-holdings:history' : null,
    () => tempHoldingsApi.history(),
    { revalidateOnFocus: false },
  );

  const items = data?.items ?? [];
  const codes = useMemo(() => Array.from(new Set(items.map((i) => i.code).filter(Boolean))), [items]);
  const t2 = useTempHoldingsT2(codes);
  const accumulation = useMonitorAccumulation(codes);
  // 实时行情：WS 推送 + HTTP 兜底；仅在「今日候选」页订阅，切走即退订省连接
  const realtime = useRealtimeQuotesBatch(codes, { enabled: tab === 'today' });

  const pending = useMemo(() => items.filter((i) => i.status === 'pending'), [items]);
  const confirmedCount = items.filter((i) => i.status === 'confirmed').length;

  const doAction = async (code: string, action: () => Promise<unknown>) => {
    setBusyCode(code);
    try {
      await action();
      await Promise.all([mutate(), confirmedList.mutate(), historyList.mutate()]);
    } finally {
      setBusyCode(null);
    }
  };

  const onConfirm = (code: string, amount: number, quantity: number) =>
    doAction(code, () => tempHoldingsApi.confirm(code, amount, quantity));
  const onUndo = (code: string) => doAction(code, () => tempHoldingsApi.undo(code));
  const onIgnore = (code: string) => doAction(code, () => tempHoldingsApi.ignore(code));
  // 存量错误数据修正：旧口径把「买入价」当成「总金额」登记，成本被算成 买入价/股数。
  // 这里 amount 参数实际是用户当初填的买入价，按 买入价×股数 重建正确的账本记录。
  const onRebook = (code: string, priceValue: number, quantity: number) => {
    if (!Number.isFinite(priceValue) || priceValue <= 0 || !Number.isFinite(quantity) || quantity <= 0) return;
    const correctAmount = priceValue * quantity;
    doAction(code, async () => {
      await tempHoldingsApi.undo(code);
      await tempHoldingsApi.confirm(code, correctAmount, quantity);
    });
  };

  const listForTab =
    tab === 'confirmed' ? confirmedList.data ?? []
      : tab === 'history' ? historyList.data ?? [] : [];

  return (
    <section className="mt-3 rounded-xl border border-border/60 bg-card/40">
      {/* 标题栏 */}
      <div className="flex flex-wrap items-center gap-2 border-b border-border/50 px-3 py-2">
        <Sparkles className="h-4 w-4 text-primary" />
        <span className="text-sm font-bold text-foreground">每日强度前5 · 临时持仓</span>
        <span className="rounded bg-primary/15 px-1.5 py-0.5 font-mono text-caption text-primary">{items.length} 只</span>
        <div className="ml-auto flex shrink-0 items-center gap-3 whitespace-nowrap text-caption text-muted-text">
          <span>交易日 <b className="font-mono tabular-nums text-foreground">{data?.tradeDate ?? '--'}</b></span>
          <button type="button" onClick={() => void mutate()} disabled={isValidating} data-tooltip="刷新（后端自动处理跨日失效与重新生成）"
            className="shrink-0 whitespace-nowrap rounded border border-border/50 px-1.5 py-0.5 transition-colors hover:text-foreground disabled:opacity-50">
            {isValidating ? '刷新中…' : '刷新'}
          </button>
        </div>
      </div>

      {/* Tab 切换：窄屏横向滚动，避免标签被压窄截断 */}
      <div className="flex gap-1 overflow-x-auto border-b border-border/40 px-3 py-1.5">
        {([
          ['today', `今日候选 · 待确认 ${pending.length}`],
          ['confirmed', `已确认 ${confirmedCount}`],
          ['history', '失效/忽略'],
        ] as const).map(([key, label]) => (
          <button key={key} type="button" onClick={() => setTab(key)}
            className={cn('shrink-0 whitespace-nowrap rounded px-2.5 py-1 text-caption transition-colors',
              tab === key ? 'bg-primary/15 font-semibold text-primary' : 'text-muted-text hover:text-foreground')}>
            {label}
          </button>
        ))}
      </div>

      {/* 内容 */}
      <div className="p-3">
        {tab === 'today' ? (
          data?.error ? (
            <div className="rounded border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-caption text-amber-400">{data.error}（{data.errorCode ?? 'unknown'}）</div>
          ) : isLoading ? (
            <div className="py-6 text-center text-caption text-muted-text">加载中…</div>
          ) : error ? (
            <div className="py-6 text-center text-caption text-danger">加载失败，请刷新重试</div>
          ) : items.length === 0 ? (
            <div className="py-6 text-center text-caption text-muted-text">当日无临时持仓候选</div>
          ) : (
            <>
              <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-caption text-muted-text">
                <span>强度榜目标日 <b className="font-mono tabular-nums text-foreground">{items[0]?.targetDate || '--'}</b></span>
                <span>·</span>
                <span>来源：高精度综合强度前5（全量百分位均值）</span>
                <span className="ml-auto text-amber-400">未确认的次日自动失效并重生成</span>
              </div>
              <div className="flex flex-col gap-1.5">
                {items.map((item) => (
                  <CandidateCard
                    key={`${item.tradeDate}-${item.code}`}
                    item={item}
                    busy={busyCode === item.code}
                    assist={t2.byCode.get(item.code)}
                    accumulation={accumulation.byCode.get(item.code)}
                    quote={realtime.quotes.get(item.code)}
                    onConfirm={onConfirm}
                    onUndo={onUndo}
                    onIgnore={onIgnore}
                    onRebook={onRebook}
                    onSelectStock={onSelectStock}
                  />
                ))}
              </div>
            </>
          )
        ) : (
          <>
            {listForTab.length === 0 ? (
              <div className="flex items-center justify-center gap-2 py-6 text-caption text-muted-text">
                <History className="h-3.5 w-3.5" />
                {tab === 'confirmed' ? '暂无已确认持仓（确认后跨日保留，仅标记不下单）' : '暂无失效/忽略记录'}
              </div>
            ) : (
              <div className="flex flex-col gap-1.5">
                {listForTab.map((item) => (
                  <div key={`${item.tradeDate}-${item.code}-${item.id}`}
                    className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-border/50 bg-card/50 px-3 py-1.5 text-caption">
                    <button type="button" onClick={() => onSelectStock?.(item.code, item.name)}
                      className="inline-flex items-baseline gap-1.5 font-semibold text-foreground transition-colors hover:text-primary"
                      data-tooltip="打开个股中控台浏览">
                      {item.name} <span className="font-mono text-muted-text">{item.code}</span>
                      <span className="text-muted-text">→</span>
                    </button>
                    <span className="font-mono tabular-nums text-muted-text">{item.tradeDate}</span>
                    {tab === 'confirmed' ? (
                      <>
                        <span className="text-muted-text">投入 <b className="font-mono tabular-nums text-emerald-400">{money(item.amount)}</b></span>
                        <span className="text-muted-text">数量 <b className="font-mono tabular-nums text-emerald-400">{item.quantity} 股</b></span>
                        <span className="text-muted-text">成本价 <b className="font-mono tabular-nums">{item.amount && item.quantity ? fmtNum(item.amount / item.quantity, 3) : '--'}</b></span>
                        {isCostAbnormal(item.amount, item.quantity, realtime.quotes.get(item.code)?.price) && item.amount != null && item.quantity != null ? (
                          <button type="button" disabled={busyCode === item.code}
                            onClick={() => onRebook(item.code, item.amount as number, item.quantity as number)}
                            data-testid={`rebook-${item.code}`}
                            className="rounded border border-amber-500/60 bg-amber-500/10 px-2 py-0.5 font-semibold text-amber-400 transition-colors hover:bg-amber-500/20 disabled:opacity-50"
                            data-tooltip={`成本价异常，按买入价 ${fmtNum(item.amount, 2)} × ${item.quantity} 股 重建账本`}>
                            ⚠ 修正成本
                          </button>
                        ) : null}
                      </>
                    ) : (
                      <span className="text-muted-text">{item.note || '已失效'}</span>
                    )}
                  </div>
                ))}
              </div>
            )}
          </>
        )}
      </div>

      {/* 脚注 */}
      <div className="border-t border-border/40 px-3 py-2 text-caption leading-relaxed text-muted-text">
        HLC 为强度榜台账预测值；T+2 为两段迭代情景区间、吸筹为日线资金行为推导，均非收益承诺。卡片闪烁仅表示实时价触及/接近预测低点 L（容差 0.3%）的数据信号；「可关注/中性」与闪烁提示均不构成买入指令。
        非交易时段现价为最近行情快照。确认按「买入价×股数」登记真实持仓账本记录（成本价=买入价，portfolio 手工记账，非券商下单），撤销时同步删除该笔；联动失败仅作标记。数据仅供参考，不构成投资建议。
      </div>
    </section>
  );
}

export default TempHoldingsPanel;
