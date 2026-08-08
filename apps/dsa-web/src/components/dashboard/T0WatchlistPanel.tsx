import React, { useEffect, useState, useRef, useMemo } from 'react';
import useSWR from 'swr';
import { useT0Store } from '../../stores/t0Store';
import { klineApi, type RealtimeQuote } from '../../api/kline';
import { stocksApi, type EngineSignalItem } from '../../api/stocks';
import { calcT0WatchlistSignal, T0_GRID_PCT, type T0CardSignal } from '../../utils/t0WatchlistSignal';
import { isQuoteStale, pickRefreshMs } from '../../utils/realtime';
import { X, BellRing, Activity, ArrowDownRight, ArrowUpRight, ChevronDown, Sparkles, Pin, PinOff } from 'lucide-react';
import type { VisibilityMode } from '../../hooks/useSmartVisibility';
import { motion } from 'framer-motion';

// Play a short, pleasant beep using Web Audio API
const playBeep = () => {
  try {
    const AudioContext = window.AudioContext || (window as any).webkitAudioContext;
    if (!AudioContext) return;
    const ctx = new AudioContext();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.type = 'sine';
    osc.frequency.setValueAtTime(880, ctx.currentTime);
    osc.frequency.exponentialRampToValueAtTime(1760, ctx.currentTime + 0.1);
    gain.gain.setValueAtTime(0.1, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.3);
    osc.start();
    osc.stop(ctx.currentTime + 0.3);
  } catch (e) {
    console.warn('Audio play failed', e);
  }
};

const SimpleSparkline = ({ data, color }: { data: number[], color: string }) => {
  if (data.length < 2) return <div className="w-16 h-8 bg-surface/20 rounded opacity-50"></div>;
  const min = Math.min(...data);
  const max = Math.max(...data);
  const range = max - min || 1;
  const width = 64;
  const height = 32;
  const pts = data.map((d, i) => {
    const x = (i / (data.length - 1)) * width;
    const y = height - ((d - min) / range) * height;
    return `${x},${y}`;
  }).join(' ');

  // Coordinates of the last point
  const lastX = width;
  const lastY = height - ((data[data.length - 1] - min) / range) * height;

  return (
    <div className="relative" style={{ width, height }}>
      <svg width={width} height={height} className="overflow-visible opacity-90">
        <polyline
          fill="none"
          stroke={color}
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          points={pts}
        />
      </svg>
      {/* Last point glowing dot */}
      <div 
        className="absolute w-2 h-2 rounded-full -ml-1 -mt-1" 
        style={{ left: lastX, top: lastY, backgroundColor: color, boxShadow: `0 0 6px ${color}` }}
      >
        <div className="w-full h-full rounded-full animate-ping opacity-75" style={{ backgroundColor: color }}></div>
      </div>
    </div>
  );
};

const T0Scale = ({ quote }: { quote: RealtimeQuote }) => {
  const currentPct = quote.changePct ?? 0;
  const position = Math.max(0, Math.min(100, ((currentPct + 2.5) / 5.0) * 100));

  return (
    <div className="relative w-full h-[6px] bg-black/30 dark:bg-black/50 rounded-full overflow-hidden mt-2 group-hover:h-[8px] transition-all">
      <div className="absolute inset-0 bg-gradient-to-r from-success/50 via-surface/30 to-danger/50"></div>
      
      {/* Markers */}
      <div className="absolute top-0 bottom-0 left-[10%] w-[1px] bg-success/80 opacity-70"></div> {/* -2.0% */}
      <div className="absolute top-0 bottom-0 left-[50%] w-[1px] bg-muted-text/50"></div> {/* 0% */}
      <div className="absolute top-0 bottom-0 left-[90%] w-[1px] bg-danger/80 opacity-70"></div> {/* +2.0% */}
      
      {/* Thumb（静态渲染，行情更新不触发动画，避免矩阵抖动） */}
      <div
        className="absolute top-0 bottom-0 w-[4px] -ml-[2px] bg-white rounded-full shadow-[0_0_8px_rgba(255,255,255,0.9)]"
        style={{ left: `${position}%` }}
      ></div>
    </div>
  );
};

interface T0StockCardProps {
  code: string;
  quote?: RealtimeQuote;
  /** 本系统 K 线引擎日线多周期信号（引擎评分列） */
  engineSignal?: EngineSignalItem;
  /** 该代码是否已在个股栏（有分析报告） */
  tracked?: boolean;
  onSelect: (code: string) => void;
  onToggle: (code: string) => void;
  muteAlerts: boolean;
}

const SIGNAL_STYLE: Record<T0CardSignal['action'], { chip: string; bar: string }> = {
  SELL_T:      { chip: 'bg-danger/20 text-danger ring-danger/30',        bar: 'border-danger/30 bg-danger/10' },
  BUY_T:       { chip: 'bg-success/20 text-success ring-success/30',     bar: 'border-success/30 bg-success/10' },
  HOLD:        { chip: 'bg-muted-text/10 text-muted-text ring-muted-text/20', bar: 'border-border/40 bg-surface/40' },
  WATCH_SPIKE: { chip: 'bg-amber-500/20 text-amber-500 ring-amber-500/30',   bar: 'border-amber-500/30 bg-amber-500/10' },
  BACK_VWAP:   { chip: 'bg-sky-500/20 text-sky-500 ring-sky-500/30',         bar: 'border-sky-500/30 bg-sky-500/10' },
  NO_TRADE:    { chip: 'bg-muted-text/10 text-muted-text ring-muted-text/20', bar: 'border-border/40 bg-surface/40' },
};

// 实时行情 3s 轮询时仅目标卡片的 quote 引用变化：React.memo 让其余卡片跳过整卡重渲染，
// 500+ 只盯盘场景下避免每次轮询全量重建 DOM 与信号计算
const T0StockCard: React.FC<T0StockCardProps> = React.memo(({ code, quote, engineSignal, tracked = false, onSelect, onToggle, muteAlerts }) => {
  const [history, setHistory] = useState<number[]>([]);
  const alertedRef = useRef({ high: false, low: false });
  const [isFlashing, setIsFlashing] = useState<'high' | 'low' | null>(null);
  const cardRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (quote?.price) {
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setHistory(prev => {
        if (prev.length > 0 && prev[prev.length - 1] === quote.price) return prev;
        const next = [...prev, quote.price as number];
        return next.length > 60 ? next.slice(next.length - 60) : next;
      });
    }
  }, [quote?.price]);

  const changePct = quote?.changePct ?? 0;
  const isUp = changePct > 0;
  const colorClass = isUp ? 'text-danger' : changePct < 0 ? 'text-success' : 'text-muted-text';
  const strokeColor = isUp ? '#ef4444' : changePct < 0 ? '#10b981' : '#6b7280';

  // Smart Alert Logic
  useEffect(() => {
    if (!quote?.price || !quote?.prevClose) return;
    const pct = ((quote.price - quote.prevClose) / quote.prevClose) * 100;
    
    // T+0 Thresholds (e.g. 2.5% for 5 grids)
    if (pct >= 2.5 && !alertedRef.current.high) {
      alertedRef.current.high = true;
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setIsFlashing('high');
      if (!muteAlerts) playBeep();
      setTimeout(() => setIsFlashing(null), 3000);
    } else if (pct <= -2.5 && !alertedRef.current.low) {
      alertedRef.current.low = true;
      setIsFlashing('low');
      if (!muteAlerts) playBeep();
      setTimeout(() => setIsFlashing(null), 3000);
    }
  }, [quote?.price, quote?.prevClose, muteAlerts]);

  // Spotlight Effect
  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!cardRef.current) return;
    const rect = cardRef.current.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    cardRef.current.style.setProperty('--mouse-x', `${x}px`);
    cardRef.current.style.setProperty('--mouse-y', `${y}px`);
  };

  const amplitude = quote?.high && quote?.low && quote?.prevClose 
    ? ((quote.high - quote.low) / quote.prevClose) * 100 
    : 0;

  const isHot = (quote?.volumeRatio ?? 0) > 1.5;
  const isDead = amplitude > 0 && amplitude < 1.0;

  // 每卡确定性做T信号（基于实时行情 + 卡片内滚动价格历史）
  const signal = useMemo<T0CardSignal | null>(
    () => (quote ? calcT0WatchlistSignal(quote, history) : null),
    [quote, history],
  );
  const signalStyle = signal ? SIGNAL_STYLE[signal.action] : null;
  const engineScoreColor = engineSignal?.score != null
    ? (engineSignal.score >= 62 ? '#ef4444' : engineSignal.score <= 38 ? '#10b981' : '#f59e0b')
    : '#6b7280';
  const mediumScoreColor = engineSignal?.medium_score != null
    ? (engineSignal.medium_score >= 62 ? '#ef4444' : engineSignal.medium_score <= 38 ? '#10b981' : '#f59e0b')
    : '#6b7280';

  return (
    <div
      ref={cardRef}
      onMouseMove={handleMouseMove}
      className={`group relative flex flex-col gap-2 p-3.5 rounded-xl bg-surface/60 backdrop-blur-md border
        ${isFlashing === 'high' ? 'border-danger shadow-[0_0_20px_rgba(239,68,68,0.4)] z-20' :
          isFlashing === 'low' ? 'border-success shadow-[0_0_20px_rgba(16,185,129,0.4)] z-20' :
          'border-border/40 hover:border-primary/50'}
        transition-colors duration-300 shadow-sm overflow-hidden cursor-pointer`}
      onClick={() => onSelect(code)}
    >
      {/* Spotlight Gradient overlay */}
      <div 
        className="pointer-events-none absolute -inset-px rounded-xl opacity-0 transition-opacity duration-300 group-hover:opacity-100"
        style={{
          background: `radial-gradient(150px circle at var(--mouse-x, 0) var(--mouse-y, 0), rgba(168,85,247,0.1), transparent 40%)`
        }}
      ></div>

      <div className="flex items-start justify-between relative z-10">
        <div className="flex flex-col">
          <div className="flex items-center gap-1.5 flex-nowrap overflow-hidden">
            <span className="font-bold text-foreground text-base group-hover:text-primary transition-colors whitespace-nowrap truncate max-w-[140px]">
              {quote?.stockName || code}
            </span>
            <span className="text-[10px] text-muted-text font-mono bg-black/10 dark:bg-white/10 px-1 py-0.5 rounded shadow-inner shrink-0">
              {code}
            </span>
          </div>
          
          <div className="flex items-baseline gap-2 mt-0.5">
            <span className={`text-xl font-mono font-bold ${colorClass}`}>
              {quote?.price ? quote.price.toFixed(2) : '--'}
            </span>
            <span className={`text-sm font-mono font-medium ${colorClass} flex items-center`}>
              {changePct > 0 && <ArrowUpRight className="w-3.5 h-3.5 mr-0.5" />}
              {changePct < 0 && <ArrowDownRight className="w-3.5 h-3.5 mr-0.5" />}
              {quote?.changePct !== undefined ? `${Math.abs(changePct).toFixed(2)}%` : '--'}
            </span>
          </div>
        </div>
        
        <div className="flex flex-col items-end gap-1.5">
          <SimpleSparkline data={history} color={strokeColor} />
          
          <div className="flex gap-1.5 mt-1">
            {isHot && (
              <span className="flex items-center gap-0.5 text-[9px] font-medium bg-danger/10 text-danger px-1.5 py-0.5 rounded-sm">
                <Activity className="w-2.5 h-2.5" /> 放量 {quote?.volumeRatio?.toFixed(1)}
              </span>
            )}
            {isDead && !isHot && (
              <span className="text-[9px] font-medium bg-surface text-muted-text px-1.5 py-0.5 rounded-sm">
                空间极小
              </span>
            )}
          </div>
        </div>
      </div>

      {quote?.prevClose && <T0Scale quote={quote} />}

      {/* ── 引擎评分列：本系统日线多周期信号（看多/中性/看空） ─────────── */}
      {engineSignal?.available && engineSignal.score != null && (
        <div className="relative z-10 flex items-center gap-1.5 text-[10px] px-2 py-1 rounded-md bg-black/10 dark:bg-white/5">
          <span className="font-bold font-mono text-xs" style={{ color: engineScoreColor }}>
            {engineSignal.score.toFixed(0)}
          </span>
          <span className="text-muted-text shrink-0">引擎</span>
          <span className="text-muted-text font-medium truncate min-w-0">
            {engineSignal.action_label ?? '--'}
            {engineSignal.bias ? ` · ${engineSignal.bias}` : ''}
          </span>
          {engineSignal.medium_score != null && (
            <span
              className="shrink-0 font-mono font-semibold text-[10px]"
              style={{ color: mediumScoreColor }}
              aria-label={`中期评分 ${engineSignal.medium_score.toFixed(0)}${engineSignal.medium_adjustments && Object.keys(engineSignal.medium_adjustments).length > 0 ? `（5日权重校准 ${Object.entries(engineSignal.medium_adjustments).map(([k, v]) => `${k}${v >= 0 ? '+' : ''}${v}`).join(' · ')}）` : ''}`}
            >
              中{engineSignal.medium_score.toFixed(0)}
            </span>
          )}
          <span className="ml-auto flex items-center gap-1 shrink-0">
            {engineSignal.weekly_trend === 'up' && <span className="text-danger font-medium">周多</span>}
            {engineSignal.weekly_trend === 'down' && <span className="text-success font-medium">周空</span>}
          </span>
        </div>
      )}

      {/* ── 每卡实时做T推荐 ─────────────────────────────────────── */}
      {signal && signalStyle && (
        <div className={`relative z-10 rounded-lg border px-2.5 py-2 flex flex-col gap-1.5 ${signalStyle.bar}`}>
          <div className="flex items-center justify-between gap-2">
            <span className={`text-[11px] font-bold px-1.5 py-0.5 rounded ring-1 flex items-center gap-1 ${signalStyle.chip}`}>
              {signal.action === 'SELL_T' && '↓ 高抛'}
              {signal.action === 'BUY_T' && '↑ 低吸'}
              {signal.action === 'HOLD' && '· 观望'}
              {signal.action === 'WATCH_SPIKE' && '⚡ 急冲观察'}
              {signal.action === 'BACK_VWAP' && '↔ 贴均操作'}
              {signal.action === 'NO_TRADE' && '⏸ 休市'}
            </span>
            <span className="text-[10px] text-muted-text font-mono flex items-center gap-1">
              做T评分
              <span className={`font-bold ${signal.score >= 70 ? 'text-danger' : signal.score >= 50 ? 'text-amber-400' : 'text-muted-text'}`}>
                {signal.score}
              </span>
            </span>
          </div>
          <div className="text-[10px] leading-snug text-muted-text">{signal.reason}</div>
          {(signal.entryHint || signal.exitHint || signal.stopHint) && (
            <div className="flex flex-wrap gap-x-2 gap-y-0.5 text-[10px] leading-snug">
              {signal.entryHint && <span className="flex items-center gap-0.5"><span className="text-success">买</span>{signal.entryHint}</span>}
              {signal.exitHint && <span className="flex items-center gap-0.5"><span className="text-danger">卖</span>{signal.exitHint}</span>}
              {signal.stopHint && <span className="flex items-center gap-0.5"><span className="text-amber-400">损</span>{signal.stopHint}</span>}
            </div>
          )}
          {signal.vwap != null && (
            <div className="text-[9px] font-mono text-muted-text/80 flex items-center justify-between gap-1 mt-1 bg-black/5 dark:bg-white/5 p-1 rounded">
              <span className="whitespace-nowrap shrink-0">黄线 {signal.vwap.toFixed(2)}</span>
              <span className="whitespace-nowrap shrink-0">白线{signal.gridsFromVwap >= 0 ? '+' : ''}{signal.gridsFromVwap.toFixed(1)}格</span>
              <span className="whitespace-nowrap shrink-0">振幅 {signal.amplitudePct.toFixed(2)}%</span>
            </div>
          )}
        </div>
      )}

      {/* 是否已在个股栏标记 + 数据延迟提示 */}
      <div className="relative z-10 flex items-center gap-1.5 text-[9px] bg-black/5 dark:bg-white/5 p-1.5 rounded-lg mt-auto">
        {isQuoteStale(quote) && (
          <span className="px-1.5 py-0.5 rounded ring-1 shrink-0 bg-yellow-500/15 text-yellow-500 ring-yellow-500/30">
            ⚠ 数据延迟
          </span>
        )}
        <span className={`px-1.5 py-0.5 rounded ring-1 shrink-0 ${tracked ? 'bg-emerald-500/15 text-emerald-400 ring-emerald-500/30' : 'bg-amber-500/15 text-amber-400 ring-amber-500/30'}`}>
          {tracked ? '✓ 已在个股栏' : '未分析'}
        </span>
        <span className="text-muted-text/70 truncate min-w-0">
          {tracked ? '点击直接打开报告' : '点击将先分析再看结果'}
        </span>
      </div>

      {/* Remove Button - Appears on hover */}
      <button
        onClick={(e) => { e.stopPropagation(); onToggle(code); }}
        className="absolute top-2 right-2 p-1.5 rounded-lg opacity-0 group-hover:opacity-100 hover:bg-danger/20 text-muted-text hover:text-danger transition-all z-20 backdrop-blur-md"
        aria-label="解除监控"
      >
        <X className="w-3.5 h-3.5" />
      </button>
    </div>
  );
});

interface T0WatchlistPanelProps {
  onSelectStock: (code: string) => void;
  /** 判断某代码是否已在个股栏（有分析报告），用于点击行为与卡片标记 */
  isTracked?: (code: string) => boolean;
  /** 父级智能显隐：整体是否可见（滚动隐藏时停用行情轮询） */
  visible?: boolean;
  /** 显隐模式（auto/pinned-open/pinned-closed） */
  visibilityMode?: VisibilityMode;
  /** 点击显隐模式按钮：智能→锁定隐藏→锁定显示→智能 循环 */
  onToggleVisibility?: () => void;
}

export const T0WatchlistPanel: React.FC<T0WatchlistPanelProps> = ({ onSelectStock, isTracked, visible = true, visibilityMode = 'auto', onToggleVisibility }) => {
  const { t0Watchlist, toggleT0, t0Collapsed, setT0Collapsed } = useT0Store();
  const [muteAlerts, setMuteAlerts] = useState(false);
  // 窄屏（手机）默认折叠，避免矩阵挡住下方操作区；用户手动切换后记住选择
  const [isNarrow] = useState(() => typeof window !== 'undefined' && window.innerWidth < 768);
  const collapsed = t0Collapsed ?? isNarrow;

  // 内容折叠状态：父级隐藏（滚动/锁定）时视为折叠，同时停用行情轮询
  const effectiveCollapsed = collapsed || !visible;

  // Poll real-time quotes every 5 seconds for faster T0 reaction
  const { data: quotesData } = useSWR(
    t0Watchlist.length > 0 ? ['t0-realtime-quotes', t0Watchlist.join(',')] : null,
    () => klineApi.getRealtimeQuotesBatch(t0Watchlist),
    {
      // 自适应刷新节奏：盘中 3s / 非盘中 15s / 折叠或页面隐藏 30s（WS 推送负责盘中即时性）
      refreshInterval: (latest) =>
        pickRefreshMs({
          trading: latest?.items?.some((q) => q.isTrading) ?? false,
          collapsed: effectiveCollapsed,
          hidden: typeof document !== 'undefined' && document.hidden,
        }),
      keepPreviousData: true,
    }
  );

  const quotesMap = useMemo(() => {
    const map = new Map<string, RealtimeQuote>();
    if (quotesData?.items) {
      quotesData.items.forEach(item => map.set(item.stockCode, item));
    }
    return map;
  }, [quotesData]);

  // 引擎评分列：本系统日线多周期信号，10 分钟随后端缓存刷新（避免打爆数据源）
  const { data: engineSignalsData } = useSWR(
    t0Watchlist.length > 0 ? ['t0-engine-signals', t0Watchlist.join(',')] : null,
    () => stocksApi.getEngineSignals(t0Watchlist),
    {
      refreshInterval: 10 * 60 * 1000,
      keepPreviousData: true,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
    },
  );

  const engineSignalsMap = useMemo(() => {
    const map = new Map<string, EngineSignalItem>();
    if (engineSignalsData?.items) {
      engineSignalsData.items.forEach(item => map.set(item.stock_code, item));
    }
    return map;
  }, [engineSignalsData]);

  if (t0Watchlist.length === 0) {
    return null;
  }

  return (
    <div
      className={`flex flex-col gap-3 md:gap-4 ${collapsed ? 'p-3' : 'p-3.5 md:p-5'} bg-gradient-to-br from-surface/80 via-elevated/90 to-surface/80 backdrop-blur-xl border border-primary/20 rounded-2xl shadow-2xl shadow-primary/5 relative overflow-hidden select-none`}
    >
      {/* Decorative background elements */}
      <div className="absolute -top-32 -right-32 w-96 h-96 bg-primary/10 rounded-full blur-[80px] pointer-events-none"></div>
      <div className="absolute -bottom-32 -left-32 w-80 h-80 bg-blue-500/10 rounded-full blur-[80px] pointer-events-none"></div>
      
      <div className="flex items-center justify-between relative z-10">
        <div className="flex items-center gap-3 text-sm font-medium">
          <div className="relative flex items-center justify-center">
            <span className="absolute w-3 h-3 rounded-full bg-primary/40 animate-ping"></span>
            <span className="relative w-2 h-2 rounded-full bg-primary"></span>
          </div>
          <span className="text-primary text-base tracking-widest font-bold drop-shadow-sm uppercase">
            T+0 实时监控矩阵
          </span>
          <span className="px-2 py-0.5 rounded-md bg-primary/15 text-primary text-xs font-bold ring-1 ring-primary/30">
            {t0Watchlist.length} 支
          </span>
        </div>
        
        <div className="flex items-center gap-1.5">
          {onToggleVisibility && (
            <button
              type="button"
              onClick={onToggleVisibility}
              aria-label={
                visibilityMode === 'auto'
                  ? '随页面滚动浏览（点击改为收起并固定）'
                  : visibilityMode === 'pinned-closed'
                    ? '已收起：滚动到页面顶部自动展开（点击改为固定显示）'
                    : '已固定显示（点击恢复智能跟随）'
              }
              className={`flex items-center gap-1 px-1.5 py-1 rounded-lg text-[10px] font-medium transition-all ${
                visibilityMode === 'auto'
                  ? 'bg-primary/10 text-primary hover:bg-primary/20'
                  : visibilityMode === 'pinned-open'
                    ? 'bg-emerald-500/10 text-emerald-400 hover:bg-emerald-500/20'
                    : 'bg-amber-500/10 text-amber-400 hover:bg-amber-500/20'
              }`}
            >
              {visibilityMode === 'auto'
                ? <Sparkles className="w-3.5 h-3.5" />
                : visibilityMode === 'pinned-open'
                  ? <Pin className="w-3.5 h-3.5" />
                  : <PinOff className="w-3.5 h-3.5" />}
              <span className="hidden sm:inline">
                {visibilityMode === 'auto' ? '智能' : visibilityMode === 'pinned-open' ? '固定显示' : '固定隐藏'}
              </span>
            </button>
          )}
          <button
            onClick={() => setMuteAlerts(!muteAlerts)}
            className={`p-1.5 rounded-lg transition-all duration-300 ${muteAlerts ? 'text-muted-text hover:bg-surface' : 'text-primary bg-primary/10 hover:bg-primary/20 shadow-[0_0_10px_rgba(168,85,247,0.2)]'}`}
            aria-label={muteAlerts ? "开启警报声音" : "关闭警报声音"}
          >
            <BellRing className={`w-4 h-4 ${muteAlerts ? 'opacity-50' : ''}`} />
            {muteAlerts && (
              <div className="absolute w-5 h-[1.5px] bg-muted-text rotate-45 -ml-0.5 mt-[-10px]"></div>
            )}
          </button>
          <button
            onClick={() => setT0Collapsed(!collapsed)}
            className="p-1.5 rounded-lg text-primary bg-primary/10 hover:bg-primary/20 transition-all"
            aria-label={collapsed ? "展开监控矩阵" : "收起监控矩阵"}
          >
            <ChevronDown className={`w-4 h-4 transition-transform duration-300 ${collapsed ? '' : 'rotate-180'}`} />
          </button>
        </div>
      </div>

      {!collapsed && (
          <div className="flex flex-col gap-4 overflow-hidden relative z-10">
            {/* 内容区域：全部监控个股卡片，平滑过渡效果 */}
            <div className="relative min-h-[220px]">
              <motion.div
                key="t0-grid"
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.2 }}
                data-t0-scroll-region 
                className="md:max-h-[28vh] md:overflow-y-auto md:pr-1"
              >
                <div className="flex md:grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-3 md:gap-4 overflow-x-auto snap-x snap-mandatory md:snap-none md:overflow-x-visible pb-2 md:pb-0 -mx-1 px-1 md:mx-0 md:px-0">
                  {t0Watchlist.map((code) => (
                    <div key={code} className="snap-start shrink-0 w-[80%] min-w-[260px] max-w-[320px] md:w-auto md:min-w-0 md:max-w-none">
                      <T0StockCard
                        code={code}
                        quote={quotesMap.get(code)}
                        engineSignal={engineSignalsMap.get(code)}
                        tracked={isTracked?.(code)}
                        onSelect={onSelectStock}
                        onToggle={toggleT0}
                        muteAlerts={muteAlerts}
                      />
                    </div>
                  ))}
                </div>
              </motion.div>
            </div>
            
            <div className="flex items-center gap-3 text-xs text-muted-text/90 bg-black/20 dark:bg-black/40 px-3 py-2.5 rounded-lg border border-white/5 dark:border-white/5">
              <span className="flex-shrink-0 text-primary font-medium">💡 实时做T信号：</span>
              <div className="flex flex-wrap gap-2 items-center">
                <span>黄白 3格内管住双手；</span>
                <span className="flex items-center gap-1">上偏 5格 (<span className="text-danger font-mono font-bold">+{T0_GRID_PCT * 5}%</span>) <span className="bg-danger/20 text-danger px-1 rounded-sm">高抛</span>；</span>
                <span className="flex items-center gap-1">下偏 5格 (<span className="text-success font-mono font-bold">-{T0_GRID_PCT * 5}%</span>) <span className="bg-success/20 text-success px-1 rounded-sm">低吸</span>；</span>
                <span>回落均价接回；</span>
                <span>卡片内「引擎评分」= 本系统日线多周期信号，辅助判断当日做T方向；</span>
                <span>点击卡片：已在个股栏直接打开报告，未分析则先分析。</span>
                <span className="opacity-60">卡片右上角「解除监控」可移出盯盘。</span>
              </div>
            </div>
        </div>
      )}

      {collapsed && (
        <div className="relative z-10 flex items-center gap-2 text-xs text-muted-text/80 px-1 pb-0.5">
          <span>矩阵已收起（{t0Watchlist.length} 支监控中）</span>
          <span className="opacity-50">点击箭头展开 · 随页面滚动浏览全部监控</span>
        </div>
      )}
    </div>
  );
};
