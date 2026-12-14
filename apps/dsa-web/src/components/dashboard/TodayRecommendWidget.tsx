import React, { useState, useCallback, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion, useDragControls } from 'framer-motion';
import { LineChart, Zap, TrendingUp, RefreshCw, ChevronDown, ChevronUp, AlertCircle, ExternalLink, Sparkles } from 'lucide-react';
import clsx from 'clsx';
import api from '../../api/index';
import { useStockPoolStore } from '../../stores/stockPoolStore';
import { summarizeDailyPicks, useRecommendationSignalStore } from '../../stores/recommendationSignalStore';
import { areStockCodesEquivalent, normalizeStockCode } from '../../utils/stockCode';
import { resolveStockCategoryTag, cleanCategoryOrIndustryName } from '../../utils/stockCategoryHelper';
import { Tooltip } from '../common';
import { useMobileDockRightClass } from '../../hooks/useMobileDockRightClass';
import { subscribeFloatingWidget } from '../../utils/floatingWidgetBus';
import { uiText } from '../../i18n/translate';


/* ─────────────────────────── types ─────────────────────────── */

interface RecommendStock {
  code: string;
  name: string;
  current_price: number;
  is_top_pick: boolean;
  predicted_3d_up_prob: number;
  predicted_3d_increase: string;
  predicted_5d_up_prob: number;
  predicted_5d_increase: string;
  confidence_interval: string;
  accuracy_rate: number;
  reason: string;
  is_holding?: boolean;   // 是否为用户当前持仓股
}

interface RecommendationResponse {
  market_overview: string;
  source: string;
  stocks: RecommendStock[];
  risk_warning: string;
  candidate_pool_size?: number;
}

/* ─────────────────────────── helpers ───────────────────────── */

/** 涨跌颜色（A 股：红涨绿跌） */
const getPctColor = (val: string): string => {
  if (!val) return 'text-muted-text';
  if (val.startsWith('+') && val !== '+0.0%') return 'text-danger';
  if (val.startsWith('-')) return 'text-success';
  return 'text-muted-text';
};

/** 胜率颜色 */
const getWinRateColor = (prob: number): string => {
  if (prob >= 0.75) return 'text-danger bg-danger/10';
  if (prob >= 0.6)  return 'text-amber-500 bg-amber-500/10';
  return 'text-muted-text bg-surface/60';
};

/** 准确率展示：去掉多余 .0 */
const fmtRate = (rate: number) => {
  const pct = rate * 100;
  return Number.isInteger(pct) ? `${pct}%` : `${pct.toFixed(1)}%`;
};

/* ─────────────────────────── sub-components ────────────────── */

const SkeletonCard: React.FC = () => (
  <div className="p-3 rounded-xl border border-border/30 bg-surface/10 animate-pulse space-y-2">
    <div className="flex justify-between items-center">
      <div className="flex gap-2 items-center">
        <div className="h-4 w-20 bg-border/40 rounded" />
        <div className="h-3 w-14 bg-border/20 rounded" />
      </div>
      <div className="h-4 w-16 bg-border/40 rounded" />
    </div>
    <div className="grid grid-cols-2 gap-2">
      <div className="h-12 bg-border/20 rounded-lg" />
      <div className="h-12 bg-border/20 rounded-lg" />
    </div>
    <div className="h-3 w-full bg-border/10 rounded" />
  </div>
);

interface StockCardProps {
  stock: RecommendStock;
  isPinned: boolean;
  onPin: (e: React.MouseEvent) => void;
  onClick: () => void;
}

const StockCard: React.FC<StockCardProps> = ({ stock, isPinned, onPin, onClick }) => {
  const [reasonOpen, setReasonOpen] = useState(stock.is_top_pick); // 最佳股默认展开推荐逻辑
  const resolvedCat = resolveStockCategoryTag({
    stockCode: stock.code,
    stockName: stock.name,
  });

  return (
    <button
      type="button"
      onClick={onClick}
      className={clsx(
        'w-full text-left p-3 rounded-xl border transition-all duration-200 group',
        'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60',
        stock.is_top_pick
          ? 'border-amber-400/50 bg-gradient-to-br from-amber-500/10 via-surface/60 to-transparent shadow-[0_0_20px_rgba(251,191,36,0.12)] hover:shadow-[0_0_28px_rgba(251,191,36,0.22)] hover:border-amber-400/70 ring-1 ring-amber-500/20'
          : 'border-border/40 bg-surface/20 hover:border-amber-500/30 hover:bg-surface/40',
      )}
    >
      {/* 标签行：最佳可入手股 + 持仓标 */}
      {(stock.is_top_pick || stock.is_holding) && (
        <div className="mb-2 flex items-center gap-1.5">
          {stock.is_top_pick && (
            <span className="inline-flex items-center gap-1 rounded-full bg-gradient-to-r from-amber-400 to-amber-600 px-2.5 py-0.5 text-caption font-bold text-black shadow-sm">
              {uiText('auto.components.1331')}
            </span>
          )}
          {stock.is_holding && (
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 border border-emerald-500/30 px-2 py-0.5 text-caption font-bold text-emerald-500">
              {uiText('auto.components.1332')}
            </span>
          )}
        </div>
      )}

      {/* 名称行 + 板块类别 */}
      <div className="flex items-center justify-between gap-2 mb-2">
        <div className="flex items-center gap-1.5 min-w-0 flex-1">
          <span className="font-bold text-foreground truncate">{cleanCategoryOrIndustryName(stock.name, stock.code)}</span>
          <span
            className="shrink-0 text-microToken font-semibold px-1.5 py-0.5 rounded border leading-none"
            style={{
              color: resolvedCat.category_color,
              backgroundColor: `${resolvedCat.category_color}18`,
              borderColor: `${resolvedCat.category_color}35`,
            }}
          >
            {resolvedCat.category_name}
          </span>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <div className="flex flex-col items-end">
            <span className="font-mono text-labelToken text-muted-text">{stock.code}</span>
            <span className="font-mono text-sm font-bold text-danger">
              ¥{stock.current_price > 0 ? stock.current_price.toFixed(2) : '--'}
            </span>
          </div>
          {/* 留存按钮 */}
          <button
            type="button"
            onClick={onPin}
            aria-label={isPinned ? uiText('auto.components.2547') : uiText('auto.components.2548')}
            className={clsx(
              'p-1.5 rounded-full transition-colors shrink-0',
              isPinned
                ? 'bg-blue-500/10 text-blue-400'
                : 'bg-surface/50 text-muted-text hover:text-blue-400 hover:bg-blue-500/10',
            )}
          >
            <svg className="w-3.5 h-3.5" fill={isPinned ? 'currentColor' : 'none'} stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={isPinned ? 1 : 2} d="M5 5a2 2 0 012-2h10a2 2 0 012 2v16l-7-3.5L5 21V5z" />
            </svg>
          </button>
        </div>
      </div>

      {/* 预测网格 */}
      <div className="grid grid-cols-2 gap-2 mb-2">
        {/* 3 天 */}
        <div className="relative overflow-hidden rounded-lg border border-amber-500/25 bg-gradient-to-br from-amber-500/8 to-surface/40 p-2 group/pred">
          <div className="absolute -top-1 -right-1 opacity-10 group-hover/pred:opacity-25 transition-opacity">
            <Zap className="w-9 h-9 text-amber-500" />
          </div>
          <div className="text-caption font-semibold text-amber-500/80 mb-1 flex items-center gap-1">
            <TrendingUp className="w-3 h-3" /> {uiText('auto.components.1333')}
          </div>
          <div className="flex justify-between items-baseline relative z-10">
            <span className={clsx('text-sm font-black', getPctColor(stock.predicted_3d_increase))}>
              {stock.predicted_3d_increase}
            </span>
            <span className={clsx('text-caption font-bold px-1.5 py-0.5 rounded', getWinRateColor(stock.predicted_3d_up_prob))}>
              {Math.round(stock.predicted_3d_up_prob * 100)}{uiText('auto.components.1334')}
            </span>
          </div>
        </div>
        {/* 5 天 */}
        <div className="rounded-lg border border-border/40 bg-surface/50 p-2">
          <div className="text-caption text-muted-text mb-1">{uiText('auto.components.1335')}</div>
          <div className="flex justify-between items-baseline">
            <span className={clsx('text-xs font-bold', getPctColor(stock.predicted_5d_increase))}>
              {stock.predicted_5d_increase}
            </span>
            <span className={clsx('text-caption font-semibold px-1.5 py-0.5 rounded', getWinRateColor(stock.predicted_5d_up_prob))}>
              {Math.round(stock.predicted_5d_up_prob * 100)}{uiText('auto.components.1334')}
            </span>
          </div>
        </div>
      </div>

      {/* 准确率 & 置信 */}
      <div className="flex items-center justify-between text-caption text-muted-text mb-2">
        <span className="flex items-center gap-1">
          {uiText('auto.components.1336')}
          <span className="text-foreground/70 font-mono">{stock.confidence_interval}</span>
        </span>
        <span className="bg-emerald-500/10 text-emerald-500 px-1.5 py-0.5 rounded font-semibold">
          {uiText('auto.components.1337')} {fmtRate(stock.accuracy_rate)}
        </span>
      </div>

      {/* 推荐逻辑（可折叠） */}
      {stock.reason && (
        <div className="border-t border-border/40 pt-2 mt-1">
          <button
            type="button"
            onClick={(e) => { e.stopPropagation(); setReasonOpen(v => !v); }}
            className="flex items-center gap-1 text-caption text-muted-text hover:text-foreground/80 transition-colors w-full"
          >
            <span className="text-primary">💡</span>
            <span className="font-semibold text-foreground/70">{uiText('auto.components.1338')}</span>
            {reasonOpen ? <ChevronUp className="w-3 h-3 ml-auto" /> : <ChevronDown className="w-3 h-3 ml-auto" />}
          </button>
          {reasonOpen && (
            <p className="mt-1.5 text-labelToken leading-relaxed text-secondary-text bg-surface/30 rounded-lg p-2">
              {stock.reason}
            </p>
          )}
        </div>
      )}

      {/* 操作提示 */}
      <div className="mt-2 flex items-center gap-1 text-caption text-muted-text/60 group-hover:text-amber-500/60 transition-colors">
        <ExternalLink className="w-3 h-3" />
        <span>{uiText('auto.components.1339')}</span>
      </div>
    </button>
  );
};

/* ─────────────────────────── main widget ───────────────────── */

export const TodayRecommendWidget: React.FC = () => {
  const [isMinimized, setIsMinimized] = useState(true);
  const [opacity, setOpacity] = useState(0.95);
  const [useCache, setUseCache] = useState(true);
  const [data, setData] = useState<RecommendationResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fetchedAt, setFetchedAt] = useState<Date | null>(null);

  const navigate = useNavigate();
  const dragControls = useDragControls();
  const pinnedStocks = useStockPoolStore((state) => state.pinnedStocks);
  // 助手浮标关闭时右移补位
  const mobileDockRight = useMobileDockRightClass('today');
  // 取数成功后同步给首页「今日信号」概览卡（该卡被动读取，不自己发请求）
  const setDailySignals = useRecommendationSignalStore((state) => state.setDailySignals);

  /* ── fetch ── */
  const fetchData = useCallback(async (cache: boolean) => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.get('/api/v1/recommendation/daily', { params: { use_cache: cache } });
      setData(res.data);
      setFetchedAt(new Date());
      // 同步首页「今日信号」卡。口径必须与「今日精选」模块一致（妖股 + 稳涨 + 红利三轨合计），
      // 所以另取一次只读的 /daily-picks（读缓存文件，毫秒级）；不能拿 /daily 的 stocks 顶替
      // —— 它只聚合妖股 + 稳涨，两轨为空时会把「还有红利股」显示成 0 条。
      // 单独 try：同步失败不能连带把浮窗本体变成错误态。
      try {
        const picks = await api.get('/api/v1/recommendation/daily-picks');
        const summary = summarizeDailyPicks(picks.data);
        if (summary) setDailySignals(summary);
      } catch {
        /* 同步失败忽略，浮窗自身展示不受影响 */
      }
      if (res.data?.stocks?.length > 0) {
        setIsMinimized(false);
      }
    } catch (err: unknown) {
      console.error('Failed to fetch recommendation', err);
      const msg = (err instanceof Error) ? err.message : '获取推荐失败，请稍后重试';
      setError(msg);
    } finally {
      setLoading(false);
    }
  }, [setDailySignals]);

  const openWidget = useCallback(() => {
    setIsMinimized(false);
    if (!data && !loading) {
      void fetchData(useCache);
    }
  }, [data, fetchData, loading, useCache]);

  // 移动端入口收进页眉「更多」菜单，这里只响应展开请求
  useEffect(() => subscribeFloatingWidget('today', openWidget), [openWidget]);

  /* ── 点击股票卡片 ── */
  const handleStockClick = useCallback((stock: RecommendStock) => {
    const store = useStockPoolStore.getState();

    // 用 stockBarItems（侧边栏每只股票最新分析汇总）查找已有报告
    // 不调用 setQuery，避免触发搜索栏自动补全逻辑导致重复分析
    const existingItem = store.stockBarItems.find(
      (item) => item.stockCode && areStockCodesEquivalent(item.stockCode, stock.code) && item.reportType !== 'market_review',
    );

    if (existingItem && existingItem.id > 0) {
      useStockPoolStore.getState().markConsoleNav();
      void store.selectHistoryItem(existingItem.id);
    } else {
      useStockPoolStore.getState().markConsoleNav();
      void store.submitAnalysis({
        stockCode: stock.code,
        stockName: stock.name,
        selectionSource: 'manual',
      });
    }
    navigate('/');
  }, [navigate]);



  /* ── 切换实时 / 缓存 ── */
  const handleToggleMode = () => {
    const next = !useCache;
    setUseCache(next);
    void fetchData(next);
  };

  /* ── 格式化更新时间 ── */
  const fetchedAtStr = fetchedAt
    ? fetchedAt.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
    : null;

  /* ─────────────── render ─────────────── */
  return (
    <motion.div
      drag
      dragControls={dragControls}
      dragListener={isMinimized}
      dragConstraints={{ left: 0, right: window.innerWidth - 60, top: 0, bottom: window.innerHeight - 60 }}
      className={clsx(
        'fixed z-[90] transition-all duration-300',
        // 桌面端（lg）仍在右侧竖列最上方：T+0 1.25rem → 助手 7.75rem → 权重 10.5rem → 本浮标 13.5rem。
        // 曾出现 7.5rem 与助手 7.75rem 叠住的问题，故桌面间距由测试锁死。
        // 移动端（<lg）：收起态入口已并入页眉「更多」菜单，浮标只在桌面竖列显示。
        isMinimized && 'max-lg:hidden',
        isMinimized
          ? `${mobileDockRight} bottom-[calc(4.5rem+env(safe-area-inset-bottom))] lg:right-6 lg:bottom-[calc(13.5rem+env(safe-area-inset-bottom))] cursor-grab active:cursor-grabbing`
          : 'right-6 bottom-[calc(4.5rem+env(safe-area-inset-bottom))] lg:bottom-[calc(4rem+env(safe-area-inset-bottom))] w-[400px] rounded-2xl bg-white/96 dark:bg-slate-900/96 backdrop-blur-2xl border border-amber-500/25 shadow-[0_8px_32px_rgba(0,0,0,0.18)] overflow-hidden flex flex-col max-h-[calc(82vh-4.5rem-env(safe-area-inset-bottom))] lg:max-h-[calc(82vh-4rem-env(safe-area-inset-bottom))]',
      )}
      style={{ opacity, touchAction: isMinimized ? 'none' : 'auto' }}
    >
      {/* ── 收起态：胶囊按钮 ── */}
      {isMinimized ? (
        <Tooltip content={uiText('auto.components.1340')} side="top">
          <button
            type="button"
            onClick={openWidget}
            className="group relative flex items-center justify-center w-9 h-9 rounded-full bg-slate-900/80 dark:bg-slate-800/80 backdrop-blur-md shadow-[0_4px_16px_rgba(0,0,0,0.25)] hover:bg-slate-700/80 active:bg-slate-950/90 transition-all duration-150 text-slate-300 hover:text-white border-0 outline-none select-none cursor-pointer"
            aria-label={uiText('auto.components.1341')}
          >
            <Sparkles className="w-4 h-4 text-amber-400 group-hover:text-amber-300 transition-colors shrink-0" />
            {data?.stocks?.length ? (
              <span className="absolute -top-1 -right-1 px-1 min-w-4 h-4 flex items-center justify-center rounded-full bg-amber-500 text-slate-950 text-microToken font-bold leading-none shadow-sm">
                {data.stocks.length}
              </span>
            ) : null}
          </button>
        </Tooltip>
      ) : (
        <>
          {/* ── Header ── */}
          <div
            className="bg-gradient-to-r from-amber-500/15 to-transparent px-4 py-2.5 border-b border-amber-500/15 flex items-center justify-between cursor-grab active:cursor-grabbing shrink-0"
            onPointerDown={(e) => dragControls.start(e)}
          >
            <div className="flex items-center gap-2">
              <span className="text-base animate-pulse">👑</span>
              <div>
                <h3 className="font-bold text-amber-500 text-sm leading-tight">{uiText('auto.components.1342')}</h3>
                {fetchedAtStr && (
                  <span className="text-caption text-muted-text">
                    {data?.source === 'realtime' ? uiText('auto.components.1343') : uiText('auto.components.1344')} · {fetchedAtStr} {uiText('auto.components.304')}
                  </span>
                )}
              </div>
            </div>
            {/* Header 右侧控件 */}
            <div
              className="flex items-center gap-2"
              onPointerDown={(e) => e.stopPropagation()}
              onClick={(e) => e.stopPropagation()}
            >
              {/* 透明度 */}
              <input
                type="range" min="0.3" max="1" step="0.1"
                value={opacity}
                onChange={(e) => setOpacity(Number(e.target.value))}
                className="w-14 accent-amber-500 opacity-60 hover:opacity-100 transition-opacity"
                aria-label={uiText('auto.components.1345')}
              />
              {/* 刷新 */}
              <button
                type="button"
                onClick={() => void fetchData(useCache)}
                disabled={loading}
                className="p-1 rounded-full text-muted-text hover:text-amber-500 transition-colors disabled:opacity-40"
                aria-label={uiText('auto.components.899')}
              >
                <RefreshCw className={clsx('w-3.5 h-3.5', loading && 'animate-spin')} />
              </button>
              {/* 收起 */}
              <button
                type="button"
                onClick={() => setIsMinimized(true)}
                className="p-1 rounded-full text-muted-text hover:text-foreground hover:bg-surface/60 transition-colors text-base leading-none"
                aria-label={uiText('auto.components.102')}
              >
                −
              </button>
            </div>
          </div>

          {/* ── Content ── */}
          <div
            className="flex-1 overflow-y-auto p-3 space-y-3"
            onPointerDown={(e) => e.stopPropagation()}
          >
            {/* 模式切换 */}
            <div className="flex items-center justify-between bg-surface/40 px-3 py-2 rounded-xl border border-border/40">
              <div className="flex items-center gap-2">
                <span className="text-xs text-muted-text">{uiText('auto.components.1346')}</span>
                <span className="text-caption text-amber-500/70">{uiText('auto.components.1347')}</span>
              </div>
              <div className="flex items-center gap-2">
                <span className="text-caption text-muted-text">
                  {useCache ? <span className="text-success">{uiText('auto.components.565')}</span> : <span className="text-warning animate-pulse font-semibold">{uiText('auto.components.407')}</span>}
                </span>
                <button
                  type="button"
                  onClick={handleToggleMode}
                  disabled={loading}
                  className={clsx(
                    'relative inline-flex h-5 w-9 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none disabled:opacity-50',
                    !useCache ? 'bg-amber-500' : 'bg-border',
                  )}
                  role="switch"
                  aria-checked={!useCache}
                >
                  <span className={clsx(
                    'pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out',
                    !useCache ? 'translate-x-4' : 'translate-x-0',
                  )} />
                </button>
              </div>
            </div>

            {/* Loading */}
            {loading ? (
              <div className="space-y-3">
                <SkeletonCard />
                <SkeletonCard />
                <SkeletonCard />
                <p className="text-center text-xs text-primary/60 animate-bounce pt-1">
                  {useCache ? uiText('auto.components.1348') : uiText('auto.components.1349')}
                </p>
              </div>
            ) : error ? (
              /* Error State */
              <div className="py-6 flex flex-col items-center gap-3 text-center">
                <AlertCircle className="w-8 h-8 text-danger/60" />
                <p className="text-sm text-muted-text">{uiText('auto.components.1350')}</p>
                <p className="text-xs text-muted-text/70 max-w-[260px] break-words">{error}</p>
                <button
                  type="button"
                  onClick={() => void fetchData(useCache)}
                  className="mt-1 px-4 py-1.5 rounded-lg bg-amber-500/10 text-amber-500 text-xs font-semibold hover:bg-amber-500/20 transition-colors"
                >
                  {uiText('auto.components.206')}
                </button>
              </div>
            ) : data?.stocks?.length ? (
              <>
                {/* 行情概览 */}
                <div className="text-xs text-secondary-text leading-relaxed bg-gradient-to-r from-primary/8 to-transparent p-2.5 rounded-xl border-l-2 border-primary/60">
                  <span className="font-bold text-primary flex items-center gap-1 mb-1 text-labelToken">
                    <LineChart className="w-3.5 h-3.5" /> {uiText('auto.components.1351')}
                  </span>
                  {data.market_overview}
                </div>

                {/* 股票卡片列表 */}
                <div className="space-y-2.5">
                  {data.stocks.map((stock) => (
                    <StockCard
                      key={stock.code}
                      stock={stock}
                      isPinned={pinnedStocks.includes(normalizeStockCode(stock.code))}
                      onPin={(e) => {
                        e.stopPropagation();
                        useStockPoolStore.getState().togglePinStock(stock.code);
                      }}
                      onClick={() => handleStockClick(stock)}
                    />
                  ))}
                </div>

                {/* 免责声明 */}
                <div className="text-caption text-muted-text/70 bg-danger/4 p-2.5 rounded-xl border border-danger/10 leading-relaxed">
                  <span className="font-bold text-danger/70">{uiText('auto.components.1352')}</span>
                  {data.risk_warning}
                </div>
              </>
            ) : (
              <div className="py-10 text-center text-sm text-muted-text">
                <div className="text-3xl mb-2 opacity-40">📭</div>
                {uiText('auto.components.1353')}
              </div>
            )}
          </div>
        </>
      )}
    </motion.div>
  );
};
