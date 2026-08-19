import { describe, expect, it } from 'vitest';
import type { KLineBar } from '../../api/kline';
import { analyzeMarketTrend, analyzeRiskHistory, matchStockSector } from '../positionRiskHistory';

/** 构造日 K：base 100，随后每日涨跌幅序列 */
function makeBars(dailyPctChanges: number[]): KLineBar[] {
  let close = 100;
  const bars: KLineBar[] = [{ date: '2026-01-01', open: 100, close, pctChg: 0 }];
  dailyPctChanges.forEach((p, idx) => {
    const prev = close;
    close = Number((close * (1 + p / 100)).toFixed(3));
    bars.push({
      date: `2026-01-${String(idx + 2).padStart(2, '0')}`,
      open: prev,
      high: Math.max(prev, close),
      low: Math.min(prev, close),
      close,
      pctChg: p,
    });
  });
  return bars;
}

describe('analyzeRiskHistory 历史类似案例对比', () => {
  it('统计恐慌日数量与后续 5 日表现', () => {
    // 40 天：常态 +3%~-2%，中间 3 天 -9%/-10%/-8%（恐慌日），之后 5 天反弹
    const pcts: number[] = [];
    for (let i = 0; i < 28; i += 1) pcts.push(i % 5 === 0 ? -3 : 1);
    pcts.push(-9, -10, -8, 3, 4, 2, 1, 1.5, -1, 1, 2, 3);
    const bars = makeBars(pcts);

    const result = analyzeRiskHistory(bars, -8);
    expect(result.sampleCount).toBeGreaterThanOrEqual(3);
    expect(result.forwardWinRate).not.toBeNull();
    expect(result.forwardAvgPct).not.toBeNull();
    // 后续反弹 → 平均涨幅为正
    expect(result.forwardAvgPct!).toBeGreaterThan(0);
    expect(result.maxSingleDayDrop).toBeLessThanOrEqual(-10);
    expect(result.maxDrawdown).not.toBeNull();
    expect(result.usedFallbackThreshold).toBe(false);
  });

  it('样本不足时放宽阈值到 -5% 并标记', () => {
    // 温和行情：-8% 阈值仅 2 个案例，放宽到 -5% 后有 5 个
    const pcts: number[] = [];
    for (let i = 0; i < 30; i += 1) pcts.push(-1.2);
    pcts.splice(10, 0, -5.5, -5.8, -6.0);
    pcts.splice(22, 0, -8.5, -8.2);
    const bars = makeBars(pcts);

    const result = analyzeRiskHistory(bars, -8);
    expect(result.usedFallbackThreshold).toBe(true);
    expect(result.sampleCount).toBeGreaterThanOrEqual(5);
  });

  it('数据不足返回空统计', () => {
    const result = analyzeRiskHistory(makeBars([1, 2, 3]), -8);
    expect(result.sampleCount).toBe(0);
    expect(result.forwardAvgPct).toBeNull();
  });
});

describe('analyzeMarketTrend 市场趋势评级', () => {
  it('深度下行评级 5', () => {
    const pcts = Array.from({ length: 30 }, (_, i) => (i < 10 ? 0.5 : -0.9));
    const result = analyzeMarketTrend(makeBars(pcts));
    expect(result.pct20d).toBeLessThan(-4);
    expect(result.trendLevel).toBe(5);
    expect(result.trendLabel).toBe('深度下行');
  });

  it('强势上行评级 1', () => {
    const pcts = Array.from({ length: 30 }, () => 0.8);
    const result = analyzeMarketTrend(makeBars(pcts));
    expect(result.trendLevel).toBe(1);
    expect(result.trendLabel).toBe('强势上行');
  });

  it('震荡评级 3', () => {
    const pcts = Array.from({ length: 30 }, (_, i) => (i % 2 === 0 ? 0.3 : -0.3));
    const result = analyzeMarketTrend(makeBars(pcts));
    expect(result.trendLevel).toBe(3);
  });
});

describe('matchStockSector 个股行业精确匹配', () => {
  const groups = [
    {
      key: 'industry' as const,
      label: '行业',
      top: [
        { name: '酿酒行业', change_pct: 2.1, expected_score: 1.5, direction: 'up' as const, direction_label: '偏强' },
        { name: '半导体', change_pct: 1.8, expected_score: 1.2, direction: 'up' as const, direction_label: '偏强' },
      ],
      bottom: [
        { name: '房地产', change_pct: -2.3, expected_score: -1.8, direction: 'down' as const, direction_label: '偏弱' },
        { name: '钢铁行业', change_pct: -1.9, expected_score: -1.4, direction: 'down' as const, direction_label: '偏弱' },
      ],
    },
    {
      key: 'concept' as const,
      label: '概念',
      top: [{ name: 'MSCI中国', change_pct: 0.9, expected_score: 0.5, direction: 'up' as const, direction_label: '偏强' }],
      bottom: [],
    },
  ];

  it('精确/包含/别名命中并返回匹配详情', () => {
    const matched = matchStockSector(['白酒Ⅲ', '半导体'], groups);
    expect(matched.map((m) => m.name).sort()).toEqual(['半导体', '酿酒行业']);
    const liquor = matched.find((m) => m.name === '酿酒行业');
    expect(liquor?.matchType).toBe('alias'); // 白酒 → 酿酒 别名命中
    expect(liquor?.matchedIndustry).toBe('白酒Ⅲ');
    expect(liquor?.direction).toBe('up');
    const semi = matched.find((m) => m.name === '半导体');
    expect(semi?.matchType).toBe('exact');
  });

  it('无行业或板块数据时返回空', () => {
    expect(matchStockSector([], groups)).toEqual([]);
    expect(matchStockSector(['白酒Ⅲ'], [])).toEqual([]);
    expect(matchStockSector(null as unknown as string[], groups)).toEqual([]);
  });

  it('未命中时不返回', () => {
    expect(matchStockSector(['医疗器械'], groups)).toEqual([]);
  });
});
