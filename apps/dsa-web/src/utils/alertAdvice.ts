/**
 * 预警触发应对建议生成器
 *
 * 当个股触发价格/风险预警时，基于后端附带的本系统决策信号摘要
 * （entryLow/entryHigh/stopLoss/targetPrice/riskSummary 等关键价位），
 * 生成可直接执行的应对建议：方向、入场/目标/止损价位、预期空间与风险提示。
 * 无决策信号时返回 null（不做猜测性建议）。
 */

import type { AlertTriggerItem } from '../types/alerts';
import type { DecisionAction } from '../types/analysis';

export interface AlertAdvice {
  /** 操作方向标签：低吸 / 高抛 / 减仓 / 规避 / 观望 / 关注 */
  action: string;
  /** 建议正文（含关键价位） */
  advice: string;
  /** 预期上涨空间（%，基于目标价与观察价） */
  spacePct?: number | null;
  /** 入场区间文本 */
  entryRange?: string | null;
  /** 止损价 */
  stopLoss?: number | null;
  /** 风险摘要 */
  risk?: string | null;
  /** 语气：buy/sell/risk/hold，用于前端配色 */
  tone: 'buy' | 'sell' | 'risk' | 'hold';
}

const ACTION_LABEL: Record<DecisionAction, string> = {
  buy: '低吸',
  add: '加仓',
  hold: '持有',
  reduce: '减仓',
  sell: '高抛',
  watch: '关注',
  avoid: '规避',
  alert: '关注',
};

function fmtPrice(v?: number | null): string | null {
  return v != null && Number.isFinite(v) && v > 0 ? v.toFixed(2) : null;
}

/**
 * 根据预警触发的决策信号摘要生成应对建议。
 * 观察价优先取触发时的 observedValue（当前价），其次取阈值。
 */
export function buildAlertAdvice(trigger: AlertTriggerItem): AlertAdvice | null {
  const s = trigger.decisionSignalSummary;
  if (!s || !s.action) return null;

  const basePrice = trigger.observedValue ?? trigger.threshold ?? null;
  const target = s.targetPrice && Number.isFinite(s.targetPrice) && s.targetPrice > 0 ? s.targetPrice : null;
  const spacePct = target && basePrice && basePrice > 0 ? ((target - basePrice) / basePrice) * 100 : null;
  const entryRange =
    s.entryLow != null && s.entryHigh != null
      ? `${s.entryLow.toFixed(2)}~${s.entryHigh.toFixed(2)}`
      : fmtPrice(s.entryLow) ?? fmtPrice(s.entryHigh);
  const stopLoss = s.stopLoss != null ? s.stopLoss : null;
  const risk = s.riskSummary ?? null;
  const confidence = s.confidence != null ? Math.round(s.confidence) : null;

  const action = s.action as DecisionAction;
  const label = ACTION_LABEL[action] ?? '关注';
  const tone: AlertAdvice['tone'] =
    action === 'buy' || action === 'add' ? 'buy'
    : action === 'sell' || action === 'reduce' ? 'sell'
    : action === 'avoid' ? 'risk'
    : 'hold';

  const parts: string[] = [];
  if (entryRange) parts.push(`入场区间 ${entryRange} 元`);
  if (target) {
    parts.push(`目标价 ${target.toFixed(2)} 元${spacePct != null ? `（空间 ${spacePct >= 0 ? '+' : ''}${spacePct.toFixed(1)}%）` : ''}`);
  }
  if (stopLoss) parts.push(`止损 ${stopLoss.toFixed(2)} 元`);
  if (confidence != null) parts.push(`置信度 ${confidence}%`);
  if (risk) parts.push(`风险：${risk}`);

  const advice = parts.length > 0
    ? `${label}：${parts.join('；')}`
    : `决策信号方向为「${label}」，请结合K线确认后操作`;

  return {
    action: label,
    advice,
    spacePct,
    entryRange,
    stopLoss,
    risk,
    tone,
  };
}

/** 建议语气对应配色（Tailwind 类） */
export const ADVICE_TONE_CLASS: Record<AlertAdvice['tone'], string> = {
  buy: 'border-success/30 bg-success/10 text-success',
  sell: 'border-danger/30 bg-danger/10 text-danger',
  risk: 'border-amber-500/30 bg-amber-500/10 text-amber-500',
  hold: 'border-border/50 bg-foreground/5 text-secondary-text',
};
