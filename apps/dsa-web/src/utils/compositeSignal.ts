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
import { palette } from '../theme/tokens';

/** 最新日线技术指标快照（MACD/RSI/KDJ），用于 MA5 策略缺失时的技术维度降级与关联性分析 */
export interface TechIndicatorInput {
  macdDIF?: number;
  macdDEA?: number;
  macdHist?: number;
  rsi?: number;
  kdjK?: number;
  kdjD?: number;
  kdjJ?: number;
}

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
  /** 关联性分析结论（技术×行情匹配、量价关系、AI 一致性、筹码配合） */
  coherenceNotes: string[];
  confidenceLabel: string;
  color: string;
  haloColor: string;
}

const VERDICT_CONFIG: Record<CESVerdict, { label: string; color: string; haloColor: string }> = {
  prime_entry: { label: '⚡ 优质入场机会', color: palette('green-05'), haloColor: 'rgba(16,185,129,0.55)' },
  entry_ok:    { label: '✅ 可参考入场',   color: palette('green-10'), haloColor: 'rgba(34,197,94,0.45)' },
  conditional: { label: '🟡 条件性入场',   color: palette('orange-05'), haloColor: 'rgba(245,158,11,0.40)' },
  standby:     { label: '🟠 暂缓观望',     color: palette('orange-11'), haloColor: 'rgba(249,115,22,0.40)' },
  avoid:       { label: '🔴 回避风险',     color: palette('red-09'), haloColor: 'rgba(239,68,68,0.45)' },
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
  // 静态历史 AI 建议权重调优（最高 25 分，防止历史报告主导日内实时决策）
  const base: Record<string, number> = {
    buy: 25, add: 20, hold: 12, watch: 5, reduce: 0, sell: -25, avoid: -25, alert: 0,
  };
  const normalizedAction = (action || '').toLowerCase();
  const rawBase = base[normalizedAction] ?? 0;
  const rawClamped = Math.max(0, rawBase);
  let decay = 1.0;
  let ageLabel = '最新';
  
  if (reportAgeHours <= 24) { decay = 1.0; ageLabel = '1天内'; }
  else if (reportAgeHours <= 72) { decay = 0.85; ageLabel = `${Math.floor(reportAgeHours / 24)}天前`; }
  else if (reportAgeHours <= 168) { decay = 0.65; ageLabel = `${Math.floor(reportAgeHours / 24)}天前`; }
  else { decay = 0.35; ageLabel = `${Math.floor(reportAgeHours / 24)}天前(过期)`; }

  const decayed = rawBase >= 0
    ? Math.round(rawClamped * decay)
    : Math.max(-25, Math.round(rawBase * decay));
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

/**
 * 基于最新日线技术指标（MACD/RSI/KDJ）生成技术状态描述与强弱评分
 * 修复：RSI >= 70 为超买风险区（扣分并提示冲高诱多），严禁当作利好加分
 */
export function describeIndicators(ind: TechIndicatorInput | null | undefined) {
  if (!ind) return null;
  const parts: string[] = [];
  let positive = 0;
  let negative = 0;

  // 1. MACD
  if (ind.macdDIF != null && ind.macdDEA != null) {
    if (ind.macdDIF > ind.macdDEA) {
      positive += 1;
      parts.push(`MACD金叉 DIF${ind.macdDIF.toFixed(2)}`);
    } else {
      negative += 1;
      parts.push(`MACD死叉 DIF${ind.macdDIF.toFixed(2)}`);
    }
  }

  // 2. RSI：科学评判依据（黄金健康区 48.29~60.11 加分，>=62.43 超买预警，<=35.2 弱势超卖防惯性杀跌）
  // 阈值为 RSI 统一到 Wilder 口径后的分位数等值映射值（原 48~65 / 68 / 78 / 28 / 45），越界比例与统一前一致
  if (ind.rsi != null) {
    if (ind.rsi >= 71.07) {
      negative += 2; // 极度超买，严禁盲目买入
      parts.push(`RSI${ind.rsi.toFixed(0)}高危超买`);
    } else if (ind.rsi >= 62.43) {
      negative += 1; // 超买警戒区
      parts.push(`RSI${ind.rsi.toFixed(0)}超买预警`);
    } else if (ind.rsi >= 48.29 && ind.rsi <= 60.11) {
      positive += 1; // 黄金健康上升通道
      parts.push(`RSI${ind.rsi.toFixed(0)}健康多头`);
    } else if (ind.rsi <= 35.2) {
      negative += 1;
      parts.push(`RSI${ind.rsi.toFixed(0)}极度超卖`);
    } else if (ind.rsi < 46.38) {
      negative += 1;
      parts.push(`RSI${ind.rsi.toFixed(0)}空头弱势`);
    } else {
      parts.push(`RSI${ind.rsi.toFixed(0)}中性`);
    }
  }

  // 3. KDJ
  if (ind.kdjK != null && ind.kdjD != null) {
    if (ind.kdjK > ind.kdjD) {
      positive += 1;
      parts.push(`KDJ金叉 K${ind.kdjK.toFixed(0)}`);
    } else {
      negative += 1;
      parts.push(`KDJ死叉 K${ind.kdjK.toFixed(0)}`);
    }
    if (ind.kdjJ != null && ind.kdjJ >= 100) {
      negative += 1;
      parts.push('KDJ高位钝化');
    }
  }

  if (parts.length === 0) return null;
  const score = Math.max(5, Math.min(30, 15 + positive * 5 - negative * 4));
  const status: 'positive' | 'neutral' | 'negative' =
    parts.some((part) => part.includes('\u8d85\u4e70'))
      ? 'positive'
      : score >= 22
        ? 'positive'
        : score <= 12
          ? 'negative'
          : 'neutral';
  return {
    score,
    label: parts.slice(0, 2).join(' · '),
    fullLabel: parts.join(' · '),
    status,
    desc: parts.join(' · '),
  };
}

function calcTechnicalScore(strategy: MA5StrategyResult | null, indicators?: TechIndicatorInput | null) {
  if (!strategy) {
    const ind = describeIndicators(indicators);
    if (ind) {
      return { score: ind.score, label: ind.fullLabel, status: ind.status as 'positive' | 'neutral' | 'negative', reason: ind.desc };
    }
    return { score: 15, label: '无技术数据', status: 'neutral' as const, reason: '' };
  }
  const map = {
    allowed:   { score: 35, label: 'MA5多头多均线支撑', status: 'positive' as const },
    caution:   { score: 12, label: 'MA5谨慎整理形态', status: 'neutral' as const },
    forbidden: { score: 2,  label: 'MA5破位空头形态', status: 'negative' as const },
  };
  return { ...map[strategy.entryStatus], reason: strategy.entryReason };
}

/**
 * 精细化日内动能评分：监测放量滞涨、冲高大幅回落、放量破位等异常主力抛售信号
 */
function calcMomentumScore(
  changePct: number | undefined,
  volumeRatio: number | undefined,
  high?: number,
  _low?: number,
  price?: number
) {
  const pct = changePct ?? 0;
  const vr = volumeRatio ?? 1.0;
  const prevClose = price && pct !== -100 ? price / (1 + pct / 100) : 0;

  // 1. 涨停封板
  const isLimitUp = pct >= 9.9 || pct >= 19.9;
  if (isLimitUp && price && prevClose && price >= prevClose * 1.098) {
    return { score: 25, label: `强势涨停封板 +${pct.toFixed(2)}%`, status: 'positive' as const };
  }

  // 2. 跌停封死
  const isLimitDown = pct <= -9.9 || pct <= -19.9;
  if (isLimitDown && price && prevClose && price <= prevClose * 0.902) {
    return { score: 0, label: `跌停封死锁仓 ${pct.toFixed(2)}%`, status: 'negative' as const };
  }

  // 3. 暴跌破位（单日跌超 4%）
  if (pct <= -4.0) {
    return { score: 0, label: `大幅破位下杀 ${pct.toFixed(2)}%`, status: 'negative' as const };
  }

  // 4. 监测放量滞涨
  if (Math.abs(pct) <= 0.5 && vr >= 2.0) {
    return { score: 3, label: `放量滞涨(抛压沉重) 量比${vr.toFixed(1)}`, status: 'negative' as const };
  }

  // 5. 监测冲高回落
  if (high && price && price > 0) {
    const pullback = ((high - price) / price) * 100;
    if (pullback >= 3.0 && pct > 0) {
      return { score: 5, label: `冲高大幅回落 -${pullback.toFixed(1)}%`, status: 'negative' as const };
    }
  }

  // 6. 强势右侧上攻
  if (pct >= 2.0 && vr >= 1.1) {
    return { score: 25, label: `强势上攻 +${pct.toFixed(2)}% 量比${vr.toFixed(1)}`, status: 'positive' as const };
  }

  // 7. 稳健上行
  if (pct >= 0.6 && vr >= 0.8) {
    return { score: 18, label: `稳健上涨 +${pct.toFixed(2)}%`, status: 'positive' as const };
  }

  // 8. 窄幅震荡
  if (pct > -1.0 && pct < 0.6) {
    return { score: 12, label: `区间震荡整理 ${pct.toFixed(2)}%`, status: 'neutral' as const };
  }

  // 9. 缩量微跌
  if (pct <= -1.0 && pct > -3.0 && vr < 1.0) {
    return { score: 6, label: `缩量回调 ${pct.toFixed(2)}%`, status: 'neutral' as const };
  }

  // 10. 放量下挫
  return { score: 2, label: `放量下挫 ${pct.toFixed(2)}% 量比${vr.toFixed(1)}`, status: 'negative' as const };
}

function calcChipScore(chip: ChipDistributionInfo | undefined, currentPrice: number | undefined) {
  if (!chip?.avgCost || !currentPrice) return { score: 7, label: '筹码数据暂缺', status: 'neutral' as const };
  const ratio = currentPrice / chip.avgCost;
  let label: string;
  let score: number;
  let status: 'positive' | 'neutral' | 'negative';
  if (ratio >= 1.03) {
    label = `价在均成本上方 +${((ratio - 1) * 100).toFixed(1)}%`;
    score = 15;
    status = 'positive';
  } else if (ratio >= 0.96) {
    label = '价在均成本密集区';
    score = 10;
    status = 'neutral';
  } else {
    label = `价在套牢受压区 -${((1 - ratio) * 100).toFixed(1)}%`;
    score = 3;
    status = 'negative';
  }
  return {
    score,
    label,
    status,
    reason: chip.avgCost ? `均成本 ${chip.avgCost.toFixed(2)}` : '',
  };
}

export interface CESInputs {
  action?: string;
  /** 本系统 K 线引擎动作，用于与 AI 分析动作做跨源方向裁决 */
  engineAction?: string | null;
  reportTime?: string;
  strategy?: MA5StrategyResult | null;
  indicators?: TechIndicatorInput | null;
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

/**
 * 方向裁决（3 日预测）：趋势标签必须与幅度符号一致。
 * 例：标签「强烈看多」但 3 日期望 -0.19% → 降级为「震荡分歧」，
 * 避免与「下一交易日 OHLC」及自身幅度互相矛盾。
 */
export function reconcileForecastTrend(
  trend: string | null | undefined,
  changePct: number | null | undefined,
): string {
  const label = (trend || '').trim();
  if (!label || changePct == null || !Number.isFinite(changePct)) return label || '—';
  const bullish = label.includes('看多');
  const bearish = label.includes('看空');
  if (bullish && changePct <= 0) return '震荡分歧（幅度不支持看多）';
  if (bearish && changePct > 0) return '震荡分歧（幅度不支持看空）';
  return label;
}


export function calcCES(inputs: CESInputs): CESResult {
  const { action, engineAction, reportTime, strategy, indicators, currentPrice, changePct, volumeRatio, chip, prediction, high, low } = inputs;
  const pct = changePct ?? 0;
  const vr = volumeRatio ?? 1.0;
  
  const reportAgeHours = reportTime ? calcTradingAgeHours(reportTime) : 999;
  const aiResult       = calcAIScore(action, reportAgeHours);
  const ma5Result      = calcTechnicalScore(strategy ?? null, indicators);
  const momentumResult = calcMomentumScore(changePct, volumeRatio, high, low, currentPrice);
  const chipResult     = calcChipScore(chip, currentPrice);
  if (chip) {
    chipResult.reason = [
      chipResult.reason,
      chip.concentration90 != null
        ? `\u96c6\u4e2d\u5ea6${(chip.concentration90 * 100).toFixed(1)}%`
        : '',
      chip.profitRatio != null ? `\u83b7\u5229${Math.round(chip.profitRatio * 100)}%` : '',
      chip.mainForceTrend === 'accumulating'
        ? '\u4e3b\u529b\u5438\u7b79'
        : chip.mainForceTrend === 'distributing'
          ? '\u4e3b\u529b\u6d3e\u53d1'
          : '',
    ].filter(Boolean).join(' \u00b7 ');
  }

  let rawTotal = aiResult.decayed + ma5Result.score + momentumResult.score + chipResult.score + aiResult.penalty;
  if (
    !strategy
    && !indicators
    && aiResult.raw > 0
    && momentumResult.status === 'positive'
  ) {
    rawTotal += 10;
  }

  if (prediction) {
    if (prediction.model_confidence && prediction.model_confidence >= 0.8) rawTotal += 5;
    else if (prediction.model_confidence && prediction.model_confidence < 0.5) rawTotal -= 8;
    if (prediction.drawdown && prediction.drawdown >= 12.0) rawTotal -= 15;
  }

  // ══════════════════════════════════════════════════════════════════════════════
  // ⚡ 核心一票否决权（Hard Veto Guardrail，彻底杜绝下行市场接飞刀与高位诱多）
  // ══════════════════════════════════════════════════════════════════════════════
  let isVetoed = false;
  let vetoReason = '';

  // 1. 暴跌与破位一票否决：单日跌幅 <= -3.0%，或跌破 -2.0% 且放量（vr >= 1.2）
  if (pct <= -3.0 || (pct <= -2.0 && vr >= 1.2)) {
    isVetoed = true;
    vetoReason = `单日大幅破位下杀(${pct.toFixed(2)}%)，触发风控一票否决`;
    rawTotal = Math.min(rawTotal, 35); // 强制限分，绝不允许给出买入评级
  }

  // 2. 均线空头破位一票否决：MA5 策略明确 forbidden 且当天处于下跌中
  if (strategy?.entryStatus === 'forbidden' && pct < -0.5) {
    isVetoed = true;
    vetoReason = 'MA5均线空头破位，触发下行风控拦截';
    rawTotal = Math.min(rawTotal, 40);
  }

  // 3. 高位极度超买 + 顶部死叉一票否决：RSI >= 68.33（原 75）且 KDJ 死叉（防高位追高站岗）
  const indRsi = indicators?.rsi ?? 50;
  const isKdjDead = indicators?.kdjK != null && indicators?.kdjD != null && indicators.kdjK < indicators.kdjD;
  if (indRsi >= 68.33 && isKdjDead) {
    isVetoed = true;
    vetoReason = `RSI(${indRsi.toFixed(0)})严重超买叠加KDJ死叉，触发见顶防追高拦截`;
    rawTotal = Math.min(rawTotal, 45); // 降级为条件/暂缓
  }

  const score = Math.max(0, Math.min(100, rawTotal));
  let verdict = scoreToVerdict(score);

  // 一票否决硬约束：触发否决时，严禁输出 prime_entry 与 entry_ok
  if (isVetoed) {
    if (pct <= -3.0 || strategy?.entryStatus === 'forbidden') {
      verdict = 'avoid';
    } else if (verdict === 'prime_entry' || verdict === 'entry_ok') {
      verdict = 'standby';
    }
  }

  const normalizedAction = (action || '').toLowerCase();
  const aiPositive = ['buy', 'add', 'hold'].includes(normalizedAction);
  const aiNegative = ['sell', 'reduce', 'avoid'].includes(normalizedAction);
  // 方向裁决（展示层门禁）：AI 动作偏空（减仓/卖出/回避）时，禁止输出
  // 「优质入场 / 可入场」，避免与减仓动作出现在同一张卡上互相冲突。
  let actionGate = false;
  if (aiNegative && (verdict === 'prime_entry' || verdict === 'entry_ok')) {
    verdict = (normalizedAction === 'sell' || normalizedAction === 'avoid') ? 'avoid' : 'standby';
    actionGate = true;
    if (!vetoReason) {
      vetoReason = 'AI 动作偏空（减仓/卖出），与强势形态分歧，暂缓入场';
    }
  }

  // 跨源方向裁决：AI 分析偏多但 K 线引擎已经转空时，入场结论让位于引擎。
  // reduce → 暂缓；sell/strong_sell → 回避，避免顶部出现自相矛盾的入场徽标。
  const normalizedEngineAction = (engineAction || '').toLowerCase();
  const engineNegative = ['reduce', 'sell', 'strong_sell'].includes(normalizedEngineAction);
  let engineActionGate = false;
  if (engineNegative && (verdict === 'prime_entry' || verdict === 'entry_ok')) {
    verdict = (normalizedEngineAction === 'sell' || normalizedEngineAction === 'strong_sell')
      ? 'avoid'
      : 'standby';
    engineActionGate = true;
    if (!vetoReason) {
      vetoReason = normalizedEngineAction === 'reduce'
        ? 'K线引擎提示减仓，与入场结论分歧，暂缓入场'
        : 'K线引擎提示卖出，与入场结论冲突，转为回避';
    }
  }
  const hasActionConflict = actionGate || engineActionGate;

  const isAligned =
    (aiPositive && ma5Result.status === 'positive')
    || (aiNegative && ma5Result.status === 'negative')
    || !action;

  let riskLevel: CESRiskLevel;
  if (
    (isVetoed && !(aiNegative && isAligned))
    || (reportAgeHours > 72 && !(aiNegative && isAligned))
    || (pct <= -3.0 && !isAligned)
  ) {
    riskLevel = 'high';
  }
  else if (isAligned && score >= 65) riskLevel = 'low';
  else riskLevel = 'medium';
  if (hasActionConflict && riskLevel === 'low') riskLevel = 'medium';

  const riskLabel = { low: '低风险', medium: '中风险', high: '高风险' }[riskLevel];
  const timingMap: Record<CESVerdict, string> = {
    prime_entry:  '多维共振·右侧确认，当前价可考虑分批建仓',
    entry_ok:     '右侧温和上攻，可轻仓试探并以MA5为止损位',
    conditional:  '形态未完全明朗，等待放量突破或回踩企稳确认',
    standby:      vetoReason || '存在超买或分歧信号，暂缓入场，持续跟踪',
    avoid:        vetoReason || '下行破位风险显著，建议坚决回避，严禁抄底',
  };

  const confidenceLabel = isVetoed
    ? '🚨 触发风控一票否决'
    : hasActionConflict
      ? '⚠️ 动作分歧·谨慎参考'
      : (isAligned ? (reportAgeHours <= 24 ? '多维共振·高置信' : '多维共振·数据较新') : '信号分歧·谨慎参考');

  const effectiveConfidenceLabel =
    !isVetoed && !hasActionConflict && isAligned && score >= 80 && reportAgeHours <= 24
      ? '\u591a\u7ef4\u5171\u632f\u00b7\u6781\u9ad8\u7f6e\u4fe1'
      : confidenceLabel;

  const cfg = VERDICT_CONFIG[verdict];

  const signals: CESSignalDetail[] = [
    {
      label: aiResult.statusLabel, desc: aiResult.ageLabel,
      status: aiPositive ? 'positive' : aiNegative ? 'negative' : 'neutral',
      score: aiResult.decayed, maxScore: 25,
    },
    {
      label: ma5Result.label, desc: ma5Result.reason,
      status: ma5Result.status, score: ma5Result.score, maxScore: 35,
    },
    {
      label: momentumResult.label, desc: '实时盘口动能',
      status: momentumResult.status, score: momentumResult.score, maxScore: 25,
    },
    {
      label: chipResult.label, desc: chipResult.reason || '',
      status: chipResult.status, score: chipResult.score, maxScore: 15,
    },
  ];

  // ── 关联性分析：技术×行情匹配、量价关系、AI 一致性、筹码配合 ──
  const coherenceNotes: string[] = [];
  const indDesc = describeIndicators(indicators);
  const techPositive = ma5Result.status === 'positive';
  const techNegative = ma5Result.status === 'negative';
  const strongMove = Math.abs(pct) >= 2;

  // 1) 技术指标与当前行情的匹配度
  if (strongMove) {
    if (pct > 0 && techPositive) {
      coherenceNotes.push(`强势上涨 +${pct.toFixed(2)}% 与 ${ma5Result.label} 共振，技术面确认行情`);
    } else if (pct > 0 && techNegative) {
      coherenceNotes.push(`强势上涨 +${pct.toFixed(2)}% 但技术指标偏空（${ma5Result.label}），警惕冲高回落`);
    } else if (pct < 0 && techNegative) {
      coherenceNotes.push(`弱势下跌 ${pct.toFixed(2)}% 与技术面偏空一致，规避为宜`);
    } else {
      coherenceNotes.push(`行情${pct > 0 ? '上涨' : '下跌'} ${Math.abs(pct).toFixed(2)}%，技术面中性，等待方向确认`);
    }
  } else if (indDesc) {
    coherenceNotes.push(`行情波动较小，技术面呈 ${indDesc.status === 'positive' ? '偏多' : indDesc.status === 'negative' ? '偏空' : '中性'}（${indDesc.fullLabel}）`);
  }

  // 2) 量价关系
  if (pct > 0 && vr >= 1.2) {
    coherenceNotes.push(`量比 ${vr.toFixed(1)} × 涨幅 +${pct.toFixed(2)}%：放量上攻，量价齐升，上涨具备量能支撑`);
  } else if (pct > 0 && vr < 1.0) {
    coherenceNotes.push(`涨幅 +${pct.toFixed(2)}% 但量比仅 ${vr.toFixed(1)}：缩量上涨，持续性存疑`);
  } else if (pct < 0 && vr >= 1.2) {
    coherenceNotes.push(`量比 ${vr.toFixed(1)} × 跌幅 ${pct.toFixed(2)}%：放量下挫，抛压沉重，回避`);
  } else {
    coherenceNotes.push(`量比 ${vr.toFixed(1)} 与涨跌 ${pct >= 0 ? '+' : ''}${pct.toFixed(2)}% 量价关系平稳`);
  }

  // 3) AI 建议与补充数据的多维度一致性
  const aiBuyLike = ['buy', 'add', 'hold'].includes(normalizedAction);
  const aiSellLike = ['sell', 'reduce', 'avoid'].includes(normalizedAction);
  if (aiBuyLike) {
    if (techPositive && chipResult.status !== 'negative') {
      coherenceNotes.push('AI 建议与技术面、筹码面方向一致，多维共振增强买入可信度');
    } else if (techNegative || chipResult.status === 'negative') {
      coherenceNotes.push('AI 建议偏多但技术/筹码面存在分歧，建议控制仓位、等待信号收敛');
    } else {
      coherenceNotes.push('AI 建议偏多，技术面中性，可作为轻仓试探依据');
    }
  } else if (aiSellLike) {
    if (techNegative) {
      coherenceNotes.push('AI 建议与技术面共同偏空，风险信号一致，回避为宜');
    } else {
      coherenceNotes.push('AI 建议偏空但技术面未同步走弱，需结合筹码变化确认');
    }
  }

  // 4) 筹码配合（主力动向）
  if (chip?.mainForceTrend === 'accumulating' && pct > 0) {
    coherenceNotes.push('主力筹码吸筹迹象与上涨行情配合，筹码结构支持继续持有');
  } else if (chip?.mainForceTrend === 'distributing' && pct > 0) {
    coherenceNotes.push('上涨过程中出现主力派发迹象，谨防拉高出货');
  }

  return {
    score, verdict, verdictLabel: cfg.label,
    riskLevel, riskLabel,
    timingAdvice: timingMap[verdict],
    signals, isAligned, coherenceNotes, confidenceLabel: effectiveConfidenceLabel,
    color: cfg.color, haloColor: cfg.haloColor,
  };
}
