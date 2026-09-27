import type {
  ForecastSummary,
  ReportStrategy,
  ReportSummary as ReportSummaryType,
  SectorRankings,
} from '../types/analysis';
import type { MarketQuantStockDetail } from '../api/marketQuant';

export type OutlookImpact = 'positive' | 'neutral' | 'negative';

export interface OutlookDimension {
  key: string;
  label: string;
  score: number;
  value: string;
  summary: string;
  impact: OutlookImpact;
  available: boolean;
}

export interface ShortTermOutlook {
  score: number;
  successProbability: number;
  entryStatus: string;
  expectedReturnPct: number;
  entryLow: number | null;
  entryHigh: number | null;
  stopLoss: number | null;
  targetPrice: number | null;
  holdingPeriod: string;
  reasons: string[];
}

export interface LongTermOutlook {
  score: number;
  trend: string;
  confidence: number;
  expectedReturnPct: number;
  targetPrice: number | null;
  horizon: string;
  riskLevel: string;
  reasons: string[];
}

export interface OutlookProjectionPoint {
  label: string;
  price: number;
  kind: 'current' | 'short' | 'long' | 'stop';
}

export interface OutlookMarketStandard {
  available: boolean;
  version: string;
  grade: string;
  strictOpportunity: boolean;
  qualityScore: number | null;
  qualityStatus: string;
  hardFilterReasons: string[];
  entryCondition: string;
  tradeDate?: string;
  targetTradeDate?: string;
  dataSource?: string;
}

export interface StockOutlook {
  asOf: string;
  completeness: number;
  dimensions: OutlookDimension[];
  shortTerm: ShortTermOutlook;
  longTerm: LongTermOutlook;
  projection: {
    points: OutlookProjectionPoint[];
    min: number;
    max: number;
  };
  marketStandard: OutlookMarketStandard;
  dataWarnings: string[];
}

interface BuildStockOutlookInput {
  summary: ReportSummaryType;
  strategy?: ReportStrategy;
  rawResult?: Record<string, unknown>;
  contextSnapshot?: Record<string, unknown>;
  sectorRankings?: SectorRankings;
  kronosForecast?: ForecastSummary;
  marketQuant?: MarketQuantStockDetail;
  currentPrice?: number;
  changePct?: number;
}

type AnyRecord = Record<string, any>;

function asRecord(value: unknown): AnyRecord {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as AnyRecord
    : {};
}

function asNumber(...values: unknown[]): number | undefined {
  for (const value of values) {
    if (value === null || value === undefined || value === '') continue;
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return undefined;
}

function clamp(value: number, minimum = 0, maximum = 100): number {
  return Math.max(minimum, Math.min(maximum, value));
}

function round(value: number, digits = 2): number {
  return Number(value.toFixed(digits));
}

function impactFromScore(score: number): OutlookImpact {
  if (score >= 58) return 'positive';
  if (score <= 42) return 'negative';
  return 'neutral';
}

function parsePrice(value: unknown): number | undefined {
  if (typeof value === 'number') return Number.isFinite(value) && value > 0 ? value : undefined;
  const match = String(value ?? '').replace(/,/g, '').match(/\d+(?:\.\d+)?/);
  return match ? Number(match[0]) : undefined;
}

function textOf(...values: unknown[]): string {
  for (const value of values) {
    if (typeof value === 'string' && value.trim()) return value.trim();
  }
  return '';
}

function scoreFromText(text: string, positive: RegExp, negative: RegExp): number {
  if (positive.test(text)) return 72;
  if (negative.test(text)) return 28;
  return 50;
}

function dimension(
  key: string,
  label: string,
  score: number,
  value: string,
  summary: string,
  available = true,
): OutlookDimension {
  const normalized = clamp(Math.round(score));
  return {
    key,
    label,
    score: normalized,
    value,
    summary,
    impact: impactFromScore(normalized),
    available,
  };
}

function mergeReasons(reasons: Array<string | undefined>, fallback: string): string[] {
  const result = reasons.filter((item): item is string => Boolean(item?.trim()));
  return result.length > 0 ? result.slice(0, 3) : [fallback];
}

export function buildStockOutlook(input: BuildStockOutlookInput): StockOutlook {
  const raw = asRecord(input.rawResult);
  const snapshot = asRecord(input.contextSnapshot);
  const marketQuant = asRecord(input.marketQuant);
  const marketQuantStock = asRecord(marketQuant.stock);
  const marketStandardAvailable = Boolean(
    input.marketQuant?.success
    && Object.keys(marketQuantStock).length > 0,
  );
  const marketGrade = marketStandardAvailable
    ? textOf(marketQuantStock.opportunityGrade, 'C不入选')
    : '暂不可用';
  const marketStrictOpportunity = marketStandardAvailable
    && marketQuantStock.strictOpportunity === true;
  const marketQualityScore = marketStandardAvailable
    ? asNumber(marketQuantStock.dataQualityScore)
    : undefined;
  const marketQualityStatus = marketStandardAvailable
    ? textOf(marketQuantStock.dataQualityStatus, 'fail')
    : 'unavailable';
  const marketHardFilterReasons = marketStandardAvailable && Array.isArray(marketQuantStock.hardFilterReasons)
    ? marketQuantStock.hardFilterReasons.map(textOf).filter(Boolean)
    : [];
  const marketEntryCondition = marketStandardAvailable
    ? textOf(marketQuantStock.entryCondition)
    : '';
  const marketQuantProbability = marketStandardAvailable
    ? asNumber(marketQuantStock.nextDayProbabilityPct)
    : undefined;
  const marketQuantExpectedReturn = marketStandardAvailable
    ? asNumber(marketQuantStock.expectedReturnPct)
    : undefined;
  const enhanced = asRecord(snapshot.enhanced_context ?? snapshot.enhancedContext);
  const dashboard = asRecord(raw.dashboard);
  const perspective = asRecord(dashboard.data_perspective ?? dashboard.dataPerspective);
  const trend = asRecord(enhanced.trend_analysis ?? enhanced.trendAnalysis);
  const realtime = asRecord(enhanced.realtime ?? snapshot.realtime_quote_raw ?? snapshot.realtimeQuoteRaw);
  const chip = asRecord(enhanced.chip ?? snapshot.chip_distribution_raw);
  const fundamental = asRecord(enhanced.fundamental_context ?? enhanced.fundamentalContext);
  const fundData = asRecord(fundamental.data);
  const valuation = asRecord(fundamental.valuation?.data);
  const capitalFlow = asRecord(fundamental.capital_flow?.data);
  const stockFlow = asRecord(capitalFlow.stock_flow);
  const intelligence = asRecord(dashboard.intelligence);
  const quant = asRecord(raw.quant_score_result ?? raw.quantScoreResult);
  const marketSnapshot = asRecord(raw.market_snapshot ?? raw.marketSnapshot);
  const pricePosition = asRecord(perspective.price_position ?? perspective.pricePosition);
  const volumeAnalysis = asRecord(perspective.volume_analysis ?? perspective.volumeAnalysis);
  const chipStructure = asRecord(perspective.chip_structure ?? perspective.chipStructure);
  const oscillator = asRecord(perspective.oscillator_status ?? perspective.oscillatorStatus);

  const currentPrice = asNumber(
    input.currentPrice,
    raw.current_price,
    realtime.price,
    pricePosition.current_price,
    marketQuantStock.close,
  );
  const changePct = asNumber(
    input.changePct,
    raw.change_pct,
    realtime.change_pct,
    trend.current_price ? trend.change_pct : undefined,
    marketQuantStock.changePct,
  ) ?? 0;
  const volumeRatio = asNumber(
    volumeAnalysis.volume_ratio,
    realtime.volume_ratio,
    trend.volume_ratio_5d,
    marketQuantStock.volumeRatio,
  );
  const turnoverRate = asNumber(
    volumeAnalysis.turnover_rate,
    realtime.turnover_rate,
    trend.turnover_result?.turnover_rate,
    marketQuantStock.turnoverRate,
  );
  const amountYiFromMarketQuant = asNumber(marketQuantStock.amountYi);
  const amount = asNumber(
    realtime.amount,
    marketSnapshot.amount,
    enhanced.today?.amount,
    amountYiFromMarketQuant !== undefined ? amountYiFromMarketQuant * 100_000_000 : undefined,
  );
  const amplitude = asNumber(
    realtime.amplitude,
    trend.atr_pct,
    enhanced.today?.amplitude,
    marketQuantStock.amplitudePct,
  );
  const profitRatio = asNumber(chip.profit_ratio, chipStructure.profit_ratio);
  const concentration = asNumber(chip.concentration_90, chipStructure.concentration);
  const pe = asNumber(valuation.pe_ratio, realtime.pe_ratio, fundData.pe_ttm);
  const pb = asNumber(valuation.pb_ratio, realtime.pb_ratio, fundData.pb);
  const roe = asNumber(fundamental.growth?.data?.roe, fundData.roe);
  const roeValue = roe && Math.abs(roe) <= 1 ? roe * 100 : roe;

  const trendBase = asNumber(
    trend.signal_score,
    trend.trend_strength,
    perspective.trend_status?.trend_score,
    quant.score,
    input.summary.sentimentScore,
    50,
  ) ?? 50;
  const maText = textOf(trend.ma_alignment, perspective.trend_status?.ma_alignment);
  const technicalScore = clamp(
    trendBase
    + (/多头|bull/i.test(maText) ? 6 : /空头|bear/i.test(maText) ? -7 : 0)
    + (/金叉|bullish|多头/i.test(textOf(oscillator.macd_status, trend.macd_status)) ? 4 : 0)
    + (/死叉|空头|bearish/i.test(textOf(oscillator.macd_status, trend.macd_status)) ? -4 : 0),
  );

  let volumeScore = 50;
  if (volumeRatio !== undefined) {
    const active = volumeRatio >= 1.15;
    volumeScore += changePct >= 0 ? (active ? 18 : 4) : (active ? -18 : 2);
  }
  let turnoverScore = 50;
  if (turnoverRate !== undefined) {
    if (turnoverRate < 0.2) turnoverScore -= 18;
    else if (turnoverRate <= 6) turnoverScore += 12;
    else if (turnoverRate > 15) turnoverScore -= 18;
    else turnoverScore -= 4;
  }

  const mainNetPct = asNumber(
    stockFlow.main_net_pct,
    stockFlow.main_net_inflow_pct,
    stockFlow.net_main_pct,
    capitalFlow.main_net_pct,
  );
  const capitalAvailable = mainNetPct !== undefined || Object.keys(stockFlow).length > 0;
  const capitalScore = mainNetPct !== undefined
    ? clamp(50 + mainNetPct * 6)
    : 50;

  const positiveNews = Array.isArray(intelligence.positive_catalysts) ? intelligence.positive_catalysts.length : 0;
  const negativeNews = Array.isArray(intelligence.risk_alerts) ? intelligence.risk_alerts.length : 0;
  const newsText = [
    intelligence.sentiment_summary,
    intelligence.latest_news,
    raw.news_summary,
    snapshot.news_content,
  ].map(textOf).join(' ');
  const newsAvailable = positiveNews + negativeNews > 0 || Boolean(newsText);
  const newsScore = clamp(
    50 + Math.min(positiveNews, 3) * 7 - Math.min(negativeNews, 3) * 8
    + (/利好|增长|突破|中标|增持|positive|bullish/i.test(newsText) ? 8 : 0)
    - (/利空|减持|下滑|亏损|处罚|risk|bearish/i.test(newsText) ? 8 : 0),
  );

  const boardNames = new Set(
    (Array.isArray(fundamental.belong_boards) ? fundamental.belong_boards : [])
      .map((board: unknown) => textOf(asRecord(board).name))
      .filter(Boolean),
  );
  const topBoards = Array.isArray(input.sectorRankings?.top) ? input.sectorRankings!.top! : [];
  const bottomBoards = Array.isArray(input.sectorRankings?.bottom) ? input.sectorRankings!.bottom! : [];
  const matchedSectorPct = [
    ...topBoards.map((item) => ({ name: textOf(item.name), pct: asNumber(item.changePct) ?? 0 })),
    ...bottomBoards.map((item) => ({ name: textOf(item.name), pct: asNumber(item.changePct) ?? 0 })),
  ].filter((item) => boardNames.has(item.name)).map((item) => item.pct);
  const sectorText = textOf(raw.sector_position, dashboard.sector_position, intelligence.ai_and_industry);
  const sectorAvailable = matchedSectorPct.length > 0 || Boolean(sectorText);
  const sectorScore = matchedSectorPct.length > 0
    ? clamp(50 + matchedSectorPct.reduce((sum, pct) => sum + pct, 0) / matchedSectorPct.length * 6)
    : scoreFromText(sectorText, /领涨|强势|景气|龙头|bullish/i, /领跌|弱势|承压|下行|bearish/i);

  const volatilityScore = amplitude === undefined
    ? 50
    : amplitude <= 2.5
      ? 68
      : amplitude <= 5
        ? 55
        : amplitude <= 8
          ? 40
          : 25;
  const amountYi = amount !== undefined ? amount / 100000000 : undefined;
  const liquidityScore = amountYi === undefined
    ? 50
    : amountYi >= 10
      ? 82
      : amountYi >= 3
        ? 70
        : amountYi >= 1
          ? 58
          : amountYi >= 0.3
            ? 42
            : 28;

  let valuationScore = 50;
  let valuationAvailable = false;
  if (pe !== undefined) {
    valuationAvailable = true;
    if (pe <= 0) valuationScore -= 12;
    else if (pe < 20) valuationScore += 16;
    else if (pe < 35) valuationScore += 8;
    else if (pe > 80) valuationScore -= 16;
  }
  if (roeValue !== undefined) {
    valuationAvailable = true;
    if (roeValue >= 15) valuationScore += 12;
    else if (roeValue < 0) valuationScore -= 18;
  }
  if (pb !== undefined) {
    valuationAvailable = true;
    if (pb > 8) valuationScore -= 8;
    else if (pb > 0 && pb < 3) valuationScore += 5;
  }
  if (profitRatio !== undefined) {
    valuationAvailable = true;
    if (profitRatio < 0.3) valuationScore += 5;
    else if (profitRatio > 0.85) valuationScore -= 5;
  }
  if (concentration !== undefined) {
    valuationAvailable = true;
    if (concentration <= 0.1) valuationScore += 4;
    else if (concentration >= 0.25) valuationScore -= 5;
  }

  const marketPriceCloses = (Array.isArray(marketQuantStock.priceHistory) ? marketQuantStock.priceHistory : [])
    .map((point: unknown) => asNumber(asRecord(point).close))
    .filter((value): value is number => value !== undefined && value > 0);
  const marketMomentum = (lookback: number): number | undefined => {
    if (marketPriceCloses.length <= lookback) return undefined;
    const latest = marketPriceCloses[marketPriceCloses.length - 1];
    const base = marketPriceCloses[marketPriceCloses.length - 1 - lookback];
    return base > 0 ? round((latest / base - 1) * 100, 2) : undefined;
  };
  const momentum5 = asNumber(trend.momentum_5, marketSnapshot.momentum_5, marketMomentum(5));
  const momentum20 = asNumber(trend.momentum_20, marketSnapshot.momentum_20, marketMomentum(20));
  const momentum60 = asNumber(trend.momentum_60, marketSnapshot.momentum_60);
  const performanceScore = clamp(
    50
    + (momentum5 ?? 0) * 1.2
    + (momentum20 ?? 0) * 0.8
    + (momentum60 ?? 0) * 0.45,
  );

  const dimensions: OutlookDimension[] = [
    dimension(
      'technical',
      '趋势指标',
      technicalScore,
      textOf(maText, `量化分 ${Math.round(trendBase)}`),
      textOf(oscillator.oscillator_meaning, trend.macd_signal, '均线与震荡指标综合判断'),
    ),
    dimension(
      'volume',
      '量比',
      volumeScore,
      volumeRatio !== undefined ? `量比 ${volumeRatio.toFixed(2)}` : '数据未覆盖',
      changePct >= 0 ? '量价配合情况' : '放量下跌风险',
      volumeRatio !== undefined,
    ),
    dimension(
      'turnover',
      '换手率',
      turnoverScore,
      turnoverRate !== undefined ? `${turnoverRate.toFixed(2)}%` : '数据未覆盖',
      turnoverRate !== undefined && turnoverRate > 15 ? '交易过热，波动风险升高' : '衡量筹码活跃度与流动性',
      turnoverRate !== undefined,
    ),
    dimension(
      'capital',
      '资金动向',
      capitalScore,
      mainNetPct !== undefined ? `主力净流入 ${mainNetPct.toFixed(2)}%` : '数据未覆盖',
      mainNetPct === undefined ? '资金流源缺失，按中性处理' : mainNetPct >= 0 ? '主力资金偏流入' : '主力资金偏流出',
      capitalAvailable,
    ),
    dimension(
      'news',
      '新闻情绪',
      newsScore,
      positiveNews + negativeNews > 0 ? `利好 ${positiveNews} / 风险 ${negativeNews}` : '数据未覆盖',
      textOf(intelligence.sentiment_summary, '消息面影响按中性处理'),
      newsAvailable,
    ),
    dimension(
      'sector',
      '行业板块',
      sectorScore,
      matchedSectorPct.length > 0 ? `关联板块均幅 ${(matchedSectorPct.reduce((a, b) => a + b, 0) / matchedSectorPct.length).toFixed(2)}%` : textOf(sectorText, '数据未覆盖'),
      matchedSectorPct.length > 0 ? '关联板块相对市场强弱' : '行业表现与板块联动',
      sectorAvailable,
    ),
    dimension(
      'volatility',
      '价格波动',
      volatilityScore,
      amplitude !== undefined ? `振幅 ${amplitude.toFixed(2)}%` : '数据未覆盖',
      amplitude !== undefined && amplitude > 8 ? '波动偏高，仓位应更保守' : '波动率处于可控区间',
      amplitude !== undefined,
    ),
    dimension(
      'liquidity',
      '成交金额',
      liquidityScore,
      amountYi !== undefined ? `${amountYi.toFixed(2)} 亿元` : '数据未覆盖',
      amountYi !== undefined && amountYi < 0.3 ? '成交额偏低，流动性风险较高' : '衡量资金承载能力与交易活跃度',
      amountYi !== undefined,
    ),
    dimension(
      'performance',
      '收益表现',
      performanceScore,
      momentum20 !== undefined ? `20日 ${momentum20 >= 0 ? '+' : ''}${momentum20.toFixed(2)}%` : '数据未覆盖',
      textOf((momentum5 ?? 0) >= 0 ? '短线动量保持正向' : '短线动量仍偏弱', '历史收益表现'),
      momentum5 !== undefined || momentum20 !== undefined || momentum60 !== undefined,
    ),
    dimension(
      'valuation',
      '估值质量',
      valuationScore,
      pe !== undefined || roeValue !== undefined
        ? `PE ${pe?.toFixed(1) ?? '--'} / ROE ${roeValue?.toFixed(1) ?? '--'}%${profitRatio !== undefined ? ` / 获利盘 ${(profitRatio * 100).toFixed(0)}%` : ''}`
        : '数据未覆盖',
      valuationAvailable ? '估值与盈利质量综合判断' : '基本面数据缺失，按中性处理',
      valuationAvailable,
    ),
  ];

  const availableCount = dimensions.filter((item) => item.available).length;
  const completeness = Math.round(availableCount / dimensions.length * 100);
  const dimensionScore = (key: string) => dimensions.find((item) => item.key === key)?.score ?? 50;

  const shortScore = clamp(
    dimensionScore('technical') * 0.26
    + dimensionScore('volume') * 0.16
    + dimensionScore('capital') * 0.18
    + dimensionScore('news') * 0.10
    + dimensionScore('sector') * 0.10
    + dimensionScore('volatility') * 0.08
    + dimensionScore('liquidity') * 0.12,
  );
  const nextDayProbability = asNumber(input.kronosForecast?.nextDayProbUp);
  const blendedSuccessProbability = clamp(
    (0.55 + (shortScore - 50) / 100) * 70
    + (nextDayProbability !== undefined ? nextDayProbability * 0.45 : 50 * 0.30)
    + completeness * 0.08,
    8,
    92,
  );
  const successProbability = marketQuantProbability ?? blendedSuccessProbability;
  const nextDayReturn = asNumber(input.kronosForecast?.nextDayChangePct);
  const blendedShortExpectedReturn = clamp(
    nextDayReturn ?? ((shortScore - 50) * 0.12),
    -4,
    6,
  );
  const shortExpectedReturn = marketQuantExpectedReturn ?? blendedShortExpectedReturn;

  const strategyBuy = parsePrice(input.strategy?.idealBuy);
  const strategyStop = parsePrice(input.strategy?.stopLoss);
  const strategyTarget = parsePrice(input.strategy?.takeProfit);
  const support = strategyBuy
    ?? asNumber(trend.support_levels?.[0], pricePosition.support_level, chip.cost_90_low)
    ?? (currentPrice ? currentPrice * 0.98 : undefined);
  const resistance = strategyTarget
    ?? asNumber(trend.resistance_levels?.[0], pricePosition.resistance_level)
    ?? (currentPrice ? currentPrice * 1.04 : undefined);

  const entryStatus = marketStandardAvailable
    ? marketStrictOpportunity
      ? '严格机会 · 可分批入场'
      : marketGrade.startsWith('B')
        ? '备选观察 · 等待确认'
        : '未通过严格门禁'
    : shortScore >= 68
      ? '可分批入场'
      : shortScore >= 56
        ? '等待回踩确认'
        : shortScore >= 44
          ? '观察等待'
          : '暂不介入';
  const stopLoss = strategyStop
    ?? (support !== undefined ? support * 0.98 : undefined)
    ?? (currentPrice ? currentPrice * 0.95 : undefined);
  const shortTarget = currentPrice !== undefined
    ? currentPrice * (1 + shortExpectedReturn / 100)
    : resistance;

  const longScore = clamp(
    dimensionScore('technical') * 0.30
    + dimensionScore('performance') * 0.18
    + dimensionScore('capital') * 0.14
    + dimensionScore('sector') * 0.13
    + dimensionScore('valuation') * 0.15
    + dimensionScore('news') * 0.10,
  );
  const longExpectedReturn = clamp(
    (longScore - 50) * 0.72
    + (momentum20 ?? 0) * 0.22
    + (momentum60 ?? 0) * 0.12,
    -30,
    60,
  );
  const longTarget = currentPrice !== undefined
    ? currentPrice * (1 + longExpectedReturn / 100)
    : undefined;
  const longTrend = longScore >= 65
    ? '中长期偏强'
    : longScore <= 38
      ? '中长期偏弱'
      : '中长期震荡';
  const longConfidence = clamp(
    38 + Math.abs(longScore - 50) * 0.55 + completeness * 0.30,
    35,
    90,
  );
  const longRiskLevel = dimensionScore('volatility') <= 35 || longScore <= 35
    ? '高'
    : dimensionScore('volatility') <= 50 || longScore <= 50
      ? '中'
      : '低';

  const shortReasons = mergeReasons([
    marketStandardAvailable
      ? `雷达${marketGrade}${marketQualityScore !== undefined ? ` · 数据质量 ${marketQualityScore.toFixed(0)} 分` : ''}`
      : undefined,
    `技术${technicalScore >= 58 ? '偏强' : technicalScore <= 42 ? '偏弱' : '中性'}（${Math.round(technicalScore)}）`,
    volumeRatio !== undefined ? `量比 ${volumeRatio.toFixed(2)}` : undefined,
    nextDayProbability !== undefined ? `Kronos 次日上涨概率 ${nextDayProbability.toFixed(0)}%` : undefined,
    sectorAvailable ? `板块评分 ${Math.round(sectorScore)}` : undefined,
  ], '等待更多实时数据确认');
  const longReasons = mergeReasons([
    `长期综合评分 ${Math.round(longScore)}`,
    momentum20 !== undefined ? `20日动量 ${momentum20 >= 0 ? '+' : ''}${momentum20.toFixed(2)}%` : undefined,
    valuationAvailable ? '估值与盈利质量已纳入' : undefined,
    sectorAvailable ? '行业板块表现已纳入' : undefined,
  ], '基本面与板块数据不足，需继续跟踪');

  const projectionPoints: OutlookProjectionPoint[] = [];
  if (currentPrice !== undefined) {
    projectionPoints.push({ label: '现价', price: currentPrice, kind: 'current' });
  }
  if (shortTarget !== undefined) {
    projectionPoints.push({ label: '短线目标', price: shortTarget, kind: 'short' });
  }
  if (longTarget !== undefined) {
    projectionPoints.push({ label: '长线目标', price: longTarget, kind: 'long' });
  }
  if (stopLoss !== undefined && currentPrice !== undefined && stopLoss < currentPrice * 1.5) {
    projectionPoints.push({ label: '防守', price: stopLoss, kind: 'stop' });
  }
  const projectionPrices = projectionPoints.map((point) => point.price);
  const projectionMin = projectionPrices.length > 0 ? Math.min(...projectionPrices) : 0;
  const projectionMax = projectionPrices.length > 0 ? Math.max(...projectionPrices) : 0;

  const dataWarnings = dimensions
    .filter((item) => !item.available)
    .map((item) => `${item.label}数据未覆盖`);
  if (marketStandardAvailable && marketQualityStatus === 'fail') {
    dataWarnings.push('雷达数据质量未通过');
  }

  return {
    asOf: textOf(snapshot.market_phase_summary?.market_local_time, raw.created_at, new Date().toISOString()),
    completeness,
    dimensions,
    shortTerm: {
      score: Math.round(shortScore),
      successProbability: round(successProbability, 1),
      entryStatus,
      expectedReturnPct: round(shortExpectedReturn, 2),
      entryLow: support !== undefined ? round(support * 0.99, 2) : null,
      entryHigh: support !== undefined ? round(support * 1.01, 2) : null,
      stopLoss: stopLoss !== undefined ? round(stopLoss, 2) : null,
      targetPrice: shortTarget !== undefined ? round(shortTarget, 2) : null,
      holdingPeriod: '1-3 个交易日',
      reasons: shortReasons,
    },
    longTerm: {
      score: Math.round(longScore),
      trend: longTrend,
      confidence: Math.round(longConfidence),
      expectedReturnPct: round(longExpectedReturn, 2),
      targetPrice: longTarget !== undefined ? round(longTarget, 2) : null,
      horizon: '20-60 个交易日',
      riskLevel: longRiskLevel,
      reasons: longReasons,
    },
    projection: {
      points: projectionPoints,
      min: round(projectionMin * 0.985, 2),
      max: round(projectionMax * 1.015, 2),
    },
    marketStandard: {
      available: marketStandardAvailable,
      version: marketStandardAvailable ? 'market-data-standard-v1' : 'unavailable',
      grade: marketGrade,
      strictOpportunity: marketStrictOpportunity,
      qualityScore: marketQualityScore ?? null,
      qualityStatus: marketQualityStatus,
      hardFilterReasons: marketHardFilterReasons,
      entryCondition: marketEntryCondition,
      tradeDate: textOf(marketQuant.tradeDate) || undefined,
      targetTradeDate: textOf(marketQuant.targetTradeDate) || undefined,
      dataSource: textOf(marketQuant.dataSource) || undefined,
    },
    dataWarnings,
  };
}
