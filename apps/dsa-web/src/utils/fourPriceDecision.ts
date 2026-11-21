import type { ForecastSummary, ReportStrategy, ReportSummary } from '../types/analysis';
import type { JiayiPrediction } from '../api/jiayiScore';

export type FourPriceDirection = 'bullish' | 'bearish' | 'neutral';
export type FourPriceAction = 'buy' | 'add' | 'hold' | 'reduce' | 'sell' | 'watch' | 'avoid';

export interface FourPriceRadarItem {
  key: string;
  label: string;
  score: number | null;
  value: string;
  summary: string;
}

export interface FourPriceDecision {
  available: boolean;
  source: string;
  sourceLabel: string;
  asOfDate: string | null;
  targetDate: string | null;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  prevClose: number | null;
  currentPrice: number | null;
  probUp: number | null;
  confidence: number | null;
  dataQualityScore: number | null;
  expectedClosePct: number | null;
  actionClosePct: number | null;
  openGapPct: number | null;
  upRoomPct: number | null;
  downRiskPct: number | null;
  rangeWidthPct: number | null;
  closePositionPct: number | null;
  direction: FourPriceDirection;
  directionLabel: string;
  sentimentScore: number | null;
  sentimentLabel: string;
  action: FourPriceAction;
  actionLabel: string;
  actionReason: string;
  trendLabel: string;
  confidenceLabel: string;
  position: string;
  entryLabel: string;
  entry: string;
  exit: string;
  entryLow: number | null;
  entryHigh: number | null;
  targetPrice: number | null;
  stopLoss: number | null;
  thesis: string;
  basis: string[];
  radar: FourPriceRadarItem[];
  riskWarnings: string[];
  limitations: string[];
}

interface BuildFourPriceDecisionInput {
  prediction?: Partial<JiayiPrediction> | null;
  forecast?: ForecastSummary | null;
  summary?: ReportSummary;
  strategy?: ReportStrategy;
  currentPrice?: number | null;
  dataQualityScore?: number | null;
}

const numberOrNull = (...values: unknown[]): number | null => {
  for (const value of values) {
    if (value === null || value === undefined || value === '') continue;
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
};

const positiveOrNull = (...values: unknown[]): number | null => {
  const value = numberOrNull(...values);
  return value !== null && value > 0 ? value : null;
};

const clamp = (value: number, minimum = 0, maximum = 100): number =>
  Math.max(minimum, Math.min(maximum, value));

const round = (value: number, digits = 2): number => Number(value.toFixed(digits));

const pctFrom = (value: number | null, base: number | null): number | null =>
  value !== null && base !== null && base > 0 ? round((value / base - 1) * 100, 2) : null;

const parsePrice = (value: unknown): number | null => {
  if (typeof value === 'number') return Number.isFinite(value) && value > 0 ? value : null;
  const match = String(value ?? '').replace(/,/g, '').match(/\d+(?:\.\d+)?/);
  return match ? Number(match[0]) : null;
};

export function forecastToFourPricePrediction(
  forecast?: ForecastSummary | null,
): Partial<JiayiPrediction> | null {
  if (!forecast) return null;
  const open = positiveOrNull(forecast.nextDayOpen);
  const high = positiveOrNull(forecast.nextDayHigh);
  const low = positiveOrNull(forecast.nextDayLow);
  const close = positiveOrNull(forecast.nextDayClose, forecast.predFinalClose);
  if (open === null && high === null && low === null && close === null) return null;
  return {
    open,
    high,
    low,
    close,
    prevClose: positiveOrNull(forecast.lastClose),
    confidence: numberOrNull(forecast.nextDayConfidence),
    probUp: numberOrNull(forecast.nextDayProbUp),
    changePct: numberOrNull(forecast.nextDayChangePct),
    source: 'panel',
    asOfDate: null,
    targetDate: null,
    note: '报告同步四价',
  };
}

export function hasCompleteFourPrice(
  prediction?: Partial<JiayiPrediction> | null,
): prediction is Partial<JiayiPrediction> & {
  open: number;
  high: number;
  low: number;
  close: number;
} {
  return Boolean(
    positiveOrNull(prediction?.open) !== null
    && positiveOrNull(prediction?.high) !== null
    && positiveOrNull(prediction?.low) !== null
    && positiveOrNull(prediction?.close) !== null,
  );
}

const emptyDecision = (): FourPriceDecision => ({
  available: false,
  source: 'none',
  sourceLabel: '四价预测未就绪',
  asOfDate: null,
  targetDate: null,
  open: null,
  high: null,
  low: null,
  close: null,
  prevClose: null,
  currentPrice: null,
  probUp: null,
  confidence: null,
  dataQualityScore: null,
  expectedClosePct: null,
  actionClosePct: null,
  openGapPct: null,
  upRoomPct: null,
  downRiskPct: null,
  rangeWidthPct: null,
  closePositionPct: null,
  direction: 'neutral',
  directionLabel: '四价未就绪',
  sentimentScore: null,
  sentimentLabel: '待模型',
  action: 'watch',
  actionLabel: '等待四价',
  actionReason: '当前报告尚未取得完整的开盘、最高、最低、收盘四价预测。',
  trendLabel: '方向待定',
  confidenceLabel: '未知',
  position: '暂不调整',
  entryLabel: '观察区',
  entry: '等待四价预测就绪',
  exit: '以现有风控纪律为准',
  entryLow: null,
  entryHigh: null,
  targetPrice: null,
  stopLoss: null,
  thesis: '四价预测尚未完整生成，不能给出与四价体系一致的买卖结论。',
  basis: ['缺少完整四价，暂不生成方向判断'],
  radar: [],
  riskWarnings: ['四价数据不完整'],
  limitations: ['概率与置信度均以模型输出为准，不构成收益承诺。'],
});

const ACTION_LABELS: Record<FourPriceAction, string> = {
  buy: '分批买入',
  add: '回踩加仓',
  hold: '持股观察',
  reduce: '反弹减仓',
  sell: '卖出离场',
  watch: '观望等待',
  avoid: '暂不参与',
};

const actionFromText = (text: string): FourPriceAction | null => {
  if (/清仓|卖出|离场/.test(text)) return 'sell';
  if (/减仓|降低仓位/.test(text)) return 'reduce';
  if (/买入|建仓|低吸/.test(text)) return 'buy';
  if (/加仓|补仓/.test(text)) return 'add';
  if (/回避|不参与/.test(text)) return 'avoid';
  if (/观望|等待/.test(text)) return 'watch';
  if (/持有|持股/.test(text)) return 'hold';
  return null;
};

const actionDirection = (action: FourPriceAction): FourPriceDirection => {
  if (action === 'buy' || action === 'add') return 'bullish';
  if (action === 'reduce' || action === 'sell' || action === 'avoid') return 'bearish';
  return 'neutral';
};

export function buildFourPriceDecision(
  input: BuildFourPriceDecisionInput,
): FourPriceDecision {
  const prediction = hasCompleteFourPrice(input.prediction)
    ? input.prediction
    : hasCompleteFourPrice(forecastToFourPricePrediction(input.forecast))
      ? forecastToFourPricePrediction(input.forecast)
      : null;
  if (!prediction || !hasCompleteFourPrice(prediction)) return emptyDecision();

  const open = positiveOrNull(prediction.open) as number;
  const high = positiveOrNull(prediction.high) as number;
  const low = positiveOrNull(prediction.low) as number;
  const close = positiveOrNull(prediction.close) as number;
  const prevClose = positiveOrNull(
    prediction.prevClose,
    input.currentPrice,
    input.forecast?.lastClose,
  );
  const currentPrice = positiveOrNull(input.currentPrice, prevClose);
  const probUp = numberOrNull(prediction.probUp, input.forecast?.nextDayProbUp);
  const confidence = numberOrNull(prediction.confidence, input.forecast?.nextDayConfidence);
  const dataQualityScore = numberOrNull(
    input.dataQualityScore,
    input.forecast?.nextDayDataQualityScore,
  );
  const expectedClosePct = pctFrom(close, prevClose);
  const actionClosePct = pctFrom(close, currentPrice);
  const openGapPct = pctFrom(open, prevClose);
  const upRoomPct = pctFrom(high, currentPrice);
  const downRiskPct = pctFrom(low, currentPrice);
  const rangeWidthPct = currentPrice !== null && currentPrice > 0
    ? round(((high - low) / currentPrice) * 100, 2)
    : null;
  const closePositionPct = high > low
    ? round(((close - low) / (high - low)) * 100, 1)
    : 50;
  const qualityWeight = dataQualityScore !== null ? (dataQualityScore - 50) * 0.12 : 0;
  const sentimentScore = Math.round(clamp(
    50
    + Math.tanh((expectedClosePct ?? 0) / 6) * 32
    + ((closePositionPct - 50) / 50) * 8
    + Math.tanh((openGapPct ?? 0) / 4) * 6
    + (probUp !== null ? (probUp - 50) * 0.12 : 0)
    + qualityWeight,
    1,
    99,
  ));
  const direction: FourPriceDirection = sentimentScore >= 56
    ? 'bullish'
    : sentimentScore <= 44
      ? 'bearish'
      : 'neutral';
  const directionLabel = direction === 'bullish' ? '偏多' : direction === 'bearish' ? '偏空' : '震荡';
  const sentimentLabel = sentimentScore >= 68
    ? '明显偏强'
    : sentimentScore >= 56
      ? '偏强'
      : sentimentScore <= 32
        ? '明显偏弱'
        : sentimentScore <= 44
          ? '偏弱'
          : '中性';
  const summaryAction = actionFromText(`${input.summary?.operationAdvice ?? ''} ${input.summary?.actionLabel ?? ''}`);

  let action: FourPriceAction;
  if (direction === 'bullish') {
    if (currentPrice !== null && currentPrice <= low * 1.005) action = 'buy';
    else if (currentPrice !== null && currentPrice <= open * 1.005) action = 'add';
    else if (currentPrice !== null && currentPrice >= high * 0.995) action = 'watch';
    else action = 'hold';
  } else if (direction === 'bearish') {
    if (currentPrice !== null && currentPrice >= Math.max(open, close) * 0.995) action = 'reduce';
    else if (currentPrice !== null && currentPrice < low) action = 'avoid';
    else action = 'sell';
  } else {
    action = currentPrice !== null && currentPrice >= high * 0.995 ? 'reduce' : 'watch';
  }
  if (summaryAction && actionDirection(summaryAction) === direction) {
    action = summaryAction;
  }

  const trendLabel = direction === 'bullish'
    ? close >= open
      ? '低开走强 / 收在高位'
      : '高开回落后仍偏多'
    : direction === 'bearish'
      ? close <= open
        ? '高开走弱 / 收在低位'
        : '低开反弹但收盘仍偏空'
      : '区间震荡 / 方向不强';
  const confidenceLabel = confidence === null
    ? '未提供'
    : confidence >= 70
      ? '高'
      : confidence >= 50
        ? '中'
        : '低';
  const actionReason = action === 'buy'
    ? '现价接近四价预测低位，且模型收盘方向向上，适合分批低吸。'
    : action === 'add'
      ? '现价处于预测开盘附近，四价结构未破坏，可回踩加仓。'
      : action === 'hold'
        ? '四价方向偏多且现价仍在预测收盘之下，持仓观察、不追高。'
        : action === 'reduce'
          ? '现价接近或高于模型反抽区，四价收盘方向偏弱，优先减仓。'
          : action === 'sell'
            ? '四价收盘低于锚定价且价格弱于预测开盘，按纪律卖出。'
            : action === 'avoid'
              ? '现价跌破预测低位，弱势结构延续，暂不参与。'
              : '现价接近预测上沿或方向不强，等待四价结构进一步确认。';
  const stop = parsePrice(input.strategy?.stopLoss) ?? low;
  const target = high;
  const position = action === 'buy' || action === 'add'
    ? confidence !== null && confidence >= 65
      ? '2-3 成，分批'
      : '1-2 成，试仓'
    : action === 'hold'
      ? '维持现有仓位'
      : action === 'reduce'
        ? '降至 1 成以下'
        : action === 'sell' || action === 'avoid'
          ? '0 成或清仓'
          : '0-1 成观察';
  const entryLabel = direction === 'bullish' ? '介入' : direction === 'bearish' ? '减仓区' : '观察区';
  const entryLow = direction === 'bullish'
    ? Math.min(low, open)
    : direction === 'bearish'
      ? Math.max(open, close)
      : Math.min(low, open);
  const entryHigh = direction === 'bullish'
    ? Math.max(low, Math.min(open, close))
    : direction === 'bearish'
      ? high
      : Math.max(high, open);
  const entry = direction === 'bullish'
    ? `优先 ${entryLow.toFixed(2)} ~ ${entryHigh.toFixed(2)} 分批；高于 ${high.toFixed(2)} 不追`
    : direction === 'bearish'
      ? `不新开仓；反弹 ${entryLow.toFixed(2)} ~ ${entryHigh.toFixed(2)} 分批减仓`
      : `等待站稳 ${open.toFixed(2)} 或回踩 ${low.toFixed(2)} 后再确认`;
  const exit = direction === 'bullish'
    ? `接近 ${target.toFixed(2)} 分批止盈；跌破 ${Math.min(stop, low).toFixed(2)} 离场`
    : direction === 'bearish'
      ? `跌破 ${Math.min(stop, low).toFixed(2)} 继续离场；反抽 ${high.toFixed(2)} 附近减仓`
      : `下破 ${low.toFixed(2)} 离场；上沿 ${high.toFixed(2)} 不追`;
  const thesis = [
    `目标日 ${prediction.targetDate || '下一交易日'} 四价：开 ${open.toFixed(2)}、高 ${high.toFixed(2)}、低 ${low.toFixed(2)}、收 ${close.toFixed(2)}`,
    expectedClosePct !== null ? `收盘较锚定 ${expectedClosePct > 0 ? '+' : ''}${expectedClosePct.toFixed(2)}%` : '',
    `收盘位于预测区间 ${closePositionPct.toFixed(0)}%`,
    `方向${directionLabel}`,
    probUp !== null ? `模型上涨概率 ${probUp.toFixed(1)}%` : '模型未提供上涨概率',
    confidence !== null ? `置信度 ${confidence.toFixed(0)}%` : '',
  ].filter(Boolean).join('；') + '。';

  const radar: FourPriceRadarItem[] = [
    {
      key: 'close_direction',
      label: '收盘方向',
      score: Math.round(clamp(50 + (expectedClosePct ?? 0) * 9)),
      value: expectedClosePct !== null ? `${expectedClosePct > 0 ? '+' : ''}${expectedClosePct.toFixed(2)}%` : '--',
      summary: '预测收盘相对锚定收盘的方向强度',
    },
    {
      key: 'open_gap',
      label: '开盘缺口',
      score: Math.round(clamp(50 + (openGapPct ?? 0) * 10)),
      value: openGapPct !== null ? `${openGapPct > 0 ? '+' : ''}${openGapPct.toFixed(2)}%` : '--',
      summary: '预测开盘相对锚定收盘的承接强弱',
    },
    {
      key: 'upside_room',
      label: '上行空间',
      score: Math.round(clamp(50 + (upRoomPct ?? 0) * 7)),
      value: upRoomPct !== null ? `${upRoomPct > 0 ? '+' : ''}${upRoomPct.toFixed(2)}%` : '--',
      summary: '预测最高价相对当前价的上行空间',
    },
    {
      key: 'downside_control',
      label: '下行控制',
      score: Math.round(clamp(100 - Math.abs(Math.min(0, downRiskPct ?? 0)) * 10)),
      value: downRiskPct !== null ? `${downRiskPct.toFixed(2)}%` : '--',
      summary: '预测最低价相对当前价的下行暴露，越高表示风险越小',
    },
    {
      key: 'close_position',
      label: '收盘位置',
      score: Math.round(clamp(closePositionPct)),
      value: `${closePositionPct.toFixed(0)}%`,
      summary: '预测收盘在预测高低区间中的位置',
    },
    {
      key: 'range_control',
      label: '区间收敛',
      score: rangeWidthPct !== null ? Math.round(clamp(100 - rangeWidthPct * 9)) : null,
      value: rangeWidthPct !== null ? `${rangeWidthPct.toFixed(2)}%` : '--',
      summary: '四价区间越窄，模型波动约束越强',
    },
    {
      key: 'probability',
      label: '模型概率',
      score: probUp !== null ? Math.round(clamp(probUp)) : null,
      value: probUp !== null ? `${probUp.toFixed(1)}%` : '--',
      summary: '模型估计的上涨概率，不代表确定性收益',
    },
    {
      key: 'confidence',
      label: '模型置信',
      score: confidence !== null ? Math.round(clamp(confidence)) : null,
      value: confidence !== null ? `${confidence.toFixed(0)}%` : '--',
      summary: '四价模型对本次预测的置信程度',
    },
  ];

  const basis = [
    `开盘 ${open.toFixed(2)}，较锚定收盘 ${openGapPct !== null ? `${openGapPct > 0 ? '+' : ''}${openGapPct.toFixed(2)}%` : '--'}`,
    `最高 ${high.toFixed(2)} / 最低 ${low.toFixed(2)}，区间宽度 ${rangeWidthPct !== null ? `${rangeWidthPct.toFixed(2)}%` : '--'}`,
    `收盘 ${close.toFixed(2)}，位于区间 ${closePositionPct.toFixed(0)}%，较锚定 ${expectedClosePct !== null ? `${expectedClosePct > 0 ? '+' : ''}${expectedClosePct.toFixed(2)}%` : '--'}`,
    probUp !== null ? `模型上涨概率 ${probUp.toFixed(1)}%，仅作估计值` : '模型未给出上涨概率，按缺失处理',
    `四价来源：${prediction.note || (prediction.source === 'engine' ? '确定性引擎' : '模型面板')}`,
  ];

  const isPrior = prediction.source === 'listing-prior';
  const riskWarnings = [
    ...(isPrior ? ['新股上市不足 30 日，四价来自同板块同阶段的统计先验，仅供观察，不构成交易依据'] : []),
    ...(rangeWidthPct !== null && rangeWidthPct >= 8 ? [`四价区间宽度 ${rangeWidthPct.toFixed(1)}%，波动风险偏高`] : []),
    ...(probUp === null ? ['模型未提供上涨概率'] : []),
    ...(probUp !== null && probUp < 40 ? [`模型上涨概率仅 ${probUp.toFixed(1)}%`] : []),
    ...(confidence !== null && confidence < 50 ? [`模型置信度仅 ${confidence.toFixed(0)}%`] : []),
    ...(dataQualityScore !== null && dataQualityScore < 60 ? [`数据质量 ${dataQualityScore.toFixed(0)} 分`] : []),
  ];
  const limitations = [
    `目标交易日：${prediction.targetDate || '--'}；锚定交易日：${prediction.asOfDate || '--'}`,
    isPrior
      ? `新股统计先验：上市第 ${prediction.priorMeta?.age ?? '--'} 个交易日、同阶段样本 ${prediction.priorMeta?.sample ?? '--'}，不参与定级与交易信号`
      : prediction.source === 'engine'
        ? '确定性引擎档；综合分可用时由该四价与量化快照补评，不调用 Kronos'
        : '四价来自模型面板，概率为估计值',
  ];

  return {
    available: true,
    source: prediction.source || 'engine',
    sourceLabel: prediction.source === 'panel'
      ? '模型面板'
      : prediction.source === 'engine'
        ? '确定性引擎'
        : prediction.source === 'listing-prior'
          ? '新股统计先验'
          : '四价模型',
    asOfDate: prediction.asOfDate || null,
    targetDate: prediction.targetDate || null,
    open,
    high,
    low,
    close,
    prevClose,
    currentPrice,
    probUp,
    confidence,
    dataQualityScore,
    expectedClosePct,
    actionClosePct,
    openGapPct,
    upRoomPct,
    downRiskPct,
    rangeWidthPct,
    closePositionPct,
    direction,
    directionLabel,
    sentimentScore,
    sentimentLabel,
    action,
    actionLabel: ACTION_LABELS[action],
    actionReason,
    trendLabel,
    confidenceLabel,
    position,
    entryLabel,
    entry,
    exit,
    entryLow: round(entryLow, 2),
    entryHigh: round(entryHigh, 2),
    targetPrice: round(target, 2),
    stopLoss: round(Math.min(stop, low), 2),
    thesis,
    basis,
    radar,
    riskWarnings,
    limitations,
  };
}
