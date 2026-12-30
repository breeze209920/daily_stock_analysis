import React from 'react';
import { Badge, Button, Tooltip } from '../common';
import type { StockBarItem as StockBarItemType } from '../../types/analysis';
import { getSentimentColor } from '../../types/analysis';
import { buildDecisionActionLabelMap, getDecisionActionLabel } from '../../utils/decisionAction';
import { formatDateTime } from '../../utils/format';
import { getMarketPhaseSummaryLabel } from '../../utils/marketPhase';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import type { RealtimeQuote, ChipDistributionInfo } from '../../api/kline';
import type { ValueAssessment } from '../../api/valueAssessment';
import type { EngineSignalItem } from '../../api/stocks';
import type { TrendForecastItem, DividendOpportunityItem } from '../../api/stockForecast';
import { motion } from 'framer-motion';
import { calcCES, reconcileForecastTrend } from '../../utils/compositeSignal';
import { buildPredictionQuote, isUsablePrediction } from '../../utils/predictionBasis';
import { resolveStopLoss, resolveT0Opportunity } from '../../utils/stockBarSignals';
import { DEFAULT_ALERT_PREFS } from '../../utils/alertPrefs';
import { isQuoteStale } from '../../utils/realtime';
import {
  changePctOf,
  describeOhlcIssues,
  lowToClosePct,
  normalizeOhlc,
  toFiniteNumber,
  toFinitePrice,
} from '../../utils/predictionOhlc';
import { IntradayMiniChart } from '../charts/IntradayMiniChart';
import type { MA5StrategyResult } from '../../utils/ma5Strategy';
import type { TechIndicatorSnapshot } from '../../hooks/useStockBarTechnicalData';
import { StockCategoryTag } from '../category/StockCategoryTag';
import type { StockCategoryTag as StockCategoryTagType, StockCategoryItem } from '../../types/stockCategory';
import { resolveStockCategoryTag } from '../../utils/stockCategoryHelper';
import { CallAuctionBadge } from '../auction/CallAuctionBadge';
import type { CallAuctionEvaluation } from '../../types/callAuction';
import type { YouziOverviewItem } from '../../api/youzi';
import type { JiayiPrediction } from '../../api/jiayiScore';
import { StockBarPeopleSignal } from './StockBarPeopleSignal';
import { useStockPoolStore } from '../../stores/stockPoolStore';
import { normalizeT0Code, useT0Store } from '../../stores/t0Store';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

/** 五维评估因子说明：评分 = 五维加权（趋势25%/动量20%/位置20%/量能15%/市场20%） */
const FACTOR_KEYS = ['trend', 'momentum', 'position', 'volume', 'market'] as const;
type FactorKey = typeof FACTOR_KEYS[number];

/** OHLC 单元格红绿：以昨收为基准（A 股口径：涨红跌绿），与 T+0 监控矩阵一致。 */
function ohlcPointTone(value: number | null | undefined, base: number | null | undefined): string {
  if (value == null || base == null || base <= 0) return 'text-foreground';
  if (value > base) return 'text-danger';
  if (value < base) return 'text-success';
  return 'text-muted-text';
}

/** LC（低→收）百分比文案：正值带 + 号，缺失 / 非有限值显示 --。 */
function formatLcPct(pct: number | null): string {
  if (pct == null || !Number.isFinite(pct)) return '--';
  return `${pct > 0 ? '+' : ''}${pct.toFixed(2)}%`;
}

/** LC（低→收）百分比颜色：涨红跌绿，缺失弱化。 */
function lcTone(pct: number | null): string {
  if (pct == null || !Number.isFinite(pct)) return 'text-muted-text/60';
  if (pct > 0) return 'text-danger';
  if (pct < 0) return 'text-success';
  return 'text-muted-text';
}

const FACTOR_META: Record<FactorKey, { label: string; desc: string }> = {
  trend: { label: '趋势', desc: '均线多头排列、价格站上关键均线（权重 25%）' },
  momentum: { label: '动量', desc: '5/20/60 日收益健康，非暴涨非深跌（权重 20%）' },
  position: { label: '位置', desc: 'RSI 健康区、贴近短期高位、距 60 日高点回撤可控（权重 20%）' },
  volume: { label: '量能', desc: '量比温和放量、换手适中、上涨放量（权重 15%）' },
  market: { label: '市场', desc: '大盘情绪配合（权重 20%）' },
};

/**
 * 卡片排版基线（统一留白体系）。
 *
 * 卡片内边距 10px → 区块间距 6px → 区块内行距 4px；
 * 所有次级信息块共用同一套圆角 / 描边 / 内边距 / 字号，
 * 避免逐块手写数值导致同类信息在不同卡片上厚度不一致。
 */
const CARD_BODY = 'flex min-w-0 flex-1 flex-col gap-1.5';
/** 次级信息块：指标、依据、建议、预测等「补充说明」统一外观 */
const CARD_INFO_BLOCK = 'flex flex-col gap-1 rounded-md border border-border/30 bg-black/[0.03] px-0 py-1 text-microToken leading-snug dark:bg-white/[0.04]';
/** 单行小字号信息行（meta / 标签）：统一横向间距与行距 */
const CARD_CHIP_ROW = 'flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-1 text-microToken leading-none';

/** 安全清洗显示名称或行业板块名称（消除 {'name': '乳品', 'code': '...'} 等原始字典字符串） */
function cleanDisplayName(raw: any, fallback = ''): string {
  if (!raw) return fallback;
  if (typeof raw === 'object') {
    return raw.name || raw.label || raw.title || fallback;
  }
  const str = String(raw).trim();
  if (str.startsWith('{') && (str.includes('name') || str.includes('label'))) {
    try {
      const parsed = JSON.parse(str.replace(/'/g, '"'));
      if (parsed && typeof parsed === 'object') {
        return parsed.name || parsed.label || parsed.title || fallback;
      }
    } catch {
      const match = str.match(/['"](?:name|label)['"]\s*:\s*['"]([^'"]+)['"]/);
      if (match && match[1]) {
        return match[1];
      }
    }
  }
  return str.replace(/^['"]+|['"]+$/g, '') || fallback;
}

/**
 * 是否处于 A 股集合竞价窗口（09:15–09:25 北京时间，仅工作日）。
 *
 * 卡面没有真实竞价量能数据源，竞价徽标只做形态推断；窗口外（收盘后、
 * 夜间、午休）必须隐藏，避免把推断结果当成实时竞价展示。
 */
function isCallAuctionWindow(now = new Date()): boolean {
  const beijing = new Date(now.toLocaleString('en-US', { timeZone: 'Asia/Shanghai' }));
  const day = beijing.getDay();
  if (day === 0 || day === 6) return false;
  const minutes = beijing.getHours() * 60 + beijing.getMinutes();
  return minutes >= 9 * 60 + 15 && minutes <= 9 * 60 + 25;
}

interface StockBarItemProps {
  item: StockBarItemType;
  isViewing: boolean;
  onClick: (recordId: number) => void;
  onDelete?: (stockCode: string) => void;
  onReanalyze?: (stockCode: string, stockName: string) => void;
  isDeleting?: boolean;
  isMarketReview?: boolean;
  quote?: RealtimeQuote;
  isQuoteLoading?: boolean;
  onLock?: (code: string, name: string) => void;
  isLocked?: boolean;
  onPin?: (code: string) => void;
  isPinned?: boolean;
  /** 持仓信息（成本价/数量/浮动盈亏%），有值则展示"持仓"徽章与盈亏 */
  lockedInfo?: { buyPrice: number; volume: number; profitPct: number; industry?: string } | null;
  /** 全局止损线（负数，%）：与顶部「触及止损」摘要共用同一阈值 */
  stopLossPct?: number;
  /** 点击持仓徽章打开持仓管理（加仓/减仓/清仓/目标价提醒） */
  onManage?: (code: string, name: string) => void;
  /** 个股价值时效评估（三档评级 + 持有/卖出信号） */
  assessment?: ValueAssessment | null;
  /** 本系统 K 线引擎日线多周期信号（引擎评分列） */
  engineSignal?: EngineSignalItem;
  /** 未来 3 天上涨趋势与期望涨幅预测 */
  forecast?: TrendForecastItem | null;
  /** 下一交易日固定预测四价（与「T+0 实时监控矩阵」同源，用于卡面预测 OHLC + 预LC） */
  prediction?: JiayiPrediction | null;
  /** 分红红利机会与权益获取条件 */
  dividend?: DividendOpportunityItem | null;
  /** MA5 五大规则策略结果（解决"无技术数据"：由父组件批量预取后传入） */
  strategy?: MA5StrategyResult | null;
  /** 筹码分布数据（解决"筹码数据暂缺"：由父组件批量预取后传入） */
  chip?: ChipDistributionInfo;
  /** 最新日线技术指标快照（MACD/RSI/KDJ，MA5 策略缺失时降级展示真实指标） */
  indicators?: TechIndicatorSnapshot | null;
  /** 股票分类标签数据 */
  categoryTag?: StockCategoryTagType | null;
  /** 系统可用分类体系列表 */
  categories?: StockCategoryItem[];
  /** 分类修改回调 */
  onCategoryChanged?: (newTag: StockCategoryTagType) => void;
  /** 游资席位、牛散与私募公开持仓线索 */
  youziSignal?: YouziOverviewItem | null;
  /** 「池↻更新」：一键把池里那份落成本账户历史（2026-10-17 用户诉求 ①） */
  onImportPoolNewer?: (stockCode: string) => void;
  /**
   * 该票当前的分析任务进度（0~100）。有值时卡面显示「分析中 N%」小条 ——
   * 用户从「重跑」提交后不用去控制台找进度（2026-10-17 用户诉求 ①）。
   */
  taskProgress?: number | null;
}

export const StockBarItemComponent: React.FC<StockBarItemProps> = React.memo(({
  item,
  isViewing,
  onClick,
  onDelete,
  onReanalyze,
  isDeleting = false,
  isMarketReview = false,
  quote,
  isQuoteLoading = false,
  onLock,
  isLocked = false,
  onPin,
  isPinned = false,
  lockedInfo = null,
  stopLossPct = DEFAULT_ALERT_PREFS.stopLossPct,
  onManage,
  assessment = null,
  engineSignal,
  forecast = null,
  prediction = null,
  dividend = null,
  strategy = null,
  chip = undefined,
  indicators = null,
  categoryTag = null,
  categories,
  onCategoryChanged,
  youziSignal = null,
  onImportPoolNewer,
  taskProgress = null,
}) => {

  const { language, t } = useUiLanguage();
  // T+0 盯盘开关：加入/移出监控矩阵，加入时顺带把首页矩阵滚动到可视区
  const t0Watchlist = useT0Store((state) => state.t0Watchlist);
  const toggleT0 = useT0Store((state) => state.toggleT0);
  const markT0Nav = useStockPoolStore((state) => state.markT0Nav);
  const t0Watched = React.useMemo(
    () => t0Watchlist.includes(normalizeT0Code(item.stockCode)),
    [item.stockCode, t0Watchlist],
  );
  const handleT0Toggle = React.useCallback(() => {
    toggleT0(item.stockCode);
    if (!t0Watched) {
      markT0Nav();
    }
  }, [item.stockCode, markT0Nav, t0Watched, toggleT0]);

  // 预测 / 实时 OHLC + LC（低→收）：与「T+0 实时监控矩阵」同一口径。
  // 预测取下一交易日固定评分快照；实时「收」盘中为最新价，收盘后为当日收盘。
  // 降级预测（新股统计先验）不参与任何判定，卡面也不展示，避免「看到的预测」与
  // 「参与 CES/做T/止损判定的行情」不是同一份数据。
  const usablePrediction = isUsablePrediction(prediction) ? prediction : null;
  // 出库后的最后一道展示校验：非有限/非正价格显示 --，并修正高低价与实体矛盾，
  // 避免历史快照或降级档把 NaN / Infinity / 倒挂区间直接画到卡面。
  const predictionOhlc = React.useMemo(
    () => normalizeOhlc(usablePrediction, usablePrediction?.prevClose),
    [usablePrediction],
  );
  const dayOhlc = React.useMemo(
    () => normalizeOhlc(
      { open: quote?.open, high: quote?.high, low: quote?.low, close: quote?.price },
      quote?.prevClose,
      { maxDeviationPct: 0 },
    ),
    [quote],
  );
  const predOhlcPoints = [
    { key: 'open', label: 'O', value: predictionOhlc.open },
    { key: 'high', label: 'H', value: predictionOhlc.high },
    { key: 'low', label: 'L', value: predictionOhlc.low },
    { key: 'close', label: 'C', value: predictionOhlc.close },
  ];
  const hasPredOhlc = predictionOhlc.hasAny;
  const predLcPct = lowToClosePct(predictionOhlc.low, predictionOhlc.close);
  const dayOhlcPoints = [
    { key: 'open', label: 'O', value: dayOhlc.open },
    { key: 'high', label: 'H', value: dayOhlc.high },
    { key: 'low', label: 'L', value: dayOhlc.low },
    { key: 'close', label: 'C', value: dayOhlc.close },
  ];
  const hasDayOhlc = dayOhlc.hasAny;
  const dayLcPct = lowToClosePct(dayOhlc.low, dayOhlc.close);
  // 只有盘中 isTrading=true 时 quote.price 才是现价；盘前/休市/收盘后它是最近交易日收盘价。
  const isLiveQuote = quote?.isTrading === true;
  const snapshotHint = `非交易时段最近交易日快照（收=${quote?.tradeDate || '最近交易日'} 收盘价，不是现价）；LC = 当日最低 → 收盘`;
  // 预测与实时各占一组两行：OHLC 独占一行，下一行是「预/实 + LC」；
  // 两行都展示，便于上下对照预测价与实时价。
  const ohlcRows = [
    {
      key: 'pred',
      label: uiText('stockBar.ohlcPred'),
      hint: [
        `${uiText('stockBar.ohlcPredHint')}${usablePrediction?.targetDate ? ` · ${usablePrediction.targetDate}` : ''}`,
        describeOhlcIssues(predictionOhlc.issues),
        predictionOhlc.issues.includes('partial') ? '四价不完整，缺失值显示 --' : '',
      ].filter(Boolean).join('；'),
      points: predOhlcPoints,
      base: usablePrediction?.prevClose ?? null,
      pct: predLcPct,
      accent: true,
      visible: hasPredOhlc,
      anomalous: predictionOhlc.anomalous,
    },
    {
      key: 'day',
      label: isLiveQuote ? uiText('stockBar.ohlcDay') : '近',
      hint: [
        isLiveQuote ? uiText('stockBar.ohlcDayHint') : snapshotHint,
        describeOhlcIssues(dayOhlc.issues),
      ].filter(Boolean).join('；'),
      points: dayOhlcPoints,
      base: quote?.prevClose ?? null,
      pct: dayLcPct,
      accent: false,
      visible: hasDayOhlc,
      anomalous: dayOhlc.anomalous,
    },
  ];
  // 实时报价同样过一遍有限性校验：非数/非正价格显示 --，缺失涨跌幅时用现价与昨收推导。
  const quotePrice = toFinitePrice(quote?.price);
  const quoteChangePct = toFiniteNumber(quote?.changePct) ?? changePctOf(quotePrice, quote?.prevClose);
  // 只有「字段存在但不是有效价格」才算行情异常；字段整体缺失按加载中/无行情处理。
  const quotePriceInvalid = quote != null
    && quote.price !== undefined
    && quote.price !== null
    && quotePrice === null;
  // 悬停预取：池条目预取公共池那份报告（按代码），本账户记录预取历史详情（按 recordId）
  const prefetchItem = React.useCallback(() => {
    const store = useStockPoolStore.getState();
    if (item.poolOnly) {
      store.prefetchPoolReport(item.stockCode);
      return;
    }
    store.prefetchHistoryDetail(item.id);
  }, [item.id, item.poolOnly, item.stockCode]);
  const scoreColor =
    assessment?.rating === 'high' ? 'text-emerald-400'
    : assessment?.rating === 'medium' ? 'text-amber-400/80'
    : 'text-red-400/80';
  const sentimentScore = typeof item.sentimentScore === 'number' ? item.sentimentScore : null;
  const sentimentColor = sentimentScore !== null ? getSentimentColor(sentimentScore) : null;
  const stockName = cleanDisplayName(item.stockName, item.stockCode);
  const actionLabels = React.useMemo(() => buildDecisionActionLabelMap(t), [t]);
  const operationLabel = React.useMemo(() => getDecisionActionLabel(
    item.action,
    item.actionLabel,
    item.operationAdvice,
    t('history.sentiment'),
    actionLabels,
  ), [item.action, item.actionLabel, item.operationAdvice, t, actionLabels]);
  const phaseLabel = getMarketPhaseSummaryLabel(item.marketPhaseSummary, language)
    ?.replace(/^市场阶段[：:]\s*|^Market phase:\s*/i, '');

  // ── CES 综合入场评分（预测口径：与顶部「预测盯盘」统计、卡片预测四价同源）
  // 有可用预测四价时按预测收盘 / 预测高低开判定，缺预测时回落到实时行情
  const signalQuote = React.useMemo(
    () => buildPredictionQuote(quote, usablePrediction) ?? quote ?? null,
    [quote, usablePrediction],
  );
  const ces = React.useMemo(() => {
    return item.action ? calcCES({
      action: item.action,
      engineAction: engineSignal?.action,
      reportTime: item.lastAnalysisTime ?? undefined,
      strategy: strategy ?? null,    // 由父组件批量预取传入，非 null 时使用真实 MA5 形态
      indicators: indicators ?? undefined, // MA5 缺失时用 MACD/RSI/KDJ 真实数值降级
      currentPrice: signalQuote?.price,
      changePct: signalQuote?.changePct,
      volumeRatio: signalQuote?.volumeRatio,
      chip: chip,                    // 由父组件批量预取传入，有值时使用真实筹码分布
      high: signalQuote?.high,
      low: signalQuote?.low,
      open: signalQuote?.open,
    }) : null;
  }, [item.action, item.lastAnalysisTime, signalQuote, strategy, chip, indicators, engineSignal?.action]);

  // 角标文字：评分 + 结论（精简版）
  const verdictShortMap: Record<string, string> = {
    prime_entry: '⚡优质入场',
    entry_ok:    '✅可入场',
    conditional: '🟡条件入场',
    standby:     '🟠暂缓',
    avoid:       '🔴回避',
  };
  const finalOperationLabel = ces
    ? `${verdictShortMap[ces.verdict] ?? ces.verdictLabel} ${ces.score}`
    : (operationLabel ?? '');
  const finalBadgeColor = ces?.color ?? sentimentColor;
  const isExtreme = !!ces;
  const haloColor = ces?.haloColor ?? '';

  // ── 实时做T信号（与顶部「做T信号」摘要共用同一判定与口径） ──
  const t0Opportunity = React.useMemo(
    () => resolveT0Opportunity({ quote, prediction: usablePrediction }),
    [quote, usablePrediction],
  );
  const t0Signal = t0Opportunity.signal;
  // 引擎评分列配色：≥62 看多红 / ≤38 看空绿 / 其余中性琥珀（与盯盘卡片一致）
  const engineScoreClass = engineSignal?.score != null
    ? engineSignal.score >= 62
      ? 'text-danger bg-danger/10 ring-danger/25'
      : engineSignal.score <= 38
        ? 'text-success bg-success/10 ring-success/25'
        : 'text-amber-400 bg-amber-500/10 ring-amber-500/25'
    : '';

  // ── 市场状态 + 交易日（开市状态才展示开盘信息，保证时效性） ──
  const marketPhaseLabel = (() => {
    if (!quote) return '';
    if (quote.isTrading) return '开市中';
    if (quote.marketPhase === 'premarket') return '盘前';
    if (quote.marketPhase === 'lunch_break') return '午间休市';
    if (quote.marketPhase === 'postmarket') return '已收盘';
    if (quote.marketPhase === 'non_trading') return '休市';
    return '未开市';
  })();

  // ── 技术指标（MACD/RSI/KDJ）与筹码详情展示文本 ──
  const techIndicatorText = React.useMemo(() => {
    if (!indicators) return '';
    const parts: string[] = [];
    if (indicators.macdDIF != null && indicators.macdDEA != null) {
      parts.push(indicators.macdDIF > indicators.macdDEA ? 'MACD金叉' : 'MACD死叉');
    }
    if (indicators.rsi != null) parts.push(`RSI${indicators.rsi.toFixed(0)}`);
    if (indicators.kdjK != null && indicators.kdjD != null) {
      parts.push(indicators.kdjK > indicators.kdjD ? 'KDJ金叉' : 'KDJ死叉');
      parts.push(`K${indicators.kdjK.toFixed(0)}`);
    }
    return parts.join(' ');
  }, [indicators]);

  const chipDetailText = React.useMemo(() => {
    if (!chip?.avgCost) return '';
    const parts = [`均成本${chip.avgCost.toFixed(2)}`];
    if (chip.profitRatio != null) parts.push(`获利${(chip.profitRatio * 100).toFixed(0)}%`);
    if (chip.concentration90 != null) parts.push(`集中${(chip.concentration90 * 100).toFixed(1)}%`);
    if (chip.mainForceTrend === 'accumulating') parts.push('主力吸筹');
    else if (chip.mainForceTrend === 'distributing') parts.push('主力派发');
    // 日线样本偏少时给出显式提示，避免把粗估当成精确筹码
    if (/样本偏少|精度有限/.test(chip.mainForceDesc ?? '')) parts.push('⚠样本少');
    return parts.join(' ');
  }, [chip]);

  const coherenceTooltip = ces?.coherenceNotes?.length
    ? (
      <div className="max-w-[260px] space-y-1 text-labelToken leading-snug">
        <div className="font-bold text-primary">{uiText('auto.components.1513')}</div>
        {ces.coherenceNotes.map((note) => (
          <div key={note} className="text-secondary-text">• {note}</div>
        ))}
      </div>
    )
    : null;

  // ── 止损位：全局止损线（默认 -5%，与顶部摘要同一阈值与参考价） ──
  const stopState = resolveStopLoss({
    buyPrice: lockedInfo?.buyPrice,
    quote,
    prediction: usablePrediction,
    stopLossPct,
  });
  const stopPrice = stopState.stopPrice;
  const stopTriggered = stopState.triggered;
  // 逼近止损：未击穿但当前价距止损位不足 2% → 黄色预警
  const stopDistancePct = stopState.distancePct;

  // ── 早盘集合竞价量能形态智能量化与推断 ──
  const callAuctionEvaluation = React.useMemo<CallAuctionEvaluation | null>(() => {
    if (isMarketReview) return null;
    // 卡面没有真实竞价量能数据源：只在 09:15–09:25 窗口做形态推断，
    // 收盘后 / 夜间 / 午休一律不展示，避免把推断结果当成实时竞价数据。
    if (!isCallAuctionWindow()) return null;
    const changePct = quote?.changePct ?? 0;
    const volRatio = quote?.volumeRatio ?? 1.0;

    let pCode = 'neutral_auction';
    let pLabel = '⚖️ 常规均衡竞价';
    let pType = 'neutral';
    let pScore = 0;
    let recLabel = '多空均衡·开盘观察';
    let reason = '9:15~9:25 竞价多空双方相对均衡，建议观察开盘分时承接';

    if (changePct >= 9.5) {
      pCode = 'limit_up_auction';
      pLabel = '🔥 涨停抢筹竞价';
      pType = 'bullish';
      pScore = 25;
      recLabel = '极强进攻·抢筹入场';
      reason = '涨幅接近涨停，竞价形态偏抢筹；未接入实时竞价量能，仅作形态参考';
    } else if (changePct >= 2.0 && volRatio >= 1.5) {
      pCode = 'steady_growth_auction';
      pLabel = '🚀 量能稳增形态';
      pType = 'bullish';
      pScore = 18;
      recLabel = '突破买入·逢低加仓';
      reason = '涨幅与量比同步走强，竞价形态偏进攻；未接入实时竞价量能，仅作形态参考';
    } else if (changePct <= -2.0 && volRatio >= 1.5) {
      pCode = 'sell_dump_auction';
      pLabel = '⛔ 卖单暴增防守';
      pType = 'bearish';
      pScore = -30;
      recLabel = '严禁入场·一票否决';
      reason = '跌幅与量比同步走弱，竞价形态偏防守；未接入实时竞价量能，仅作形态参考';
    } else if (changePct > 1.5 && volRatio < 0.9) {
      pCode = 'bull_trap_auction';
      pLabel = '⚠️ 高位诱多陷阱';
      pType = 'bearish';
      pScore = -25;
      recLabel = '严禁追高·防御观望';
      reason = '涨幅偏高但量比不足，竞价形态偏诱多；未接入实时竞价量能，仅作形态参考';
    } else if (changePct < 0 && volRatio <= 0.6) {
      pCode = 'washout_shakeout';
      pLabel = '🛡️ 缩量洗盘诱空';
      pType = 'bullish';
      pScore = 12;
      recLabel = '逢低潜伏·分批低吸';
      reason = '小幅下跌且量比萎缩，竞价形态偏洗盘；未接入实时竞价量能，仅作形态参考';
    }

    return {
      stock_code: item.stockCode,
      pattern_code: pCode,
      pattern_name: pLabel,
      pattern_label: pLabel,
      pattern_type: pType,
      auction_score: pScore,
      entry_weight: 0.85,
      entry_recommendation: 'observe',
      recommendation_label: recLabel,
      // 无真实竞价量能：占位为 0，由 CallAuctionBadge 在 is_fallback 时整块隐藏
      matched_volume: 0,
      unmatched_buy_volume: 0,
      unmatched_sell_volume: 0,
      phase2_ratio: 0,
      buy_pressure_ratio: 0,
      auction_turnover_rate: quote?.turnoverRate ?? 0,
      reason,
      evaluated_at: new Date().toISOString(),
      is_live_auction: false,
      is_fallback: true,
      data_source: 'inferred',
      data_warnings: ['该形态由涨跌幅与量比推断，不含实时竞价量能；量能明细已隐藏。'],
    };
  }, [isMarketReview, quote, item.stockCode]);
  const stopNear = !stopTriggered && stopDistancePct != null && stopDistancePct >= 0 && stopDistancePct <= 2;
  const stopCutAdvice = stopPrice != null
    ? `已跌破止损位 ${stopPrice.toFixed(2)}：建议当日反弹减仓 50%，剩余仓位若再破日内低点则清仓离场，避免深套。`
    : '';

  const displayIndustry = cleanDisplayName(lockedInfo?.industry || item.industry, '');

  // ── 100% 全覆盖板块类别解析（标签 > 行业 > 智能规则兜底） ──
  const resolvedCategoryTag = React.useMemo(() => {
    if (isMarketReview) return null;
    return resolveStockCategoryTag({
      stockCode: item.stockCode,
      stockName: stockName,
      industry: displayIndustry,
      categoryTag: categoryTag,
      categories: categories,
    });
  }, [isMarketReview, item.stockCode, stockName, displayIndustry, categoryTag, categories]);

  // 辅助标签（照搬/重跑、评级变化、数据陈旧）单独成行，避免挤占名称与代码的宽度
  const hasAuxTags = !isMarketReview && (
    (!item.poolOnly && !!item.poolNewerAt)
    || assessment?.change_direction === 'upgrade'
    || assessment?.change_direction === 'downgrade'
    || !!(assessment?.stale && assessment.rating)
  );

  const decisionBadge = isMarketReview ? (
    <Badge
      variant="default"
      size="sm"
      className="shrink-0 whitespace-nowrap text-caption font-semibold leading-none shadow-none"
      style={{
        color: palette('orange-05'),
        borderColor: 'rgba(245,158,11,0.3)',
        backgroundColor: 'rgba(245,158,11,0.1)',
      }}
    >
      {t('stockBar.market')}
    </Badge>
  ) : finalBadgeColor ? (
    <Badge
      variant="default"
      size="sm"
      className="home-history-sentiment-badge shrink-0 whitespace-nowrap text-caption font-semibold leading-none shadow-none transition-opacity duration-200 group-hover/item:opacity-0"
      style={{
        color: finalBadgeColor,
        borderColor: `${finalBadgeColor}40`,
        backgroundColor: `${finalBadgeColor}15`,
      }}
    >
      {finalOperationLabel}
    </Badge>
  ) : null;

  /**
   * 卡片操作条（固定到前排 / 重新分析 / 标记买入 / 删除）。
   *
   * 排版约定：放在 meta 页脚行的**保留槽位**里（常驻占位、悬停显现），
   * 不再用绝对定位悬浮，因此不会遮挡任何文字与按钮。
   */
  const hasCardActions = Boolean(
    (onPin && !isMarketReview)
    || (onReanalyze && !isMarketReview)
    || (onLock && !isMarketReview)
    || (onDelete && !item.poolOnly),
  );
  const cardActions = hasCardActions ? (
    <div
      className="pointer-events-none flex shrink-0 flex-row items-center justify-end gap-0.5 rounded-md border border-white/10 bg-background/85 px-0.5 py-0.5 opacity-0 shadow-sm shadow-black/5 backdrop-blur-md transition-opacity group-hover/item:pointer-events-auto group-hover/item:opacity-100 focus-within:pointer-events-auto focus-within:opacity-100"
      data-testid="stock-bar-actions"
    >
      {onPin && !isMarketReview && (
        <Tooltip content={isPinned ? uiText('auto.components.2064') : uiText('auto.components.2555')}>
          <span className="inline-flex">
            <Button
              variant="ghost"
              size="xsm"
              onClick={(e) => {
                e.stopPropagation();
                onPin(item.stockCode);
              }}
              disabled={isDeleting}
              className={`h-4 w-4 p-0 flex items-center justify-center shrink-0 transition-all duration-300 ${isPinned ? 'scale-110' : 'text-muted-text hover:scale-110'}`}
              style={isPinned ? { color: palette('blue-31'), filter: 'drop-shadow(0 0 6px rgba(59,130,246,0.8))' } : undefined}
              aria-label={isPinned ? uiText('auto.components.2064') : uiText('auto.components.2555')}
            >
              <svg className="h-3 w-3" fill={isPinned ? "currentColor" : "none"} stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={isPinned ? 1 : 2} d="M5 5a2 2 0 012-2h10a2 2 0 012 2v16l-7-3.5L5 21V5z" />
              </svg>
            </Button>
          </span>
        </Tooltip>
      )}
      {onReanalyze && !isMarketReview && (
        <Tooltip content={uiText('auto.components.1522')}>
          <span className="inline-flex">
            <Button
              variant="ghost"
              size="xsm"
              onClick={(e) => {
                e.stopPropagation();
                onReanalyze(item.stockCode, stockName);
              }}
              disabled={isDeleting}
              className="h-4 w-4 p-0 flex items-center justify-center shrink-0"
              aria-label={`重新分析 ${stockName}`}
            >
              <svg className="h-3 w-3 text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
              </svg>
            </Button>
          </span>
        </Tooltip>
      )}
      {onLock && !isMarketReview && (
        <Tooltip content={isLocked ? uiText('auto.components.2556') : uiText('auto.components.2557')}>
          <span className="inline-flex">
            <Button
              variant="ghost"
              size="xsm"
              onClick={(e) => {
                e.stopPropagation();
                onLock(item.stockCode, item.stockName || item.stockCode);
              }}
              disabled={isDeleting}
              className={`h-4 w-4 p-0 flex items-center justify-center shrink-0 transition-all duration-300 ${isLocked ? 'scale-110' : 'text-muted-text hover:scale-110'}`}
              style={isLocked ? { color: palette('orange-05'), filter: 'drop-shadow(0 0 6px rgba(245,158,11,0.8))' } : undefined}
              aria-label={`标记买入 ${item.stockName || item.stockCode}`}
            >
              <svg className="h-3 w-3" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                {isLocked ? (
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z" />
                ) : (
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M8 11V7a4 4 0 118 0m-4 8v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2z" />
                )}
              </svg>
            </Button>
          </span>
        </Tooltip>
      )}
      {/* 池条目里没有本账户的记录可删（删也只是删自己那份），直接不给删除入口 */}
      {onDelete && !item.poolOnly && (
        <Button
          variant="ghost"
          size="xsm"
          onClick={(e) => {
            e.stopPropagation();
            onDelete(item.stockCode);
          }}
          disabled={isDeleting}
          className="h-4 w-4 p-0 flex items-center justify-center shrink-0"
          aria-label={t('history.deleteRecord', { name: item.stockName || item.stockCode })}
        >
          <svg className="h-3 w-3 text-danger" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
          </svg>
        </Button>
      )}
    </div>
  ) : null;

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => onClick(item.id)}
      // 悬停/触摸即预取：真正点开时直接命中缓存，做到"秒开"。
      // 池条目（本账户没有这条记录，`/history/{id}` 必然 404）改预取公共池那份。
      onMouseEnter={prefetchItem}
      onTouchStart={prefetchItem}
      onFocus={prefetchItem}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onClick(item.id);
        }
      }}
      aria-label={t('history.itemAria', { name: stockName, code: item.stockCode })}
      className={`home-history-item w-full min-w-0 flex-1 text-left py-2.5 pr-2 group/item transition-all duration-300 ${
        isViewing ? 'home-history-item-selected' : ''
      } ${
        stopTriggered ? 'ring-1 ring-danger/40 border-danger/30 bg-danger/[0.03]' : stopNear ? 'ring-1 ring-amber-400/25 border-amber-400/20' : ''
      } ${
        isPinned ? 'ring-1 ring-blue-500/50 border-blue-500/30 bg-blue-500/[0.04] relative z-10' : ''
      }`}
      style={isPinned ? { boxShadow: '0 0 15px rgba(59,130,246,0.15)' } : undefined}
    >
      <div className="relative z-10 flex items-start gap-1">
        {isMarketReview ? (
          <div className="mt-0.5 h-5 w-1 rounded-full flex-shrink-0 bg-amber-400" style={{ boxShadow: '0 0 12px rgba(251,191,36,0.4)' }} />
        ) : isExtreme ? (
          <div className="relative mt-0.5 h-5 w-1 flex-shrink-0">
            <motion.div
              className="absolute inset-0 rounded-full"
              style={{ backgroundColor: finalBadgeColor! }}
              animate={{ boxShadow: [`0 0 0px 0px ${haloColor}`, `0 0 12px 4px ${haloColor}`, `0 0 0px 0px ${haloColor}`] }}
              transition={{ duration: 2, repeat: Infinity, ease: "easeInOut" }}
            />
          </div>
        ) : sentimentColor ? (
          <div
            className="mt-0.5 h-5 w-1 rounded-full flex-shrink-0"
            style={{
              backgroundColor: sentimentColor,
              boxShadow: `0 0 10px ${sentimentColor}40`,
            }}
          />
        ) : (
          <div className="mt-0.5 h-5 w-1 rounded-full flex-shrink-0 bg-subtle" />
        )}
        <div className={CARD_BODY}>
          {/* 第1行：股票名称 + 代码。名称/代码优先占满整行，状态类标签全部下移，避免被挤截断 */}
          <div className="flex min-w-0 items-center gap-2 transition-all">
            <div className="flex min-w-0 flex-1 items-center gap-2">
              <Tooltip content={stockName} className="min-w-0">
                <span className="block truncate text-lgToken font-bold text-foreground tracking-tight">
                  {stockName}
                </span>
              </Tooltip>
              {/* 「监」：固定紧跟股票名称，一键加入/移出 T+0 实时监控矩阵，加入后自动定位到矩阵 */}
              {!isMarketReview ? (
                <Tooltip
                  content={t0Watched ? uiText('stockBar.t0Remove') : uiText('stockBar.t0Add')}
                  className="shrink-0"
                >
                  <button
                    type="button"
                    data-testid="stock-bar-t0-toggle"
                    aria-label={t0Watched ? uiText('stockBar.t0Remove') : uiText('stockBar.t0Add')}
                    aria-pressed={t0Watched}
                    onClick={(e) => {
                      e.stopPropagation();
                      handleT0Toggle();
                    }}
                    className={`rounded-sm border px-1 py-px text-microToken font-bold leading-none transition-colors ${
                      t0Watched
                        ? 'border-amber-400/40 bg-amber-400/15 text-amber-400'
                        : 'border-white/15 bg-white/5 text-muted-text hover:border-amber-400/40 hover:text-amber-400'
                    }`}
                  >
                    {uiText('stockBar.t0Button')}
                  </button>
                </Tooltip>
              ) : null}
              <span className="shrink-0 text-xs font-mono font-medium text-secondary-text">
                {item.stockCode}
              </span>
              {item.poolOnly ? (
                <Tooltip content={uiText('auto.components.1514')}>
                  <span
                    data-testid="stock-bar-pool-badge"
                    className="shrink-0 rounded-sm border border-primary/30 bg-primary/10 px-1 py-px text-microToken font-medium leading-none text-primary"
                  >
                    {uiText('auto.components.1515')}
                  </span>
                </Tooltip>
              ) : null}
            </div>
          </div>

          {/* 分析任务进行中：卡面直接给进度，用户不用去控制台找（2026-07-17 用户诉求 ①） */}
          {typeof taskProgress === 'number' ? (
            <div className="flex items-center gap-1.5" data-testid="stock-bar-task-progress">
              <div className="h-1 flex-1 overflow-hidden rounded-full bg-subtle">
                <div
                  className="h-full rounded-full bg-primary transition-all duration-500"
                  style={{ width: `${Math.max(4, Math.min(100, taskProgress))}%` }}
                />
              </div>
              <span className="shrink-0 text-microToken font-medium tabular-nums text-primary">
                {uiText('auto.components.1521')} {Math.round(taskProgress)}%
              </span>
            </div>
          ) : null}

          {/* 第2行：实时价格（加大加粗） */}
          {!isMarketReview && (
            <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
              {quote ? (
                <span
                  className="inline-flex items-center gap-1 font-mono text-baseToken font-bold tracking-tight tabular-nums"
                  style={
                    quoteChangePct !== null && quoteChangePct !== 0
                      ? { color: quoteChangePct > 0 ? 'var(--home-price-up)' : 'var(--home-price-down)' }
                      : { color: 'hsl(var(--foreground))' }
                  }
                  data-tooltip={quotePriceInvalid
                    ? '行情价格缺失或非法，暂不可用'
                    : !isLiveQuote
                      ? `非交易时段无现价，显示 ${quote?.tradeDate || '最近交易日'} 收盘价`
                      : undefined}
                >
                  {!isLiveQuote ? (
                    <span
                      className="text-microToken font-medium text-muted-text"
                      data-testid="stock-bar-quote-basis"
                    >
                      收
                    </span>
                  ) : null}
                  <span data-testid="stock-bar-quote-price">{quotePrice !== null ? quotePrice.toFixed(2) : '--'}</span>
                  <span className="text-smToken" data-testid="stock-bar-quote-change">
                    ({quoteChangePct !== null ? `${quoteChangePct > 0 ? '+' : ''}${quoteChangePct.toFixed(2)}%` : '--'})
                  </span>
                </span>
              ) : isQuoteLoading ? (
                <div className="h-[20px] w-[120px] animate-pulse rounded bg-border/40" />
              ) : (
                <span className="inline-block font-mono text-baseToken font-medium tracking-tight text-muted-foreground">--</span>
              )}
              {quotePriceInvalid && (
                <span
                  className="shrink-0 rounded border border-amber-500/30 bg-amber-500/10 px-1 py-0.5 text-microToken font-medium leading-none text-amber-500"
                  data-testid="stock-bar-quote-invalid"
                  data-tooltip="行情返回的价格为空 / 非数 / 非正，已隐藏异常值"
                >
                  {uiText('auto.components.2698')}
                </span>
              )}
              {engineSignal?.available && engineSignal.score != null && (
                <Tooltip content={`K线引擎评分（日线多周期）· ${engineSignal.bias ?? uiText('auto.components.636')}${engineSignal.weekly_trend === 'up' ? uiText('auto.components.2558') : engineSignal.weekly_trend === 'down' ? uiText('auto.components.2559') : ''}`}>
                  <span className={`inline-flex shrink-0 items-center gap-0.5 rounded-md px-1.5 py-0.5 text-microToken font-bold leading-none ring-1 ${engineScoreClass}`}>
                    <span className="font-mono">{engineSignal.score.toFixed(0)}</span>
                    <span className="font-medium opacity-80">{engineSignal.action_label ?? '--'}</span>
                  </span>
                </Tooltip>
              )}
              {/* 决策徽标跟随价格行右对齐，不再与股票名称争抢标题行宽度 */}
              <div className="relative z-10 ml-auto shrink-0" data-testid="history-card-badge">
                {decisionBadge}
              </div>
            </div>
          )}

          {/* 预测 / 实时 OHLC + LC（低→收）：OHLC 独占一行，不再带「预/实」前缀；
              LC 单独换行，并把「预/实」放到 LC 前，避免前缀挤占四价格宽度 */}
          {!isMarketReview && (hasPredOhlc || hasDayOhlc) && (
            <div className="flex flex-col gap-1" data-testid="stock-bar-ohlc">
              {ohlcRows.filter((row) => row.visible).map((row) => (
                <Tooltip key={row.key} content={row.hint} className="w-full">
                  <div
                    className="flex w-full min-w-0 flex-col gap-1"
                    data-testid={`stock-bar-${row.key}-ohlc`}
                    data-quote-state={row.key === 'day' ? (isLiveQuote ? 'live' : 'snapshot') : undefined}
                  >
                    <div className="flex w-full min-w-0 items-center gap-1 font-mono text-caption leading-none tabular-nums">
                      {row.anomalous && (
                        <span
                          className="shrink-0 cursor-help text-microToken leading-none text-amber-500"
                          data-tooltip={row.hint}
                          data-testid={`stock-bar-${row.key}-ohlc-warning`}
                          aria-label={uiText('auto.components.2699')}
                        >
                          ⚠
                        </span>
                      )}
                      <div className="grid min-w-0 flex-1 grid-cols-4 gap-1">
                        {row.points.map((point) => (
                          <span
                            key={point.key}
                            className={`flex min-w-0 flex-col items-center rounded px-1 py-0.5 ${
                              row.accent
                                ? 'border border-primary/25 bg-primary/5'
                                : 'border border-border/35 bg-black/10 dark:bg-white/5'
                            }`}
                            data-tooltip={`${point.label} ${point.value != null ? point.value.toFixed(2) : '--'}`}
                          >
                            <span className="text-nanoToken leading-none text-muted-text">{point.label}</span>
                            <span className={`mt-0.5 w-full whitespace-nowrap text-center text-labelToken font-semibold leading-none ${ohlcPointTone(point.value, row.base)}`}>
                              {point.value != null ? point.value.toFixed(2) : '--'}
                            </span>
                          </span>
                        ))}
                      </div>
                    </div>
                    <div
                      className="flex w-full items-center justify-between gap-1 font-mono text-caption leading-none tabular-nums"
                      data-testid={`stock-bar-${row.key}-lc`}
                    >
                      <span className="flex items-center gap-1">
                        <span className={`text-caption font-semibold ${row.accent ? 'text-primary/80' : 'text-muted-text'}`}>
                          {row.label}
                        </span>
                        <span className="text-microToken leading-none text-muted-text">LC</span>
                      </span>
                      <span className={`text-labelToken font-semibold leading-none ${lcTone(row.pct)}`}>{formatLcPct(row.pct)}</span>
                    </div>
                  </div>
                </Tooltip>
              ))}
            </div>
          )}

          {/* 第2.5行：照搬/重跑、评级变化、数据陈旧等辅助标签单独成行，避免遮挡名称与代码 */}
          {hasAuxTags && (
            <div className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-1">
              {!item.poolOnly && item.poolNewerAt ? (
                <span
                  data-testid="stock-bar-pool-newer"
                  className="inline-flex shrink-0 items-center gap-px rounded-sm border border-amber-400/30 bg-amber-400/10 px-1 py-px"
                >
                  {/* 两个动作，口径不同：照搬=秒回不烧模型；重跑=在本账户跑一份新的（烧模型） */}
                  <Tooltip content={uiText('auto.components.1516')}>
                    <button
                      type="button"
                      data-testid="stock-bar-pool-import"
                      onClick={(e) => {
                        e.stopPropagation();
                        onImportPoolNewer?.(item.stockCode);
                      }}
                      className="rounded-sm px-1 py-px text-microToken font-medium leading-none text-amber-400 transition-colors hover:bg-amber-400/20"
                    >
                      {uiText('auto.components.1517')}
                    </button>
                  </Tooltip>
                  <span className="text-microToken leading-none text-amber-400/40">|</span>
                  <Tooltip content={uiText('auto.components.1518')}>
                    <button
                      type="button"
                      data-testid="stock-bar-pool-rerun"
                      onClick={(e) => {
                        e.stopPropagation();
                        onReanalyze?.(item.stockCode, item.stockName || item.stockCode);
                      }}
                      className="rounded-sm px-1 py-px text-microToken font-medium leading-none text-amber-400 transition-colors hover:bg-amber-400/20"
                    >
                      {uiText('auto.components.1519')}
                    </button>
                  </Tooltip>
                </span>
              ) : null}
              {assessment?.change_direction === 'upgrade' || assessment?.change_direction === 'downgrade' ? (
                <Tooltip content={assessment.change_direction === 'upgrade' ? uiText('auto.components.2553') : uiText('auto.components.2554')}>
                  <span
                    className={`shrink-0 text-caption font-bold leading-none ${
                      assessment.change_direction === 'upgrade' ? 'text-emerald-400' : 'text-red-400'
                    }`}
                  >
                    {assessment.change_direction === 'upgrade' ? '↑' : '↓'}
                  </span>
                </Tooltip>
              ) : null}
              {assessment?.stale && assessment.rating ? (
                <span className="shrink-0 text-microToken font-medium leading-none text-muted-text/50">
                  {uiText('auto.components.1520')}
                </span>
              ) : null}
            </div>
          )}

          {/* 技术指标 + 筹码数据：补充 MACD/RSI/KDJ 数值与筹码集中度/获利/主力动向；悬浮查看关联性分析 */}
          {!isMarketReview && (techIndicatorText || chipDetailText) && (
            <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 rounded-md border border-border/30 bg-black/[0.03] px-0 py-1 text-microToken leading-snug text-muted-text dark:bg-white/[0.04]">
              {coherenceTooltip ? (
                <Tooltip content={coherenceTooltip}>
                  <span className="inline-flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                    {techIndicatorText && <span className="font-mono">{techIndicatorText}</span>}
                    {techIndicatorText && chipDetailText && <span className="opacity-40">|</span>}
                    {chipDetailText && <span className="font-mono">{chipDetailText}</span>}
                  </span>
                </Tooltip>
              ) : (
                <span className="inline-flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                  {techIndicatorText && <span className="font-mono">{techIndicatorText}</span>}
                  {techIndicatorText && chipDetailText && <span className="opacity-40">|</span>}
                  {chipDetailText && <span className="font-mono">{chipDetailText}</span>}
                </span>
              )}
            </div>
          )}

          {/* 市场状态：开市状态 + 交易日（仅开市时突出开盘信息，非开市弱化） */}
          {isMarketReview && (item.operationAdvice || item.sentimentScore) && (
            <div className="flex items-start gap-1.5 rounded-md border border-amber-500/20 bg-amber-500/[0.05] px-0 py-1 text-caption leading-snug text-secondary-text">
              <span className="shrink-0 font-semibold text-amber-500/90">{uiText('auto.components.1523')}</span>
              <span className="min-w-0 flex-1 leading-snug">{item.operationAdvice || `当前情绪得分：${item.sentimentScore}`}</span>
            </div>
          )}
          {quote && (
            <div className={`flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-1 text-microToken leading-none ${quote.isTrading ? 'text-emerald-500/90' : 'text-muted-text/45'}`}>
              <span className={`h-1.5 w-1.5 rounded-full ${quote.isTrading ? 'bg-emerald-400 animate-pulse' : 'bg-muted-text/40'}`} />
              <span className="font-semibold">{marketPhaseLabel}</span>
              {isQuoteStale(quote) && (
                <span className="shrink-0 rounded bg-yellow-500/15 px-1 py-0.5 text-yellow-500 ring-1 ring-yellow-500/30">
                  {uiText('auto.components.1273')}
                </span>
              )}
              {quote.tradeDate && <span className="font-mono">{quote.tradeDate.slice(5)}</span>}
              {quote.isTrading && toFinitePrice(quote.open) !== null && (
                <span className="font-mono">{uiText('auto.components.1459')} {toFinitePrice(quote.open)!.toFixed(2)}</span>
              )}
            </div>
          )}

          {/* 做T操作：标题（信号 + 分数）与低吸/高抛/止损价分两层，窄栏也不会挤成一行 */}
          {(t0Opportunity.basis === 'prediction' || quote?.isTrading) && t0Signal && t0Signal.action !== 'NO_TRADE' && (
            <div
              className="flex flex-col gap-1 rounded-md border border-primary/15 bg-primary/5 px-0 py-1 text-microToken leading-snug text-secondary-text"
              data-tooltip="做T信号按下一交易日预测四价判定（与顶部摘要同源）"
            >
              <div className="flex min-w-0 items-center justify-between gap-2">
                <span className={`truncate font-semibold ${
                  t0Signal.action === 'SELL_T' ? 'text-danger' : t0Signal.action === 'BUY_T' ? 'text-success' : 'text-muted-text/70'
                }`}>
                  {t0Signal.action === 'SELL_T' && '↓ 做T高抛'}
                  {t0Signal.action === 'BUY_T' && '↑ 做T低吸'}
                  {t0Signal.action === 'HOLD' && '· 做T观望'}
                  {t0Signal.action === 'WATCH_SPIKE' && '⚡ 急冲观察'}
                  {t0Signal.action === 'BACK_VWAP' && '↔ 贴均操作'}
                </span>
                <span className="shrink-0 font-mono font-semibold text-muted-text">{t0Signal.score}</span>
              </div>
              <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
                {t0Signal.entryHint && (
                  <span className="flex items-center gap-0.5">
                    <span className="shrink-0 font-semibold text-success">{uiText('auto.components.1524')}</span>
                    <span className="font-mono">{t0Signal.entryHint}</span>
                  </span>
                )}
                {t0Signal.exitHint && (
                  <span className="flex items-center gap-0.5">
                    <span className="shrink-0 font-semibold text-danger">{uiText('auto.components.1525')}</span>
                    <span className="font-mono">{t0Signal.exitHint}</span>
                  </span>
                )}
                {t0Signal.stopHint && (
                  <span className="flex items-center gap-0.5">
                    <span className="shrink-0 font-semibold text-amber-400">{uiText('auto.components.1264')}</span>
                    <span className="font-mono">{t0Signal.stopHint}</span>
                  </span>
                )}
              </div>
            </div>
          )}

          {/* 迷你分时图：仅开市时展示（非交易时段不拉取，控制请求量） */}
          {quote?.isTrading && (
            <div className="flex items-center gap-1.5">
              <span className="shrink-0 text-microToken font-semibold uppercase tracking-wider text-muted-text/60 select-none">{uiText('auto.components.410')}</span>
              <div className="min-w-0 flex-1">
                <IntradayMiniChart stockCode={item.stockCode} height={36} />
              </div>
            </div>
          )}

          {/* 持仓行（独立一行，避免与股价/涨浮同行越界） */}
          {lockedInfo && quote?.price != null && (
            <>
            <div className="flex flex-wrap items-center gap-1.5">
              <span
                role={onManage ? 'button' : undefined}
                tabIndex={onManage ? 0 : undefined}
                onClick={(e) => {
                  e.stopPropagation();
                  onManage?.(item.stockCode, item.stockName || item.stockCode);
                }}
                onKeyDown={(e) => {
                  if (onManage && (e.key === 'Enter' || e.key === ' ')) {
                    e.preventDefault();
                    e.stopPropagation();
                    onManage(item.stockCode, item.stockName || item.stockCode);
                  }
                }}
                className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-caption font-bold font-mono leading-none shrink-0 ${
                  onManage ? 'cursor-pointer hover:brightness-125 active:scale-95 transition-all' : ''
                } ${
                  lockedInfo.profitPct >= 0
                    ? 'border-danger/25 bg-danger/5 text-danger'
                    : 'border-success/25 bg-success/5 text-success'
                }`}
              >
                <Tooltip content={onManage ? `点击管理持仓：成本 ${lockedInfo.buyPrice.toFixed(2)} · ${lockedInfo.volume} 股` : `成本价 ${lockedInfo.buyPrice.toFixed(2)} · ${lockedInfo.volume} 股`}>
                  <span className="inline-flex items-center gap-0.5">
                    {uiText('auto.components.1526')}{lockedInfo.volume > 0 ? ` ${lockedInfo.volume}股` : ''}
                    {lockedInfo.profitPct >= 0 ? '+' : ''}{lockedInfo.profitPct.toFixed(1)}%
                  </span>
                </Tooltip>
              </span>
              {onManage && (
                <span className="text-caption text-muted-text/80 font-mono leading-none">
                  {uiText('auto.components.706')} {lockedInfo.buyPrice.toFixed(2)}
                </span>
              )}
              {stopPrice != null && (
                <span
                  className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-microToken font-mono leading-none shrink-0 ${
                    stopTriggered
                      ? 'border-danger/50 bg-danger/10 text-danger'
                      : stopNear
                        ? 'border-amber-400/40 bg-amber-400/10 text-amber-400'
                        : 'border-border/40 bg-background/40 text-muted-text/80'
                  }`}
                >
                  {stopTriggered ? uiText('auto.components.1527') : uiText('auto.components.832')} {stopPrice.toFixed(2)}
                  {stopDistancePct != null && !stopTriggered && (
                    <span className={stopNear ? '' : 'text-muted-text/60'}>
                      {uiText('auto.components.1528')} {stopDistancePct.toFixed(1)}%
                    </span>
                  )}
                </span>
              )}
            </div>
            {stopTriggered && (
              <div className="flex items-start gap-1 rounded-md border border-danger/30 bg-danger/5 px-0 py-1 text-microToken leading-snug text-danger">
                <span className="shrink-0 font-bold">{uiText('auto.components.1529')}</span>
                <span className="min-w-0 flex-1">{stopCutAdvice}</span>
              </div>
            )}
            </>
          )}

          {/* 价值时效信号：何时持有 / 何时卖出 */}
          {assessment?.rating && (assessment.hold_signal || assessment.sell_signal) && (
            <div className={`${CARD_INFO_BLOCK} text-secondary-text`}>
              <span className="flex items-start gap-1 text-microToken leading-snug text-secondary-text">
                <span className="shrink-0 font-semibold text-emerald-500/90">{uiText('auto.components.1530')}</span>
                <Tooltip content={assessment.hold_signal} className="min-w-0 flex-1">
                  <span className="line-clamp-2 block">{assessment.hold_signal}</span>
                </Tooltip>
              </span>
              <span className="flex items-start gap-1 text-microToken leading-snug text-secondary-text">
                <span className="shrink-0 font-semibold text-red-500/80">{uiText('auto.components.1525')}</span>
                <Tooltip content={assessment.sell_signal || uiText('auto.components.1531')} className="min-w-0 flex-1">
                  <span className="line-clamp-2 block">{assessment.sell_signal || uiText('auto.components.1531')}</span>
                </Tooltip>
              </span>
            </div>
          )}

          {/* 评估依据：时效总分 + 五维因子明细（为什么得这个评级） */}
          {assessment?.rating && assessment.factors && assessment.score != null && (
            <div
              data-testid="stock-card-factors"
              className="flex min-w-0 items-center gap-1.5 rounded-md border border-border/30 bg-black/[0.03] px-0 py-1 text-microToken leading-snug dark:bg-white/[0.04]"
            >
              <Tooltip
                content={`时效价值分 ${assessment.score.toFixed(1)}：≥62 高价值（值得入手）/ <62 低价值（完全远离）；每日开盘后/收盘后自动更新`}
              >
                <span className="flex items-baseline gap-0.5 shrink-0">
                  <span className="text-microToken font-semibold text-secondary-text">{uiText('auto.components.1532')}</span>
                  <span className={`text-labelToken font-mono font-bold leading-none ${scoreColor}`}>
                    {Math.round(assessment.score)}
                  </span>
                </span>
              </Tooltip>
              <span className="h-3 w-px bg-border/40 shrink-0" />
              <div className="grid min-w-0 flex-1 grid-cols-3 gap-x-2 gap-y-0.5">
                {FACTOR_KEYS.map((key) => {
                  const value = assessment.factors?.[key];
                  if (value == null) return null;
                  const meta = FACTOR_META[key];
                  return (
                    <Tooltip key={key} content={`${meta.label}：${meta.desc}`}>
                      <span className="flex items-center gap-0.5 text-microToken font-mono text-muted-text">
                        <span className="h-1 w-1 rounded-full bg-primary/50" />
                        {meta.label}
                        <span className="text-secondary-text font-semibold">{Math.round(value)}</span>
                      </span>
                    </Tooltip>
                  );
                })}
              </div>
            </div>
          )}

          {/* 3日上涨趋势与涨幅预测（交易范式、波动率区间与背离深度融合） */}
          {forecast && forecast.available && (
            <div className="flex min-w-0 items-center justify-between gap-2 rounded-md border border-sky-500/20 bg-sky-500/5 px-0 py-1 text-microToken">
              <Tooltip
                content={
                  <div className="space-y-1 text-labelToken p-1 max-w-[260px]">
                    <div className="flex items-center justify-between font-semibold text-sky-400">
                      <span>{uiText('auto.components.2560')}</span>
                      <span className={`text-caption px-1 py-0.5 rounded font-normal ${
                        forecast.trade_mode === 'right_trend' ? 'bg-emerald-500/20 text-emerald-300' :
                        forecast.trade_mode === 'left_reversal' ? 'bg-amber-500/20 text-amber-300' :
                        forecast.trade_mode === 'breakdown_bear' ? 'bg-rose-500/20 text-rose-300' :
                        'bg-slate-500/20 text-slate-300'
                      }`}>
                        {forecast.trade_mode_cn || uiText('auto.components.2561')}
                      </span>
                    </div>
                    <div>{uiText('auto.components.2562')}<span className={forecast.predicted_change_pct_3d >= 0 ? 'text-danger font-bold font-mono' : 'text-success font-bold font-mono'}>{forecast.predicted_change_pct_3d > 0 ? '+' : ''}{forecast.predicted_change_pct_3d.toFixed(2)}%</span></div>
                    <div>{uiText('auto.components.2563')}<span className="font-bold text-amber-400 font-mono">{forecast.up_probability.toFixed(0)}%</span> ({forecast.forecast_trend})</div>
                    {forecast.price_range_3d && (
                      <div>{uiText('auto.components.2564')}<span className="font-mono text-foreground">{forecast.price_range_3d[0].toFixed(2)} ~ {forecast.price_range_3d[1].toFixed(2)}</span></div>
                    )}
                    {forecast.risk_reward_ratio != null && forecast.risk_reward_ratio > 0 && (
                      <div>{uiText('auto.components.2565')}<span className="font-mono font-semibold text-primary">{forecast.risk_reward_ratio.toFixed(1)} : 1</span></div>
                    )}
                    {forecast.stop_loss_price != null && (
                      <div>{uiText('auto.components.2566')}<span className="font-mono text-emerald-400">{forecast.stop_loss_price.toFixed(2)}</span></div>
                    )}
                    {forecast.reasons && forecast.reasons.length > 0 && (
                      <div className="pt-1 border-t border-border/40 text-muted-text text-caption leading-tight">
                        {uiText('auto.components.99')}{forecast.reasons.join(' · ')}
                      </div>
                    )}
                  </div>
                }
              >
                <span className="flex items-center gap-1 cursor-pointer">
                  {forecast.trade_mode === 'right_trend' && (
                    <span className="text-nanoToken px-1 py-0.2 rounded bg-emerald-500/15 text-emerald-400 font-medium">{uiText('auto.components.1533')}</span>
                  )}
                  {forecast.trade_mode === 'left_reversal' && (
                    <span className="text-nanoToken px-1 py-0.2 rounded bg-amber-500/15 text-amber-400 font-medium">{uiText('auto.components.1534')}</span>
                  )}
                  {forecast.trade_mode === 'breakdown_bear' && (
                    <span className="text-nanoToken px-1 py-0.2 rounded bg-rose-500/15 text-rose-400 font-medium">{uiText('auto.components.1535')}</span>
                  )}
                  <span className={`font-mono font-bold ${forecast.predicted_change_pct_3d >= 0 ? 'text-danger' : 'text-success'}`}>
                    {forecast.predicted_change_pct_3d > 0 ? '+' : ''}{forecast.predicted_change_pct_3d.toFixed(1)}%
                  </span>
                  <span className="text-nanoToken px-1 py-0.2 rounded bg-sky-500/10 text-sky-300 font-mono">
                    {forecast.up_probability.toFixed(0)}{uiText('auto.components.1536')}
                  </span>
                </span>
              </Tooltip>
              {/* 周期标识：这里的方向是「未来 3 个交易日」预测，必须与中控台的
                  「下一交易日 OHLC」区分开，否则会被误读成同一周期的矛盾结论。 */}
              <span className="flex items-center gap-1 text-microToken text-muted-text font-medium truncate max-w-[45%]">
                <span className="shrink-0 rounded bg-sky-500/10 px-1 py-0.2 text-nanoToken font-bold text-sky-300">
                  {uiText('auto.components.1368')}
                </span>
                <span className="truncate">
                  {reconcileForecastTrend(forecast.forecast_trend, forecast.predicted_change_pct_3d)}
                </span>
              </span>
            </div>
          )}

          {/* 分红红利机会与权益获取条件 */}
          {dividend && dividend.has_dividend_opportunity && (
            <div className={`flex flex-col gap-0.5 rounded-md border px-0 py-1 text-microToken ${
              dividend.is_near_term_3d
                ? 'bg-amber-500/10 border-amber-500/30 text-amber-300'
                : 'bg-emerald-500/5 border-emerald-500/20 text-secondary-text'
            }`}>
              <div className="flex items-center justify-between">
                <span className="font-semibold flex items-center gap-1">
                  <span>🎁</span>
                  <span>{dividend.dividend_type}</span>
                </span>
                <span className="font-mono font-bold text-amber-400">
                  {dividend.dividend_amount_text}
                </span>
              </div>
              {dividend.harvest_condition && (
                <div className="text-nanoToken text-muted-text truncate">
                  {uiText('auto.components.1537')} {dividend.harvest_condition}
                </div>
              )}
            </div>
          )}

          {/* 游资席位、牛散与私募：持有变化、保有量与入场线索 */}
          {!isMarketReview && <StockBarPeopleSignal signal={youziSignal} />}

          {/* 页脚：与正文之间用分隔线划出边界；上行 = 分类 + 阶段徽标，下行 = 竞价/时间/次数 + 操作条 */}
          <div className="flex flex-col gap-1.5 border-t border-border/25 pt-1.5" data-testid="history-card-meta">
            <div className="flex min-w-0 items-center gap-1.5">
              {!isMarketReview && resolvedCategoryTag && (
                <StockCategoryTag
                  tag={resolvedCategoryTag}
                  stockCode={item.stockCode}
                  stockName={stockName}
                  editable={true}
                  categories={categories}
                  onCategoryChanged={onCategoryChanged}
                  size="xs"
                  className="min-w-0 max-w-[calc(100%-64px)]"
                />
              )}
              {/* 右侧徽标组：大盘卡片把「大盘」徽标与市场阶段一起放在 meta 行，标题行只留名称与代码 */}
              <div className="ml-auto flex shrink-0 items-center gap-1.5">
                {isMarketReview ? (
                  <div className="relative z-10" data-testid="history-card-badge">
                    {decisionBadge}
                  </div>
                ) : null}
                {phaseLabel ? (
                  <Badge variant="default" size="sm" className="shrink-0 whitespace-nowrap px-1 py-0.5 text-microToken leading-none shadow-none">
                    {phaseLabel}
                  </Badge>
                ) : null}
              </div>
            </div>

            {/* 操作条为常驻槽位：无操作按钮时也保留同等行高，卡片高度不随悬停状态变化 */}
            <div className="flex min-h-5 min-w-0 items-center justify-between gap-2">
              <div className={`${CARD_CHIP_ROW} text-muted-text/80`}>
                {!isMarketReview && callAuctionEvaluation && (
                  <CallAuctionBadge
                    evaluation={callAuctionEvaluation}
                    stockCode={item.stockCode}
                    size="xs"
                    className="min-w-0 max-w-full"
                  />
                )}
                {item.lastAnalysisTime && (
                  <span className="whitespace-nowrap">
                    {formatDateTime(item.lastAnalysisTime)}
                  </span>
                )}
                {item.analysisCount > 1 && (
                  <span className="whitespace-nowrap">
                    {t('history.analysisCount', { count: item.analysisCount })}
                  </span>
                )}
              </div>
              {cardActions}
            </div>
          </div>

        </div>
      </div>
    </div>
  );
});

StockBarItemComponent.displayName = 'StockBarItemComponent';
