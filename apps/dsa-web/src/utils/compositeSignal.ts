/**
 * CES：综合入场评分（Composite Entry Score）
 *
 * 融合 4 个维度：
 *  1. AI 综合决策（40分）+ 报告时效衰减（剔除周末交易空白期）
 *  2. MA5 技术形态（30分）
 *  3. 实时价格动能（20分）（智能量价共振判定）
 *  4. 筹码分布位置（10分）
 */

import type { MA5StrategyResult } from './ma5Strategy';
import type { ChipDistributionInfo } from '../api/kline';

export type CESRiskLevel = 'low' | 'medium' | 'high';
export type CESVerdict = 'prime_entry' | 'entry_ok' | 'conditional' | 'standby' | 'avoid';

export interface CESSignalDetail {
  label: string;
  status: 'positive' | 'neutral' | 'negative';
  desc: string;
  score: number;
  maxScore: number;
}

export interface CESResult {
  score: number;
  verdict: CESVerdict;
  verdictLabel: string;
  riskLevel: CESRiskLevel;
  riskLabel: string;
  timingAdvice: string;
  signals: CESSignalDetail[];
  isAligned: boolean;
  confidenceLabel: string;
  color: string;
  haloColor: string;
}

const VERDICT_CONFIG: Record<CESVerdict, { label: string; color: string; haloColor: string }> = {
  prime_entry: { label: '⚡ 优质入场机会', color: '#10b981', haloColor: 'rgba(16,185,129,0.55)' },
  entry_ok:    { label: '✅ 可参考入场',   color: '#22c55e', haloColor: 'rgba(34,197,94,0.45)' },
  conditional: { label: '🟡 条件性入场',   color: '#f59e0b', haloColor: 'rgba(245,158,11,0.40)' },
  standby:     { label: '🟠 暂缓观望',     color: '#f97316', haloColor: 'rgba(249,115,22,0.40)' },
  avoid:       { label: '🔴 回避风险',     color: '#ef4444', haloColor: 'rgba(239,68,68,0.45)' },
};

function scoreToVerdict(score: number): CESVerdict {
  if (score >= 80) return 'prime_entry';
  if (score >= 60) return 'entry_ok';
  if (score >= 45) return 'conditional';
  if (score >= 30) return 'standby';
  return 'avoid';
}

/**
 * 修正交易天数：对于跨越周末的报告，扣减交易空白期 (周六、周日)，避免评分过早失效
 */
export function calcTradingAgeHours(reportTime: string): number {
  const reportDate = new Date(reportTime);
  const nowDate = new Date();
  const diffMs = nowDate.getTime() - reportDate.getTime();
  if (diffMs <= 0) return 0;

  let diffHours = diffMs / 3600000;

  // 统计在报告期内的非交易周末天数并予以扣除 (每日扣 24 小时)
  const tempDate = new Date(reportDate.getTime());
  let weekendDays = 0;
  while (tempDate < nowDate) {
    const day = tempDate.getDay();
    if (day === 0 || day === 6) {
      weekendDays++;
    }
    tempDate.setDate(tempDate.getDate() + 1);
  }

  if (weekendDays > 0) {
    diffHours = Math.max(0, diffHours - weekendDays * 24);
  }
  return diffHours;
}

function calcAIScore(action: string | undefined, reportAgeHours: number) {
  const base: Record<string, number> = {
    buy: 40, add: 35, hold: 20, watch: 5, reduce: 0, sell: -20, avoid: -20, alert: 5,
  };
  const normalizedAction = (action || '').toLowerCase();
  const rawBase = base[normalizedAction] ?? 0;
  const rawClamped = Math.max(0, rawBase);
  let decay = 1.0;
  let ageLabel = '最新';
  
  if (reportAgeHours <= 24) { decay = 1.0; ageLabel = '1天内'; }
  else if (reportAgeHours <= 72) { decay = 0.88; ageLabel = `${Math.floor(reportAgeHours / 24)}天前`; }
  else if (reportAgeHours <= 168) { decay = 0.75; ageLabel = `${Math.floor(reportAgeHours / 24)}天前`; }
  else { decay = 0.50; ageLabel = `${Math.floor(reportAgeHours / 24)}天前(过期)`; }

  const decayed = rawBase >= 0
    ? Math.round(rawClamped * decay)
    : Math.max(-20, Math.round(rawBase * decay));
  const statusLabels: Record<string, string> = {
    buy: 'AI建议买入', add: 'AI建议加仓', hold: 'AI建议持有',
    watch: 'AI建议观望', reduce: 'AI建议减仓', sell: 'AI建议卖出', avoid: 'AI建议回避',
    alert: 'AI建议预警',
  };
  return {
    raw: rawBase,
    decayed: Math.max(0, decayed),
    penalty: rawBase < 0 ? rawBase : 0,
    ageLabel,
    statusLabel: normalizedAction && statusLabels[normalizedAction] ? statusLabels[normalizedAction] : '暂无AI判断',
  };
}

function calcMA5Score(strategy: MA5StrategyResult | null) {
  if (!strategy) return { score: 15, label: '无技术数据', status: 'neutral' as const, reason: '' };
  const map = {
    allowed:   { score: 30, label: 'MA5多头形态', status: 'positive' as const },
    caution:   { score: 10, label: 'MA5谨慎形态', status: 'neutral' as const },
    forbidden: { score: 5,  label: 'MA5空头形态', status: 'negative' as const },
  };
  return { ...map[strategy.entryStatus], reason: strategy.entryReason };
}

/**
 * 精细化日内动能评分：监测放量滞涨与冲高大幅回落等异常主力抛售信号
 */
function calcMomentumScore(
  changePct: number | undefined,
  volumeRatio: number | undefined,
  high?: number,
  low?: number,

  price?: number
) {
  const pct = changePct ?? 0;
  const vr = volumeRatio ?? 1.0;

  // 计算昨收价以供振幅与涨跌停精确计算
  const prevClose = price && pct !== -100 ? price / (1 + pct / 100) : 0;

  // 1. 智能识别涨停板封板：
  // 针对不同板块识别涨停（主板约 10%，科创板/创业板约 20%）
  // 即使缩量封板也是多头极强信号，直接给予满分 20 分
  const isLimitUp = pct >= 9.9 || pct >= 19.9;
  if (isLimitUp && price && prevClose && price >= prevClose * 1.098) {
    return { score: 20, label: `强势涨停封板 +${pct.toFixed(2)}%`, status: 'positive' as const };
  }

  // 2. 智能识别跌停板封板：
  // 跌停封死直接 0 分
  const isLimitDown = pct <= -9.9 || pct <= -19.9;
  if (isLimitDown && price && prevClose && price <= prevClose * 0.902) {
    return { score: 0, label: `跌停封死锁仓 ${pct.toFixed(2)}%`, status: 'negative' as const };
  }

  // 3. 监测放量滞涨：股价微幅震荡 (涨跌幅在 0.5% 内)，但量比却大于 2.0，说明分歧巨大或主力放量出逃
  if (Math.abs(pct) <= 0.5 && vr >= 2.0) {
    return { score: 2, label: `放量滞涨(抛压重) 量比${vr.toFixed(1)}`, status: 'negative' as const };
  }

  // 4. 监测冲高回落：日内大涨但相比于最高点大幅撤退 3.5% 以上，说明上方压制明显
  if (high && price && price > 0) {
    const pullback = ((high - price) / price) * 100;
    if (pullback >= 3.5 && pct > 0) {
      return { score: 5, label: `冲高回落 -${pullback.toFixed(1)}%`, status: 'negative' as const };
    }
  }

  // 5. 监测天地板或超高波动（以昨收计算的日内振幅大于 15%），属于高风险主力对倒/洗盘
  if (high && low && prevClose > 0) {
    const amp = ((high - low) / prevClose) * 100;
    if (amp >= 15.0) {
      return { score: 3, label: `异常宽幅震荡 振幅${amp.toFixed(1)}%`, status: 'negative' as const };
    }
  }

  // 6. 强势上攻形态
  if (pct >= 2.5 && vr >= 1.2) {
    return { score: 20, label: `强势上涨 +${pct.toFixed(2)}% 量比${vr.toFixed(1)}`, status: 'positive' as const };
  }

  // 7. 锁筹上涨
  if (pct >= 0.8 && vr >= 0.8) {
    return { score: 15, label: `锁筹稳健上涨 +${pct.toFixed(2)}%`, status: 'positive' as const };
  }

  // 8. 震荡整理
  if (pct > -1.0 && pct < 0.8) {
    return { score: 10, label: `区间震荡整理 ${pct.toFixed(2)}%`, status: 'neutral' as const };
  }

  // 9. 缩量阴跌
  if (pct <= -1.0 && vr < 1.0) {
    return { score: 5, label: `缩量阴跌 ${pct.toFixed(2)}%`, status: 'neutral' as const };
  }

  // 10. 放量暴跌
  return { score: 0, label: `放量下挫 ${pct.toFixed(2)}% 量比${vr.toFixed(1)}`, status: 'negative' as const };
}

function calcChipScore(chip: ChipDistributionInfo | undefined, currentPrice: number | undefined) {
  if (!chip?.avgCost || !currentPrice) return { score: 5, label: '筹码数据暂缺', status: 'neutral' as const };
  const ratio = currentPrice / chip.avgCost;
  if (ratio >= 1.05) return { score: 10, label: `价在均成本上方 +${((ratio - 1) * 100).toFixed(1)}%`, status: 'positive' as const };
  if (ratio >= 0.95) return { score: 7,  label: '价在均成本附近', status: 'neutral' as const };
  return { score: 3, label: `价在套牢区 -${((1 - ratio) * 100).toFixed(1)}%`, status: 'negative' as const };
}

export interface CESInputs {
  action?: string;
  reportTime?: string;
  strategy?: MA5StrategyResult | null;
  currentPrice?: number;
  changePct?: number;
  volumeRatio?: number;
  chip?: ChipDistributionInfo;
  prediction?: {
    model_confidence?: number;
    drawdown?: number;
  };
  high?: number;
  low?: number;
  open?: number;
}

export function calcCES(inputs: CESInputs): CESResult {
  const { action, reportTime, strategy, currentPrice, changePct, volumeRatio, chip, prediction, high, low } = inputs;
  
  // 采用经过交易周末休市修正的有效天数/小时数
  const reportAgeHours = reportTime
    ? calcTradingAgeHours(reportTime)
    : 999;

  const aiResult       = calcAIScore(action, reportAgeHours);
  const ma5Result      = calcMA5Score(strategy ?? null);
  const momentumResult = calcMomentumScore(changePct, volumeRatio, high, low, currentPrice);
  const chipResult     = calcChipScore(chip, currentPrice);

  let rawTotal = aiResult.decayed + ma5Result.score + momentumResult.score + chipResult.score + aiResult.penalty;

  // 融合预测模型的置信度和回撤风险
  if (prediction) {
    if (prediction.model_confidence && prediction.model_confidence >= 0.8) {
      rawTotal += 10;
    } else if (prediction.model_confidence && prediction.model_confidence < 0.5) {
      rawTotal -= 5;
    }
    
    if (prediction.drawdown && prediction.drawdown >= 15.0) {
      rawTotal -= 15;
    }
  }

  const score = Math.max(0, Math.min(100, rawTotal));

  const normalizedAction = (action || '').toLowerCase();
  const aiPositive = ['buy', 'add', 'hold'].includes(normalizedAction);
  const aiNegative = ['sell', 'reduce', 'avoid'].includes(normalizedAction);
  const ma5Positive = ma5Result.status === 'positive';
  const ma5Negative = ma5Result.status === 'negative';
  const isAligned = (aiPositive && ma5Positive) || (aiNegative && ma5Negative) || !action;

  let riskLevel: CESRiskLevel;
  // 时效优先：报告超过 3 个交易日（72h）未更新，无论信号是否共振一律高风险
  if (reportAgeHours > 72) riskLevel = 'high';
  else if (isAligned && score >= 60) riskLevel = 'low';
  else if (!isAligned) riskLevel = 'high';
  else riskLevel = 'medium';

  const riskLabel = { low: '低风险', medium: '中风险', high: '高风险' }[riskLevel];
  const verdict = scoreToVerdict(score);
  const timingMap: Record<CESVerdict, string> = {
    prime_entry:  '当前价可考虑分批建仓，设好止损位',
    entry_ok:     '可轻仓试探，回踩MA5支撑再加仓',
    conditional:  '等待回踩MA5支撑或放量大阳线确认',
    standby:      '暂缓入场，持续跟踪信号变化',
    avoid:        '建议回避，等待趋势明朗后重新评估',
  };
  let confidenceLabel = isAligned
    ? (reportAgeHours <= 24 ? '多维共振·高置信' : '多维共振·数据较新')
    : (reportAgeHours > 72  ? '信号分歧·AI数据过旧' : '信号分歧·谨慎参考');

  if (prediction?.model_confidence && prediction.model_confidence >= 0.85 && isAligned) {
      confidenceLabel = '趋势共振·极高置信';
  }

  const cfg = VERDICT_CONFIG[verdict];

  const signals: CESSignalDetail[] = [
    {
      label: aiResult.statusLabel, desc: aiResult.ageLabel,
      status: aiPositive ? 'positive' : aiNegative ? 'negative' : 'neutral',
      score: aiResult.decayed, maxScore: 40,
    },
    {
      label: ma5Result.label, desc: ma5Result.reason,
      status: ma5Result.status, score: ma5Result.score, maxScore: 30,
    },
    {
      label: momentumResult.label, desc: '实时行情动能',
      status: momentumResult.status, score: momentumResult.score, maxScore: 20,
    },
    {
      label: chipResult.label,
      desc: chip?.avgCost ? `均成本 ${chip.avgCost.toFixed(2)}` : '暂无筹码数据',
      status: chipResult.status, score: chipResult.score, maxScore: 10,
    },
  ];

  return {
    score, verdict, verdictLabel: cfg.label,
    riskLevel, riskLabel,
    timingAdvice: timingMap[verdict],
    signals, isAligned, confidenceLabel,
    color: cfg.color, haloColor: cfg.haloColor,
  };
}
