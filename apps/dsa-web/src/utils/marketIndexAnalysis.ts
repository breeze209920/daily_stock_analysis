/**
 * 大盘指数研判聚合引擎（确定性规则，不依赖 LLM）
 *
 * 将大盘复盘中的三大指数技术面（MA/MACD/RSI/量能/技术评分）聚合成单一可执行结论：
 *   - 综合技术温度分（0-100）
 *   - 方向判定（≥2 只偏多 → 看多；≥2 只偏空 → 看空；否则中性）
 *   - 量能趋势、板块轮动领涨/领跌、操作剧本
 */

import type { MarketReviewIndexItem, MarketReviewSectorRotation } from '../api/preMarket';

export type MarketDirection = 'up' | 'down' | 'flat';

export interface IndexReviewSummary {
  /** 三大指数技术评分均值（0-100） */
  avgScore: number;
  /** 偏多/偏空/中性指数数量 */
  bullishCount: number;
  bearishCount: number;
  neutralCount: number;
  /** 大盘方向判定 */
  direction: MarketDirection;
  /** 用户可见方向标签（偏多/偏空/中性） */
  label: string;
  /** 配色类名 */
  colorClass: string;
  /** 一句话结论（确定性规则推导） */
  conclusion: string;
  /** 量能趋势汇总 */
  volumeTrend: string;
  /** 板块轮动领涨/领跌板块 */
  topRotation: string[];
  bottomRotation: string[];
  /** 操作剧本（配置倾向） */
  playbook: string;
}

const BULLISH_SCORE = 60;
const BEARISH_SCORE = 40;

/** 依据技术评分判定单只指数倾向 */
export function indexBias(score: number | undefined | null): 'bullish' | 'bearish' | 'neutral' {
  if (score === undefined || score === null || Number.isNaN(score)) return 'neutral';
  if (score >= BULLISH_SCORE) return 'bullish';
  if (score <= BEARISH_SCORE) return 'bearish';
  return 'neutral';
}

/** 聚合三大指数技术面为大盘研判结论 */
export function summarizeIndexReview(
  indices: MarketReviewIndexItem[],
  sectorRotation: Record<string, MarketReviewSectorRotation> = {},
): IndexReviewSummary {
  const scores = indices
    .map((idx) => idx.signal_score)
    .filter((s): s is number => typeof s === 'number' && Number.isFinite(s));

  const avgScore = scores.length > 0
    ? Math.round(scores.reduce((a, b) => a + b, 0) / scores.length)
    : 50;

  const bullishCount = indices.filter((idx) => indexBias(idx.signal_score) === 'bullish').length;
  const bearishCount = indices.filter((idx) => indexBias(idx.signal_score) === 'bearish').length;
  const neutralCount = indices.length - bullishCount - bearishCount;

  const direction: MarketDirection =
    bullishCount >= 2 ? 'up' : bearishCount >= 2 ? 'down' : 'flat';

  const label = direction === 'up' ? '偏多' : direction === 'down' ? '偏空' : '中性';
  const colorClass =
    direction === 'up'
      ? 'bg-red-500/10 text-red-500 border-red-500/25'
      : direction === 'down'
        ? 'bg-green-500/10 text-green-500 border-green-500/25'
        : 'bg-gray-500/10 text-gray-500 border-gray-500/25';

  // 量能趋势：多数指数放量/缩量则给出汇总口径
  const volumeTrends = indices.map((idx) => idx.volume_trend).filter(Boolean) as string[];
  const volumeTrend =
    volumeTrends.length === 0
      ? '量能数据缺失'
      : volumeTrends.every((v) => v.includes('放量'))
        ? '三大指数同步放量，资金参与度提升'
        : volumeTrends.every((v) => v.includes('缩量'))
          ? '三大指数同步缩量，观望情绪占优'
          : `量能分化：${Array.from(new Set(volumeTrends)).slice(0, 3).join(' / ')}`;

  // 板块轮动：取各轮动条目的领涨/领跌（去重保序）
  const topRotation = Array.from(new Set(
    Object.values(sectorRotation).flatMap((rot) => rot.top.map((t) => t.name)),
  )).slice(0, 5);
  const bottomRotation = Array.from(new Set(
    Object.values(sectorRotation).flatMap((rot) => rot.bottom.map((t) => t.name)),
  )).slice(0, 5);

  // 后端 index_review.macd_status 为中文枚举（金叉/死叉/多头/空头/上穿零轴/下穿零轴），
  // 历史版本前端误按英文枚举判断导致 MACD 多空统计恒为 0（"多空均衡"失真）；
  // 此处同时兼容中文文案与英文枚举，并保留数值条件兜底。
  const MACD_BULLISH_KEYS = new Set(['golden_cross', 'golden_cross_zero', 'bullish', 'crossing_up', '金叉', '零轴上金叉', '多头', '上穿零轴']);
  const MACD_BEARISH_KEYS = new Set(['death_cross', 'bearish', 'crossing_down', '死叉', '空头', '下穿零轴']);
  const macdBullish = indices.filter(
    (idx) => MACD_BULLISH_KEYS.has(idx.macd_status ?? '') || (idx.macd_dif > idx.macd_dea && idx.macd_bar > 0),
  ).length;
  const macdBearish = indices.filter(
    (idx) => MACD_BEARISH_KEYS.has(idx.macd_status ?? '') || (idx.macd_dif < idx.macd_dea && idx.macd_bar < 0),
  ).length;
  const macdNote =
    macdBullish > macdBearish
      ? `MACD 多头 ${macdBullish} 只领先`
      : macdBearish > macdBullish
        ? `MACD 空头 ${macdBearish} 只占优`
        : 'MACD 多空均衡';

  const conclusion =
    direction === 'up'
      ? `技术面偏多（温度 ${avgScore}）：${macdNote}，指数回踩可逢低分批；关注${topRotation.slice(0, 3).join('、') || '强势板块'}的持续性`
      : direction === 'down'
        ? `技术面偏空（温度 ${avgScore}）：${macdNote}，控制仓位、反弹减仓；规避${bottomRotation.slice(0, 3).join('、') || '弱势板块'}`
        : `技术面中性（温度 ${avgScore}）：${macdNote}，指数多空分歧，以结构性机会为主，轻仓试错`;

  const playbook =
    direction === 'up'
      ? '核心配置 60% · 卫星 25% · 主题 15%，回踩不破 20 日线可持有'
      : direction === 'down'
        ? '核心配置 30% · 卫星 30% · 主题 40% 现金为王，反弹至压力位分批降仓'
        : '核心配置 45% · 卫星 30% · 主题 25%，等待方向选择后再加仓';

  return {
    avgScore,
    bullishCount,
    bearishCount,
    neutralCount,
    direction,
    label,
    colorClass,
    conclusion,
    volumeTrend,
    topRotation,
    bottomRotation,
    playbook,
  };
}
