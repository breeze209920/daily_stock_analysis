import { describe, expect, it } from 'vitest';
import { buildStockOutlook } from '../stockOutlook';

const summary = {
  analysisSummary: '多维分析',
  operationAdvice: '分批买入',
  action: 'buy' as const,
  actionLabel: '买入',
  trendPrediction: '震荡偏强',
  sentimentScore: 68,
};

describe('buildStockOutlook', () => {
  it('uses the market radar strict standard as the authoritative short-term gate', () => {
    const outlook = buildStockOutlook({
      summary,
      currentPrice: 63.17,
      changePct: 1.84,
      marketQuant: {
        success: true,
        code: '600519',
        tradeDate: '2026-09-17',
        targetTradeDate: '2026-09-18',
        dataSource: 'warehouse.duckdb',
        stock: {
          code: '600519',
          name: '贵州茅台',
          tradeDate: '2026-09-17',
          nextDayProbabilityPct: 73.5,
          expectedReturnPct: 1.65,
          strictOpportunity: true,
          opportunityGrade: 'A严格机会',
          dataQualityScore: 94,
          dataQualityStatus: 'pass',
          hardFilterReasons: [],
          entryCondition: '回踩 MA5 或核心支撑附近，分 2-3 批入场',
          reasons: [],
          priceHistory: [],
        },
      },
    });

    expect(outlook.marketStandard.available).toBe(true);
    expect(outlook.marketStandard.strictOpportunity).toBe(true);
    expect(outlook.marketStandard.grade).toBe('A严格机会');
    expect(outlook.shortTerm.successProbability).toBe(73.5);
    expect(outlook.shortTerm.expectedReturnPct).toBe(1.65);
    expect(outlook.shortTerm.entryStatus).toBe('严格机会 · 可分批入场');
  });

  it('blocks actionable entry when the radar standard rejects the stock', () => {
    const outlook = buildStockOutlook({
      summary,
      currentPrice: 10,
      changePct: -1.2,
      marketQuant: {
        success: true,
        code: '600519',
        tradeDate: '2026-09-17',
        stock: {
          code: '600519',
          name: '贵州茅台',
          tradeDate: '2026-09-17',
          nextDayProbabilityPct: 58,
          expectedReturnPct: 0.1,
          strictOpportunity: false,
          opportunityGrade: 'C不入选',
          dataQualityScore: 72,
          dataQualityStatus: 'watch',
          hardFilterReasons: ['数据质量不足', '支撑评分不足'],
          entryCondition: '不满足严格机会条件，继续观察',
          reasons: [],
          priceHistory: [],
        },
      },
    });

    expect(outlook.shortTerm.entryStatus).toBe('未通过严格门禁');
    expect(outlook.marketStandard.strictOpportunity).toBe(false);
    expect(outlook.marketStandard.hardFilterReasons).toEqual(['数据质量不足', '支撑评分不足']);
    expect(outlook.dataWarnings).not.toContain('雷达数据质量未通过');
  });

  it('integrates multi-dimensional report data into short and long outlooks', () => {
    const outlook = buildStockOutlook({
      summary,
      strategy: {
        idealBuy: '61.50',
        stopLoss: '58.20',
        takeProfit: '69.80',
      },
      currentPrice: 63.17,
      changePct: 1.84,
      kronosForecast: {
        lastClose: 63.17,
        predFinalClose: 64.2,
        predChangePct: 1.63,
        predMaxClose: 64.6,
        predMinClose: 62.8,
        upDays: 1,
        downDays: 0,
        upRatio: 1,
        nextDayChangePct: 1.63,
        nextDayProbUp: 72,
        nextDayConfidence: 68,
      },
      rawResult: {
        dashboard: {
          data_perspective: {
            trend_status: { ma_alignment: '多头排列 MA5>MA10>MA20', trend_score: 76 },
            volume_analysis: { volume_ratio: 1.46, turnover_rate: 3.2 },
            oscillator_status: { macd_status: '金叉', rsi_status: '强势' },
          },
          intelligence: {
            positive_catalysts: ['行业需求提升'],
            risk_alerts: ['短期涨幅较快'],
            sentiment_summary: '消息面偏正面',
          },
        },
        quant_score_result: { score: 71 },
        sector_position: '行业龙头，板块景气',
      },
      contextSnapshot: {
        enhanced_context: {
          realtime: {
            price: 63.17,
            change_pct: 1.84,
            volume_ratio: 1.46,
            turnover_rate: 3.2,
            amount: 860000000,
            amplitude: 3.1,
          },
          trend_analysis: {
            signal_score: 74,
            ma_alignment: '多头排列 MA5>MA10>MA20',
            momentum_5: 4.1,
            momentum_20: 8.6,
            momentum_60: 14.2,
            support_levels: [61.8],
            resistance_levels: [68.5],
          },
          fundamental_context: {
            valuation: { data: { pe_ratio: 22.4, pb_ratio: 3.2 } },
            growth: { data: { roe: 17.5 } },
            capital_flow: { data: { stock_flow: { main_net_pct: 3.6 } } },
            belong_boards: [{ name: '半导体' }],
          },
        },
      },
      sectorRankings: {
        top: [{ name: '半导体', changePct: 2.4 }],
        bottom: [],
      },
    });

    expect(outlook.dimensions).toHaveLength(10);
    expect(outlook.completeness).toBeGreaterThanOrEqual(80);
    expect(outlook.shortTerm.successProbability).toBeGreaterThan(60);
    expect(outlook.shortTerm.entryStatus).toMatch(/入场|确认/);
    expect(outlook.shortTerm.entryLow).toBeCloseTo(60.88, 2);
    expect(outlook.shortTerm.stopLoss).toBe(58.2);
    expect(outlook.shortTerm.targetPrice).toBeGreaterThan(63.17);
    expect(outlook.longTerm.expectedReturnPct).toBeGreaterThan(0);
    expect(outlook.longTerm.targetPrice).toBeGreaterThan(63.17);
    expect(outlook.projection.points.map((point) => point.kind)).toContain('long');
    expect(outlook.dataWarnings).toEqual([]);
  });

  it('marks missing dimensions as neutral instead of fabricating values', () => {
    const outlook = buildStockOutlook({
      summary: {
        ...summary,
        sentimentScore: 50,
        operationAdvice: '观察',
        action: 'hold',
        actionLabel: '观望',
      },
      currentPrice: 10,
      changePct: 0,
    });

    expect(outlook.completeness).toBeLessThan(50);
    expect(outlook.shortTerm.successProbability).toBeGreaterThanOrEqual(8);
    expect(outlook.shortTerm.successProbability).toBeLessThanOrEqual(92);
    expect(outlook.dataWarnings.length).toBeGreaterThan(0);
    expect(outlook.dimensions.every((item) => item.score >= 0 && item.score <= 100)).toBe(true);
  });

  it('backfills missing report dimensions from the market radar stock detail', () => {
    const priceHistory = Array.from({ length: 21 }, (_, index) => ({
      date: `2026-08-${String(index + 1).padStart(2, '0')}`,
      close: 10 + index * 0.1,
    }));
    const outlook = buildStockOutlook({
      summary: {
        ...summary,
        sentimentScore: 50,
        operationAdvice: '观察',
        action: 'hold',
        actionLabel: '观望',
      },
      marketQuant: {
        success: true,
        code: '603663',
        tradeDate: '2026-09-18',
        stock: {
          code: '603663',
          name: '三祥新材',
          tradeDate: '2026-09-18',
          close: 49.82,
          changePct: 10,
          volumeRatio: 0.9,
          turnoverRate: 1.84,
          amplitudePct: 7.33,
          amountYi: 5.34,
          dataQualityScore: 89,
          dataQualityStatus: 'pass',
          opportunityGrade: 'B备选观察',
          strictOpportunity: false,
          hardFilterReasons: ['盈亏比不足'],
          entryCondition: '等待放量站稳 MA5，并确认资金流不再转弱',
          reasons: [],
          priceHistory,
        },
      },
    });

    const dimension = (key: string) => outlook.dimensions.find((item) => item.key === key);
    expect(outlook.completeness).toBeGreaterThanOrEqual(70);
    expect(dimension('volume')?.available).toBe(true);
    expect(dimension('turnover')?.value).toContain('1.84');
    expect(dimension('volatility')?.value).toContain('7.33');
    expect(dimension('liquidity')?.value).toContain('5.34');
    expect(dimension('performance')?.available).toBe(true);
    expect(outlook.shortTerm.entryStatus).toBe('备选观察 · 等待确认');
    expect(outlook.marketStandard.hardFilterReasons).toEqual(['盈亏比不足']);
  });

  it('缺口维度降权而不是用 50 分替它们投票', () => {
    // 只把「趋势指标」喂成高分，其余维度全缺
    const outlook = buildStockOutlook({
      summary: { ...summary, sentimentScore: 80, trendPrediction: '强势' },
      currentPrice: 10,
      changePct: 1.2,
    });

    // 旧口径：0.26×80 + 其余按 50 固定权重加权 → 被拽回 ~58、覆盖率虚高
    // 新口径：只在「计权且已有数据」的维度上归一化 → 方向分直接等于趋势维得分
    expect(outlook.shortTerm.score).toBeGreaterThan(70);
    // 覆盖率只统计"计权且已有数据"的维度，绝不会因为缺口被 50 分填满而虚高到 100%
    expect(outlook.directionCoverage).toBeLessThanOrEqual(40);
    expect(outlook.usableDimensionCount).toBeLessThan(outlook.countedDimensionCount);
  });

  it('波动/成交额/估值只作标签，不计入方向分', () => {
    const outlook = buildStockOutlook({ summary, currentPrice: 10, changePct: 1 });
    const byKey = (key: string) => outlook.dimensions.find((item) => item.key === key);
    expect(byKey('volatility')?.counted).toBe(false);
    expect(byKey('liquidity')?.counted).toBe(false);
    expect(byKey('valuation')?.counted).toBe(false);
    // 方向维：趋势/量比/换手/资金/新闻/行业/相对位置
    for (const key of ['technical', 'volume', 'turnover', 'capital', 'news', 'sector', 'performance']) {
      expect(byKey(key)?.counted).toBe(true);
    }
  });

  it('收益表现改为相对位置：见顶回撤后不再给"看多"读数', () => {
    const close = [10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 25, 24, 23, 22, 21, 20, 19, 14];
    const outlook = buildStockOutlook({
      summary,
      currentPrice: 14,
      changePct: -2,
      marketQuant: {
        success: true,
        code: '601086',
        tradeDate: '2026-10-09',
        stock: {
          code: '601086',
          name: '国芳集团',
          tradeDate: '2026-10-09',
          reasons: [],
          priceHistory: close.map((value, index) => ({ date: `2026-09-${String(index + 1).padStart(2, '0')}`, close: value })),
        },
      },
    });
    const performance = outlook.dimensions.find((item) => item.key === 'performance');
    expect(performance?.label).toBe('相对位置');
    // 距 60 日高点 −44%、位于区间下沿 → 应显著低于中性，而不是"过去涨得多"的高分
    expect(performance?.score).toBeLessThan(40);
    expect(performance?.value).toContain('距60日高');
  });

  it('行业热力图兜底：报告无板块榜时也能给出行业当日涨跌', () => {
    const outlook = buildStockOutlook({
      summary,
      currentPrice: 10,
      changePct: 1,
      industryName: '电子元件',
      industryChanges: { 电子元件: 3.5, 银行: -0.4 },
    });
    const sector = outlook.dimensions.find((item) => item.key === 'sector');
    expect(sector?.available).toBe(true);
    // 50 + 3.5×6 = 71（红涨绿跌口径，与热力图同源）
    expect(sector?.score).toBe(71);
    expect(sector?.value).toContain('热力图');
  });
});
