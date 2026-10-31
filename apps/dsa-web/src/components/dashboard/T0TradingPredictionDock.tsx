import React, { useCallback, useEffect, useMemo, useState } from 'react';
import useSWR from 'swr';
import {
  t0PredictionDockApi,
  type DockPredictionItem,
  type DockSettlementSummary,
} from '../../api/t0PredictionDockApi';
import { lockedStocksApi } from '../../api/lockedStocks';
import { useT0Store } from '../../stores/t0Store';
import { formatNumberGrouped } from '../../utils/format';
import { Modal } from '../common';
import { InlineAlert } from '../common/InlineAlert';
import {
  Activity,
  BarChart3,
  Calendar,
  ChevronRight,
  Edit3,
  Filter,
  MinusCircle,
  Plus,
  PlusCircle,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  TrendingDown,
  TrendingUp,
  X,
  Zap,
} from 'lucide-react';
import { uiText } from '../../i18n/translate';

interface T0TradingPredictionDockProps {
  onSelectStock?: (code: string) => void;
  visible?: boolean;
}

const roundToTwo = (num: number) => Math.round((num + Number.EPSILON) * 100) / 100;

/** 凯利公式建议仓位（%）：盈亏比未定义（无亏损样本）时返回 0，避免除零得到 Infinity。 */
const kellyFractionPct = (winRate: number, winLossRatio: number): number => {
  if (!(winLossRatio > 0)) return 0;
  const p = Math.min(1, Math.max(0, winRate / 100));
  return Math.max(0, Math.round((p - (1 - p) / winLossRatio) * 100));
};

/** 读取 HTTP 状态码：后端 404 表示记录已不存在（重复点击或已被清理），按「已删除」处理。 */
const httpStatusOf = (err: unknown): number | null => {
  const status = (err as { response?: { status?: number } } | null)?.response?.status;
  return typeof status === 'number' ? status : null;
};

export const T0TradingPredictionDock: React.FC<T0TradingPredictionDockProps> = ({
  onSelectStock,
  visible = true,
}) => {
  const [activeTab, setActiveTab] = useState<'signals' | 'analytics' | 'history'>('signals');
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'WIN' | 'LOSS' | 'OPEN'>('ALL');
  const [isSettling, setIsSettling] = useState(false);
  /** 一键清空 DOCK 卡片（active 持仓 + 全部预测）的进行中状态。 */
  const [isClearingAll, setIsClearingAll] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<string>('');
  const [actionError, setActionError] = useState<string | null>(null);
  /** 正在移除的股票代码：防止同一卡片被连点、以及清除期间的重复请求。 */
  const [removingCode, setRemovingCode] = useState<string | null>(null);

  // 新增/管理持仓个股弹窗状态
  const [addModalOpen, setAddModalOpen] = useState(false);
  const [inputCode, setInputCode] = useState('');
  const [inputName, setInputName] = useState('');
  const [inputPrice, setInputPrice] = useState('');
  const [inputVolume, setInputVolume] = useState('100');
  const [isAdding, setIsAdding] = useState(false);

  // 单股交易操作弹窗（改成本价 / 补仓 + / 出货 -）
  const [tradeModalState, setTradeModalState] = useState<{
    open: boolean;
    stock: DockPredictionItem | null;
    type: 'buy' | 'sell' | 'edit_price' | 'edit_target_stop';
  }>({ open: false, stock: null, type: 'buy' });
  const [tradePrice, setTradePrice] = useState('');
  const [tradeVolume, setTradeVolume] = useState('');
  const [targetPriceInput, setTargetPriceInput] = useState('');
  const [stopLossInput, setStopLossInput] = useState('');
  const [isSubmittingTrade, setIsSubmittingTrade] = useState(false);

  // 盘中实时预测：原为 5s 硬轮询，2 vCPU 上叠加盯盘行情(5s)过重；
  // 预测本身按日内节奏变化很慢，降到 30s 足够，需要即时刷新用顶栏的手动刷新按钮。
  const { data: predData, mutate: mutatePred, isValidating: isPredLoading } = useSWR(
    visible ? 't0_dock_predictions' : null,
    () => t0PredictionDockApi.getPredictions(),
    { refreshInterval: 30000, revalidateOnFocus: true },
  );

  // 结算与历史数据：变化更慢，60s 即可。
  const { data: settleData, mutate: mutateSettle } = useSWR(
    visible ? 't0_dock_settlements' : null,
    () => t0PredictionDockApi.getSettlements(),
    { refreshInterval: 60000 },
  );

  useEffect(() => {
    setLastUpdated(new Date().toLocaleTimeString('zh-CN', { hour12: false }));
  }, [predData]);

  const handleRefresh = useCallback(async () => {
    await Promise.all([mutatePred(), mutateSettle()]);
  }, [mutatePred, mutateSettle]);

  const handleTriggerSettle = useCallback(async () => {
    if (isSettling) return;
    setIsSettling(true);
    try {
      await t0PredictionDockApi.triggerSettle();
      await mutateSettle();
    } catch (_e) {
      /* ignore */
    } finally {
      setIsSettling(false);
    }
  }, [isSettling, mutateSettle]);

  /** 一键清空：与逐张「移出持仓预测」同语义，一次删掉全部 active 持仓卡与预测卡。 */
  const handleClearAll = useCallback(async () => {
    if (isClearingAll) return;
    const proceed = await new Promise<boolean>((resolve) => {
      if (!Modal.confirm) {
        resolve(true);
        return;
      }
      Modal.confirm({
        title: '清空 DOCK 全部卡片',
        content:
          '将移除 DOCK 中全部持仓卡（active 持仓记录）与预测卡（全部预测行），已解锁的历史持仓和结算记录不受影响。确定清空？',
        okText: '清空',
        okType: 'danger',
        onOk: () => resolve(true),
        onCancel: () => resolve(false),
      });
    });
    if (!proceed) return;

    setIsClearingAll(true);
    setActionError(null);
    try {
      await t0PredictionDockApi.clearAllItems();
      // 卡片与盯盘矩阵共用同一批标的：卡片清空后矩阵也一并清空，避免只清一半。
      useT0Store.setState({ t0Watchlist: [] });
      await Promise.all([mutatePred(), mutateSettle()]);
    } catch (err) {
      console.warn('清空 DOCK 全部卡片失败', err);
      setActionError('清空全部卡片失败，请稍后重试');
      await Promise.all([mutatePred(), mutateSettle()]);
    } finally {
      setIsClearingAll(false);
    }
  }, [isClearingAll, mutatePred, mutateSettle]);

  const predictions = predData?.items || [];
  const isCompact = predictions.length >= 3;
  const summary: DockSettlementSummary = settleData?.summary || {
    total_pnl: 0.00,
    total_pnl_pct: 0.00,
    win_rate: 0.0,
    win_loss_ratio: 0.00,
    total_trades: 0,
    winning_trades: 0,
    losing_trades: 0,
    avg_win: 0.00,
    avg_loss: 0.00,
    max_drawdown: 0.00,
  };

  const todayTotalPnl = predData?.today_total_pnl ?? 0.0;
  const monthTotalPnl = predData?.month_total_pnl ?? 0.0;

  // 筛选后的历史记录
  const filteredTrades = useMemo(() => {
    const rawTrades = settleData?.trades || [];
    return rawTrades.filter((t) => {
      const matchSearch =
        !searchQuery ||
        t.code.toLowerCase().includes(searchQuery.toLowerCase()) ||
        t.name.toLowerCase().includes(searchQuery.toLowerCase());
      const matchStatus = statusFilter === 'ALL' || t.status === statusFilter;
      return matchSearch && matchStatus;
    });
  }, [settleData?.trades, searchQuery, statusFilter]);

  if (!visible) return null;

  return (
    <div
      data-testid="t0-prediction-dock"
      className="relative flex flex-col gap-3 p-4 rounded-2xl bg-surface/70 backdrop-blur-xl border border-border/60 shadow-xl transition-all duration-300"
    >
      {actionError ? (
        <InlineAlert
          variant="danger"
          message={actionError}
          action={
            <button
              type="button"
              onClick={() => setActionError(null)}
              className="rounded-lg border border-border/50 px-2.5 py-1 text-xs text-muted-text transition-colors hover:text-foreground"
            >
              关闭
            </button>
          }
        />
      ) : null}

      {/* ── Dock 顶栏：标题、实时状态点、控制器 ── */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/40 pb-3">
        <div className="flex items-center gap-2.5">
          <div className="flex items-center justify-center w-8 h-8 rounded-xl bg-primary-gradient text-white shadow-md">
            <Zap className="w-4 h-4 animate-pulse" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h3 className="text-sm font-bold text-foreground tracking-tight">
                {uiText('auto.components.1160')}
              </h3>
              <span className="inline-flex items-center gap-1 text-[10px] font-semibold text-emerald-400 bg-emerald-500/10 px-2 py-0.5 rounded-full ring-1 ring-emerald-500/30">
                <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-ping"></span>
                {uiText('auto.components.1161')}
              </span>
            </div>
            <p className="text-[11px] text-muted-text mt-0.5">
              {uiText('auto.components.1162')}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-end gap-1.5 md:gap-2">
          <span className="text-[10px] text-muted-text font-mono hidden sm:inline">
            {uiText('auto.components.1163')} {lastUpdated || '--:--:--'}
          </span>
          <button
            type="button"
            onClick={() => setAddModalOpen(true)}
            className="flex items-center gap-1 whitespace-nowrap rounded-lg border border-emerald-500/30 bg-emerald-500/15 px-2 py-1.5 text-[11px] font-semibold text-emerald-400 transition-all active:scale-95 hover:bg-emerald-500/25 md:px-2.5"
            aria-label={uiText('auto.components.1164')}
          >
            <Plus className="w-3.5 h-3.5" />
            <span className="md:hidden">添加</span>
            <span className="hidden md:inline">{uiText('auto.components.1165')}</span>
          </button>
          <button
            type="button"
            onClick={handleClearAll}
            disabled={isClearingAll}
            className="flex items-center gap-1 whitespace-nowrap rounded-lg border border-danger/30 bg-danger/10 px-2 py-1.5 text-[11px] font-medium text-danger transition-all active:scale-95 hover:bg-danger/20 disabled:opacity-50 md:px-2.5"
            aria-label={uiText('auto.components.1166')}
          >
            <Trash2 className={`w-3.5 h-3.5 ${isClearingAll ? 'animate-pulse' : ''}`} />
            <span className="md:hidden">{isClearingAll ? '清空…' : '清空'}</span>
            <span className="hidden md:inline">{isClearingAll ? uiText('auto.components.1167') : uiText('auto.components.1168')}</span>
          </button>
          <button
            type="button"
            onClick={handleRefresh}
            disabled={isPredLoading}
            className="flex items-center gap-1 whitespace-nowrap rounded-lg border border-border/50 bg-surface px-2 py-1.5 text-[11px] font-medium text-foreground transition-all active:scale-95 hover:bg-surface/80 md:px-2.5"
            aria-label={uiText('auto.components.1169')}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isPredLoading ? 'animate-spin text-primary' : ''}`} />
            <span>{uiText('auto.components.547')}</span>
          </button>
          <button
            type="button"
            onClick={handleTriggerSettle}
            disabled={isSettling}
            className="flex items-center gap-1 whitespace-nowrap rounded-lg bg-primary-gradient px-2 py-1.5 text-[11px] font-semibold text-white shadow-md transition-all active:scale-95 hover:brightness-110 disabled:opacity-50 md:px-2.5"
            aria-label={uiText('auto.components.1170')}
          >
            <Sparkles className={`w-3.5 h-3.5 ${isSettling ? 'animate-spin' : ''}`} />
            <span className="md:hidden">{isSettling ? '结算…' : '结算'}</span>
            <span className="hidden md:inline">{isSettling ? uiText('auto.components.1171') : uiText('auto.components.1172')}</span>
          </button>
        </div>
      </div>

      {/* ── KPI 盈亏汇总看板 (包含累计结算、当日持仓、当月持仓与预测胜率) ── */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
        <div className="flex flex-col p-2.5 rounded-xl bg-surface/50 border border-border/40">
          <span className="text-[10px] text-muted-text font-medium">{uiText('auto.components.1173')}</span>
          <div className="flex items-baseline gap-1.5 mt-1">
            <span
              className={`text-base font-bold font-mono ${
                summary.total_pnl >= 0 ? 'text-danger' : 'text-success'
              }`}
            >
              {summary.total_pnl >= 0 ? `+¥${formatNumberGrouped(summary.total_pnl, { digits: 3 })}` : `-¥${formatNumberGrouped(Math.abs(summary.total_pnl), { digits: 3 })}`}
            </span>
            <span
              className={`text-[10px] font-bold ${
                summary.total_pnl_pct >= 0 ? 'text-danger' : 'text-success'
              }`}
            >
              ({summary.total_pnl_pct >= 0 ? '+' : ''}{summary.total_pnl_pct}%)
            </span>
          </div>
        </div>

        <div className="flex flex-col p-2.5 rounded-xl bg-surface/50 border border-border/40">
          <span className="text-[10px] text-muted-text font-medium">{uiText('auto.components.1174')}</span>
          <div className="flex items-baseline gap-1.5 mt-1">
            <span
              className={`text-base font-bold font-mono ${
                todayTotalPnl >= 0 ? 'text-danger' : 'text-success'
              }`}
            >
              {todayTotalPnl >= 0 ? `+¥${formatNumberGrouped(todayTotalPnl, { digits: 3 })}` : `-¥${formatNumberGrouped(Math.abs(todayTotalPnl), { digits: 3 })}`}
            </span>
            <span className="text-[10px] text-muted-text">{uiText('auto.components.1175')}</span>
          </div>
        </div>

        <div className="flex flex-col p-2.5 rounded-xl bg-surface/50 border border-border/40">
          <span className="text-[10px] text-muted-text font-medium">{uiText('auto.components.1176')}</span>
          <div className="flex items-baseline gap-1.5 mt-1">
            <span
              className={`text-base font-bold font-mono ${
                monthTotalPnl >= 0 ? 'text-danger' : 'text-success'
              }`}
            >
              {monthTotalPnl >= 0 ? `+¥${formatNumberGrouped(monthTotalPnl, { digits: 3 })}` : `-¥${formatNumberGrouped(Math.abs(monthTotalPnl), { digits: 3 })}`}
            </span>
            <span className="text-[10px] text-muted-text">{uiText('auto.components.1177')}</span>
          </div>
        </div>

        <div className="flex flex-col p-2.5 rounded-xl bg-surface/50 border border-border/40">
          <span className="text-[10px] text-muted-text font-medium">{uiText('auto.components.1178')}</span>
          <div className="flex items-baseline justify-between mt-1 text-xs font-mono font-bold">
            <span className="text-amber-400">{summary.win_rate}%</span>
            <span className="text-sky-400">{summary.win_loss_ratio} : 1</span>
          </div>
        </div>
      </div>

      {/* ── 功能页签 Navigation Tabs ── */}
      <div className="-mx-0.5 flex items-center gap-1 overflow-x-auto border-b border-border/30 pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        <button
          type="button"
          onClick={() => setActiveTab('signals')}
          className={`flex shrink-0 items-center gap-1 whitespace-nowrap rounded-lg px-2 py-1.5 text-xs font-semibold transition-all md:gap-1.5 md:px-3 ${
            activeTab === 'signals'
              ? 'bg-primary/20 text-primary border border-primary/30 shadow-sm'
              : 'text-muted-text hover:text-foreground hover:bg-surface/60'
          }`}
        >
          <Activity className="w-3.5 h-3.5" />
          <span className="md:hidden">🎯 预测 ({predictions.length})</span>
          <span className="hidden md:inline">{uiText('auto.components.1179')}{predictions.length})</span>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('analytics')}
          className={`flex shrink-0 items-center gap-1 whitespace-nowrap rounded-lg px-2 py-1.5 text-xs font-semibold transition-all md:gap-1.5 md:px-3 ${
            activeTab === 'analytics'
              ? 'bg-primary/20 text-primary border border-primary/30 shadow-sm'
              : 'text-muted-text hover:text-foreground hover:bg-surface/60'
          }`}
        >
          <BarChart3 className="w-3.5 h-3.5" />
          <span className="md:hidden">📊 盈亏</span>
          <span className="hidden md:inline">{uiText('auto.components.1180')}</span>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('history')}
          className={`flex shrink-0 items-center gap-1 whitespace-nowrap rounded-lg px-2 py-1.5 text-xs font-semibold transition-all md:gap-1.5 md:px-3 ${
            activeTab === 'history'
              ? 'bg-primary/20 text-primary border border-primary/30 shadow-sm'
              : 'text-muted-text hover:text-foreground hover:bg-surface/60'
          }`}
        >
          <Calendar className="w-3.5 h-3.5" />
          <span className="md:hidden">📜 复盘 ({filteredTrades.length})</span>
          <span className="hidden md:inline">{uiText('auto.components.1181')}{filteredTrades.length})</span>
        </button>
      </div>

      {/* ── 页签 1：盘中实时预测与标记 ── */}
      {activeTab === 'signals' && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          {predictions.map((pred) => {
            const buyPriceFormatted = (pred.buy_price ?? pred.price).toFixed(2);
            const volumeFormatted = formatNumberGrouped(pred.volume ?? 100, { digits: 3 });
            const todayPnl = pred.today_pnl ?? 0.0;
            const todayPnlPct = pred.today_pnl_pct ?? 0.0;
            const monthPnl = pred.month_pnl ?? 0.0;
            const monthPnlPct = pred.month_pnl_pct ?? 0.0;

            return (
              <div
                key={pred.id || pred.code}
                onClick={() => onSelectStock?.(pred.code)}
                className="group relative flex flex-col justify-between p-3 rounded-xl bg-surface/60 hover:bg-surface/90 border border-border/50 hover:border-primary/50 transition-all cursor-pointer shadow-sm hover:shadow-md"
              >
                <div>
                  {/* 卡片顶栏：个股名称、代码、信号标牌与快捷交易按钮 */}
                  <div className="flex items-center justify-between mb-1.5 min-w-0 gap-1 select-none">
                    <div className="flex items-center gap-1 min-w-0 overflow-hidden">
                      <span className="font-bold text-sm text-foreground group-hover:text-primary transition-colors whitespace-nowrap truncate">
                        {pred.name}
                      </span>
                      <span className="text-[10px] font-mono text-muted-text bg-surface px-1 py-0.5 rounded border border-border/40 whitespace-nowrap shrink-0">
                        {pred.code}
                      </span>
                    </div>

                    <div className="flex items-center gap-1 shrink-0">
                      {/* 信号标牌：低吸买入 (B) / 高抛卖出 (S) */}
                      {(() => {
                        const isBuy = pred.entry_signal.includes(uiText('auto.components.721')) || pred.entry_signal.includes(uiText('auto.components.1182')) || pred.entry_signal.includes(uiText('auto.components.148')) || pred.entry_signal.includes('B');
                        const isSell = pred.entry_signal.includes(uiText('auto.components.722')) || pred.entry_signal.includes(uiText('auto.components.150')) || pred.entry_signal.includes(uiText('auto.components.164')) || pred.entry_signal.includes('S');
                        const badgeText = isCompact ? (isBuy ? 'B' : isSell ? 'S' : pred.entry_signal) : pred.entry_signal;
                        const tooltipText = isBuy ? `低吸买入 (${pred.entry_signal})` : isSell ? `高抛卖出 (${pred.entry_signal})` : pred.entry_signal;
                        const colorClass = isBuy
                          ? 'bg-danger/15 text-danger ring-danger/30'
                          : isSell
                          ? 'bg-success/15 text-success ring-success/30'
                          : 'bg-primary/15 text-primary ring-primary/30';

                        return (
                          <span
                            aria-label={tooltipText}
                            className={`text-[10px] font-bold px-1.5 py-0.5 rounded-md ring-1 whitespace-nowrap cursor-help ${colorClass}`}
                          >
                            {badgeText}
                          </span>
                        );
                      })()}

                      {/* 补仓 + 按钮 */}
                      <button
                        type="button"
                        data-tooltip="快捷补仓建仓 (+100股)"
                        onClick={(e) => {
                          e.stopPropagation();
                          setTradeModalState({ open: true, stock: pred, type: 'buy' });
                          setTradePrice(pred.price.toString());
                          setTradeVolume('100');
                        }}
                        className={`flex items-center justify-center gap-0.5 rounded border border-emerald-500/30 transition-all bg-emerald-500/15 text-emerald-400 hover:bg-emerald-500/30 font-bold whitespace-nowrap ${
                          isCompact ? 'w-6 h-5 text-xs font-mono' : 'px-1.5 py-0.5 text-[10px]'
                        }`}
                        aria-label={`补仓 ${pred.name}`}
                      >
                        <PlusCircle className={isCompact ? 'hidden' : 'w-3 h-3'} />
                        <span>{isCompact ? '+' : uiText('auto.components.1183')}</span>
                      </button>

                      {/* 出货 - 按钮 */}
                      <button
                        type="button"
                        data-tooltip="快捷出货减仓 (-100股)"
                        onClick={(e) => {
                          e.stopPropagation();
                          setTradeModalState({ open: true, stock: pred, type: 'sell' });
                          setTradePrice(pred.price.toString());
                          setTradeVolume('100');
                        }}
                        className={`flex items-center justify-center gap-0.5 rounded border border-amber-500/30 transition-all bg-amber-500/15 text-amber-400 hover:bg-amber-500/30 font-bold whitespace-nowrap ${
                          isCompact ? 'w-6 h-5 text-xs font-mono' : 'px-1.5 py-0.5 text-[10px]'
                        }`}
                        aria-label={`出货 ${pred.name}`}
                      >
                        <MinusCircle className={isCompact ? 'hidden' : 'w-3 h-3'} />
                        <span>{isCompact ? '-' : uiText('auto.components.1184')}</span>
                      </button>

                      {/* 移除持仓按钮 */}
                      <button
                        type="button"
                        data-tooltip="解除持仓与盯盘"
                        onClick={async (e) => {
                          e.stopPropagation();
                          if (removingCode) return;
                          const proceed = await new Promise<boolean>((resolve) => {
                            if (!Modal.confirm) {
                              resolve(true);
                              return;
                            }
                            Modal.confirm({
                              title: '移出持仓预测',
                              content: `确定将 [${pred.name || pred.code}] 移出持仓预测模块并同步解除盯盘？`,
                              okText: '移出',
                              okType: 'danger',
                              onOk: () => resolve(true),
                              onCancel: () => resolve(false),
                            });
                          });
                          if (!proceed) return;
                          setRemovingCode(pred.code);
                          setActionError(null);
                          try {
                            // 不再 .catch(()=>{})：删除失败必须让用户看到，否则界面把行移除了、
                            // 刷新后又会「长回来」，且持仓/预测的删改不一致。
                            if (pred.is_locked_stock) {
                              await lockedStocksApi.deleteStock(pred.id);
                            } else {
                              // DOCK 按代码去重只展示最新一条，单删 id 后同代码旧行会「顶回来」，
                              // 因此预测行按代码一次清理该代码的全部记录。
                              await t0PredictionDockApi.deletePredictionsByCode(pred.code);
                            }
                            useT0Store.getState().removeT0(pred.code);
                            await Promise.all([mutatePred(), mutateSettle()]);
                          } catch (err) {
                            if (httpStatusOf(err) === 404) {
                              // 记录已不存在（重复点击 / 已被清理）：按「已删除」处理，不打断用户。
                              useT0Store.getState().removeT0(pred.code);
                            } else {
                              console.warn('移除持仓预测失败', err);
                              setActionError(`移除 ${pred.name || pred.code} 失败，请稍后重试`);
                            }
                            await Promise.all([mutatePred(), mutateSettle()]);
                          } finally {
                            setRemovingCode(null);
                          }
                        }}
                        disabled={removingCode === pred.code}
                        className="p-1 rounded-md text-muted-text/60 hover:text-danger hover:bg-danger/10 transition-colors shrink-0 disabled:cursor-not-allowed disabled:opacity-40"
                        aria-label={`移除 ${pred.name || pred.code}`}
                      >
                        <Trash2 className={`w-3.5 h-3.5 ${removingCode === pred.code ? 'animate-pulse' : ''}`} />
                      </button>
                    </div>
                  </div>

                  <div className="flex items-center justify-between text-xs my-2">
                    <div>
                      <span className="text-[10px] text-muted-text block">{uiText('auto.components.1185')}</span>
                      <span
                        className={`font-bold flex items-center gap-0.5 ${
                          pred.predicted_trend === 'UP' ? 'text-danger' : pred.predicted_trend === 'DOWN' ? 'text-success' : 'text-muted-text'
                        }`}
                      >
                        {pred.predicted_trend === 'UP' ? (
                          <>
                            <TrendingUp className="w-3.5 h-3.5" /> {uiText('auto.components.1186')}
                          </>
                        ) : pred.predicted_trend === 'DOWN' ? (
                          <>
                            <TrendingDown className="w-3.5 h-3.5" /> {uiText('auto.components.1187')}
                          </>
                        ) : (
                          uiText('auto.components.1188')
                        )}
                      </span>
                    </div>

                    <div className="text-right">
                      <span className="text-[10px] text-muted-text block">{uiText('auto.components.1189')}</span>
                      <span className="font-bold font-mono text-amber-400 text-sm">
                        {pred.win_probability}%
                      </span>
                    </div>
                  </div>

                  {/* 盘中最新现价、目标止盈、止损控制 */}
                  <div className="flex items-center justify-between bg-black/10 dark:bg-white/5 p-1.5 rounded-lg text-[10px] font-mono mb-2">
                    <div className="grid grid-cols-3 gap-1 flex-1">
                      <div aria-label={uiText('auto.components.1190')}>
                        <span className="text-muted-text block text-[9px]">{uiText('auto.components.1191')}</span>
                        <span className="font-bold text-foreground">{pred.price.toFixed(2)}</span>
                      </div>
                      <div aria-label={uiText('auto.components.1192')}>
                        <span className="text-muted-text block text-[9px]">{uiText('auto.components.1193')}</span>
                        <span className="font-bold text-danger">{pred.target_price.toFixed(2)}</span>
                      </div>
                      <div aria-label={uiText('auto.components.1194')}>
                        <span className="text-muted-text block text-[9px]">{uiText('auto.components.1195')}</span>
                        <span className="font-bold text-success">{pred.stop_loss_price.toFixed(2)}</span>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        setTradeModalState({ open: true, stock: pred, type: 'edit_target_stop' });
                        setTargetPriceInput(pred.target_price.toFixed(2));
                        setStopLossInput(pred.stop_loss_price.toFixed(2));
                      }}
                      className="p-1 text-muted-text hover:text-primary rounded transition-colors shrink-0 ml-1"
                      data-tooltip="手动修改目标价与止损价"
                      aria-label={`修改目标止损价 ${pred.name}`}
                    >
                      <Edit3 className="w-3 h-3" />
                    </button>
                  </div>

                  {/* 买入成本价 (带快捷修改买入价 ✏️) 与 持仓股数 */}
                  <div className="flex items-center justify-between p-1.5 rounded-lg bg-surface/50 border border-border/30 text-[11px] font-mono mb-2">
                    <div className="flex items-center gap-1">
                      <span className="text-muted-text">{uiText('auto.components.1196')}</span>
                      <span className="font-bold text-foreground">¥{buyPriceFormatted}</span>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setTradeModalState({ open: true, stock: pred, type: 'edit_price' });
                          setTradePrice(buyPriceFormatted);
                          setTradeVolume((pred.volume ?? 100).toString());
                        }}
                        className="p-0.5 text-muted-text hover:text-primary rounded transition-colors"
                        data-tooltip="手动修改买入成本价"
                        aria-label={`修改买入成本价 ${pred.name}`}
                      >
                        <Edit3 className="w-3 h-3" />
                      </button>
                    </div>
                    <div className="text-muted-text text-[10px]">
                      {uiText('auto.components.1197')} <span className="font-semibold text-foreground">{volumeFormatted}</span> {uiText('auto.components.40')}
                    </div>
                  </div>

                  {/* 当日持仓盈亏 & 当月持仓盈亏 */}
                  <div className="grid grid-cols-2 gap-1.5 p-1.5 rounded-lg bg-black/15 dark:bg-white/5 text-[10px] font-mono mb-2">
                    <div>
                      <span className="text-muted-text block text-[9px]">{uiText('auto.components.1198')}</span>
                      <span className={`font-bold ${todayPnl >= 0 ? 'text-danger' : 'text-success'}`}>
                        {todayPnl >= 0 ? '+' : ''}¥{todayPnl.toFixed(2)} ({todayPnlPct >= 0 ? '+' : ''}{todayPnlPct.toFixed(2)}%)
                      </span>
                    </div>
                    <div className="text-right">
                      <span className="text-muted-text block text-[9px]">{uiText('auto.components.1199')}</span>
                      <span className={`font-bold ${monthPnl >= 0 ? 'text-danger' : 'text-success'}`}>
                        {monthPnl >= 0 ? '+' : ''}¥{monthPnl.toFixed(2)} ({monthPnlPct >= 0 ? '+' : ''}{monthPnlPct.toFixed(2)}%)
                      </span>
                    </div>
                  </div>

                  <p className="text-[10px] text-muted-text line-clamp-2 leading-relaxed">
                    💡 <span className="font-medium text-foreground/90">{pred.signal_reason}</span>
                  </p>
                </div>

                <div className="flex items-center justify-between text-[9px] text-muted-text mt-2.5 pt-2 border-t border-border/30">
                  <span>{uiText('auto.components.1200')}</span>
                  <span className="flex items-center gap-0.5 text-primary group-hover:underline">
                    {uiText('auto.components.1201')} <ChevronRight className="w-3 h-3" />
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* ── 页签 2：多维度盈亏统计分析 ── */}
      {activeTab === 'analytics' && (
        <div className="flex flex-col gap-3">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div className="flex flex-col p-3 rounded-xl bg-surface/50 border border-border/40">
              <span className="text-xs font-bold text-foreground mb-2">{uiText('auto.components.1202')}</span>
              <div className="flex items-center justify-around my-2">
                <div className="text-center">
                  <span className="text-2xl font-bold font-mono text-danger">{summary.winning_trades}</span>
                  <span className="text-[10px] text-muted-text block mt-0.5">{uiText('auto.components.1203')}</span>
                </div>
                <div className="w-[1px] h-8 bg-border/40"></div>
                <div className="text-center">
                  <span className="text-2xl font-bold font-mono text-success">{summary.losing_trades}</span>
                  <span className="text-[10px] text-muted-text block mt-0.5">{uiText('auto.components.1204')}</span>
                </div>
              </div>
              <div className="w-full bg-surface rounded-full h-2 mt-1 overflow-hidden flex">
                <div className="bg-danger h-full" style={{ width: `${summary.win_rate}%` }}></div>
                <div className="bg-success h-full" style={{ width: `${100 - summary.win_rate}%` }}></div>
              </div>
            </div>

            <div className="flex flex-col p-3 rounded-xl bg-surface/50 border border-border/40">
              <span className="text-xs font-bold text-foreground mb-2">{uiText('auto.components.1205')}</span>
              <div className="flex items-center justify-between text-xs my-1 font-mono">
                <span className="text-muted-text">{uiText('auto.components.1206')}</span>
                <span className="font-bold text-danger">+¥{summary.avg_win}</span>
              </div>
              <div className="flex items-center justify-between text-xs my-1 font-mono">
                <span className="text-muted-text">{uiText('auto.components.1207')}</span>
                <span className="font-bold text-success">-¥{summary.avg_loss}</span>
              </div>
              <div className="flex items-center justify-between text-xs my-1 font-mono pt-1 border-t border-border/30">
                <span className="text-muted-text">{uiText('auto.components.1208')}</span>
                <span className="font-bold text-sky-400">{summary.win_loss_ratio} : 1</span>
              </div>
            </div>

            <div className="flex flex-col p-3 rounded-xl bg-surface/50 border border-border/40">
              <span className="text-xs font-bold text-foreground mb-2">{uiText('auto.components.1209')}</span>
              <div className="flex items-center justify-between text-xs my-1 font-mono">
                <span className="text-muted-text">{uiText('auto.components.1210')}</span>
                <span className="font-bold text-amber-400">-{summary.max_drawdown}%</span>
              </div>
              <div className="flex items-center justify-between text-xs my-1 font-mono">
                <span className="text-muted-text">{uiText('auto.components.1211')}</span>
                <span className="font-bold text-emerald-400">
                  {kellyFractionPct(summary.win_rate, summary.win_loss_ratio)}%
                </span>
              </div>
              <div className="flex items-center justify-between text-xs my-1 font-mono pt-1 border-t border-border/30">
                <span className="text-muted-text">{uiText('auto.components.1212')}</span>
                <span className="font-bold text-foreground">{summary.total_trades} {uiText('auto.components.684')}</span>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* ── 页签 3：历史复盘与结算明细 ── */}
      {activeTab === 'history' && (
        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="relative flex-1 min-w-[200px]">
              <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-text" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder={uiText('auto.components.1213')}
                className="w-full bg-surface/60 border border-border/50 rounded-lg pl-8 pr-3 py-1.5 text-xs text-foreground placeholder:text-muted-text focus:outline-none focus:border-primary"
              />
            </div>

            <button type="button" onClick={() => { Modal.confirm?.({
              title: '清空暗盘历史复盘',
              content: '确定要清空所有暗盘历史复盘记录吗？',
              okText: '清空',
              okType: 'danger',
              onOk: async () => { await t0PredictionDockApi.clearSettlements(); mutateSettle(); },
            }); }} className="px-2 py-1 text-[11px] font-medium rounded text-muted-text hover:text-danger hover:bg-danger/10 transition-colors mr-2">{uiText('auto.components.1168')}</button><div className="flex items-center gap-1 bg-surface/60 p-1 rounded-lg border border-border/40 text-xs">
              <Filter className="w-3 h-3 text-muted-text ml-1" />
              <button
                type="button"
                onClick={() => setStatusFilter('ALL')}
                className={`px-2 py-0.5 rounded text-[11px] font-medium transition-all ${
                  statusFilter === 'ALL' ? 'bg-primary text-white font-bold' : 'text-muted-text hover:text-foreground'
                }`}
              >
                {uiText('auto.components.1214')}{settleData?.trades.length || 0})
              </button>
              <button
                type="button"
                onClick={() => setStatusFilter('WIN')}
                className={`px-2 py-0.5 rounded text-[11px] font-medium transition-all ${
                  statusFilter === 'WIN' ? 'bg-danger text-white font-bold' : 'text-muted-text hover:text-foreground'
                }`}
              >
                {uiText('auto.components.1215')}
              </button>
              <button
                type="button"
                onClick={() => setStatusFilter('LOSS')}
                className={`px-2 py-0.5 rounded text-[11px] font-medium transition-all ${
                  statusFilter === 'LOSS' ? 'bg-success text-white font-bold' : 'text-muted-text hover:text-foreground'
                }`}
              >
                {uiText('auto.components.1216')}
              </button>
            </div>
          </div>

          <div className="overflow-x-auto rounded-xl border border-border/50">
            <table className="w-full text-left text-xs">
              <thead className="bg-surface/80 text-muted-text font-medium border-b border-border/40">
                <tr>
                  <th className="px-3 py-2">{uiText('auto.components.1217')}</th>
                  <th className="px-3.5 py-2">{uiText('auto.components.1218')}</th>
                  <th className="px-3.5 py-2">{uiText('auto.components.1219')}</th>
                  <th className="px-3 py-2 text-right">{uiText('auto.components.1220')}</th>
                  <th className="px-3 py-2 text-center">{uiText('auto.components.15')}</th>
                  <th className="px-3 py-2 text-center">{uiText('auto.components.748')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/30 font-mono text-[11px]">
                {filteredTrades.map((t) => (
                  <tr
                    key={t.id}
                    onClick={() => onSelectStock?.(t.code)}
                    className="hover:bg-surface/60 cursor-pointer transition-colors"
                  >
                    <td className="px-3 py-2">
                      <div className="font-bold text-foreground">{t.name}</div>
                      <div className="text-[10px] text-muted-text">{t.code}</div>
                    </td>
                    <td className="px-3 py-2">
                      <div>{t.entry_date}</div>
                      <div className="text-muted-text">¥{t.entry_price.toFixed(2)}</div>
                    </td>
                    <td className="px-3 py-2">
                      <div>{t.exit_date}</div>
                      <div className="text-muted-text">¥{t.exit_price.toFixed(2)}</div>
                    </td>
                    <td className="px-3 py-2 text-right font-bold">
                      <span className={t.realized_pnl >= 0 ? 'text-danger' : 'text-success'}>
                        {t.realized_pnl >= 0 ? `+¥${t.realized_pnl.toFixed(2)}` : `-¥${Math.abs(t.realized_pnl).toFixed(2)}`}
                      </span>
                      <span className="block text-[10px] font-medium opacity-90">
                        ({t.realized_pnl_pct >= 0 ? '+' : ''}{t.realized_pnl_pct}%)
                      </span>
                    </td>
                    <td className="px-3 py-2 text-center">
                      <span
                        className={`inline-flex items-center gap-0.5 px-2 py-0.5 rounded-full text-[10px] font-bold ${
                          t.status === 'WIN'
                            ? 'bg-danger/15 text-danger border border-danger/30'
                            : t.status === 'LOSS'
                            ? 'bg-success/15 text-success border border-success/30'
                            : 'bg-sky-500/15 text-sky-400 border border-sky-500/30'
                        }`}
                      >
                        {t.status === 'WIN' ? uiText('auto.components.1215') : t.status === 'LOSS' ? uiText('auto.components.1216') : uiText('auto.components.1221')}
                      </span>
                    </td>
                  </tr>
                ))}
                {filteredTrades.length === 0 && (
                  <tr>
                    <td colSpan={8} className="px-3 py-6 text-center text-muted-text font-sans text-xs">
                      {uiText('auto.components.1222')}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* ── 管理持仓/添加个股 Modal ── */}
      {addModalOpen && (
        <div className="fixed inset-0 z-[9999] flex items-center justify-center bg-black/60 backdrop-blur-sm p-4">
          <div className="w-full max-w-md rounded-2xl border border-border/60 bg-elevated p-5 shadow-2xl space-y-4 select-none">
            <div className="flex items-center justify-between border-b border-border/40 pb-3">
              <h4 className="text-sm font-bold text-foreground flex items-center gap-2">
                <Plus className="w-4 h-4 text-emerald-400" />
                {uiText('auto.components.1223')}
              </h4>
              <button
                type="button"
                onClick={() => setAddModalOpen(false)}
                className="p-1 text-muted-text hover:text-foreground rounded-lg hover:bg-surface"
                aria-label={uiText('auto.components.1224')}
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="space-y-3 text-xs">
              <div>
                <label className="block text-muted-text mb-1 font-medium">
                  {uiText('auto.components.1225')} <span className="text-danger">*</span>
                </label>
                <input
                  type="text"
                  value={inputCode}
                  onChange={(e) => setInputCode(e.target.value.toUpperCase())}
                  placeholder={uiText('auto.components.1226')}
                  autoFocus
                  className="w-full rounded-lg border border-border/50 bg-background px-3 py-2 text-xs font-mono focus:border-primary/60 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-muted-text mb-1 font-medium">{uiText('auto.components.1227')}</label>
                <input
                  type="text"
                  value={inputName}
                  onChange={(e) => setInputName(e.target.value)}
                  placeholder={uiText('auto.components.1228')}
                  className="w-full rounded-lg border border-border/50 bg-background px-3 py-2 text-xs focus:border-primary/60 focus:outline-none"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-muted-text mb-1 font-medium">{uiText('auto.components.1229')}</label>
                  <input
                    type="number"
                    step="0.01"
                    value={inputPrice}
                    onChange={(e) => setInputPrice(e.target.value)}
                    placeholder={uiText('auto.components.1230')}
                    className="w-full rounded-lg border border-border/50 bg-background px-3 py-2 text-xs font-mono focus:border-primary/60 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-muted-text mb-1 font-medium">{uiText('auto.components.1231')}</label>
                  <input
                    type="number"
                    step="100"
                    value={inputVolume}
                    onChange={(e) => setInputVolume(e.target.value)}
                    placeholder={uiText('auto.components.1232')}
                    className="w-full rounded-lg border border-border/50 bg-background px-3 py-2 text-xs font-mono focus:border-primary/60 focus:outline-none"
                  />
                </div>
              </div>
              <div className="p-2.5 rounded-lg bg-surface/50 border border-border/30 text-[11px] text-muted-text leading-snug">
                {uiText('auto.components.1233')} <code className="text-primary font-mono">locked_stocks</code> {uiText('auto.components.1234')}
              </div>
            </div>

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-border/30">
              <button
                type="button"
                onClick={() => setAddModalOpen(false)}
                className="px-3 py-1.5 rounded-lg text-xs text-muted-text hover:bg-surface"
              >
                {uiText('auto.components.295')}
              </button>
              <button
                type="button"
                disabled={isAdding || !inputCode.trim()}
                onClick={async () => {
                  if (!inputCode.trim() || isAdding) return;
                  setIsAdding(true);
                  try {
                    const code = inputCode.trim().toUpperCase();
                    const name = inputName.trim() || code;
                    const buyPrice = parseFloat(inputPrice) || 10.0;
                    const volume = parseInt(inputVolume, 10) || 100;

                    // 1. 写入数据库真实持仓表 locked_stocks
                    await lockedStocksApi.lockStock({
                      code,
                      name,
                      lock_price: buyPrice,
                      buy_price: buyPrice,
                      volume,
                      priority: 'ACTIVE',
                    });

                    // 2. 同步添加到 T0 盯盘矩阵
                    useT0Store.getState().ensureT0(code);

                    // 3. 刷新预测与结算数据
                    await Promise.all([mutatePred(), mutateSettle()]);

                    setAddModalOpen(false);
                    setInputCode('');
                    setInputName('');
                    setInputPrice('');
                  } catch (_err) {
                    /* ignore */
                  } finally {
                    setIsAdding(false);
                  }
                }}
                className="px-4 py-1.5 rounded-lg text-xs font-semibold bg-emerald-500/20 text-emerald-400 hover:bg-emerald-500/30 border border-emerald-500/40 disabled:opacity-50"
              >
                {isAdding ? uiText('auto.components.1235') : uiText('auto.components.1236')}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── 单股交易操作 Modal (修改成本价 / 补仓 + / 出货 - / 修改目标与止损价) ── */}
      {tradeModalState.open && tradeModalState.stock && (
        <div className="fixed inset-0 z-[9999] flex items-center justify-center bg-black/60 backdrop-blur-sm p-4">
          <div className="w-full max-w-sm rounded-2xl border border-border/60 bg-elevated p-5 shadow-2xl space-y-4 select-none">
            <div className="flex items-center justify-between border-b border-border/40 pb-3">
              <h4 className="text-sm font-bold text-foreground flex items-center gap-1.5">
                {tradeModalState.type === 'edit_price' && <Edit3 className="w-4 h-4 text-primary" />}
                {tradeModalState.type === 'edit_target_stop' && <Edit3 className="w-4 h-4 text-danger" />}
                {tradeModalState.type === 'buy' && <PlusCircle className="w-4 h-4 text-emerald-400" />}
                {tradeModalState.type === 'sell' && <MinusCircle className="w-4 h-4 text-amber-400" />}
                {tradeModalState.type === 'edit_price' && `修改成本价 • ${tradeModalState.stock.name}`}
                {tradeModalState.type === 'edit_target_stop' && `修改目标价/止损价 • ${tradeModalState.stock.name}`}
                {tradeModalState.type === 'buy' && `补仓(+) 建仓 • ${tradeModalState.stock.name}`}
                {tradeModalState.type === 'sell' && `出货(-) 减仓 • ${tradeModalState.stock.name}`}
              </h4>
              <button
                type="button"
                onClick={() => setTradeModalState({ open: false, stock: null, type: 'buy' })}
                className="p-1 text-muted-text hover:text-foreground rounded-lg hover:bg-surface"
                aria-label={uiText('auto.components.1237')}
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="space-y-3 text-xs">
              {tradeModalState.type === 'edit_target_stop' ? (
                <>
                  <div>
                    <label className="block text-muted-text mb-1 font-medium">{uiText('auto.components.1238')}</label>
                    <input
                      type="number"
                      step="0.01"
                      value={targetPriceInput}
                      onChange={(e) => setTargetPriceInput(e.target.value)}
                      placeholder={uiText('auto.components.1239')}
                      autoFocus
                      className="w-full rounded-lg border border-border/50 bg-background px-3 py-2 text-xs font-mono focus:border-danger/60 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="block text-muted-text mb-1 font-medium">{uiText('auto.components.1240')}</label>
                    <input
                      type="number"
                      step="0.01"
                      value={stopLossInput}
                      onChange={(e) => setStopLossInput(e.target.value)}
                      placeholder={uiText('auto.components.1241')}
                      className="w-full rounded-lg border border-border/50 bg-background px-3 py-2 text-xs font-mono focus:border-success/60 focus:outline-none"
                    />
                  </div>
                </>
              ) : (
                <>
                  <div>
                    <label className="block text-muted-text mb-1 font-medium">
                      {tradeModalState.type === 'edit_price' && '新买入/成本价格 (¥)'}
                      {tradeModalState.type === 'buy' && '补仓买入价格 (¥)'}
                      {tradeModalState.type === 'sell' && '出货卖出价格 (¥)'}
                    </label>
                    <input
                      type="number"
                      step="0.01"
                      value={tradePrice}
                      onChange={(e) => setTradePrice(e.target.value)}
                      placeholder={uiText('auto.components.1242')}
                      autoFocus
                      className="w-full rounded-lg border border-border/50 bg-background px-3 py-2 text-xs font-mono focus:border-primary/60 focus:outline-none"
                    />
                  </div>

                  {tradeModalState.type !== 'edit_price' && (
                    <div>
                      <label className="block text-muted-text mb-1 font-medium">
                        {tradeModalState.type === 'buy' && '补仓加仓股数 (股)'}
                        {tradeModalState.type === 'sell' && '出货平仓股数 (股)'}
                      </label>
                      <input
                        type="number"
                        step="100"
                        value={tradeVolume}
                        onChange={(e) => setTradeVolume(e.target.value)}
                        placeholder={uiText('auto.components.1243')}
                        className="w-full rounded-lg border border-border/50 bg-background px-3 py-2 text-xs font-mono focus:border-primary/60 focus:outline-none"
                      />
                    </div>
                  )}
                </>
              )}

              <div className="p-2.5 rounded-lg bg-surface/50 border border-border/30 text-[11px] text-muted-text leading-snug">
                {tradeModalState.type === 'edit_target_stop' && '💡 自定义修改个股的目标止盈价与止损控制价，更新后写入数据库留存。'}
                {tradeModalState.type === 'edit_price' && '💡 直接更新数据库中该股的持仓成本价，重新计算盈亏。'}
                {tradeModalState.type === 'buy' && '💡 系统将按加权平均自动重新计算新的成本价并追加持仓股数。'}
                {tradeModalState.type === 'sell' && '💡 系统将结算对应平仓盈亏，扣减持仓量并留存交易日志。'}
              </div>
            </div>

            <div className="flex items-center justify-end gap-2 pt-2 border-t border-border/30">
              <button
                type="button"
                onClick={() => setTradeModalState({ open: false, stock: null, type: 'buy' })}
                className="px-3 py-1.5 rounded-lg text-xs text-muted-text hover:bg-surface"
              >
                {uiText('auto.components.295')}
              </button>
              <button
                type="button"
                disabled={isSubmittingTrade || (tradeModalState.type === 'edit_target_stop' ? (!targetPriceInput.trim() || !stopLossInput.trim()) : !tradePrice.trim())}
                onClick={async () => {
                  const targetStock = tradeModalState.stock;
                  if (!targetStock || isSubmittingTrade) return;
                  setIsSubmittingTrade(true);
                  try {
                    const priceVal = parseFloat(tradePrice) || targetStock.price;
                    const volVal = parseInt(tradeVolume, 10) || 100;
                    const oldVol = targetStock.volume || 100;
                    const oldPrice = targetStock.buy_price || targetStock.price;

                    if (tradeModalState.type === 'edit_target_stop') {
                      const targetVal = parseFloat(targetPriceInput) || targetStock.target_price;
                      const stopVal = parseFloat(stopLossInput) || targetStock.stop_loss_price;
                      if (targetStock.id) {
                        await lockedStocksApi.updateStock(targetStock.id, {
                          buy_price: oldPrice,
                          volume: oldVol,
                          lock_price: targetStock.price,
                          target_price: targetVal,
                          stop_loss_price: stopVal,
                        });
                      }
                    } else if (tradeModalState.type === 'edit_price') {
                      if (targetStock.id) {
                        await lockedStocksApi.updateStock(targetStock.id, {
                          buy_price: priceVal,
                          volume: oldVol,
                          lock_price: priceVal,
                        });
                      }
                    } else if (tradeModalState.type === 'buy') {
                      const newVol = oldVol + volVal;
                      const newBuyPrice = roundToTwo(((oldPrice * oldVol) + (priceVal * volVal)) / newVol);
                      if (targetStock.id) {
                        // 流水写入失败就不改持仓：否则成本/数量已变、交易流水却缺一条，事后对不上账。
                        await lockedStocksApi.addTransaction(targetStock.id, {
                          transaction_type: 'buy',
                          price: priceVal,
                          volume: volVal,
                        });
                        await lockedStocksApi.updateStock(targetStock.id, {
                          buy_price: newBuyPrice,
                          volume: newVol,
                          lock_price: newBuyPrice,
                        });
                      }
                    } else if (tradeModalState.type === 'sell') {
                      const newVol = Math.max(0, oldVol - volVal);
                      if (targetStock.id) {
                        // 同上：出货流水写失败就中止，避免持仓已减、流水缺失导致对账不平。
                        await lockedStocksApi.addTransaction(targetStock.id, {
                          transaction_type: 'sell',
                          price: priceVal,
                          volume: volVal,
                        });
                        await lockedStocksApi.updateStock(targetStock.id, {
                          buy_price: oldPrice,
                          volume: newVol,
                          lock_price: oldPrice,
                        });
                      }
                    }

                    await Promise.all([mutatePred(), mutateSettle()]);
                    setTradeModalState({ open: false, stock: null, type: 'buy' });
                  } catch (err) {
                    console.warn('提交交易失败', err);
                    setActionError('提交交易失败：持仓未变更，请稍后重试');
                  } finally {
                    setIsSubmittingTrade(false);
                  }
                }}
                className={`px-4 py-1.5 rounded-lg text-xs font-semibold border disabled:opacity-50 ${
                  tradeModalState.type === 'buy'
                    ? 'bg-emerald-500/20 text-emerald-400 hover:bg-emerald-500/30 border-emerald-500/40'
                    : tradeModalState.type === 'sell'
                    ? 'bg-amber-500/20 text-amber-400 hover:bg-amber-500/30 border-amber-500/40'
                    : 'bg-primary/20 text-primary hover:bg-primary/30 border-primary/40'
                }`}
              >
                {isSubmittingTrade ? uiText('auto.components.296') : uiText('auto.components.1244')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
