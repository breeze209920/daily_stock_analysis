import React from 'react';
import { Badge, Button, Tooltip } from '../common';
import type { StockBarItem as StockBarItemType } from '../../types/analysis';
import { getSentimentColor } from '../../types/analysis';
import { buildDecisionActionLabelMap, getDecisionActionLabel } from '../../utils/decisionAction';
import { formatDateTime } from '../../utils/format';
import { getMarketPhaseSummaryLabel } from '../../utils/marketPhase';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import type { RealtimeQuote } from '../../api/kline';
import type { ValueAssessment } from '../../api/valueAssessment';
import type { EngineSignalItem } from '../../api/stocks';
import { motion } from 'framer-motion';
import { calcCES } from '../../utils/compositeSignal';
import { calcT0WatchlistSignal } from '../../utils/t0WatchlistSignal';
import { isQuoteStale } from '../../utils/realtime';
import { IntradayMiniChart } from '../charts/IntradayMiniChart';

/** 五维评估因子说明：评分 = 五维加权（趋势25%/动量20%/位置20%/量能15%/市场20%） */
const FACTOR_KEYS = ['trend', 'momentum', 'position', 'volume', 'market'] as const;
type FactorKey = typeof FACTOR_KEYS[number];

const FACTOR_META: Record<FactorKey, { label: string; desc: string }> = {
  trend: { label: '趋势', desc: '均线多头排列、价格站上关键均线（权重 25%）' },
  momentum: { label: '动量', desc: '5/20/60 日收益健康，非暴涨非深跌（权重 20%）' },
  position: { label: '位置', desc: 'RSI 健康区、贴近短期高位、距 60 日高点回撤可控（权重 20%）' },
  volume: { label: '量能', desc: '量比温和放量、换手适中、上涨放量（权重 15%）' },
  market: { label: '市场', desc: '大盘情绪配合（权重 20%）' },
};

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
  /** 持仓信息（成本价/数量/浮动盈亏%），有值则展示"持仓"徽章与盈亏 */
  lockedInfo?: { buyPrice: number; volume: number; profitPct: number } | null;
  /** 点击持仓徽章打开持仓管理（加仓/减仓/清仓/目标价提醒） */
  onManage?: (code: string, name: string) => void;
  /** 个股价值时效评估（三档评级 + 持有/卖出信号） */
  assessment?: ValueAssessment | null;
  /** 本系统 K 线引擎日线多周期信号（引擎评分列） */
  engineSignal?: EngineSignalItem;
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
  lockedInfo = null,
  onManage,
  assessment = null,
  engineSignal,
}) => {

  const { language, t } = useUiLanguage();
  const scoreColor =
    assessment?.rating === 'high' ? 'text-emerald-400'
    : assessment?.rating === 'medium' ? 'text-amber-400/80'
    : 'text-red-400/80';
  const sentimentScore = typeof item.sentimentScore === 'number' ? item.sentimentScore : null;
  const sentimentColor = sentimentScore !== null ? getSentimentColor(sentimentScore) : null;
  const stockName = item.stockName || item.stockCode;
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

  // ── CES 综合入场评分（个股栏轻量版，无实时动能）
  const ces = item.action ? calcCES({
    action: item.action,
    reportTime: item.lastAnalysisTime ?? undefined,
    strategy: null,              // 个股栏无 K 线数据，MA5 层置中性
    currentPrice: quote?.price,
    changePct: quote?.changePct,
    volumeRatio: quote?.volumeRatio,
    chip: undefined,
  }) : null;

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

  // ── 实时做T信号（确定性规则引擎，无滚动历史时自动退化为快照判定） ──
  const t0Signal = React.useMemo(() => (quote ? calcT0WatchlistSignal(quote) : null), [quote]);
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

  // ── 止损位：买入价 -8% 铁律线；盘中最低价击穿即触发离场信号 ──
  const stopPrice = lockedInfo && lockedInfo.buyPrice > 0 ? lockedInfo.buyPrice * 0.92 : null;
  const stopTriggered = stopPrice != null && quote?.low != null && quote.low > 0 && quote.low <= stopPrice;
  // 逼近止损：未击穿但当前价距止损位不足 2% → 黄色预警
  const stopDistancePct = stopPrice != null && quote?.price != null && quote.price > 0
    ? ((quote.price - stopPrice) / stopPrice) * 100
    : null;
  const stopNear = !stopTriggered && stopDistancePct != null && stopDistancePct >= 0 && stopDistancePct <= 2;
  const stopCutAdvice = stopPrice != null
    ? `已跌破止损位 ${stopPrice.toFixed(2)}：建议当日反弹减仓 50%，剩余仓位若再破日内低点则清仓离场，避免深套。`
    : '';

  return (
    <button
      type="button"
      onClick={() => onClick(item.id)}
      aria-label={t('history.itemAria', { name: stockName, code: item.stockCode })}
      className={`home-history-item w-full min-w-0 flex-1 text-left p-2.5 group/item ${
        isViewing ? 'home-history-item-selected' : ''
      } ${stopTriggered ? 'ring-1 ring-danger/40 border-danger/30 bg-danger/[0.03]' : stopNear ? 'ring-1 ring-amber-400/25 border-amber-400/20' : ''}`}
    >
      <div className="relative z-10 flex items-center gap-2.5">
        {isMarketReview ? (
          <div className="w-1 h-8 rounded-full flex-shrink-0 bg-amber-400" style={{ boxShadow: '0 0 10px rgba(251,191,36,0.4)' }} />
        ) : isExtreme ? (
          <div className="relative w-1 h-8 flex-shrink-0">
            <motion.div
              className="absolute inset-0 rounded-full"
              style={{ backgroundColor: finalBadgeColor! }}
              animate={{ boxShadow: [`0 0 0px 0px ${haloColor}`, `0 0 12px 4px ${haloColor}`, `0 0 0px 0px ${haloColor}`] }}
              transition={{ duration: 2, repeat: Infinity, ease: "easeInOut" }}
            />
          </div>
        ) : sentimentColor ? (
          <div
            className="w-1 h-8 rounded-full flex-shrink-0"
            style={{
              backgroundColor: sentimentColor,
              boxShadow: `0 0 10px ${sentimentColor}40`,
            }}
          />
        ) : (
          <div className="w-1 h-8 rounded-full flex-shrink-0 bg-subtle" />
        )}
        <div className="flex-1 min-w-0 pl-5">
          {/* 第1行：股票名称与代码（左侧预留操作区空间，右侧完整展示） */}
          <div className="flex items-center gap-1 transition-all">
            <div className="flex items-baseline gap-2 min-w-0 flex-1">
              <Tooltip content={stockName} className="min-w-0 flex-1">
                <span className="block truncate text-[15px] font-bold text-foreground tracking-tight">
                  {stockName}
                </span>
              </Tooltip>
              <span className="text-xs text-secondary-text font-mono font-medium shrink-0">
                {item.stockCode}
              </span>
              {assessment?.change_direction === 'upgrade' || assessment?.change_direction === 'downgrade' ? (
                <Tooltip content={assessment.change_direction === 'upgrade' ? '价值评级上调' : '价值评级下调'}>
                  <span
                    className={`shrink-0 text-[10px] font-bold leading-none ${
                      assessment.change_direction === 'upgrade' ? 'text-emerald-400' : 'text-red-400'
                    }`}
                  >
                    {assessment.change_direction === 'upgrade' ? '↑' : '↓'}
                  </span>
                </Tooltip>
              ) : null}
              {assessment?.stale && assessment.rating ? (
                <span className="shrink-0 text-[9px] font-medium leading-none text-muted-text/50">
                  已过期
                </span>
              ) : null}
            </div>
          </div>
          
          {/* 操作区：竖排，贴左上边界玻璃态，不遮挡卡片文字 */}
          <div className="absolute left-0 top-0 flex flex-col items-center justify-start gap-0.5 z-10 rounded-lg bg-background/25 hover:bg-background/70 backdrop-blur-md border border-white/10 hover:border-white/25 py-0.5 px-0.5 shadow-lg shadow-black/5 transition-colors">

              {onReanalyze && !isMarketReview && (
                <Tooltip content="重新分析">
                  <span className="inline-flex">
                    <Button
                      variant="ghost"
                      size="xsm"
                      onClick={(e) => {
                        e.stopPropagation();
                        onReanalyze(item.stockCode, item.stockName || item.stockCode);
                      }}
                      disabled={isDeleting}
                      className="h-5 w-5 p-0 flex items-center justify-center shrink-0"
                      aria-label={`重新分析 ${item.stockName || item.stockCode}`}
                    >
                      <svg className="h-[13px] w-[13px] text-primary" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                      </svg>
                    </Button>
                  </span>
                </Tooltip>
              )}
              {onLock && !isMarketReview && (
                <Tooltip content={isLocked ? '已标记买入，点击修改成本' : '标记已买入（持仓盯盘）'}>
                  <span className="inline-flex">
                    <Button
                      variant="ghost"
                      size="xsm"
                      onClick={(e) => {
                        e.stopPropagation();
                        onLock(item.stockCode, item.stockName || item.stockCode);
                      }}
                      disabled={isDeleting}
                      className={`h-5 w-5 p-0 flex items-center justify-center shrink-0 ${isLocked ? 'text-amber-500' : 'text-muted-text hover:text-amber-500'}`}
                      aria-label={`标记买入 ${item.stockName || item.stockCode}`}
                    >
                      <svg className="h-[13px] w-[13px]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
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
              {onDelete && (
                <Button
                  variant="ghost"
                  size="xsm"
                  onClick={(e) => {
                    e.stopPropagation();
                    onDelete(item.stockCode);
                  }}
                  disabled={isDeleting}
                  className="h-5 w-5 p-0 flex items-center justify-center shrink-0"
                  aria-label={t('history.deleteRecord', { name: item.stockName || item.stockCode })}
                >
                  <svg className="h-[13px] w-[13px] text-danger" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                  </svg>
                </Button>
              )}
            </div>
          {/* 第2行：实时价格（加大加粗） */}
          {!isMarketReview && (
            <div className="mt-1 flex items-center gap-2">
              {quote ? (
                <span 
                  className="text-[14px] font-mono font-bold tracking-tight inline-flex items-center min-w-[120px] tabular-nums"
                  style={
                    quote.changePct !== undefined && quote.changePct !== 0 
                      ? { color: quote.changePct > 0 ? 'var(--home-price-up)' : 'var(--home-price-down)' }
                      : { color: 'hsl(var(--foreground))' }
                  }
                >
                  <span className="w-[60px] text-left">{quote.price !== undefined && quote.price !== null ? quote.price.toFixed(2) : '--'}</span> 
                  <span className="ml-1 text-[13px] w-[70px] text-right">({(quote.changePct ?? 0) > 0 ? '+' : ''}{(quote.changePct ?? 0).toFixed(2)}%)</span>
                </span>
              ) : isQuoteLoading ? (
                <div className="h-[20px] w-[130px] animate-pulse rounded bg-border/40" />
              ) : (
                <span className="text-[14px] font-mono font-medium text-muted-foreground tracking-tight inline-block min-w-[120px]">--</span>
              )}
              {engineSignal?.available && engineSignal.score != null && (
                <Tooltip content={`K线引擎评分（日线多周期）· ${engineSignal.bias ?? '中性'}${engineSignal.weekly_trend === 'up' ? '·周线多头' : engineSignal.weekly_trend === 'down' ? '·周线空头' : ''}`}>
                  <span className={`inline-flex shrink-0 items-center gap-0.5 rounded-md px-1.5 py-0.5 text-[9px] font-bold leading-none ring-1 ${engineScoreClass}`}>
                    <span className="font-mono">{engineSignal.score.toFixed(0)}</span>
                    <span className="font-medium opacity-80">{engineSignal.action_label ?? '--'}</span>
                  </span>
                </Tooltip>
              )}
            </div>
          )}

          {/* 市场状态：开市状态 + 交易日（仅开市时突出开盘信息，非开市弱化） */}
          {isMarketReview && (item.operationAdvice || item.sentimentScore) && (
            <div className="mt-1 flex items-start gap-1.5 rounded-md bg-surface/40 border border-border/30 px-2 py-1 text-[11px] text-muted-text">
              <span className="shrink-0 font-semibold text-amber-500/90">盘面</span>
              <span className="min-w-0 flex-1 leading-snug">{item.operationAdvice || `当前情绪得分：${item.sentimentScore}`}</span>
            </div>
          )}
          {quote && (
            <div className={`mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[9px] leading-none ${quote.isTrading ? 'text-emerald-500/90' : 'text-muted-text/45'}`}>
              <span className={`h-1.5 w-1.5 rounded-full ${quote.isTrading ? 'bg-emerald-400 animate-pulse' : 'bg-muted-text/40'}`} />
              <span className="font-semibold">{marketPhaseLabel}</span>
              {isQuoteStale(quote) && (
                <span className="px-1 py-0.5 rounded ring-1 shrink-0 bg-yellow-500/15 text-yellow-500 ring-yellow-500/30">
                  ⚠ 数据延迟
                </span>
              )}
              {quote.tradeDate && <span className="font-mono">{quote.tradeDate.slice(5)}</span>}
              {quote.isTrading && quote.open != null && (
                <span className="font-mono">开盘 {quote.open.toFixed(2)}</span>
              )}
              {quote.isTrading && t0Signal && t0Signal.action !== 'NO_TRADE' && (
                <span className={`ml-auto font-semibold shrink-0 ${
                  t0Signal.action === 'SELL_T' ? 'text-danger' : t0Signal.action === 'BUY_T' ? 'text-success' : 'text-muted-text/70'
                }`}>
                  {t0Signal.action === 'SELL_T' && '↓ 做T高抛'}
                  {t0Signal.action === 'BUY_T' && '↑ 做T低吸'}
                  {t0Signal.action === 'HOLD' && '· 做T观望'}
                  {t0Signal.action === 'WATCH_SPIKE' && '⚡ 急冲观察'}
                  {t0Signal.action === 'BACK_VWAP' && '↔ 贴均操作'}
                  <span className="font-mono ml-0.5">{t0Signal.score}</span>
                </span>
              )}
            </div>
          )}

          {/* 做T操作提示：低吸/高抛/止损价（仅开市且有可执行价时展示） */}
          {quote?.isTrading && t0Signal && t0Signal.action !== 'NO_TRADE' && (
            <div className="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 rounded-md bg-primary/5 border border-primary/15 px-1.5 py-1 text-[9px] leading-snug text-secondary-text">
              {t0Signal.entryHint && (
                <span className="flex items-center gap-0.5">
                  <span className="font-semibold text-success shrink-0">买</span>
                  <span className="font-mono">{t0Signal.entryHint}</span>
                </span>
              )}
              {t0Signal.exitHint && (
                <span className="flex items-center gap-0.5">
                  <span className="font-semibold text-danger shrink-0">卖</span>
                  <span className="font-mono">{t0Signal.exitHint}</span>
                </span>
              )}
              {t0Signal.stopHint && (
                <span className="flex items-center gap-0.5">
                  <span className="font-semibold text-amber-400 shrink-0">损</span>
                  <span className="font-mono">{t0Signal.stopHint}</span>
                </span>
              )}
            </div>
          )}

          {/* 迷你分时图：仅开市时展示（非交易时段不拉取，控制请求量） */}
          {quote?.isTrading && (
            <div className="mt-1 flex items-center gap-1.5">
              <span className="shrink-0 text-[9px] font-semibold uppercase tracking-wider text-muted-text/60 select-none">分时</span>
              <div className="min-w-0 flex-1">
                <IntradayMiniChart stockCode={item.stockCode} height={36} />
              </div>
            </div>
          )}

          {/* 持仓行（独立一行，避免与股价/涨浮同行越界） */}
          {lockedInfo && quote?.price != null && (
            <>
            <div className="mt-1 flex flex-wrap items-center gap-1.5">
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
                className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[10px] font-bold font-mono leading-none shrink-0 ${
                  onManage ? 'cursor-pointer hover:brightness-125 active:scale-95 transition-all' : ''
                } ${
                  lockedInfo.profitPct >= 0
                    ? 'border-danger/25 bg-danger/5 text-danger'
                    : 'border-success/25 bg-success/5 text-success'
                }`}
              >
                <Tooltip content={onManage ? `点击管理持仓：成本 ${lockedInfo.buyPrice.toFixed(2)} · ${lockedInfo.volume} 股` : `成本价 ${lockedInfo.buyPrice.toFixed(2)} · ${lockedInfo.volume} 股`}>
                  <span className="inline-flex items-center gap-0.5">
                    💼 持仓{lockedInfo.volume > 0 ? ` ${lockedInfo.volume}股` : ''}
                    {lockedInfo.profitPct >= 0 ? '+' : ''}{lockedInfo.profitPct.toFixed(1)}%
                  </span>
                </Tooltip>
              </span>
              {onManage && (
                <span className="text-[10px] text-muted-text/80 font-mono leading-none">
                  成本 {lockedInfo.buyPrice.toFixed(2)}
                </span>
              )}
              {stopPrice != null && (
                <span
                  className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[9px] font-mono leading-none shrink-0 ${
                    stopTriggered
                      ? 'border-danger/50 bg-danger/10 text-danger'
                      : stopNear
                        ? 'border-amber-400/40 bg-amber-400/10 text-amber-400'
                        : 'border-border/40 bg-background/40 text-muted-text/80'
                  }`}
                >
                  {stopTriggered ? '⚠ 已破止损' : '止损'} {stopPrice.toFixed(2)}
                  {stopDistancePct != null && !stopTriggered && (
                    <span className={stopNear ? '' : 'text-muted-text/60'}>
                      · 距 {stopDistancePct.toFixed(1)}%
                    </span>
                  )}
                </span>
              )}
            </div>
            {stopTriggered && (
              <div className="mt-1 flex items-start gap-1 rounded-md border border-danger/30 bg-danger/5 px-1.5 py-1 text-[9px] leading-snug text-danger">
                <span className="shrink-0 font-bold">⚠ 离场</span>
                <span className="min-w-0 flex-1">{stopCutAdvice}</span>
              </div>
            )}
            </>
          )}

          {/* 价值时效信号：何时持有 / 何时卖出 */}
          {assessment?.rating && (assessment.hold_signal || assessment.sell_signal) && (
            <div className="mt-1 flex flex-col gap-0.5 rounded-md bg-surface/40 border border-border/30 px-1.5 py-1">
              <span className="flex items-start gap-1 text-[9px] leading-snug text-secondary-text">
                <span className="shrink-0 font-semibold text-emerald-500/90">持</span>
                <Tooltip content={assessment.hold_signal} className="min-w-0 flex-1">
                  <span className="truncate block">{assessment.hold_signal}</span>
                </Tooltip>
              </span>
              <span className="flex items-start gap-1 text-[9px] leading-snug text-secondary-text">
                <span className="shrink-0 font-semibold text-red-500/80">卖</span>
                <Tooltip content={assessment.sell_signal || '未触发卖出条件'} className="min-w-0 flex-1">
                  <span className="truncate block">{assessment.sell_signal || '未触发卖出条件'}</span>
                </Tooltip>
              </span>
            </div>
          )}

          {/* 评估依据：时效总分 + 五维因子明细（为什么得这个评级） */}
          {assessment?.rating && assessment.factors && assessment.score != null && (
            <div
              data-testid="stock-card-factors"
              className="mt-1 flex items-center gap-1.5 rounded-md bg-surface/40 border border-border/30 px-1.5 py-1"
            >
              <Tooltip
                content={`时效价值分 ${assessment.score.toFixed(1)}：≥62 高价值（值得入手）/ 45~62 中等价值（不建议入手）/ <45 低价值（完全远离）；每日开盘后/收盘后自动更新`}
              >
                <span className="flex items-baseline gap-0.5 shrink-0">
                  <span className="text-[9px] font-semibold text-secondary-text">时效</span>
                  <span className={`text-[11px] font-mono font-bold leading-none ${scoreColor}`}>
                    {Math.round(assessment.score)}
                  </span>
                </span>
              </Tooltip>
              <span className="h-3 w-px bg-border/40 shrink-0" />
              <div className="flex min-w-0 flex-1 flex-wrap items-center justify-end gap-x-1.5 gap-y-0.5">
                {FACTOR_KEYS.map((key) => {
                  const value = assessment.factors?.[key];
                  if (value == null) return null;
                  const meta = FACTOR_META[key];
                  return (
                    <Tooltip key={key} content={`${meta.label}：${meta.desc}`}>
                      <span className="flex items-center gap-0.5 text-[9px] font-mono text-muted-text">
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

          {/* 第3行：时间、阶段标签、评分角标 */}
          <div className="mt-1.5 flex items-end justify-between gap-1">
            <div className="flex flex-wrap items-center gap-1.5 flex-1 min-w-0" data-testid="history-card-meta">
              {item.lastAnalysisTime && (
                <span className="text-[10px] text-muted-text/80">
                  {formatDateTime(item.lastAnalysisTime)}
                </span>
              )}
              {item.analysisCount > 1 && (
                <>
                  <span className="w-0.5 h-0.5 rounded-full bg-subtle-hover" />
                  <span className="text-[10px] text-muted-text/80">
                    {t('history.analysisCount', { count: item.analysisCount })}
                  </span>
                </>
              )}
              {phaseLabel ? (
                <>
                  <span className="w-0.5 h-0.5 rounded-full bg-subtle-hover" />
                  <Badge variant="default" size="sm" className="shrink-0 shadow-none text-[9px] leading-none px-1 py-0.5">
                    {phaseLabel}
                  </Badge>
                </>
              ) : null}
            </div>

            {/* 角标移到底部最右侧 */}
            <div className="flex items-center shrink-0 ml-auto group-hover/item:opacity-0 transition-opacity" data-testid="history-card-badge">
              {isMarketReview ? (
                <Badge
                  variant="default"
                  size="sm"
                  className="shrink-0 shadow-none text-[10px] font-semibold leading-none whitespace-nowrap"
                  style={{
                    color: '#f59e0b',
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
                  className="home-history-sentiment-badge shrink-0 shadow-none text-[10px] font-semibold leading-none transition-opacity duration-200 whitespace-nowrap"
                  style={{
                    color: finalBadgeColor,
                    borderColor: `${finalBadgeColor}40`,
                    backgroundColor: `${finalBadgeColor}15`,
                  }}
                >
                  {finalOperationLabel}
                </Badge>
              ) : null}
            </div>
          </div>

        </div>
      </div>
    </button>
  );
});

StockBarItemComponent.displayName = 'StockBarItemComponent';
