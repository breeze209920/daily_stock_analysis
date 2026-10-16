import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import useSWR from 'swr';
import { useT0Store } from '../../stores/t0Store';
import { klineApi, type RealtimeQuote } from '../../api/kline';
import { stocksApi, type EngineSignalItem } from '../../api/stocks';
import { alertsApi } from '../../api/alerts';
import type { AlertRuleItem } from '../../types/alerts';
import { lockedStocksApi, type LockedStock } from '../../api/lockedStocks';
import { calcT0WatchlistSignal, type T0CardSignal } from '../../utils/t0WatchlistSignal';
import { buildT0PositionLedger, type T0LedgerTrack } from '../../utils/t0PositionLedger';
import { T0_GRID_PCT } from '../../utils/t0Shared';
import { isQuoteStale, parseQuoteTime, QUOTE_TIME_ZONE } from '../../utils/realtime';
import { useRealtimeQuotesBatch } from '../../hooks/useRealtimeQuote';
import { Tooltip } from '../common';
import { areStockCodesEquivalent } from '../../utils/stockCode';
import {
  X, Bell, BellRing, Activity, ArrowDownRight, ArrowUpRight, ChevronDown, ChevronsDownUp, ChevronsUpDown,
  Sparkles, Pin, PinOff, Settings2, ArrowDownAZ, ArrowUpAZ, ShieldCheck, ShieldAlert, Eye,
  RefreshCw, TriangleAlert,
} from 'lucide-react';
import type { VisibilityMode } from '../../hooks/useSmartVisibility';
import { motion } from 'framer-motion';
import { playBeep } from '../../utils/beep';

const SimpleSparkline = ({ data, color, width = 48, height = 22 }: { data: number[], color: string, width?: number, height?: number }) => {
  if (data.length < 2) return <div className="bg-surface/20 rounded opacity-50 shrink-0" style={{ width, height }}></div>;
  const min = Math.min(...data);
  const max = Math.max(...data);
  const range = max - min || 1;
  const padX = 2;
  const padY = 2;
  const usableW = Math.max(1, width - padX * 2);
  const usableH = Math.max(1, height - padY * 2);
  const pts = data.map((d, i) => {
    const x = padX + (i / (data.length - 1)) * usableW;
    const y = height - padY - ((d - min) / range) * usableH;
    return `${x},${y}`;
  }).join(' ');

  // Coordinates of the last point
  const lastX = padX + usableW;
  const lastY = height - padY - ((data[data.length - 1] - min) / range) * usableH;

  return (
    <div className="relative shrink-0" style={{ width, height }}>
      <svg width={width} height={height} className="overflow-visible opacity-90 block">
        <polyline
          fill="none"
          stroke={color}
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
          points={pts}
        />
      </svg>
      {/* Last point glowing dot */}
      <div 
        className="absolute w-1.5 h-1.5 rounded-full -ml-[3px] -mt-[3px]" 
        style={{ left: lastX, top: lastY, backgroundColor: color, boxShadow: `0 0 5px ${color}` }}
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
  /** 是否为持仓锁定股（面板排序优先展示；卡片本身不再显示锁定标记） */
  locked?: boolean;
  /** 换手率异常波动预警阈值（%），超过则卡片预警 */
  turnoverAlertPct?: number | null;
  /** 涨跌%个点离场预警阈值（%），如 2.0 代表涨跌 2 个点就离场 */
  exitAlertPct?: number | null;
  /** 该股票是否有生效中的预警规则（点亮 🔔 预警按钮） */
  hasActiveAlert?: boolean;
  /** 该股票生效中的预警规则列表 */
  activeAlertRules?: AlertRuleItem[];
  /** 预警规则变更（增删/禁用）回调 */
  onAlertRuleChanged?: () => void;
  onSetExitAlertPct?: (pct: number | null) => void;
  /** 卡片「功能设置」内点击「换手率预警」：打开面板级换手率弹窗（锚定到点击位置） */
  onOpenTurnoverSettings?: (anchor: { top: number; right: number }) => void;
  /** 卡片详情是否展开（受控：默认收起为缩小版，只显示到涨跌色条） */
  expanded?: boolean;
  /** 切换卡片详情展开/收起（仅标题行 chevron 触发；点卡片本体始终打开个股） */
  onToggleExpand?: (code: string) => void;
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
  FORCE_SELL_T:{ chip: 'bg-purple-500/20 text-purple-500 ring-purple-500/30 animate-pulse', bar: 'border-purple-500/30 bg-purple-500/10' },
  NO_TRADE:    { chip: 'bg-muted-text/10 text-muted-text ring-muted-text/20', bar: 'border-border/40 bg-surface/40' },
};

const LedgerTrackCard = ({ track }: { track: T0LedgerTrack }) => {
  const prefix = track.label === '短线台账' ? 'T' : '中';
  return (
    <div className="rounded-lg border border-border/30 bg-black/10 dark:bg-white/5 px-2 py-1.5">
      <div className="flex items-center justify-between gap-1">
        <span className="text-[10px] font-bold text-foreground">{track.label}</span>
        <span className="truncate text-[9px] font-semibold text-primary">
          {track.direction}
          {track.score != null ? ` · ${track.score.toFixed(0)}` : ''}
        </span>
      </div>
      {track.state === 'active' ? (
        <div className="mt-1 grid grid-cols-[42px_minmax(0,1fr)] gap-x-1 gap-y-0.5 text-[9px] leading-tight">
          <span className="text-muted-text">{prefix}入</span><span className="min-w-0 text-foreground/90 break-words">{track.entry}</span>
          <span className="text-muted-text">{prefix}防</span><span className="min-w-0 text-amber-400 break-words">{track.stop}</span>
          <span className="text-muted-text">{prefix}标</span><span className="min-w-0 text-danger/90 break-words">{track.target}</span>
          {track.risk ? <><span className="text-muted-text">{prefix}险</span><span className="min-w-0 text-muted-text break-words">{track.risk}</span></> : null}
        </div>
      ) : null}
      <p className={`text-[9px] leading-tight text-muted-text ${track.state === 'active' ? 'mt-1 line-clamp-2' : 'mt-1.5'}`}>
        {track.detail}
      </p>
    </div>
  );
};

// 实时行情 3s 轮询时仅目标卡片的 quote 引用变化：React.memo 让其余卡片跳过整卡重渲染，
// 500+ 只盯盘场景下避免每次轮询全量重建 DOM 与信号计算
const T0StockCard: React.FC<T0StockCardProps> = React.memo(({
  code,
  quote,
  engineSignal,
  tracked = false,
  locked = false,
  turnoverAlertPct = null,
  exitAlertPct = null,
  hasActiveAlert = false,
  activeAlertRules = [],
  onAlertRuleChanged,
  onSetExitAlertPct,
  onOpenTurnoverSettings,
  expanded = false,
  onToggleExpand,
  onSelect,
  onToggle,
  muteAlerts,
}) => {
  const [history, setHistory] = useState<number[]>([]);
  const [turnoverHistory, setTurnoverHistory] = useState<number[]>([]);
  const alertedRef = useRef({ high: false, low: false });
  const exitAlertedRef = useRef(false);
  const [isFlashing, setIsFlashing] = useState<'high' | 'low' | null>(null);
  const [turnoverFlash, setTurnoverFlash] = useState(false);
  const turnoverAlertedRef = useRef(false);
  const cardRef = useRef<HTMLDivElement>(null);

  // 快捷价格预警（收藏→预警闭环：盯盘卡片直达建规则）
  const [alertOpen, setAlertOpen] = useState(false);
  const [alertAnchor, setAlertAnchor] = useState<{ top: number; right: number } | null>(null);
  const [alertPrice, setAlertPrice] = useState('');
  const [alertDir, setAlertDir] = useState<'above' | 'below'>('above');
  const [alertBusy, setAlertBusy] = useState(false);
  const [alertMsg, setAlertMsg] = useState<string | null>(null);
  const alertPopupRef = useRef<HTMLDivElement>(null);

  // 单卡片离场%个点设置弹窗
  const [exitOpen, setExitOpen] = useState(false);
  const [exitAnchor, setExitAnchor] = useState<{ top: number; right: number } | null>(null);
  const [exitInput, setExitInput] = useState('');
  const exitPopupRef = useRef<HTMLDivElement>(null);

  // 卡片底部「功能设置」入口（下拉菜单：价格预警 / 离场保护 / 换手预警）
  const [settingsOpen, setSettingsOpen] = useState(false);
  const settingsBtnRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!exitOpen) return;
    const onDocClick = (e: MouseEvent) => {
      const el = e.target as Node;
      const inPopup = exitPopupRef.current && exitPopupRef.current.contains(el);
      if (!inPopup) setExitOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [exitOpen]);

  // 点击「功能设置」菜单外关闭
  useEffect(() => {
    if (!settingsOpen) return;
    const onDocClick = (e: MouseEvent) => {
      const el = e.target as Node;
      if (settingsBtnRef.current && settingsBtnRef.current.contains(el)) return;
      setSettingsOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [settingsOpen]);

  // 功能设置菜单项：分别打开价格预警 / 离场保护 / 换手预警弹窗
  const openSettingsAlert = (e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
    setAlertAnchor({ top: rect.bottom + 6, right: Math.max(8, window.innerWidth - rect.right) });
    setAlertPrice(quote?.price != null ? quote.price.toFixed(2) : '');
    setAlertDir('above');
    setAlertMsg(null);
    setAlertOpen(true);
    setSettingsOpen(false);
  };
  const openSettingsExit = (e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
    setExitAnchor({ top: rect.bottom + 6, right: Math.max(8, window.innerWidth - rect.right) });
    setExitInput(String(exitAlertPct ?? 2.0));
    setExitOpen(true);
    setSettingsOpen(false);
  };
  const openSettingsTurnover = (e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
    onOpenTurnoverSettings?.({ top: rect.bottom + 6, right: Math.max(8, window.innerWidth - rect.right) });
    setSettingsOpen(false);
  };

  // 点击弹窗与按钮外部关闭
  useEffect(() => {
    if (!alertOpen) return;
    const onDocClick = (e: MouseEvent) => {
      const el = e.target as Node;
      const inPopup = alertPopupRef.current && alertPopupRef.current.contains(el);
      if (!inPopup) setAlertOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [alertOpen]);

  const submitAlert = async () => {
    const v = parseFloat(alertPrice);
    if (!Number.isFinite(v) || v <= 0) { setAlertMsg('请输入有效目标价'); return; }
    setAlertBusy(true);
    setAlertMsg(null);
    try {
      await alertsApi.createRule({
        name: `${code} ${alertDir === 'above' ? '突破' : '跌破'} ${v.toFixed(2)}`,
        targetScope: 'single_symbol',
        target: code,
        alertType: 'price_cross',
        parameters: { direction: alertDir, price: v },
        severity: 'warning',
        enabled: true,
      });
      setAlertMsg('✅ 预警规则已创建');
      onAlertRuleChanged?.();
      window.setTimeout(() => { setAlertOpen(false); setAlertMsg(null); }, 900);
    } catch {
      setAlertMsg('创建失败，请稍后重试');
    } finally {
      setAlertBusy(false);
    }
  };

  useEffect(() => {
    if (quote?.price) {
      setHistory(prev => {
        if (prev.length > 0 && prev[prev.length - 1] === quote.price) return prev;
        const next = [...prev, quote.price as number];
        return next.length > 60 ? next.slice(next.length - 60) : next;
      });
    }
  }, [quote?.price]);

  useEffect(() => {
    const rate = quote?.turnoverRate;
    if (rate != null && rate > 0) {
      setTurnoverHistory(prev => {
        if (prev.length > 0 && prev[prev.length - 1] === rate) return prev;
        const next = [...prev, rate];
        return next.length > 60 ? next.slice(next.length - 60) : next;
      });
    }
  }, [quote?.turnoverRate]);

  const changePct = quote?.changePct ?? 0;
  const absChangePct = Math.abs(changePct);
  const effectiveExitPct = exitAlertPct ?? 2.0;
  const isExitReached = exitAlertPct != null && exitAlertPct > 0 ? absChangePct >= exitAlertPct : false;

  // 涨跌%个点离场预警：超过/达到设定阈值时播放声音
  useEffect(() => {
    if (isExitReached) {
      if (!exitAlertedRef.current) {
        exitAlertedRef.current = true;
        if (!muteAlerts) playBeep();
      }
    } else {
      exitAlertedRef.current = false;
    }
  }, [isExitReached, muteAlerts]);

  // 换手率异常波动预警：超过阈值闪烁 + 提示音，回落后可重新触发
  useEffect(() => {
    const rate = quote?.turnoverRate;
    if (rate == null || turnoverAlertPct == null || rate <= 0) return;
    if (rate >= turnoverAlertPct) {
      if (!turnoverAlertedRef.current) {
        turnoverAlertedRef.current = true;
        setTurnoverFlash(true);
        if (!muteAlerts) playBeep();
        setTimeout(() => setTurnoverFlash(false), 3000);
      }
    } else {
      turnoverAlertedRef.current = false;
    }
  }, [quote?.turnoverRate, turnoverAlertPct, muteAlerts]);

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

  // 换手率区间：>25 超高风险 / 8-25 高活跃 / 3-8 中度 / 1-3 低活跃 / <1 死寂
  const turnoverRate = quote?.turnoverRate ?? 0;
  const turnoverBadgeClass =
    turnoverRate > 25 ? 'bg-danger/20 text-danger ring-danger/30'
    : turnoverRate > 8 ? 'bg-orange-500/20 text-orange-400 ring-orange-500/30'
    : turnoverRate > 3 ? 'bg-sky-500/20 text-sky-400 ring-sky-500/30'
    : turnoverRate > 1 ? 'bg-muted-text/10 text-muted-text ring-muted-text/20'
    : 'bg-muted-text/5 text-muted-text/60 ring-muted-text/15';
  const turnoverStroke = turnoverRate > 8 ? '#f97316' : turnoverRate > 3 ? '#0ea5e9' : '#6b7280';
  const turnoverAlert = turnoverAlertPct != null && turnoverRate > 0 && turnoverRate >= turnoverAlertPct;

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
  const positionLedger = useMemo(
    () => buildT0PositionLedger({ quote, signal, engineSignal, locked, tracked }),
    [quote, signal, engineSignal, locked, tracked],
  );

  return (
    <>
    <div
      ref={cardRef}
      onMouseMove={handleMouseMove}
      onMouseEnter={() => klineApi.prefetchMultiPeriodKLine?.(code, { periods: ['1min', 'day'], withAnnotations: false, fast: true })}
      onTouchStart={() => klineApi.prefetchMultiPeriodKLine?.(code, { periods: ['1min', 'day'], withAnnotations: false, fast: true })}
      data-testid="t0-card"
      data-code={code}
      className={`group relative flex flex-col gap-2 p-3.5 rounded-xl bg-surface/60 backdrop-blur-md border
        ${isExitReached ? 'border-danger shadow-[0_0_20px_rgba(239,68,68,0.45)] z-20' :
          turnoverFlash ? 'border-amber-500 shadow-[0_0_20px_rgba(245,158,11,0.45)] z-20' :
          isFlashing === 'high' ? 'border-danger shadow-[0_0_20px_rgba(239,68,68,0.4)] z-20' :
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

      {/* 首行：股票名称（左） + 展开/收起 + 股票代码固定在最右边 */}
      <div className="flex items-center justify-between gap-2 min-w-0 relative z-10">
        <span className="font-bold text-foreground text-[15px] leading-tight group-hover:text-primary transition-colors truncate min-w-0 flex-1">
          {quote?.stockName || code}
        </span>
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); onToggleExpand?.(code); }}
          aria-label={expanded ? `${code} 收起详情` : `${code} 展开详情`}
          title={expanded ? '收起详情' : '展开详情'}
          className="flex items-center justify-center w-5 h-5 rounded-md bg-black/10 dark:bg-white/10 text-muted-text hover:text-primary hover:bg-primary/15 transition-all shrink-0"
        >
          <ChevronDown className={`w-3 h-3 transition-transform duration-200 ${expanded ? 'rotate-180' : ''}`} />
        </button>
        <span className="text-[9px] text-muted-text font-mono bg-black/10 dark:bg-white/10 px-1 py-0.5 rounded shadow-inner shrink-0">
          {code}
        </span>
      </div>

      {/* 第二行：最新价格与涨跌 + 迷你走势图 */}
      <div className="flex items-center justify-between gap-2 mt-0.5 relative z-10">
        <div className="flex items-baseline gap-2 min-w-0">
          <span className={`text-[22px] leading-none font-mono font-bold ${colorClass}`}>
            {quote?.price ? quote.price.toFixed(2) : '--'}
          </span>
          <span className={`text-sm font-mono font-semibold ${colorClass} flex items-center shrink-0`}>
            {changePct > 0 && <ArrowUpRight className="w-3.5 h-3.5 mr-0.5" />}
            {changePct < 0 && <ArrowDownRight className="w-3.5 h-3.5 mr-0.5" />}
            {quote?.changePct !== undefined ? `${Math.abs(changePct).toFixed(2)}%` : '--'}
          </span>
        </div>

        <div className="shrink-0">
          <SimpleSparkline data={history} color={strokeColor} width={40} height={24} />
        </div>
      </div>

      {/* 徽标行：状态提示（入场/离场/观望） + 放量/空间极小，越界也不换行 */}
      <div className="relative z-10 flex flex-nowrap items-center gap-1.5 -mt-1 overflow-x-auto no-scrollbar">
        {signal && signalStyle ? (
          <span
            data-testid={`t0-status-${code}`}
            className={`flex items-center gap-0.5 text-[9px] font-bold px-1.5 py-0.5 rounded-sm ring-1 shrink-0 whitespace-nowrap ${
              signal.action === 'BUY_T'
                ? 'bg-success/15 text-success ring-success/40'
                : signal.action === 'SELL_T'
                  ? 'bg-danger/20 text-danger ring-danger/40 animate-pulse'
                  : signal.action === 'HOLD'
                    ? 'bg-amber-500/15 text-amber-400 ring-amber-500/40'
                    : 'bg-surface text-muted-text ring-border/40'
            }`}
          >
            {signal.action === 'BUY_T' && <><ArrowUpRight className="w-2.5 h-2.5" />可入场</>}
            {signal.action === 'SELL_T' && <><ArrowDownRight className="w-2.5 h-2.5" />可离场</>}
            {signal.action === 'HOLD' && <><Eye className="w-2.5 h-2.5" />观望</>}
            {signal.action === 'WATCH_SPIKE' && <><Activity className="w-2.5 h-2.5" />急冲观察</>}
            {signal.action === 'BACK_VWAP' && <><Settings2 className="w-2.5 h-2.5" />贴均操作</>}
            {signal.action === 'NO_TRADE' && '⏸ 休市'}
          </span>
        ) : null}

        {isHot && (
          <span className="flex items-center gap-0.5 text-[9px] font-medium bg-danger/10 text-danger px-1.5 py-0.5 rounded-sm shrink-0 whitespace-nowrap">
            <Activity className="w-2.5 h-2.5" /> 放量 {quote?.volumeRatio?.toFixed(1)}
          </span>
        )}
        {isDead && !isHot && (
          <span className="text-[9px] font-medium bg-surface text-muted-text px-1.5 py-0.5 rounded-sm shrink-0 whitespace-nowrap">
            空间极小
          </span>
        )}
      </div>

      {quote?.prevClose && <T0Scale quote={quote} />}

      {/* ── 展开区（默认收起为缩小版，卡片到色条为止）：引擎评分 / 双台账 / 做T / 换手 / 功能键 ── */}
      {expanded && (<>
      {/* ── 引擎评分列：本系统日线多周期信号（看多/中性/看空） ─────────── */}
      {engineSignal?.available && engineSignal.score != null && (
        <div className="relative z-10 flex items-center justify-between text-[10px] px-2 py-1 rounded-md bg-black/10 dark:bg-white/5 gap-1">
          <div className="flex items-center gap-1 min-w-0">
            <span className="font-bold font-mono text-xs shrink-0" style={{ color: engineScoreColor }}>
              {engineSignal.score.toFixed(0)}
            </span>
            <span className="text-muted-text text-[9px] shrink-0">引擎</span>
            <span className="text-foreground/90 font-medium text-[9px] truncate">
              {engineSignal.action_label ?? '--'}
              {engineSignal.bias ? ` · ${engineSignal.bias}` : ''}
            </span>
          </div>
          <div className="flex items-center gap-1.5 shrink-0 text-[9px]">
            {engineSignal.medium_score != null && (
              <span
                className="font-mono font-semibold"
                style={{ color: mediumScoreColor }}
                data-tooltip={`中期评分 ${engineSignal.medium_score.toFixed(0)}${engineSignal.medium_adjustments && Object.keys(engineSignal.medium_adjustments).length > 0 ? `（5日权重校准 ${Object.entries(engineSignal.medium_adjustments).map(([k, v]) => `${k}${v >= 0 ? '+' : ''}${v}`).join(' · ')}）` : ''}`}
                aria-label={`中期评分 ${engineSignal.medium_score.toFixed(0)}${engineSignal.medium_adjustments && Object.keys(engineSignal.medium_adjustments).length > 0 ? `（5日权重校准 ${Object.entries(engineSignal.medium_adjustments).map(([k, v]) => `${k}${v >= 0 ? '+' : ''}${v}`).join(' · ')}）` : ''}`}
              >
                中{engineSignal.medium_score.toFixed(0)}
              </span>
            )}
            {engineSignal.weekly_trend === 'up' && <span className="text-danger font-medium">周多</span>}
            {engineSignal.weekly_trend === 'down' && <span className="text-success font-medium">周空</span>}
          </div>
        </div>
      )}

      {/* ── 短线/长线双周期台账：为每只监控股固定输出入场、防守、目标与风险 ── */}
      <div data-testid="t0-position-ledger" className="relative z-10 grid grid-cols-1 gap-1.5">
        <LedgerTrackCard track={positionLedger.shortTerm} />
        <LedgerTrackCard track={positionLedger.longTerm} />
      </div>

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

          <p className="text-[10px] text-muted-text leading-snug line-clamp-2">
            {signal.reason}
          </p>

          {signal.gridsFromVwap !== 0 && (
            <div className="flex flex-col gap-1 text-[9px] border-t border-border/20 pt-1.5 mt-0.5">
              <div className="flex items-center justify-between font-mono">
                <span className="text-muted-text">黄白偏离</span>
                <span className="font-bold text-foreground bg-black/10 dark:bg-white/10 px-1.5 py-0.5 rounded text-[9px]">
                  {signal.gridsFromVwap >= 0 ? '+' : ''}{signal.gridsFromVwap.toFixed(1)}格
                </span>
              </div>
              {(signal.entryHint || signal.exitHint) && (
                <div className="flex items-start gap-1 text-[9px] leading-tight text-foreground/90 bg-danger/5 dark:bg-danger/10 p-1.5 rounded">
                  <span className="text-danger font-bold shrink-0">瞄</span>
                  <span className="break-all">{signal.entryHint || signal.exitHint}</span>
                </div>
              )}
              {signal.stopHint && (
                <div className="flex items-start gap-1 text-[9px] leading-tight text-muted-text bg-amber-500/5 dark:bg-amber-500/10 p-1.5 rounded">
                  <span className="text-amber-400 font-bold shrink-0">损</span>
                  <span className="break-all">{signal.stopHint}</span>
                </div>
              )}
            </div>
          )}
          {signal.vwap != null && (
            <div className="grid grid-cols-3 gap-0.5 text-[9px] font-mono text-muted-text/80 mt-1 bg-black/5 dark:bg-white/5 p-1 rounded text-center">
              <div className="truncate">黄线 <span className="text-foreground font-semibold">{signal.vwap.toFixed(2)}</span></div>
              <div className="truncate">白线 <span className="text-foreground font-semibold">{signal.gridsFromVwap >= 0 ? '+' : ''}{signal.gridsFromVwap.toFixed(1)}格</span></div>
              <div className="truncate">振幅 <span className="text-foreground font-semibold">{signal.amplitudePct.toFixed(2)}%</span></div>
            </div>
          )}
        </div>
      )}

      {/* ── 换手率盘中趋势（轮询累积，随行情更新） ────────────────────── */}
      {turnoverHistory.length >= 2 && (
        <div className="relative z-10 flex items-center justify-between gap-1.5 rounded-lg border px-2 py-1 bg-black/5 dark:bg-white/5">
          <span className="text-[9px] text-muted-text shrink-0">换手趋势</span>
          <SimpleSparkline data={turnoverHistory} color={turnoverStroke} width={44} height={20} />
          <span className="text-[9px] font-mono text-muted-text shrink-0 text-right truncate">
            现 {turnoverRate.toFixed(2)}% · 峰 {Math.max(...turnoverHistory).toFixed(2)}%
          </span>
        </div>
      )}

      {/* 底部信息栏：左侧「话题XXX」，右侧「换手XXX」（移除已在个股栏标签） */}
      <div className="relative z-10 flex items-center justify-between gap-2 text-[9px] bg-black/5 dark:bg-white/5 p-1.5 rounded-lg mt-auto">
        <div className="flex items-center gap-1.5 min-w-0">
          <span className="px-1.5 py-0.5 rounded bg-primary/10 text-primary font-medium truncate min-w-0 shrink-0">
            话题 {engineSignal?.bias ? `${engineSignal.bias}` : engineSignal?.action_label ? `${engineSignal.action_label}` : tracked ? '跟踪股' : '日内T+0'}
          </span>
          {isQuoteStale(quote) && (
            <span className="px-1.5 py-0.5 rounded ring-1 shrink-0 bg-yellow-500/15 text-yellow-500 ring-yellow-500/30">
              ⚠ 数据延迟
            </span>
          )}
        </div>
        {turnoverRate > 0 ? (
          <span className={`flex items-center gap-0.5 text-[9px] font-medium px-1.5 py-0.5 rounded-sm ring-1 shrink-0 ${turnoverBadgeClass}`}>
            {turnoverAlert && <span className="animate-pulse">⚠</span>} 换手 {turnoverRate.toFixed(2)}%
          </span>
        ) : (
          <span className="text-muted-text/60 font-mono shrink-0">换手 --</span>
        )}
      </div>

      {/* 底部功能键：功能设置入口（预警 / 离场保护 / 换手预警）+ 触发状态徽标 */}
      <div className="relative z-10 flex flex-wrap items-center gap-1.5 mt-1.5">
        <button
          ref={settingsBtnRef}
          type="button"
          onClick={(e) => { e.stopPropagation(); setSettingsOpen((v) => !v); }}
          aria-label={`${code} 功能设置`}
          className={`flex items-center gap-1 text-[9px] font-semibold px-2 py-1 rounded-md ring-1 transition-all shrink-0 ${
            settingsOpen
              ? 'bg-primary/20 text-primary ring-primary/40'
              : 'bg-primary/10 text-primary/80 ring-primary/20 hover:bg-primary/15'
          }`}
        >
          <Settings2 className="w-3 h-3" />
          功能设置
          <ChevronDown className={`w-2.5 h-2.5 transition-transform ${settingsOpen ? 'rotate-180' : ''}`} />
        </button>
        {hasActiveAlert && (
          <span className="flex items-center gap-0.5 text-[9px] font-semibold bg-amber-500/20 text-amber-400 px-1.5 py-0.5 rounded-sm ring-1 ring-amber-500/40 shrink-0">
            <BellRing className="w-2.5 h-2.5 animate-pulse" /> 预警 {activeAlertRules.length}
          </span>
        )}
        {isExitReached && (
          <span className="flex items-center gap-0.5 text-[9px] font-semibold bg-danger/20 text-danger px-1.5 py-0.5 rounded-sm ring-1 ring-danger/40 animate-pulse shrink-0">
            <ShieldAlert className="w-2.5 h-2.5" /> 已触离场保护
          </span>
        )}
      </div>
      </>)}

      {/* Remove Button - Appears on hover */}
      <button
        onClick={(e) => { e.stopPropagation(); onToggle(code); }}
        className="absolute top-2 right-2 p-1.5 rounded-lg opacity-0 group-hover:opacity-100 hover:bg-danger/20 text-muted-text hover:text-danger transition-all z-20 backdrop-blur-md"
        aria-label="解除监控"
      >
        <X className="w-3.5 h-3.5" />
      </button>
    </div>

    {/* 快捷价格预警弹窗（portal 到 body，避免容器 overflow/层级遮挡） */}
    {alertOpen && alertAnchor && createPortal(
      <div
        ref={alertPopupRef}
        className="fixed z-[9999] w-64 max-w-[calc(100vw-16px)] rounded-xl border border-border/50 bg-elevated shadow-2xl p-3"
        style={{ top: alertAnchor.top, right: alertAnchor.right }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-1">
          <div className="text-[11px] font-bold text-foreground flex items-center gap-1">
            <BellRing className={`w-3.5 h-3.5 ${hasActiveAlert ? 'text-amber-400' : 'text-sky-400'}`} />
            价格预警 · {quote?.stockName || code}
          </div>
          {hasActiveAlert && (
            <span className="text-[9px] px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-400 ring-1 ring-amber-500/30 font-semibold shrink-0">
              🔔 预警已点亮
            </span>
          )}
        </div>
        <div className="text-[10px] text-muted-text mb-2">
          当前价 {quote?.price != null ? quote.price.toFixed(2) : '--'}，达到目标价自动提醒
        </div>

        {/* 已设置生效的预警规则列表 */}
        {activeAlertRules.length > 0 && (
          <div className="mb-2.5 max-h-28 overflow-y-auto flex flex-col gap-1 border-b border-border/40 pb-2">
            <div className="text-[9px] font-semibold text-muted-text">已生效规则 ({activeAlertRules.length})</div>
            {activeAlertRules.map((rule) => (
              <div key={rule.id} className="flex items-center justify-between text-[10px] bg-black/10 dark:bg-white/5 px-2 py-1 rounded gap-1">
                <span className="truncate min-w-0 font-mono text-amber-400">{rule.name}</span>
                <button
                  type="button"
                  onClick={async (e) => {
                    e.stopPropagation();
                    try {
                      await alertsApi.deleteRule(rule.id);
                      onAlertRuleChanged?.();
                    } catch { /* ignore */ }
                  }}
                  className="text-danger hover:underline text-[9px] shrink-0 font-medium"
                >
                  删除
                </button>
              </div>
            ))}
          </div>
        )}

        <div className="flex items-center gap-1.5">
          <select
            value={alertDir}
            onChange={(e) => setAlertDir(e.target.value as 'above' | 'below')}
            className="rounded-lg border border-border/50 bg-background px-1.5 py-1.5 text-xs outline-none focus:border-primary/60"
          >
            <option value="above">涨到 ≥</option>
            <option value="below">跌到 ≤</option>
          </select>
          <input
            type="number"
            min={0}
            step={0.01}
            value={alertPrice}
            onChange={(e) => setAlertPrice(e.target.value)}
            placeholder="目标价"
            className="w-full rounded-lg border border-border/50 bg-background px-2 py-1.5 text-xs font-mono focus:border-primary/60 focus:outline-none"
          />
          <span className="text-[10px] text-muted-text shrink-0">元</span>
        </div>
        {alertMsg && <div className="mt-2 text-[10px] text-foreground/90">{alertMsg}</div>}
        <div className="flex items-center justify-between gap-1.5 mt-2.5">
          <button
            type="button"
            onClick={() => setAlertOpen(false)}
            className="px-2 py-1 rounded-md text-[10px] text-muted-text hover:bg-surface"
          >
            取消
          </button>
          <button
            type="button"
            onClick={() => void submitAlert()}
            disabled={alertBusy}
            className="px-3 py-1 rounded-md text-[10px] font-semibold bg-sky-500/20 text-sky-400 hover:bg-sky-500/30 disabled:opacity-50"
          >
            {alertBusy ? '创建中…' : '创建规则'}
          </button>
        </div>
      </div>,
      document.body,
    )}

    {/* 单卡片离场%个点设置弹窗 */}
    {exitOpen && exitAnchor && createPortal(
      <div
        ref={exitPopupRef}
        className="fixed z-[9999] w-64 max-w-[calc(100vw-16px)] rounded-xl border border-border/50 bg-elevated shadow-2xl p-3"
        style={{ top: exitAnchor.top, right: exitAnchor.right }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-1">
          <div className="text-[11px] font-bold text-foreground flex items-center gap-1">
            <Settings2 className="w-3.5 h-3.5 text-danger" />
            离场%个点 · {quote?.stockName || code}
          </div>
        </div>
        <div className="text-[10px] text-muted-text mb-2 leading-snug">
          设定该股日内涨跌幅%个点离场（当前现价 {quote?.price ? quote.price.toFixed(2) : '--'}元）。
        </div>

        <div className="flex items-center gap-1.5 mb-2">
          <span className="text-[10px] text-muted-text shrink-0">涨跌 ≥ ±</span>
          <input
            type="number"
            min={0.1}
            max={20}
            step={0.5}
            value={exitInput}
            onChange={(e) => setExitInput(e.target.value)}
            placeholder="如 2.0"
            autoFocus
            className="w-full rounded-lg border border-border/50 bg-background px-2 py-1 text-xs font-mono focus:border-primary/60 focus:outline-none"
          />
          <span className="text-[10px] text-muted-text shrink-0">% 离场</span>
        </div>

        <div className="flex items-center gap-1 mb-2.5">
          {[1.5, 2.0, 2.5, 3.0, 5.0].map((v) => (
            <button
              key={v}
              type="button"
              onClick={() => setExitInput(String(v))}
              className={`px-1.5 py-0.5 rounded text-[9px] font-mono border ${
                parseFloat(exitInput) === v
                  ? 'bg-danger/20 text-danger border-danger/40 font-bold'
                  : 'bg-surface hover:bg-surface/80 border-border/40 text-muted-text'
              }`}
            >
              ±{v}%
            </button>
          ))}
        </div>

        <div className="flex items-center justify-between gap-1.5 pt-1.5 border-t border-border/30">
          <button
            type="button"
            onClick={() => setExitOpen(false)}
            className="px-2 py-1 rounded-md text-[10px] text-muted-text hover:bg-surface"
          >
            取消
          </button>
          <button
            type="button"
            onClick={() => {
              const v = parseFloat(exitInput);
              onSetExitAlertPct?.(Number.isFinite(v) && v > 0 ? v : 2.0);
              setExitOpen(false);
            }}
            className="px-3 py-1 rounded-md text-[10px] font-semibold bg-danger/20 text-danger hover:bg-danger/30"
          >
            保存设置
          </button>
        </div>
      </div>,
      document.body,
    )}

    {/* 底部「功能设置」下拉菜单 */}
    {settingsOpen && settingsBtnRef.current
      ? (() => {
          const rect = settingsBtnRef.current.getBoundingClientRect();
          return createPortal(
            <div
              className="fixed z-[9999] w-44 max-w-[calc(100vw-16px)] rounded-xl border border-border/50 bg-elevated shadow-2xl p-1.5"
              style={{ top: rect.bottom + 6, right: Math.max(8, window.innerWidth - rect.right) }}
              onClick={(e) => e.stopPropagation()}
            >
              <div className="px-2 py-1 text-[9px] font-bold text-muted-text uppercase tracking-wider">
                功能设置 · {quote?.stockName || code}
              </div>
              <button
                type="button"
                onClick={openSettingsAlert}
                className="flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-[10px] font-semibold text-foreground/90 hover:bg-sky-500/10"
              >
                <Bell className="w-3 h-3 text-sky-400" />
                价格预警
                {hasActiveAlert ? <span className="ml-auto text-[9px] text-amber-400">({activeAlertRules.length})</span> : null}
              </button>
              <button
                type="button"
                onClick={openSettingsExit}
                className="flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-[10px] font-semibold text-foreground/90 hover:bg-danger/10"
              >
                <ShieldCheck className="w-3 h-3 text-danger" />
                离场保护 <span className="font-mono text-muted-text">±{effectiveExitPct}%</span>
              </button>
              <button
                type="button"
                onClick={openSettingsTurnover}
                className="flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-[10px] font-semibold text-foreground/90 hover:bg-amber-500/10"
              >
                <Activity className="w-3 h-3 text-amber-400" />
                换手率预警
                {turnoverAlertPct != null ? <span className="ml-auto font-mono text-[9px] text-muted-text">{turnoverAlertPct}%</span> : null}
              </button>
            </div>,
            document.body,
          );
        })()
      : null}
    </>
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
  const {
    t0Watchlist, toggleT0, t0Collapsed, setT0Collapsed,
    turnoverAlertPct, setTurnoverAlertPct,
    getStockExitAlertPct, setStockExitAlertPct,
  } = useT0Store();
  const [muteAlerts, setMuteAlerts] = useState(false);
  // 持仓锁定列表（active）：锁定卡片排序优先展示
  const [lockedList, setLockedList] = useState<LockedStock[]>([]);
  const [sortMode, setSortMode] = useState<'locked' | 'alert'>('locked');
  // 卡片详情展开集合（受控）：默认全收起为缩小版，面板头部可一键全部展开/收起
  const [expandedCodes, setExpandedCodes] = useState<Set<string>>(new Set());
  const toggleCardExpanded = useCallback((code: string) => {
    setExpandedCodes((prev) => {
      const next = new Set(prev);
      if (next.has(code)) next.delete(code);
      else next.add(code);
      return next;
    });
  }, []);

  // 持仓快照（锁定卡片排序 + 台账口径）：只拉一次会让「矩阵开着不动」的场景一直用挂载时的旧持仓
  // （用户在下方资金管理/预测面板改完持仓后，这里不刷新就看不到），故改为首次 + 每分钟 + 窗口回焦。
  const loadLockedStocks = useCallback(() => {
    lockedStocksApi.getLockedStocks('active')
      .then((res) => { if (res?.data) setLockedList(res.data); })
      .catch(() => { /* 持仓接口异常时仅影响排序标记，不阻塞矩阵 */ });
  }, []);

  useEffect(() => {
    loadLockedStocks();
    const id = window.setInterval(loadLockedStocks, 60_000);
    window.addEventListener('focus', loadLockedStocks);
    return () => {
      window.clearInterval(id);
      window.removeEventListener('focus', loadLockedStocks);
    };
  }, [loadLockedStocks]);

  const isLocked = useCallback(
    (code: string) => lockedList.some((s) => areStockCodesEquivalent(s.code, code)),
    [lockedList],
  );

  // 换手率预警设置弹窗
  const [turnoverSettingsOpen, setTurnoverSettingsOpen] = useState(false);
  const [turnoverAnchor, setTurnoverAnchor] = useState<{ top: number; right: number } | null>(null);
  const [turnoverInput, setTurnoverInput] = useState('');
  const turnoverSettingsRef = useRef<HTMLDivElement>(null);
  const turnoverPopupRef = useRef<HTMLDivElement>(null);

  // 窄屏（手机）默认折叠，避免矩阵挡住下方操作区；用户手动切换后记住选择。
  // 跟随 resize：早先只在挂载时取一次宽度，手机横竖屏切换或桌面改窗口后折叠默认值就错位了。
  const [isNarrow, setIsNarrow] = useState(() => typeof window !== 'undefined' && window.innerWidth < 768);
  useEffect(() => {
    const onResize = () => setIsNarrow(window.innerWidth < 768);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  const collapsed = t0Collapsed ?? isNarrow;

  // 内容折叠状态：父级隐藏（滚动/锁定）时视为折叠，同时停用行情轮询
  const effectiveCollapsed = collapsed || !visible;

  // 点击面板外区域关闭换手率预警设置
  useEffect(() => {
    if (!turnoverSettingsOpen) return;
    const onDocClick = (e: MouseEvent) => {
      const el = e.target as Node;
      const inTurnoverPopup = turnoverPopupRef.current && turnoverPopupRef.current.contains(el);
      const inTurnoverTrigger = turnoverSettingsRef.current && turnoverSettingsRef.current.contains(el);
      if (!inTurnoverPopup && !inTurnoverTrigger) setTurnoverSettingsOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [turnoverSettingsOpen]);

  // 滚动/窗口变化时跟随触发按钮更新弹窗锚点
  useEffect(() => {
    if (!turnoverSettingsOpen || !turnoverSettingsRef.current) return;
    const updateAnchor = () => {
      if (turnoverSettingsOpen && turnoverSettingsRef.current) {
        const rect = turnoverSettingsRef.current.getBoundingClientRect();
        setTurnoverAnchor({ top: rect.bottom + 8, right: Math.max(8, window.innerWidth - rect.right) });
      }
    };
    window.addEventListener('scroll', updateAnchor, { capture: true, passive: true });
    window.addEventListener('resize', updateAnchor);
    return () => {
      window.removeEventListener('scroll', updateAnchor, { capture: true } as EventListenerOptions);
      window.removeEventListener('resize', updateAnchor);
    };
  }, [turnoverSettingsOpen]);

  const openTurnoverSettings = () => {
    if (turnoverSettingsRef.current) {
      const rect = turnoverSettingsRef.current.getBoundingClientRect();
      setTurnoverAnchor({ top: rect.bottom + 8, right: Math.max(8, window.innerWidth - rect.right) });
    }
    setTurnoverInput(turnoverAlertPct != null ? String(turnoverAlertPct) : '');
    setTurnoverSettingsOpen((prev) => !prev);
  };

  // 卡片「功能设置」内点击「换手率预警」：复用同一弹窗，锚定到卡片内点击位置
  const openTurnoverSettingsAt = useCallback((anchor: { top: number; right: number }) => {
    setTurnoverAnchor(anchor);
    setTurnoverInput(turnoverAlertPct != null ? String(turnoverAlertPct) : '');
    setTurnoverSettingsOpen(true);
  }, [turnoverAlertPct]);

  // 实时行情：**WebSocket 推送 + 10s 兜底轮询**，与个股栏 / 资金管理同一条链路。
  //
  // 为什么不再自己按 3s 轮询：服务层 fetch_realtime_quote 自带 10s TTL 缓存，
  // 比它更快的轮询只会拿到同一份快照（实测 20 只一批冷取 0.4s、缓存命中 1ms），
  // 3s 轮询等于用 3.3 倍请求换 0 秒新鲜度；WS 推送把「缓存刷新」那一刻直接送到卡片，
  // 不必让客户端去猜。旧写法的另一个坑是 HTTP 失败静默（silent）+ 无错误出口，
  // 断流时矩阵会冻结且毫无提示——这条链路把 error / refresh 一并交出来。
  const quotesEnabled = t0Watchlist.length > 0 && !effectiveCollapsed;
  const {
    quotes,
    error: quotesError,
    isLoading: quotesRefreshing,
    refresh: refreshQuotes,
  } = useRealtimeQuotesBatch(t0Watchlist, {
    enabled: quotesEnabled,
    // 收起再展开时保留最后一份快照（不闪"—"），但停用期间不订阅、不轮询。
    keepQuotesWhenDisabled: true,
  });
  const quotesMap = quotes;

  /**
   * 最近一次**有效行情**的时间（后端按上海时间生成，展示统一按上海时区）。
   *
   * 只统计价格非空的快照：数据源全挂时服务层仍会返回 `price=None` 的占位快照，
   * 其 `updated_at` 是"请求时刻"——若一并计入，这个角标会在没价可看的时候显示成"刚更新"。
   */
  const lastQuoteAt = useMemo(() => {
    let newest = 0;
    quotesMap.forEach((q) => {
      if (q.price == null) return;
      const t = parseQuoteTime(q.updatedAt);
      if (!Number.isNaN(t) && t > newest) newest = t;
    });
    return newest ? new Date(newest) : null;
  }, [quotesMap]);

  const lastQuoteLabel = useMemo(() => {
    if (!lastQuoteAt) return null;
    return lastQuoteAt.toLocaleTimeString('zh-CN', { hour12: false, timeZone: QUOTE_TIME_ZONE });
  }, [lastQuoteAt]);

  const handleManualRefresh = useCallback(() => {
    refreshQuotes();
    loadLockedStocks();
  }, [refreshQuotes, loadLockedStocks]);

  // 引擎评分列：本系统日线多周期信号
  const { data: engineSignalsData } = useSWR(
    t0Watchlist.length > 0 && !effectiveCollapsed
      ? ['t0-engine-signals', t0Watchlist.join(',')]
      : null,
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

  // 批量拉取盯盘股票已激活的预警规则，用于在卡片上点亮 🔔 预警图标
  const { data: alertRulesData, mutate: mutateAlertRules } = useSWR(
    t0Watchlist.length > 0 ? ['t0-active-alert-rules', t0Watchlist.join(',')] : null,
    () => alertsApi.listRules({ enabled: true, pageSize: 100 }),
    {
      refreshInterval: 30000,
      keepPreviousData: true,
      revalidateOnFocus: false,
    },
  );

  const activeAlertsMap = useMemo(() => {
    const map = new Map<string, AlertRuleItem[]>();
    if (alertRulesData?.items) {
      alertRulesData.items.forEach((rule) => {
        if (rule.enabled && rule.target) {
          const norm = rule.target.toUpperCase().replace(/^(SH|SZ|HK|BJ)(?=\d)/, '').replace(/\.(SH|SZ|HK|BJ)$/, '');
          const list = map.get(norm) || [];
          list.push(rule);
          map.set(norm, list);
        }
      });
    }
    return map;
  }, [alertRulesData]);

  // 预警强弱：触及离场阈值(+4) > 换手超阈值(+3) > 价格偏离≥5格(+2) > 放量(+1) / 引擎强信号(+1)
  const alertLevelFor = useCallback(
    (code: string): number => {
      const q = quotesMap.get(code);
      if (!q) return 0;
      let level = 0;
      const stockExitPct = getStockExitAlertPct(code);
      if (stockExitPct != null && Math.abs(q.changePct ?? 0) >= stockExitPct) level += 4;
      if (turnoverAlertPct != null && (q.turnoverRate ?? 0) >= turnoverAlertPct) level += 3;
      if (Math.abs(q.changePct ?? 0) >= 2.5) level += 2;
      if ((q.volumeRatio ?? 0) > 1.5) level += 1;
      const es = engineSignalsMap.get(code);
      if (es?.score != null && (es.score >= 62 || es.score <= 38)) level += 1;
      return level;
    },
    [quotesMap, engineSignalsMap, turnoverAlertPct, getStockExitAlertPct],
  );

  // 卡片排序：锁定优先（默认）或预警强弱优先；组内按预警级别降序、涨幅绝对值降序
  const sortedCodes = useMemo(() => {
    const codes = [...t0Watchlist];
    codes.sort((a, b) => {
      const aLocked = isLocked(a) ? 1 : 0;
      const bLocked = isLocked(b) ? 1 : 0;
      const la = alertLevelFor(a);
      const lb = alertLevelFor(b);
      if (sortMode === 'locked') {
        if (aLocked !== bLocked) return bLocked - aLocked;
      } else if (la !== lb) {
        return lb - la;
      }
      if (la !== lb) return lb - la;
      const pa = Math.abs(quotesMap.get(a)?.changePct ?? 0);
      const pb = Math.abs(quotesMap.get(b)?.changePct ?? 0);
      if (pa !== pb) return pb - pa;
      return a.localeCompare(b);
    });
    return codes;
  }, [t0Watchlist, quotesMap, sortMode, isLocked, alertLevelFor]);

  // 全部展开 / 收起：只要有未展开的就视为「未全开」，按钮一键切换
  const allExpanded = useMemo(
    () => sortedCodes.length > 0 && sortedCodes.every((c) => expandedCodes.has(c)),
    [sortedCodes, expandedCodes],
  );
  const toggleAllExpanded = useCallback(() => {
    setExpandedCodes(allExpanded ? new Set() : new Set(sortedCodes));
  }, [allExpanded, sortedCodes]);

  if (t0Watchlist.length === 0) {
    // 盯盘池为空时不再静默空白（2026-10-16 全系统冒烟发现：中控台「T+0监控」TAB
    // 点进来只有一个 12px 高的空块，用户既看不出原因也找不到入口）。
    // 不在该 TAB 上时依旧零占用，保持原设计。
    if (!visible) return null;
    return (
      <div
        data-testid="t0-watchlist-empty"
        className="rounded-2xl border border-border/50 bg-surface/60 p-3.5 shadow-sm backdrop-blur-xl md:p-4"
      >
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="flex h-6 w-6 items-center justify-center rounded-lg bg-primary/15 text-sm ring-1 ring-primary/30">
            🎯
          </span>
          <h2 className="text-sm font-bold tracking-wider text-primary">T+0 实时监控矩阵</h2>
          <span className="rounded-md bg-surface/80 px-2 py-0.5 text-[11px] font-semibold text-muted-text ring-1 ring-border/50">
            盯盘池为空
          </span>
        </div>
        <p className="mt-2 text-xs leading-5 text-muted-text">
          盯盘池来自左侧个股栏（对个股「加入 T+0 盯盘」），以及「选股成果 / 模拟-跟随交易」里的一键留存。
          添加任意标的后，这里会出现实时监控矩阵、量比换手门控与做 T 提示。
        </p>
      </div>
    );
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
          {/* 行情刷新状态：最后更新时刻 + 手动刷新 + 断流提示（旧写法失败时完全静默） */}
          {lastQuoteLabel && (
            <Tooltip content="最近一次行情快照时间（上海时间）">
              <span className="hidden sm:inline text-[10px] font-mono text-muted-text tabular-nums whitespace-nowrap">
                更新 {lastQuoteLabel}
              </span>
            </Tooltip>
          )}
          {quotesError && (
            <Tooltip content={`行情刷新失败：${quotesError}（点击重试）`}>
              <button
                type="button"
                onClick={handleManualRefresh}
                className="flex items-center gap-1 px-1.5 py-1 rounded-lg text-[10px] font-medium bg-rose-500/15 text-rose-400 hover:bg-rose-500/25 ring-1 ring-rose-500/30"
                aria-label="行情刷新失败，点击重试"
              >
                <TriangleAlert className="w-3.5 h-3.5" />
                <span className="hidden md:inline">行情中断</span>
              </button>
            </Tooltip>
          )}
          <Tooltip content="立即刷新行情">
            <button
              type="button"
              onClick={handleManualRefresh}
              className="flex items-center gap-1 px-1.5 py-1 rounded-lg text-[10px] font-medium bg-surface/60 text-muted-text hover:text-foreground border border-border/40 transition-all"
              aria-label="立即刷新行情"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${quotesRefreshing ? 'animate-spin' : ''}`} />
              <span className="hidden md:inline">刷新</span>
            </button>
          </Tooltip>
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
            type="button"
            onClick={() => setSortMode((m) => (m === 'locked' ? 'alert' : 'locked'))}
            aria-label={`卡片排序：${sortMode === 'locked' ? '锁定优先' : '预警优先'}（点击切换）`}
            className={`flex items-center gap-1 px-1.5 py-1 rounded-lg text-[10px] font-medium transition-all ${
              sortMode === 'locked'
                ? 'bg-emerald-500/10 text-emerald-400 hover:bg-emerald-500/20 ring-1 ring-emerald-500/25'
                : 'bg-amber-500/10 text-amber-400 hover:bg-amber-500/20 ring-1 ring-amber-500/25'
            }`}
          >
            {sortMode === 'locked' ? <ArrowDownAZ className="w-3.5 h-3.5" /> : <ArrowUpAZ className="w-3.5 h-3.5" />}
            <span className="hidden md:inline">{sortMode === 'locked' ? '锁定优先' : '预警优先'}</span>
          </button>

          {/* 卡片详情全部展开 / 收起（卡片默认缩小版，只到涨跌色条） */}
          <button
            type="button"
            onClick={toggleAllExpanded}
            aria-label={allExpanded ? '全部收起卡片详情' : '全部展开卡片详情'}
            className={`flex items-center gap-1 px-1.5 py-1 rounded-lg text-[10px] font-medium transition-all ${
              allExpanded
                ? 'bg-primary/15 text-primary hover:bg-primary/25 ring-1 ring-primary/30'
                : 'bg-surface/60 text-muted-text hover:text-foreground border border-border/40'
            }`}
          >
            {allExpanded ? <ChevronsDownUp className="w-3.5 h-3.5" /> : <ChevronsUpDown className="w-3.5 h-3.5" />}
            <span className="hidden md:inline">{allExpanded ? '全部收起' : '全部展开'}</span>
          </button>

          {/* 换手率预警设置 */}
          <div ref={turnoverSettingsRef} className="relative">
            <button
              type="button"
              onClick={openTurnoverSettings}
              className={`flex items-center gap-1 px-1.5 py-1 rounded-lg text-[10px] font-medium transition-all ${
                turnoverAlertPct != null
                  ? 'bg-amber-500/15 text-amber-400 hover:bg-amber-500/25 ring-1 ring-amber-500/30'
                  : 'bg-surface/60 text-muted-text hover:text-foreground border border-border/40'
              }`}
              aria-label={turnoverAlertPct != null ? `换手率预警 ${turnoverAlertPct}%（点击修改）` : '设置换手率预警阈值'}
            >
              <Settings2 className="w-3.5 h-3.5" />
              <span className="hidden md:inline">{turnoverAlertPct != null ? `换手预警 ${turnoverAlertPct}%` : '换手预警'}</span>
            </button>
            {turnoverSettingsOpen && turnoverAnchor && createPortal(
              <div
                ref={turnoverPopupRef}
                className="fixed z-[9999] w-56 max-w-[calc(100vw-16px)] rounded-xl border border-border/50 bg-elevated shadow-2xl p-3"
                style={{ top: turnoverAnchor.top, right: turnoverAnchor.right }}
              >
                <div className="text-[11px] font-bold text-foreground mb-2">换手率异常波动预警</div>
                <div className="text-[10px] text-muted-text leading-snug mb-2.5">
                  盯盘卡片换手率超过阈值时闪烁预警并提示音，回落后可重新触发。
                </div>
                <div className="flex items-center gap-1.5">
                  <input
                    type="number"
                    min={0}
                    max={100}
                    step={0.5}
                    value={turnoverInput}
                    onChange={(e) => setTurnoverInput(e.target.value)}
                    placeholder="如 15"
                    autoFocus
                    className="w-full rounded-lg border border-border/50 bg-background px-2 py-1.5 text-xs font-mono focus:border-primary/60 focus:outline-none"
                  />
                  <span className="text-[10px] text-muted-text shrink-0">%</span>
                </div>
                <div className="flex items-center justify-between gap-1.5 mt-2.5">
                  <button
                    type="button"
                    onClick={() => { setTurnoverAlertPct(null); setTurnoverSettingsOpen(false); }}
                    className="px-2 py-1 rounded-md text-[10px] text-muted-text hover:bg-surface"
                  >
                    关闭
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      const v = parseFloat(turnoverInput);
                      setTurnoverAlertPct(Number.isFinite(v) && v > 0 ? v : null);
                      setTurnoverSettingsOpen(false);
                    }}
                    className="px-3 py-1 rounded-md text-[10px] font-semibold bg-amber-500/20 text-amber-400 hover:bg-amber-500/30"
                  >
                    应用
                  </button>
                </div>
              </div>,
              document.body,
            )}
          </div>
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
                className="md:pr-1"
              >
                <div data-testid="t0-card-grid" className="flex md:grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3 md:gap-4 overflow-x-auto snap-x snap-mandatory md:snap-none md:overflow-x-visible pb-2 md:pb-0 -mx-1 px-1 md:mx-0 md:px-0">
                  {sortedCodes.map((code) => {
                    const normCode = code.toUpperCase().replace(/^(SH|SZ|HK|BJ)(?=\d)/, '').replace(/\.(SH|SZ|HK|BJ)$/, '');
                    const rules = activeAlertsMap.get(normCode) || [];
                    return (
                      <div key={code} className="snap-start shrink-0 w-[85%] min-w-[270px] max-w-[340px] md:w-auto md:min-w-0 md:max-w-none">
                        <T0StockCard
                          code={code}
                          quote={quotesMap.get(code)}
                          engineSignal={engineSignalsMap.get(code)}
                          expanded={expandedCodes.has(code)}
                          onToggleExpand={toggleCardExpanded}
                          tracked={isTracked?.(code)}
                          locked={isLocked(code)}
                          turnoverAlertPct={turnoverAlertPct}
                          exitAlertPct={getStockExitAlertPct(code)}
                          hasActiveAlert={rules.length > 0}
                          activeAlertRules={rules}
                          onAlertRuleChanged={() => mutateAlertRules()}
                          onSetExitAlertPct={(pct) => setStockExitAlertPct(code, pct)}
                          onOpenTurnoverSettings={openTurnoverSettingsAt}
                          onSelect={onSelectStock}
                          onToggle={toggleT0}
                          muteAlerts={muteAlerts}
                        />
                      </div>
                    );
                  })}
                </div>
              </motion.div>
            </div>

            <div className="flex items-center gap-3 text-xs text-muted-text/90 bg-black/20 dark:bg-black/40 px-3 py-2.5 rounded-lg border border-white/5 dark:border-white/5">
              <span className="flex-shrink-0 text-primary font-medium">💡 实时做T信号：</span>
              <div className="flex flex-wrap gap-2 items-center">
                <span>黄白 3格内管住双手；</span>
                <span className="flex items-center gap-1">上偏 5格 (<span className="text-danger font-mono font-bold">+{T0_GRID_PCT * 5}%</span>) <span className="bg-danger/20 text-danger px-1 rounded-sm">高抛</span>；</span>
                <span className="flex items-center gap-1">下偏 5格 (<span className="text-success font-mono font-bold">-{T0_GRID_PCT * 5}%</span>) <span className="bg-success/20 text-success px-1 rounded-sm">低吸</span>；</span>
                <span>设定的涨跌%个点（如±2%）达到即示离场；</span>
                <span>卡片右上「预警」已设规则点亮 🔔；</span>
                <span>排序：锁定持仓优先 · 预警强弱次之（点右上「锁定优先/预警优先」切换）；</span>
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
