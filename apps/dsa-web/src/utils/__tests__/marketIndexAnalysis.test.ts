import { describe, expect, it } from 'vitest';
import { indexBias, summarizeIndexReview } from '../marketIndexAnalysis';
import type { MarketReviewIndexItem, MarketReviewSectorRotation } from '../../api/preMarket';

const indexItem = (over: Partial<MarketReviewIndexItem>): MarketReviewIndexItem => ({
  code: 'sh000001',
  name: '上证指数',
  close: 3500,
  change_pct: 0.8,
  trend: 'up',
  trend_label: '多头',
  ma_alignment: '多头排列',
  ma5: 3480,
  ma10: 3460,
  ma20: 3440,
  macd_dif: 10,
  macd_dea: 5,
  macd_bar: 5,
  volume_trend: '放量',
  rsi_6: 60,
  rsi_12: 55,
  rsi_24: 52,
  support_levels: [3420, 3400],
  resistance_levels: [3550, 3600],
  signal_score: 70,
  summary: '震荡上行',
  ...over,
});

const rotation: Record<string, MarketReviewSectorRotation> = {
  industry: {
    label: '行业轮动',
    top: [{ name: '白酒', change_pct: 2.1, direction: 'up' }],
    bottom: [{ name: '煤炭', change_pct: -1.2, direction: 'down' }],
  },
};

describe('marketIndexAnalysis（大盘指数研判聚合引擎）', () => {
  it('indexBias 按技术评分分档', () => {
    expect(indexBias(70)).toBe('bullish');
    expect(indexBias(30)).toBe('bearish');
    expect(indexBias(50)).toBe('neutral');
    expect(indexBias(undefined)).toBe('neutral');
  });

  it('≥2 只偏多 → 看多，聚合温度分取均值', () => {
    const s = summarizeIndexReview(
      [
        indexItem({ name: '上证指数', signal_score: 75 }),
        indexItem({ name: '深证成指', signal_score: 62 }),
        indexItem({ name: '创业板指', signal_score: 45 }),
      ],
      rotation,
    );
    expect(s.direction).toBe('up');
    expect(s.label).toBe('偏多');
    expect(s.avgScore).toBe(Math.round((75 + 62 + 45) / 3));
    expect(s.bullishCount).toBe(2);
    expect(s.bearishCount).toBe(0);
    expect(s.conclusion).toContain('偏多');
    expect(s.conclusion).toContain('MACD');
    expect(s.topRotation).toContain('白酒');
    expect(s.bottomRotation).toContain('煤炭');
    expect(s.volumeTrend).toContain('放量');
    expect(s.playbook).toContain('60%');
  });

  it('≥2 只偏空 → 看空，给出防守剧本', () => {
    const s = summarizeIndexReview(
      [
        indexItem({ name: '上证指数', signal_score: 30 }),
        indexItem({ name: '深证成指', signal_score: 35 }),
        indexItem({ name: '创业板指', signal_score: 55 }),
      ],
      rotation,
    );
    expect(s.direction).toBe('down');
    expect(s.label).toBe('偏空');
    expect(s.conclusion).toContain('偏空');
    expect(s.playbook).toContain('现金为王');
  });

  it('多空均衡 → 中性', () => {
    const s = summarizeIndexReview([
      indexItem({ name: '上证指数', signal_score: 70 }),
      indexItem({ name: '深证成指', signal_score: 30 }),
      indexItem({ name: '创业板指', signal_score: 50 }),
    ]);
    expect(s.direction).toBe('flat');
    expect(s.label).toBe('中性');
    expect(s.neutralCount).toBe(1);
  });

  it('空数据安全降级为中性', () => {
    const s = summarizeIndexReview([]);
    expect(s.direction).toBe('flat');
    expect(s.avgScore).toBe(50);
    expect(s.volumeTrend).toBe('量能数据缺失');
  });
});

describe('marketIndexAnalysis（MACD 多空口径对齐）', () => {
  it('后端中文枚举（金叉/死叉/空头）能正确计入多空统计', () => {
    // 后端 index_review.macd_status 为中文文案；历史实现仅匹配英文枚举导致统计恒为 0
    const s = summarizeIndexReview([
      indexItem({ name: '上证指数', macd_status: '金叉', macd_dif: 10, macd_dea: 5, macd_bar: 5 }),
      indexItem({ name: '深证成指', macd_status: '空头', macd_dif: -10, macd_dea: -5, macd_bar: -5 }),
      indexItem({ name: '创业板指', macd_status: '死叉', macd_dif: -2, macd_dea: -1, macd_bar: -1 }),
    ]);
    // 1 多头 + 2 空头 → 空头占优（此前中文枚举不识别，统计为 0:0 "多空均衡"）
    expect(s.conclusion).toContain('MACD 空头 2 只占优');
  });

  it('英文枚举与数值兜底仍兼容', () => {
    const s = summarizeIndexReview([
      indexItem({ name: '上证指数', macd_status: 'golden_cross', macd_dif: 10, macd_dea: 5, macd_bar: 5 }),
      indexItem({ name: '深证成指', macd_status: 'death_cross', macd_dif: -10, macd_dea: -5, macd_bar: -5 }),
    ]);
    expect(s.conclusion).toContain('MACD 多空均衡');
  });
});
