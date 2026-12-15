/**
 * 临时持仓「入手价值决策引擎」（纯函数，前端实时计算）
 *
 * 定位：把卡片上零散的 HLC / 上涨概率 / 盈亏比 / 强度 / 吸筹等信号，
 * 融合成一个可直接回答「现在这个价位值不值得入手」的明确结论。
 *
 * 与后端 candidate_pool.py 的五维评分区别：
 *   · 后端是「静态标的筛选分」（选谁进池），日级更新；
 *   · 本引擎是「实时时点决策分」（现在买划不划算），随实时价变化。
 *   两者共用数据字段但用途不同，不可互相替代。
 *
 * 合规：所有输出仅为数据支撑结论，不构成买入指令；确认仅作标记不下单。
 */

import { MONITOR_HL_NEAR_PCT } from './multiStockMonitorAlerts';

const clamp = (v: number, min: number, max: number): number => Math.min(max, Math.max(min, v));
const num = (v: unknown): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? v : null;
const round = (v: number): number => Math.round(v * 10) / 10;

/** 现价在预测区间 [L, H] 中的位置与所处区间 */
export interface PricePosition {
  /** 0~100，0=L，100=H（越界时截断） */
  pct: number;
  zone: 'below-low' | 'near-low' | 'buy-zone' | 'above-close' | 'near-high' | 'unknown';
  zoneLabel: string;
}

/** 接近低点的相对容差，直接复用监控告警的同源常量，避免两处漂移 */
const NEAR_LOW_PCT = MONITOR_HL_NEAR_PCT;

/** 到达预测低点 L 的买入信号：命中(实时价 ≤ L) / 接近(≤ L×1.003) */
export interface LowEntrySignal {
  hit: boolean;
  target: number;
}
export function evaluateLowEntrySignal(
  price: number | null | undefined,
  predLow: number | null | undefined,
): LowEntrySignal | null {
  const current = num(price);
  const low = num(predLow);
  if (current == null || current <= 0 || low == null || low <= 0) return null;
  if (current <= low) return { hit: true, target: low };
  if (current <= low * (1 + NEAR_LOW_PCT)) return { hit: false, target: low };
  return null;
}

export function evaluatePricePosition(
  price: number | null | undefined,
  low: number | null | undefined,
  close: number | null | undefined,
  high: number | null | undefined,
): PricePosition | null {
  const p = num(price);
  const l = num(low);
  const c = num(close);
  const h = num(high);
  if (p == null || p <= 0 || l == null || l <= 0 || h == null || h <= l) return null;

  const pct = clamp(((p - l) / (h - l)) * 100, 0, 100);
  if (p <= l) return { pct: 0, zone: 'below-low', zoneLabel: '低于预测低点' };
  if (p <= l * (1 + NEAR_LOW_PCT)) return { pct: round(pct), zone: 'near-low', zoneLabel: '贴近预测低点' };
  if (p >= h) return { pct: 100, zone: 'near-high', zoneLabel: '达到预测高点' };
  if (c != null && p > c) return { pct: round(pct), zone: 'above-close', zoneLabel: '高于预测收盘' };
  return { pct: round(pct), zone: 'buy-zone', zoneLabel: '低收区间内' };
}

export type EntryGrade = 'priority' | 'candidate' | 'watch' | 'avoid';

export interface EntryDecision {
  /** 0~100 实时时点分 */
  score: number;
  grade: EntryGrade;
  label: string;
  /** 一句话结论 */
  headline: string;
  /** 支撑理由（贡献最高的至多 2 条） */
  reasons: string[];
  /** 风险提示（按需） */
  risks: string[];
}

export interface EntryDecisionInput {
  price?: number | null;
  predLow?: number | null;
  predClose?: number | null;
  predHigh?: number | null;
  probUp?: number | null;
  expectedPct?: number | null;
  lowToCloseAdjPct?: number | null;
  lowToClosePct?: number | null;
  fillProb?: number | null;
  compositeScore?: number | null;
  rewardRiskRatio?: number | null;
  recentAccuratePct?: number | null;
  recentVerified?: number | null;
  accumulationGrade?: string | null;
  lowEntryHit?: boolean;
}

const WEIGHTS = {
  timing: 0.35,      // 时点质量：现价相对 L→收 的位置（越低越好）
  winRate: 0.20,     // 方向胜率：probUp
  rewardRisk: 0.20,  // 收益风险：T+2 盈亏比 / 可捕获空间
  quality: 0.15,     // 质量可信：强度 × 历史命中率
  liquidity: 0.10,   // 可成交：低点挂单成交概率
} as const;

const GRADE_META: Record<EntryGrade, { label: string; headline: string }> = {
  priority: { label: '优先关注', headline: '低吸窗口，值得重点盯' },
  candidate: { label: '可入手', headline: '价位合理，可小仓试探' },
  watch: { label: '观察', headline: '信号中性，等更好价位' },
  avoid: { label: '谨慎', headline: '信号不足或价位偏高，暂缓' },
};

/**
 * 融合多维信号得出实时入手决策。
 * 任一维度缺失按中性/0 处理并在 reasons/risks 中体现，绝不伪造数据。
 */
export function computeEntryDecision(input: EntryDecisionInput): EntryDecision {
  const price = num(input.price);
  const low = num(input.predLow);
  const close = num(input.predClose);

  // S1 时点质量（35%）：现价在 L→收 区间的相对位置，越低越好。
  // 触及 L 记满分；到达预测收盘记 40；高于收盘继续递减但保底 15。
  let timing = 40; // 无实时价时用中性基准（不偏袒任何方向）
  if (price != null && low != null && close != null && close > low) {
    const pos = (price - low) / (close - low);
    timing = price <= low ? 100 : clamp(100 - pos * 60, 15, 100);
  } else if (input.lowEntryHit) {
    timing = 100;
  }

  // S2 方向胜率（20%）：probUp 0~100，缺失按 50 中性
  const winRate = clamp(num(input.probUp) ?? 50, 0, 100);

  // S3 收益风险（20%）：优先 T+2 盈亏比（≥2 满分），
  //   缺失时退回可捕获空间（≥5% 满分，≥1% 及格）
  const rr = num(input.rewardRiskRatio);
  const capture = num(input.lowToCloseAdjPct) ?? num(input.lowToClosePct);
  const rewardRisk = rr != null
    ? clamp((rr / 2) * 100, 0, 100)
    : capture != null
      ? clamp((capture / 5) * 100, 0, 100)
      : 40;

  // S4 质量可信（15%）：综合强度 60% + 历史命中率×核对期数折扣 40%
  const strength = clamp(num(input.compositeScore) ?? 0, 0, 100);
  const acc = num(input.recentAccuratePct);
  const verified = num(input.recentVerified) ?? 0;
  const accConfidence = acc != null ? acc * clamp(verified / 3, 0, 1) : 0;
  const quality = strength * 0.6 + accConfidence * 0.4;

  // S5 可成交（10%）：fill_prob 0~1 × 100，缺失给中性 50
  const fill = num(input.fillProb);
  const liquidity = fill != null ? clamp(fill * 100, 0, 100) : 50;

  const dims = { timing, winRate, rewardRisk, quality, liquidity };
  const score = round(
    dims.timing * WEIGHTS.timing +
    dims.winRate * WEIGHTS.winRate +
    dims.rewardRisk * WEIGHTS.rewardRisk +
    dims.quality * WEIGHTS.quality +
    dims.liquidity * WEIGHTS.liquidity,
  );

  const grade: EntryGrade = score >= 75 ? 'priority'
    : score >= 60 ? 'candidate'
      : score >= 42 ? 'watch' : 'avoid';

  // 理由：取贡献最高的两个维度（每个维度固定标签，按实际贡献排序）
  const contribution = [
    { text: rr != null ? 'T+2 盈亏比占优' : '低→收空间可观', value: rewardRisk * WEIGHTS.rewardRisk },
    { text: '现价贴近低点，时点占优', value: timing * WEIGHTS.timing },
    { text: '综合强度领先', value: quality * WEIGHTS.quality },
    { text: '上涨概率占优', value: winRate * WEIGHTS.winRate },
    { text: '低点挂单易成交', value: liquidity * WEIGHTS.liquidity },
  ].sort((a, b) => b.value - a.value);
  const reasons = contribution.slice(0, 2).filter((r) => r.value >= 18).map((r) => r.text);

  // 风险提示
  const risks: string[] = [];
  if (price != null && close != null && price > close) risks.push('现价已高于预测收盘');
  if (num(input.probUp) != null && winRate < 45) risks.push('上涨概率偏低');
  if (rr != null && rr < 1) risks.push('盈亏比不足 1');
  if (fill != null && fill < 0.2) risks.push('低点挂单成交概率低');
  if (input.accumulationGrade === 'weak') risks.push('吸筹信号偏弱');

  // 触及 L 时，无论分数如何都给明确的窗口提示（时点分已满分）
  const headline = input.lowEntryHit
    ? '现价已在预测低点，低吸窗口'
    : GRADE_META[grade].headline;

  return { score, grade, label: GRADE_META[grade].label, headline, reasons, risks };
}
