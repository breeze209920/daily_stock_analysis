/**
 * 「多股 Kronos 盯盘」× 主力吸筹：把个股中控台已有的吸筹口径对齐到盯盘卡片。
 *
 * 对齐原则（务必保持，避免两套口径互相矛盾）：
 * - 区间/强度/活跃状态一律来自后端 `getCapitalAccumulation`（与个股中控台同源），
 *   活跃判定复用 `isZoneActive`（后端真实字段是 `status: 'active' | 'closed'`）。
 * - 「现价 vs 吸筹区间」位置判定的文案与 `NextDayLiveMonitor` 的
 *   `accumulationContext` 四价判定同口径：区间内 / 上破不追高 / 下方偏弱 / 待盘中预测。
 * - 「准备买入」复用 `buildAccumulationBuyPlan`（100 股整手、结构失效一票否决），
 *   本层只给「能不能点开预案」，绝不触发下单。
 * - 资金/数量口径沿用 `useHoldingsOverview` 的账户快照，不在此层另算一份。
 */

import type {
  AccumulationSignal,
  AccumulationZone,
  CapitalAccumulationAnalysis,
} from '../api/capitalAccumulation';
import {
  buildAccumulationBuyPlan,
  isZoneActive,
  pickActionableZone,
} from './accumulationBuyPlan';

/** 现价（或动态预测收盘）相对吸筹区间的落点，与四价动态预测判定同口径。 */
export type AccumulationPosition = 'inside' | 'above' | 'below' | 'unknown';

/** 卡片吸筹状态：活跃区间 / 已闭合区间 / 仅早期信号 / 无信号。 */
export type AccumulationStatus = 'active' | 'closed' | 'early' | 'none';

export interface MonitorAccumulationSummary {
  code: string;
  status: AccumulationStatus;
  grade: 'weak' | 'medium' | 'strong' | null;
  /** 区间仍在进行中（status=active） */
  active: boolean;
  zone: AccumulationZone | null;
  low: number;
  high: number;
  durationDays: number;
  /** 现价落点（现价缺失时退化用动态/固定预测收盘） */
  position: AccumulationPosition;
  /** 动态收盘落点，单独保留供 tooltip 与四价口径核对 */
  forecastPosition: AccumulationPosition;
  /** 一句话结论（人话，与四价动态预测 × 吸筹判定同口径） */
  verdict: string;
  /** 动态收盘 vs 吸筹区间（与 NextDayLiveMonitor 完全同文案），无动态预测时为 null */
  forecastVerdict: string | null;
  /** 展示配色档：强度优先，结构失效降为中性 */
  tone: 'strong' | 'medium' | 'weak' | 'neutral';
  earlySignal: AccumulationSignal | null;
  /** 是否允许点开「准备买入」：有区间且结构未失效 */
  canPrep: boolean;
  /** 卡片徽标短文案 */
  label: string;
  /** 悬停说明：口径、来源与免责 */
  detail: string;
}

/** 吸筹预警类型，接入盯盘既有的通知渠道（站内消息/提示音/桌面通知）。 */
export type MonitorAccumulationAlertType =
  | 'accum_active'
  | 'accum_early'
  | 'accum_break';

export interface MonitorAccumulationAlert {
  key: string;
  code: string;
  name: string;
  type: MonitorAccumulationAlertType;
  severity: 'info' | 'warning' | 'critical';
  title: string;
  message: string;
  advice: string;
}

export interface MonitorAccumulationAlertEvaluation {
  activeKeys: Set<string>;
  newAlerts: MonitorAccumulationAlert[];
}

export interface MonitorAccumulationInput {
  code: string;
  analysis?: CapitalAccumulationAnalysis | null;
  /** 实时行情优先；缺省用动态/固定预测收盘兜底 */
  currentPrice?: number | null;
  /** 四价动态预测收盘（来自盯盘同源 getLiveMonitor） */
  dynamicClose?: number | null;
  /** 固定四价预测收盘（来自 getStocks 的评分快照） */
  fixedClose?: number | null;
}

const finite = (value: unknown): number | null => {
  if (value === null || value === undefined || value === '') return null;
  const numeric = Number(value);
  return Number.isFinite(numeric) && numeric > 0 ? numeric : null;
};

/** 落点判定：区间内 / 上破 / 下破 / 无有效价。区间含边界（与中控台一致）。 */
export function evaluateAccumulationPosition(
  price: number | null | undefined,
  low: number,
  high: number,
): AccumulationPosition {
  const value = finite(price);
  if (value == null || !Number.isFinite(low) || !Number.isFinite(high) || high < low) return 'unknown';
  if (value > high) return 'above';
  if (value < low) return 'below';
  return 'inside';
}

/** 与 NextDayLiveMonitor「动态收盘 vs 吸筹区间」完全同口径的四句结论。 */
export function buildForecastVerdict(
  dynamicClose: number | null | undefined,
  low: number,
  high: number,
): string | null {
  const value = finite(dynamicClose);
  if (value == null) return '暂无动态收盘，待盘中预测';
  if (value >= low && value <= high) return '动态收盘落在吸筹区间内 · 可留意准备买入';
  if (value > high) return '动态收盘已上破吸筹区间 · 不追高';
  return '动态收盘在吸筹区间下方 · 偏弱';
}

const GRADE_LABEL: Record<'weak' | 'medium' | 'strong', string> = {
  weak: '弱',
  medium: '中',
  strong: '强',
};

const fmt = (value: number): string => value.toFixed(2);

/**
 * 生成单只盯盘个股的吸筹摘要。
 * 无有效区间且无早期信号时返回 null（卡片/矩阵完全不渲染，布局不变）。
 */
export function buildMonitorAccumulation(
  input: MonitorAccumulationInput,
): MonitorAccumulationSummary | null {
  const zone = pickActionableZone(input.analysis?.zones);
  const earlySignal = input.analysis?.earlySignal ?? null;
  if (!zone && !earlySignal) return null;

  const low = zone ? finite(zone.priceLow) : null;
  const high = zone ? finite(zone.priceHigh) : null;
  const hasZone = Boolean(zone && low != null && high != null && high >= low);
  const zoneLow = low ?? 0;
  const zoneHigh = high ?? 0;

  // 现价优先，其次动态预测收盘、固定预测收盘；与 buildAccumulationBuyPlan 的 priceRef 口径一致。
  const priceRef = finite(input.currentPrice) ?? finite(input.dynamicClose) ?? finite(input.fixedClose);
  const position = hasZone ? evaluateAccumulationPosition(priceRef, zoneLow, zoneHigh) : 'unknown';
  const forecastPosition = hasZone
    ? evaluateAccumulationPosition(input.dynamicClose, zoneLow, zoneHigh)
    : 'unknown';
  const forecastVerdict = hasZone
    ? buildForecastVerdict(input.dynamicClose, zoneLow, zoneHigh)
    : null;

  const active = zone ? isZoneActive(zone) : false;
  const grade = zone?.grade ?? earlySignal?.zonePreview?.grade ?? null;
  const status: AccumulationStatus = hasZone
    ? (active ? 'active' : 'closed')
    : 'early';

  // 结构失效一票否决：复用预案层的 structureInvalid，不在本层另写一套价格规则。
  const plan = hasZone && zone
    ? buildAccumulationBuyPlan({
      zone,
      currentPrice: input.currentPrice,
      dynamicClose: input.dynamicClose,
      fixedClose: input.fixedClose,
    })
    : null;
  const canPrep = Boolean(plan && !plan.structureInvalid);

  const verdict = !hasZone
    ? '出现吸筹早期信号，尚无成熟区间，先观察'
    : position === 'inside'
      ? '现价在吸筹区间内 · 可留意准备买入'
      : position === 'above'
        ? '现价已上破吸筹区间 · 不追高'
        : position === 'below'
          ? '现价跌破吸筹下沿 · 结构失效'
          : '缺少实时行情，待盘中确认';

  const tone: MonitorAccumulationSummary['tone'] = position === 'below'
    ? 'neutral'
    : grade === 'strong'
      ? 'strong'
      : grade === 'medium'
        ? 'medium'
        : grade === 'weak'
          ? 'weak'
          : 'neutral';

  const label = !hasZone
    ? '吸筹·早期'
    : `${active ? '吸筹·进行中' : '吸筹·已闭合'}${grade ? `(${GRADE_LABEL[grade]})` : ''}`;

  const detail = hasZone
    ? [
      `吸筹区间 ${fmt(zoneLow)}–${fmt(zoneHigh)}，${zone?.durationDays ?? 0} 日，强度 ${grade ? GRADE_LABEL[grade] : '未知'}`,
      `现价 ${priceRef == null ? '--' : fmt(priceRef)}（${verdict}）`,
      forecastVerdict ? `四价动态预测：${forecastVerdict}` : null,
      '口径：日线 OHLCV 推导的量价代理，非逐笔资金流；准备买入为模拟盘预案，需手动确认',
    ].filter(Boolean).join('；')
    : `${earlySignal?.message ?? '吸筹早期信号'}；口径：日线 OHLCV 推导的量价代理，非逐笔资金流`;

  return {
    code: input.code,
    status,
    grade,
    active,
    zone: hasZone ? zone : null,
    low: zoneLow,
    high: zoneHigh,
    durationDays: zone?.durationDays ?? 0,
    position,
    forecastPosition,
    verdict,
    forecastVerdict,
    tone,
    earlySignal,
    canPrep,
    label,
    detail,
  };
}

/** 批量构造：与 hook 的 Map 口径一致，供面板/测试共享。 */
export function buildMonitorAccumulationMap(
  items: MonitorAccumulationInput[],
): Map<string, MonitorAccumulationSummary> {
  const map = new Map<string, MonitorAccumulationSummary>();
  items.forEach((input) => {
    const summary = buildMonitorAccumulation(input);
    if (summary) map.set(input.code, summary);
  });
  return map;
}

/**
 * 吸筹预警合成：与 evaluateMonitorAlerts 同样的 activeKeys/newAlerts 契约，
 * 由面板把结果并入既有通知渠道，避免再造一套通知逻辑。
 *
 * 触发门槛刻意收紧，避免每只票每轮都弹：
 * - 活跃区间且强度 medium/strong 才提醒（weak 只在卡片显示）；
 * - 早期信号仅 confirm/strong 级提醒；
 * - 跌破吸筹下沿为 critical（结构失效）。
 */
export function evaluateAccumulationAlerts(
  items: Array<{ code: string; name?: string }>,
  summaries: Map<string, MonitorAccumulationSummary>,
  previouslyActive: Set<string> = new Set(),
): MonitorAccumulationAlertEvaluation {
  const activeKeys = new Set<string>();
  const candidates: MonitorAccumulationAlert[] = [];
  const push = (
    item: { code: string; name?: string },
    type: MonitorAccumulationAlertType,
    severity: MonitorAccumulationAlert['severity'],
    title: string,
    message: string,
    advice: string,
  ) => {
    const key = `${item.code}:${type}`;
    activeKeys.add(key);
    candidates.push({
      key,
      code: item.code,
      name: item.name || item.code,
      type,
      severity,
      title,
      message,
      advice,
    });
  };

  for (const item of items) {
    const summary = summaries.get(item.code);
    if (!summary) continue;
    const name = item.name || item.code;
    if (summary.position === 'below' && summary.zone) {
      push(
        item,
        'accum_break',
        'critical',
        `${name} 吸筹结构失效`,
        `现价已跌破吸筹区间下沿 ${fmt(summary.low)}，区间 ${fmt(summary.low)}–${fmt(summary.high)} 不再作为建仓依据。`,
        '不要在破位后盲目补仓；如需买入，等新的吸筹区间确认。',
      );
    } else if (summary.active && (summary.grade === 'medium' || summary.grade === 'strong')) {
      push(
        item,
        'accum_active',
        'info',
        `${name} 主力吸筹进行中`,
        `活跃吸筹区间 ${fmt(summary.low)}–${fmt(summary.high)}，已持续 ${summary.durationDays} 日，强度${summary.grade === 'strong' ? '强' : '中'}。`,
        '价格回踩区间内可查看「准备买入」预案；上破区间不追高，需手动确认才下单。',
      );
    } else if (
      !summary.zone
      && summary.earlySignal
      && (summary.earlySignal.level === 'confirm' || summary.earlySignal.level === 'strong')
    ) {
      push(
        item,
        'accum_early',
        'warning',
        `${name} 吸筹早期信号`,
        summary.earlySignal.message || '出现连续吸筹日，尚无成熟区间。',
        '早期信号仅作观察，等区间成形与强度确认后再考虑预案。',
      );
    }
  }

  return {
    activeKeys,
    newAlerts: candidates.filter((alert) => !previouslyActive.has(alert.key)),
  };
}
