import { getVisibilityToggleAriaLabel, getVisibilityToggleTone } from '../../utils/visibilityToggle';
import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import useSWR from 'swr';
import { useT0Store } from '../../stores/t0Store';
import { klineApi, type RealtimeQuote } from '../../api/kline';
import { stocksApi, type EngineSignalItem } from '../../api/stocks';
import { jiayiScoreApi, type JiayiPrediction, type JiayiScoreItem } from '../../api/jiayiScore';
import { alertsApi } from '../../api/alerts';
import type { AlertRuleItem } from '../../types/alerts';
import { lockedStocksApi, type LockedStock } from '../../api/lockedStocks';
import { calcT0WatchlistSignal, type T0CardSignal } from '../../utils/t0WatchlistSignal';
import { buildT0PositionLedger, type T0LedgerTrack } from '../../utils/t0PositionLedger';
import { T0_GRID_PCT } from '../../utils/t0Shared';
import { palette } from '../../theme/tokens';
import { isQuoteStale, parseQuoteTime, QUOTE_TIME_ZONE } from '../../utils/realtime';
import { useRealtimeQuotesBatch } from '../../hooks/useRealtimeQuote';
import { useHoldingsOverview } from '../../hooks/useHoldingsOverview';
import { HoldingsSummaryBar } from '../holdings/HoldingsSummaryBar';
import { Tooltip } from '../common';
import { areStockCodesEquivalent } from '../../utils/stockCode';
import {
  X, Bell, BellRing, Activity, ArrowDownRight, ArrowUpRight, ChevronDown, ChevronsDownUp, ChevronsUpDown,
  Sparkles, Pin, PinOff, Settings2, ArrowDownAZ, ArrowUpAZ, ShieldCheck, ShieldAlert, Eye, EyeOff,
  RefreshCw, TriangleAlert, Lock, SlidersHorizontal, Check, History,
} from 'lucide-react';
import type { VisibilityMode } from '../../hooks/useSmartVisibility';
import { motion } from 'framer-motion';
import { playBeep } from '../../utils/beep';
import {
  appendT0HlAlertLog,
  evaluateT0HlHit,
  loadT0HlAlertLog,
  normalizeT0HlCode,
  type T0HlAlert,
  type T0HlHit,
} from '../../utils/t0HlAlerts';
import { uiText } from '../../i18n/translate';

const StockLockActionModal = lazy(() =>
  import('../lockedStocks/StockLockActionModal').then((module) => ({
    default: module.StockLockActionModal,
  })),
);

// 底部规则提示条默认隐藏（仅隐藏展示，不删除特性）；需要恢复展示时把开关改为 true
const SHOW_T0_RULE_HINT = false;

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

/** 相对基准价的涨跌幅（%）；基准价或数值缺失时返回 null。 */
function pctVsBase(base: number | null | undefined, value: number | null | undefined): number | null {
  if (base == null || value == null || base === 0) return null;
  return ((value - base) / base) * 100;
}

interface PctChip {
  key: string;
  label: string;
  pct: number | null;
}

/**
 * 涨跌幅度分栏：上涨（红）固定在上栏、下跌（绿）固定在下栏。
 *
 * 预测 OLC 与做T 实时 HLC 共用同一套分栏规则，避免每张卡的红绿位置随
 * 数值正负跳动；缺值统一按中性色落在上栏，保持行高与位置稳定。
 * ``upOnly`` 用于预LC（L→C 恒不为负）：没有负值时不渲染空的下跌栏。
 */
function T0PctBand({ label, points, upOnly = false }: { label: string; points: PctChip[]; upOnly?: boolean }) {
  const up = points.filter((point) => point.pct != null && point.pct >= 0);
  const down = points.filter((point) => point.pct != null && point.pct < 0);
  const missing = points.filter((point) => point.pct == null);
  const rows: Array<{ tone: 'up' | 'down'; list: PctChip[] }> = upOnly && down.length === 0
    ? [{ tone: 'up', list: [...up, ...missing] }]
    : [
        { tone: 'up', list: [...up, ...missing] },
        { tone: 'down', list: down },
      ];

  return (
    <div className="flex min-w-0 items-start gap-1">
      <span className="hidden w-6 shrink-0 pt-0.5 text-microToken font-semibold text-muted-text @[210px]:inline">{label}</span>
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        {rows.map(({ tone, list }) => (
          <div
            key={tone}
            data-testid={`t0-pct-row-${tone}`}
            className="flex flex-nowrap items-center gap-0.5 overflow-x-auto no-scrollbar"
          >
            <span className={`shrink-0 text-microToken font-bold ${tone === 'up' ? 'text-danger' : 'text-success'}`}>
              {tone === 'up' ? '↑' : '↓'}
            </span>
            {list.length === 0 ? (
              <span className="shrink-0 px-1 py-0.5 font-mono text-microToken text-muted-text/60">—</span>
            ) : list.map((point) => {
              const flat = point.pct == null || point.pct === 0;
              return (
                <span
                  key={point.key}
                  data-testid={`t0-pct-${tone}-${point.key}`}
                  className={`inline-flex shrink-0 items-center gap-0.5 rounded px-1 py-0.5 font-mono text-microToken tabular-nums ring-1 ${
                    flat
                      ? 'bg-black/10 text-muted-text ring-border/30 dark:bg-white/5'
                      : tone === 'up'
                        ? 'bg-danger/10 text-danger ring-danger/20'
                        : 'bg-success/10 text-success ring-success/20'
                  }`}
                >
                  <span className="text-nanoToken opacity-70">{point.label}</span>
                  <span className="font-semibold">
                    {point.pct == null ? '--' : `${point.pct > 0 ? '+' : ''}${point.pct.toFixed(2)}%`}
                  </span>
                </span>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}

type T0ViewMode = 'predLC' | 'dayLC' | 'hc' | 'oc';

interface T0ViewModeOption {
  value: T0ViewMode;
  /** 工具栏短标签 */
  short: string;
  /** 菜单标题 */
  label: string;
  /** 口径说明（菜单副标题 + Tooltip） */
  hint: string;
}

/**
 * 卡片涨跌口径：同一个开关同时决定
 * ① 幅度分栏展示哪两个价差点；② 卡片红/绿边框方向；③ 同组内排序用的强弱幅度。
 *
 * 默认「预测LC」——盯盘时最先关心的是"下一交易日预测低点买入、拿到收盘能赚多少"，
 * 因此以**预测最低价 L 为基准**计算 L→C 涨跌幅（低位吸筹→收盘），不以昨收为基准。
 * 其余口径都是交易日内的不同基准→现价关系（当天涨跌 / HC 高点回落 / OC 日内实体）。
 * 切换后分栏与边框始终同口径，不会出现"边框按预测、数字按实时"的错位。
 */
const T0_VIEW_MODES: Record<T0ViewMode, T0ViewModeOption> = {
  predLC: { value: 'predLC', short: '预LC', label: '预测 LC（默认）', hint: '预测 L→C：低位吸筹到收盘的涨幅（不以昨收为基准）' },
  dayLC: { value: 'dayLC', short: '今LC', label: '当天涨跌 LC', hint: '实时 L/现价 相对实时昨收' },
  hc: { value: 'hc', short: 'HC', label: 'HC 高点回落', hint: '现价相对今日最高（负值=从高点回落）' },
  oc: { value: 'oc', short: 'OC', label: 'OC 日内实体', hint: '现价相对今日开盘' },
};

/** 菜单展示顺序（默认口径排第一） */
const T0_VIEW_MODE_ORDER: T0ViewMode[] = ['predLC', 'dayLC', 'hc', 'oc'];

const T0_VIEW_MODE_STORAGE_KEY = 'dsa.t0.viewMode';
/** 提醒音效开关（持久化，默认开启） */
const T0_MUTE_STORAGE_KEY = 'dsa.t0.muteAlerts';
/** 仅在卡片提醒、不弹顶部浮层开关（持久化，默认开启） */
const T0_CARD_ONLY_STORAGE_KEY = 'dsa.t0.cardOnlyAlerts';

interface T0StockCardProps {
  code: string;
  quote?: RealtimeQuote;
  /** 下一交易日固定预测四价（评分快照，只读） */
  prediction?: JiayiPrediction | null;
  /** 该组预测对应的交易日 */
  predictionDate?: string | null;
  /** 本系统 K 线引擎日线多周期信号（引擎评分列） */
  engineSignal?: EngineSignalItem;
  /** 该代码是否已在个股栏（有分析报告） */
  tracked?: boolean;
  /** 是否为持仓锁定股（面板排序优先展示；卡片右上角显示持仓快捷标记） */
  locked?: boolean;
  /** 点击持仓快捷标记：打开买入/持仓弹窗 */
  onMarkLocked?: (code: string) => void;
  /** 换手率异常波动预警阈值（%），超过则卡片预警 */
  turnoverAlertPct?: number | null;
  /** 涨跌%个点离场预警阈值（%），如 2.0 代表涨跌 2 个点就离场 */
  exitAlertPct?: number | null;
  /** 该股票是否有生效中的预警规则（点亮 🔔 预警按钮） */
  hasActiveAlert?: boolean;
  /** 该股票生效中的预警规则列表 */
  activeAlertRules?: AlertRuleItem[];
  /** 未确认的「预测 H/L 触及」提醒（新→旧）；非空时卡片持续高亮闪烁 */
  hlAlerts?: T0HlAlert[];
  /** 手动确认清除某条预测 H/L 提醒 */
  onAcknowledgeHlAlert?: (code: string, tone: T0HlAlert['tone']) => void;
  /** 预警规则变更（增删/禁用）回调 */
  onAlertRuleChanged?: () => void;
  /** 保存单只个股的涨跌%个点离场阈值（code 由父级透传，保证卡片 memo 不因内联闭包失效） */
  onSetExitAlertPct?: (code: string, pct: number | null) => void;
  /** 卡片「功能设置」内点击「换手率预警」：打开面板级换手率弹窗（锚定到点击位置） */
  onOpenTurnoverSettings?: (anchor: { top: number; right: number }) => void;
  /** 卡片详情是否展开（受控：默认收起为缩小版，只显示到涨跌幅度栏与涨跌色条） */
  expanded?: boolean;
  /** 切换卡片详情展开/收起（仅标题行 chevron 触发；点卡片本体始终打开个股） */
  onToggleExpand?: (code: string) => void;
  /** 涨跌口径：决定幅度分栏、边框红绿与组内排序（默认预测 LC） */
  viewMode?: T0ViewMode;
  /** 持仓成本价（锁定持仓买入均价）；无持仓为空，持股 LC 显示 -- */
  costPrice?: number | null;
  onSelect: (code: string) => void;
  onToggle: (code: string) => void;
  muteAlerts: boolean;
}

/** 无生效预警规则时的稳定空数组（保持卡片 memo 引用不失效） */
const EMPTY_ALERT_RULES: AlertRuleItem[] = [];

/** 首屏先挂载的卡片数；其余在空闲时间分批补齐，避免 500+ 盯盘时首帧卡顿。 */
const INITIAL_T0_CARDS = 24;
const T0_CARD_BATCH = 24;

/** requestIdleCallback 的最小类型垫片（Safari 旧版无此 API）。 */
type IdleScheduler = Window & {
  requestIdleCallback?: (callback: () => void, options?: { timeout: number }) => number;
  cancelIdleCallback?: (id: number) => void;
};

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
        <span className="text-caption font-bold text-foreground">{track.label}</span>
        <span className="truncate text-microToken font-semibold text-primary">
          {track.direction}
          {track.score != null ? ` · ${track.score.toFixed(0)}` : ''}
        </span>
      </div>
      {track.state === 'active' ? (
        <div className="mt-1 grid grid-cols-[42px_minmax(0,1fr)] gap-x-1 gap-y-0.5 text-microToken leading-tight">
          <span className="text-muted-text">{prefix}{uiText('auto.components.1245')}</span><span className="min-w-0 text-foreground/90 break-words">{track.entry}</span>
          <span className="text-muted-text">{prefix}{uiText('auto.components.1246')}</span><span className="min-w-0 text-amber-400 break-words">{track.stop}</span>
          <span className="text-muted-text">{prefix}{uiText('auto.components.1247')}</span><span className="min-w-0 text-danger/90 break-words">{track.target}</span>
          {track.risk ? <><span className="text-muted-text">{prefix}{uiText('auto.components.1248')}</span><span className="min-w-0 text-muted-text break-words">{track.risk}</span></> : null}
        </div>
      ) : null}
      <p className={`text-microToken leading-tight text-muted-text ${track.state === 'active' ? 'mt-1 line-clamp-2' : 'mt-1.5'}`}>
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
  prediction = null,
  predictionDate = null,
  engineSignal,
  tracked = false,
  locked = false,
  onMarkLocked,
  turnoverAlertPct = null,
  exitAlertPct = null,
  hasActiveAlert = false,
  activeAlertRules = [],
  hlAlerts,
  onAcknowledgeHlAlert,
  onAlertRuleChanged,
  onSetExitAlertPct,
  onOpenTurnoverSettings,
  expanded = false,
  onToggleExpand,
  viewMode = 'predLC',
  costPrice = null,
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
  const strokeColor = isUp ? palette('red-09') : changePct < 0 ? palette('green-05') : palette('blue-34');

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
  const dayOhlc = [
    { key: 'open', label: 'O', value: quote?.open },
    { key: 'high', label: 'H', value: quote?.high },
    { key: 'low', label: 'L', value: quote?.low },
    { key: 'close', label: 'C', value: quote?.price },
  ];
  const predOhlc = [
    { key: 'open', label: 'O', value: prediction?.open ?? null },
    { key: 'high', label: 'H', value: prediction?.high ?? null },
    { key: 'low', label: 'L', value: prediction?.low ?? null },
    { key: 'close', label: 'C', value: prediction?.close ?? null },
  ];

  // 日内振幅与持股盈亏（固定辅助口径）：振幅=做T H-L 相对昨收；持股 LC=现价相对成本价。
  const dayAmplitudePct = quote?.high != null && quote?.low != null && quote?.prevClose
    ? ((quote.high - quote.low) / quote.prevClose) * 100
    : null;
  const costPct = pctVsBase(costPrice, quote?.price);

  // 口径价差：HC=现价相对今日最高（负值=高点回落），OC=现价相对今日开盘（日内实体）。
  const hcPct = pctVsBase(quote?.high, quote?.price);
  const ocPct = pctVsBase(quote?.open, quote?.price);

  // 当前口径的分栏点位：默认预测 LC（低位吸筹 L→C）；其余口径各自两个关键百分点。
  const viewPoints = useMemo<PctChip[]>(() => {
    switch (viewMode) {
      case 'dayLC':
        return [
          { key: 'day-low', label: '今L', pct: pctVsBase(quote?.prevClose, quote?.low) },
          { key: 'day-close', label: '今C', pct: pctVsBase(quote?.prevClose, quote?.price) },
        ];
      case 'hc':
        return [
          { key: 'hc-prev-high', label: '昨→H', pct: pctVsBase(quote?.prevClose, quote?.high) },
          { key: 'hc-high-now', label: 'H→现', pct: hcPct },
        ];
      case 'oc':
        return [
          { key: 'oc-prev-open', label: '昨→O', pct: pctVsBase(quote?.prevClose, quote?.open) },
          { key: 'oc-open-now', label: 'O→现', pct: ocPct },
        ];
      case 'predLC':
      default:
        // 低位吸筹口径：以预测最低价 L 为基准，买在 L、卖在收盘 C；不引入预测昨收。
        return [
          { key: 'pred-low-close', label: '低吸C', pct: pctVsBase(prediction?.low, prediction?.close) },
        ];
    }
  }, [viewMode, prediction, quote, hcPct, ocPct]);

  // 边框红绿方向：由所选口径的主观察值决定（低吸C / 现价 / H→现 / O→现）。
  const viewPct =
    viewMode === 'predLC' ? pctVsBase(prediction?.low, prediction?.close)
    : viewMode === 'dayLC' ? (quote?.changePct ?? pctVsBase(quote?.prevClose, quote?.price))
    : viewMode === 'hc' ? hcPct
    : ocPct;
  const viewOption = T0_VIEW_MODES[viewMode];
  // 口径边框只在没有更紧急的视觉状态（离场/闪烁/换手）时生效。
  const viewBorderClass =
    viewPct == null || viewPct === 0
      ? 'border-border/40 hover:border-primary/50'
      : viewPct > 0
        ? 'border-danger/60 hover:border-danger/80'
        : 'border-success/60 hover:border-success/80';

  // 预测 H/L 触及：优先级最高，持续闪烁直到用户手动确认；确认后由父级移除该提醒。
  const hlAlert = hlAlerts && hlAlerts.length > 0 ? hlAlerts[0] : null;
  const hlAlertStyle = hlAlert
    ? {
      borderColor: `hsl(var(--${hlAlert.tone === 'high' ? 'danger' : 'success'}))`,
      animation: `${hlAlert.tone === 'high' ? 'monitorHlHitHigh' : 'monitorHlHitLow'} 0.9s ease-in-out infinite`,
    }
    : undefined;

  // 换手率区间：>25 超高风险 / 8-25 高活跃 / 3-8 中度 / 1-3 低活跃 / <1 死寂
  const turnoverRate = quote?.turnoverRate ?? 0;
  const turnoverBadgeClass =
    turnoverRate > 25 ? 'bg-danger/20 text-danger ring-danger/30'
    : turnoverRate > 8 ? 'bg-orange-500/20 text-orange-400 ring-orange-500/30'
    : turnoverRate > 3 ? 'bg-sky-500/20 text-sky-400 ring-sky-500/30'
    : turnoverRate > 1 ? 'bg-muted-text/10 text-muted-text ring-muted-text/20'
    : 'bg-muted-text/5 text-muted-text/60 ring-muted-text/15';
  const turnoverStroke = turnoverRate > 8 ? palette('orange-11') : turnoverRate > 3 ? palette('cyan-08') : palette('blue-34');
  const turnoverAlert = turnoverAlertPct != null && turnoverRate > 0 && turnoverRate >= turnoverAlertPct;

  // 每卡确定性做T信号（基于实时行情 + 卡片内滚动价格历史）
  const signal = useMemo<T0CardSignal | null>(
    () => (quote ? calcT0WatchlistSignal(quote, history) : null),
    [quote, history],
  );
  const signalStyle = signal ? SIGNAL_STYLE[signal.action] : null;
  const engineScoreColor = engineSignal?.score != null
    ? (engineSignal.score >= 62 ? palette('red-09') : engineSignal.score <= 38 ? palette('green-05') : palette('orange-05'))
    : palette('blue-34');
  const mediumScoreColor = engineSignal?.medium_score != null
    ? (engineSignal.medium_score >= 62 ? palette('red-09') : engineSignal.medium_score <= 38 ? palette('green-05') : palette('orange-05'))
    : palette('blue-34');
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
      data-hl-alert={hlAlert?.tone ?? 'idle'}
      style={hlAlertStyle}
      className={`@container group relative flex flex-col gap-2 p-3.5 rounded-xl bg-surface/60 backdrop-blur-md border
        ${isExitReached ? 'border-danger shadow-[0_0_20px_rgba(239,68,68,0.45)] z-20' :
          turnoverFlash ? 'border-amber-500 shadow-[0_0_20px_rgba(245,158,11,0.45)] z-20' :
          isFlashing === 'high' ? 'border-danger shadow-[0_0_20px_rgba(239,68,68,0.4)] z-20' :
          isFlashing === 'low' ? 'border-success shadow-[0_0_20px_rgba(16,185,129,0.4)] z-20' :
          viewBorderClass}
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

      {/* 预测 H/L 触及的专属高亮标识：持续保留至用户手动确认，确认后由父级清除。 */}
      {hlAlert && (
        <div
          data-testid={`t0-hl-hit-${code}`}
          className={`relative z-10 flex items-center gap-1.5 rounded-md px-1.5 py-1 ring-1 ${
            hlAlert.tone === 'high'
              ? 'bg-danger/15 text-danger ring-danger/45'
              : 'bg-success/15 text-success ring-success/45'
          }`}
        >
          <BellRing className="w-3 h-3 shrink-0 animate-pulse" />
          <span className="shrink-0 text-caption font-bold">
            {uiText('auto.components.2611')}{hlAlert.tone === 'high' ? 'H' : 'L'} {hlAlert.threshold.toFixed(2)}
          </span>
          <span className="min-w-0 truncate font-mono text-microToken opacity-80">
            {uiText('auto.components.2614')} {hlAlert.price.toFixed(2)}
          </span>
          <span className="ml-auto shrink-0 font-mono text-microToken opacity-70">
            {new Date(hlAlert.time).toLocaleTimeString('zh-CN', { hour12: false, timeZone: QUOTE_TIME_ZONE })}
          </span>
          <button
            type="button"
            onClick={(e) => { e.stopPropagation(); onAcknowledgeHlAlert?.(code, hlAlert.tone); }}
            aria-label={uiText('auto.components.2612')}
            className="inline-flex shrink-0 items-center justify-center rounded bg-black/15 px-1.5 py-0.5 text-microToken font-bold hover:bg-black/25 dark:bg-white/15 dark:hover:bg-white/25"
          >
            <Check className="h-3 w-3" aria-hidden="true" />
            <span className="hidden sm:inline">{uiText('auto.components.2612')}</span>
          </button>
        </div>
      )}

      {/* 首行：股票名称（左） + 展开/收起 + 股票代码固定在最右边 */}
      <div className="flex items-center justify-between gap-2 min-w-0 relative z-10">
        <span className="font-bold text-foreground text-lgToken leading-tight group-hover:text-primary transition-colors truncate min-w-0 flex-1">
          {quote?.stockName || code}
        </span>
        <Tooltip content={locked ? uiText('auto.components.2533') : uiText('auto.components.2534')}>
          <span className="inline-flex shrink-0">
            <button
              type="button"
              onClick={(e) => { e.stopPropagation(); onMarkLocked?.(code); }}
              aria-label={`${locked ? uiText('auto.components.1197') : uiText('auto.components.2535')} ${quote?.stockName || code}`}
              data-testid={`t0-lock-${code}`}
              className={`flex items-center justify-center w-5 h-5 rounded-md transition-all ${
                locked
                  ? 'bg-amber-500/20 text-amber-400 ring-1 ring-amber-500/40'
                  : 'bg-black/10 dark:bg-white/10 text-muted-text hover:text-amber-400 hover:bg-amber-500/15'
              }`}
            >
              <Lock className="w-3 h-3" />
            </button>
          </span>
        </Tooltip>
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); onToggleExpand?.(code); }}
          aria-label={expanded ? `${code} 收起详情` : `${code} 展开详情`}
          title={expanded ? uiText('auto.components.2536') : uiText('auto.components.2537')}
          className="flex items-center justify-center w-5 h-5 rounded-md bg-black/10 dark:bg-white/10 text-muted-text hover:text-primary hover:bg-primary/15 transition-all shrink-0"
        >
          <ChevronDown className={`w-3 h-3 transition-transform duration-200 ${expanded ? 'rotate-180' : ''}`} />
        </button>
        <span className="text-microToken text-muted-text font-mono bg-black/10 dark:bg-white/10 px-1 py-0.5 rounded shadow-inner shrink-0">
          {code}
        </span>
      </div>

      {/* 第二行：最新价格与涨跌 + 迷你走势图 */}
      <div className="flex items-center justify-between gap-2 mt-0.5 relative z-10">
        <div className="flex items-baseline gap-2 min-w-0">
          <span className={`text-4xlToken leading-none font-mono font-bold ${colorClass}`}>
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

      {/* 固定预测四价：下一交易日评分快照（只读，不触发模型推理）
          日期必须取 prediction.targetDate（四价所预测的交易日），不能用 tradeDate/asOfDate——
          后者是「数据基准日」，会把 10-23 收盘算出的 10-26 预测标成「23日预测」。 */}
      <Tooltip
        content={
          prediction
            ? `固定预测四价 · 目标交易日 ${predictionDate ?? uiText('auto.components.260')}${prediction?.asOfDate ? `（基准日 ${prediction.asOfDate}）` : ''}（评分快照只读，不触发推理）`
            : uiText('auto.components.2538')
        }
      >
        <div
          data-testid={`t0-pred-ohlc-${code}`}
          className="relative z-10 flex items-center gap-1.5"
        >
          {/* 卡片宽度不足时隐藏「预测」行标，优先保证 OHLC 四个价格完整显示（容器查询，非视口断点） */}
          <span className="hidden w-6 shrink-0 text-microToken font-semibold text-primary/80 @[210px]:inline">{uiText('auto.components.110')}</span>
          <div className="grid flex-1 grid-cols-4 gap-0.5 font-mono text-microToken tabular-nums">
            {predOhlc.map((point) => {
              const pointTone = point.value == null || prediction?.prevClose == null
                ? 'text-foreground'
                : point.value > prediction.prevClose
                  ? 'text-danger'
                  : point.value < prediction.prevClose
                    ? 'text-success'
                    : 'text-muted-text';
              return (
                <span
                  key={point.key}
                  className="flex min-w-0 items-center justify-between gap-0.5 rounded border border-primary/25 bg-primary/5 px-0.5 py-0.5"
                >
                  <span className="shrink-0 text-muted-text">{point.label}</span>
                  <span className={`truncate font-semibold ${pointTone}`}>
                    {point.value != null ? point.value.toFixed(2) : '--'}
                  </span>
                </span>
              );
            })}
          </div>
          {/* 目标交易日（MM-DD）：窄卡隐藏，避免挤压四个价格 */}
          {predictionDate && (
            <span
              data-testid={`t0-pred-date-${code}`}
              className="ml-auto hidden shrink-0 font-mono text-nanoToken text-primary/70 @[260px]:inline"
            >
              {predictionDate.slice(5)}
            </span>
          )}
        </div>
      </Tooltip>

      {/* 实时 OHLC：盘中「收」取最新价，收盘后即当日最终收盘价。 */}
      <Tooltip content={uiText('auto.components.1249')}>
        <div
          data-testid={`t0-day-ohlc-${code}`}
          className="relative z-10 flex items-center gap-1.5"
        >
          <span className="hidden w-6 shrink-0 text-microToken font-semibold text-muted-text @[210px]:inline">{uiText('auto.components.407')}</span>
          <div className="grid flex-1 grid-cols-4 gap-0.5 font-mono text-microToken tabular-nums">
            {dayOhlc.map((point) => {
              const pointTone = point.value == null || quote?.prevClose == null
                ? 'text-foreground'
                : point.value > quote.prevClose
                  ? 'text-danger'
                  : point.value < quote.prevClose
                    ? 'text-success'
                    : 'text-muted-text';
              return (
                <span
                  key={point.key}
                  className="flex min-w-0 items-center justify-between gap-0.5 rounded border border-border/35 bg-black/10 px-0.5 py-0.5 dark:bg-white/5"
                >
                  <span className="shrink-0 text-muted-text">{point.label}</span>
                  <span className={`truncate font-semibold ${pointTone}`}>
                    {point.value != null ? point.value.toFixed(2) : '--'}
                  </span>
                </span>
              );
            })}
          </div>
        </div>
      </Tooltip>

      {/* 涨跌幅度：跟随工具栏「涨跌口径」切换；上栏红=涨、下栏绿=跌，卡片边框同口径。
          下面两格固定展示日内振幅（做T H-L）与持股 LC（成本价→现价），不随口径变化。 */}
      <Tooltip content={`涨跌幅度：${viewOption.label} —— ${viewOption.hint}；上栏红=涨、下栏绿=跌，卡片边框同口径`}>
        <div
          data-testid={`t0-pct-bands-${code}`}
          className="relative z-10 flex w-full flex-col gap-1 rounded-md border border-border/25 bg-black/5 px-1 py-1 dark:bg-white/[0.03]"
        >
          <T0PctBand label={viewOption.short} points={viewPoints} upOnly={viewMode === 'predLC'} />
          <div className="grid grid-cols-2 gap-1 px-0.5 font-mono text-microToken text-muted-text">
            <div className="flex min-w-0 items-center justify-between gap-1">
              <span className="truncate">{uiText('auto.components.1250')}</span>
              <span className="shrink-0 font-semibold text-foreground/80">
                {dayAmplitudePct != null ? `${dayAmplitudePct.toFixed(2)}%` : '--'}
              </span>
            </div>
            <div className="flex min-w-0 items-center justify-between gap-1">
              <span className="truncate">{uiText('auto.components.1251')}</span>
              <span
                data-testid={`t0-cost-pct-${code}`}
                className={`shrink-0 font-semibold ${
                  costPct == null ? 'text-muted-text/60' : costPct > 0 ? 'text-danger' : costPct < 0 ? 'text-success' : 'text-muted-text'
                }`}
              >
                {costPct == null ? '--' : `${costPct > 0 ? '+' : ''}${costPct.toFixed(2)}%`}
              </span>
            </div>
          </div>
        </div>
      </Tooltip>

      {/* 徽标行：状态提示（入场/离场/观望） + 放量/空间极小，越界也不换行 */}
      <div className="relative z-10 flex flex-nowrap items-center gap-1.5 -mt-1 overflow-x-auto no-scrollbar">
        {signal && signalStyle ? (
          <span
            data-testid={`t0-status-${code}`}
            className={`flex items-center gap-0.5 text-microToken font-bold px-1.5 py-0.5 rounded-sm ring-1 shrink-0 whitespace-nowrap ${
              signal.action === 'BUY_T'
                ? 'bg-success/15 text-success ring-success/40'
                : signal.action === 'SELL_T'
                  ? 'bg-danger/20 text-danger ring-danger/40 animate-pulse'
                  : signal.action === 'HOLD'
                    ? 'bg-amber-500/15 text-amber-400 ring-amber-500/40'
                    : 'bg-surface text-muted-text ring-border/40'
            }`}
          >
            {signal.action === 'BUY_T' && <><ArrowUpRight className="w-2.5 h-2.5" />{uiText('auto.components.1252')}</>}
            {signal.action === 'SELL_T' && <><ArrowDownRight className="w-2.5 h-2.5" />{uiText('auto.components.1253')}</>}
            {signal.action === 'HOLD' && <><Eye className="w-2.5 h-2.5" />{uiText('auto.components.161')}</>}
            {signal.action === 'WATCH_SPIKE' && <><Activity className="w-2.5 h-2.5" />{uiText('auto.components.1254')}</>}
            {signal.action === 'BACK_VWAP' && <><Settings2 className="w-2.5 h-2.5" />{uiText('auto.components.1255')}</>}
            {signal.action === 'NO_TRADE' && '⏸ 休市'}
          </span>
        ) : null}

        {isHot && (
          <span className="flex items-center gap-0.5 text-microToken font-medium bg-danger/10 text-danger px-1.5 py-0.5 rounded-sm shrink-0 whitespace-nowrap">
            <Activity className="w-2.5 h-2.5" /> {uiText('auto.components.1256')} {quote?.volumeRatio?.toFixed(1)}
          </span>
        )}
        {isDead && !isHot && (
          <span className="text-microToken font-medium bg-surface text-muted-text px-1.5 py-0.5 rounded-sm shrink-0 whitespace-nowrap">
            {uiText('auto.components.1257')}
          </span>
        )}
      </div>

      {quote?.prevClose && <T0Scale quote={quote} />}

      {/* ── 展开区（默认收起为缩小版，卡片到涨跌幅度栏/色条为止）：引擎评分 / 双台账 / 做T / 换手 / 功能键 ── */}
      {expanded && (<>
      {/* ── 引擎评分列：本系统日线多周期信号（看多/中性/看空） ─────────── */}
      {engineSignal?.available && engineSignal.score != null && (
        <div className="relative z-10 flex items-center justify-between text-caption px-2 py-1 rounded-md bg-black/10 dark:bg-white/5 gap-1">
          <div className="flex items-center gap-1 min-w-0">
            <span className="font-bold font-mono text-xs shrink-0" style={{ color: engineScoreColor }}>
              {engineSignal.score.toFixed(0)}
            </span>
            <span className="text-muted-text text-microToken shrink-0">{uiText('auto.components.426')}</span>
            <span className="text-foreground/90 font-medium text-microToken truncate">
              {engineSignal.action_label ?? '--'}
              {engineSignal.bias ? ` · ${engineSignal.bias}` : ''}
            </span>
          </div>
          <div className="flex items-center gap-1.5 shrink-0 text-microToken">
            {engineSignal.medium_score != null && (
              <span
                className="font-mono font-semibold"
                style={{ color: mediumScoreColor }}
                data-tooltip={`中期评分 ${engineSignal.medium_score.toFixed(0)}${engineSignal.medium_adjustments && Object.keys(engineSignal.medium_adjustments).length > 0 ? `（5日权重校准 ${Object.entries(engineSignal.medium_adjustments).map(([k, v]) => `${k}${v >= 0 ? '+' : ''}${v}`).join(' · ')}）` : ''}`}
                aria-label={`中期评分 ${engineSignal.medium_score.toFixed(0)}${engineSignal.medium_adjustments && Object.keys(engineSignal.medium_adjustments).length > 0 ? `（5日权重校准 ${Object.entries(engineSignal.medium_adjustments).map(([k, v]) => `${k}${v >= 0 ? '+' : ''}${v}`).join(' · ')}）` : ''}`}
              >
                {uiText('auto.components.978')}{engineSignal.medium_score.toFixed(0)}
              </span>
            )}
            {engineSignal.weekly_trend === 'up' && <span className="text-danger font-medium">{uiText('auto.components.1258')}</span>}
            {engineSignal.weekly_trend === 'down' && <span className="text-success font-medium">{uiText('auto.components.1259')}</span>}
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
            <span className={`text-labelToken font-bold px-1.5 py-0.5 rounded ring-1 flex items-center gap-1 ${signalStyle.chip}`}>
              {signal.action === 'SELL_T' && '↓ 高抛'}
              {signal.action === 'BUY_T' && '↑ 低吸'}
              {signal.action === 'HOLD' && '· 观望'}
              {signal.action === 'WATCH_SPIKE' && '⚡ 急冲观察'}
              {signal.action === 'BACK_VWAP' && '↔ 贴均操作'}
              {signal.action === 'NO_TRADE' && '⏸ 休市'}
            </span>
            <span className="text-caption text-muted-text font-mono flex items-center gap-1">
              {uiText('auto.components.1260')}
              <span className={`font-bold ${signal.score >= 70 ? 'text-danger' : signal.score >= 50 ? 'text-amber-400' : 'text-muted-text'}`}>
                {signal.score}
              </span>
            </span>
          </div>

          <p className="text-caption text-muted-text leading-snug line-clamp-2">
            {signal.reason}
          </p>

          {signal.gridsFromVwap !== 0 && (
            <div className="flex flex-col gap-1 text-microToken border-t border-border/20 pt-1.5 mt-0.5">
              <div className="flex items-center justify-between font-mono">
                <span className="text-muted-text">{uiText('auto.components.1261')}</span>
                <span className="font-bold text-foreground bg-black/10 dark:bg-white/10 px-1.5 py-0.5 rounded text-microToken">
                  {signal.gridsFromVwap >= 0 ? '+' : ''}{signal.gridsFromVwap.toFixed(1)}{uiText('auto.components.1262')}
                </span>
              </div>
              {(signal.entryHint || signal.exitHint) && (
                <div className="flex items-start gap-1 text-microToken leading-tight text-foreground/90 bg-danger/5 dark:bg-danger/10 p-1.5 rounded">
                  <span className="text-danger font-bold shrink-0">{uiText('auto.components.1263')}</span>
                  <span className="break-all">{signal.entryHint || signal.exitHint}</span>
                </div>
              )}
              {signal.stopHint && (
                <div className="flex items-start gap-1 text-microToken leading-tight text-muted-text bg-amber-500/5 dark:bg-amber-500/10 p-1.5 rounded">
                  <span className="text-amber-400 font-bold shrink-0">{uiText('auto.components.1264')}</span>
                  <span className="break-all">{signal.stopHint}</span>
                </div>
              )}
            </div>
          )}
          {signal.vwap != null && (
            <div className="grid grid-cols-3 gap-0.5 text-microToken font-mono text-muted-text/80 mt-1 bg-black/5 dark:bg-white/5 p-1 rounded text-center">
              <div className="truncate">{uiText('auto.components.1265')} <span className="text-foreground font-semibold">{signal.vwap.toFixed(2)}</span></div>
              <div className="truncate">{uiText('auto.components.1266')} <span className="text-foreground font-semibold">{signal.gridsFromVwap >= 0 ? '+' : ''}{signal.gridsFromVwap.toFixed(1)}{uiText('auto.components.1262')}</span></div>
              <div className="truncate">{uiText('auto.components.591')} <span className="text-foreground font-semibold">{signal.amplitudePct.toFixed(2)}%</span></div>
            </div>
          )}
        </div>
      )}

      {/* ── 换手率盘中趋势（轮询累积，随行情更新） ────────────────────── */}
      {turnoverHistory.length >= 2 && (
        <div className="relative z-10 flex items-center justify-between gap-1.5 rounded-lg border px-2 py-1 bg-black/5 dark:bg-white/5">
          <span className="text-microToken text-muted-text shrink-0">{uiText('auto.components.1267')}</span>
          <SimpleSparkline data={turnoverHistory} color={turnoverStroke} width={44} height={20} />
          <span className="text-microToken font-mono text-muted-text shrink-0 text-right truncate">
            {uiText('auto.components.1268')} {turnoverRate.toFixed(2)}{uiText('auto.components.1269')} {Math.max(...turnoverHistory).toFixed(2)}%
          </span>
        </div>
      )}

      {/* 底部信息栏：左侧「话题XXX」，右侧「换手XXX」（移除已在个股栏标签） */}
      <div className="relative z-10 flex items-center justify-between gap-2 text-microToken bg-black/5 dark:bg-white/5 p-1.5 rounded-lg mt-auto">
        <div className="flex items-center gap-1.5 min-w-0">
          <span className="px-1.5 py-0.5 rounded bg-primary/10 text-primary font-medium truncate min-w-0 shrink-0">
            {uiText('auto.components.1270')} {engineSignal?.bias ? `${engineSignal.bias}` : engineSignal?.action_label ? `${engineSignal.action_label}` : tracked ? uiText('auto.components.1271') : uiText('auto.components.1272')}
          </span>
          {isQuoteStale(quote) && (
            <span className="px-1.5 py-0.5 rounded ring-1 shrink-0 bg-yellow-500/15 text-yellow-500 ring-yellow-500/30">
              {uiText('auto.components.1273')}
            </span>
          )}
        </div>
        {turnoverRate > 0 ? (
          <span className={`flex items-center gap-0.5 text-microToken font-medium px-1.5 py-0.5 rounded-sm ring-1 shrink-0 ${turnoverBadgeClass}`}>
            {turnoverAlert && <span className="animate-pulse">⚠</span>} {uiText('auto.components.1274')} {turnoverRate.toFixed(2)}%
          </span>
        ) : (
          <span className="text-muted-text/60 font-mono shrink-0">{uiText('auto.components.1275')}</span>
        )}
      </div>

      {/* 底部功能键：功能设置入口（预警 / 离场保护 / 换手预警）+ 触发状态徽标 */}
      <div className="relative z-10 flex flex-wrap items-center gap-1.5 mt-1.5">
        <button
          ref={settingsBtnRef}
          type="button"
          onClick={(e) => { e.stopPropagation(); setSettingsOpen((v) => !v); }}
          aria-label={`${code} 功能设置`}
          className={`flex items-center gap-1 text-microToken font-semibold px-2 py-1 rounded-md ring-1 transition-all shrink-0 ${
            settingsOpen
              ? 'bg-primary/20 text-primary ring-primary/40'
              : 'bg-primary/10 text-primary/80 ring-primary/20 hover:bg-primary/15'
          }`}
        >
          <Settings2 className="w-3 h-3" />
          {uiText('auto.components.1276')}
          <ChevronDown className={`w-2.5 h-2.5 transition-transform ${settingsOpen ? 'rotate-180' : ''}`} />
        </button>
        {hasActiveAlert && (
          <span className="flex items-center gap-0.5 text-microToken font-semibold bg-amber-500/20 text-amber-400 px-1.5 py-0.5 rounded-sm ring-1 ring-amber-500/40 shrink-0">
            <BellRing className="w-2.5 h-2.5 animate-pulse" /> {uiText('auto.components.127')} {activeAlertRules.length}
          </span>
        )}
        {isExitReached && (
          <span className="flex items-center gap-0.5 text-microToken font-semibold bg-danger/20 text-danger px-1.5 py-0.5 rounded-sm ring-1 ring-danger/40 animate-pulse shrink-0">
            <ShieldAlert className="w-2.5 h-2.5" /> {uiText('auto.components.1277')}
          </span>
        )}
      </div>
      </>)}

      {/* Remove Button - Appears on hover */}
      <button
        onClick={(e) => { e.stopPropagation(); onToggle(code); }}
        className="absolute top-2 right-2 p-1.5 rounded-lg opacity-0 group-hover:opacity-100 hover:bg-danger/20 text-muted-text hover:text-danger transition-all z-20 backdrop-blur-md"
        aria-label={uiText('auto.components.1278')}
      >
        <X className="w-3.5 h-3.5" />
      </button>
    </div>

    {/* 快捷价格预警弹窗（portal 到 body，避免容器 overflow/层级遮挡） */}
    {alertOpen && alertAnchor && createPortal(
      <div
        ref={alertPopupRef}
        className="fixed z-popover w-64 max-w-[calc(100vw-16px)] rounded-xl border border-border/50 bg-elevated shadow-2xl p-3"
        style={{ top: alertAnchor.top, right: alertAnchor.right }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-1">
          <div className="text-labelToken font-bold text-foreground flex items-center gap-1">
            <BellRing className={`w-3.5 h-3.5 ${hasActiveAlert ? 'text-amber-400' : 'text-sky-400'}`} />
            {uiText('auto.components.1279')} {quote?.stockName || code}
          </div>
          {hasActiveAlert && (
            <span className="text-microToken px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-400 ring-1 ring-amber-500/30 font-semibold shrink-0">
              {uiText('auto.components.1280')}
            </span>
          )}
        </div>
        <div className="text-caption text-muted-text mb-2">
          {uiText('auto.components.1281')} {quote?.price != null ? quote.price.toFixed(2) : '--'}{uiText('auto.components.1282')}
        </div>

        {/* 已设置生效的预警规则列表 */}
        {activeAlertRules.length > 0 && (
          <div className="mb-2.5 max-h-28 overflow-y-auto flex flex-col gap-1 border-b border-border/40 pb-2">
            <div className="text-microToken font-semibold text-muted-text">{uiText('auto.components.1283')}{activeAlertRules.length})</div>
            {activeAlertRules.map((rule) => (
              <div key={rule.id} className="flex items-center justify-between text-caption bg-black/10 dark:bg-white/5 px-2 py-1 rounded gap-1">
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
                  className="text-danger hover:underline text-microToken shrink-0 font-medium"
                >
                  {uiText('auto.components.1284')}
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
            <option value="above">{uiText('auto.components.1285')}</option>
            <option value="below">{uiText('auto.components.1286')}</option>
          </select>
          <input
            type="number"
            min={0}
            step={0.01}
            value={alertPrice}
            onChange={(e) => setAlertPrice(e.target.value)}
            placeholder={uiText('auto.components.1287')}
            className="w-full rounded-lg border border-border/50 bg-background px-2 py-1.5 text-xs font-mono focus:border-primary/60 focus:outline-none"
          />
          <span className="text-caption text-muted-text shrink-0">{uiText('auto.components.263')}</span>
        </div>
        {alertMsg && <div className="mt-2 text-caption text-foreground/90">{alertMsg}</div>}
        <div className="flex items-center justify-between gap-1.5 mt-2.5">
          <button
            type="button"
            onClick={() => setAlertOpen(false)}
            className="px-2 py-1 rounded-md text-caption text-muted-text hover:bg-surface"
          >
            {uiText('auto.components.295')}
          </button>
          <button
            type="button"
            onClick={() => void submitAlert()}
            disabled={alertBusy}
            className="px-3 py-1 rounded-md text-caption font-semibold bg-sky-500/20 text-sky-400 hover:bg-sky-500/30 disabled:opacity-50"
          >
            {alertBusy ? uiText('auto.components.1288') : uiText('auto.components.1289')}
          </button>
        </div>
      </div>,
      document.body,
    )}

    {/* 单卡片离场%个点设置弹窗 */}
    {exitOpen && exitAnchor && createPortal(
      <div
        ref={exitPopupRef}
        className="fixed z-popover w-64 max-w-[calc(100vw-16px)] rounded-xl border border-border/50 bg-elevated shadow-2xl p-3"
        style={{ top: exitAnchor.top, right: exitAnchor.right }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-1">
          <div className="text-labelToken font-bold text-foreground flex items-center gap-1">
            <Settings2 className="w-3.5 h-3.5 text-danger" />
            {uiText('auto.components.1290')} {quote?.stockName || code}
          </div>
        </div>
        <div className="text-caption text-muted-text mb-2 leading-snug">
          {uiText('auto.components.1291')} {quote?.price ? quote.price.toFixed(2) : '--'}{uiText('auto.components.1292')}
        </div>

        <div className="flex items-center gap-1.5 mb-2">
          <span className="text-caption text-muted-text shrink-0">{uiText('auto.components.1293')}</span>
          <input
            type="number"
            min={0.1}
            max={20}
            step={0.5}
            value={exitInput}
            onChange={(e) => setExitInput(e.target.value)}
            placeholder={uiText('auto.components.1294')}
            autoFocus
            className="w-full rounded-lg border border-border/50 bg-background px-2 py-1 text-xs font-mono focus:border-primary/60 focus:outline-none"
          />
          <span className="text-caption text-muted-text shrink-0">{uiText('auto.components.1295')}</span>
        </div>

        <div className="flex items-center gap-1 mb-2.5">
          {[1.5, 2.0, 2.5, 3.0, 5.0].map((v) => (
            <button
              key={v}
              type="button"
              onClick={() => setExitInput(String(v))}
              className={`px-1.5 py-0.5 rounded text-microToken font-mono border ${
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
            className="px-2 py-1 rounded-md text-caption text-muted-text hover:bg-surface"
          >
            {uiText('auto.components.295')}
          </button>
          <button
            type="button"
            onClick={() => {
              const v = parseFloat(exitInput);
              onSetExitAlertPct?.(code, Number.isFinite(v) && v > 0 ? v : 2.0);
              setExitOpen(false);
            }}
            className="px-3 py-1 rounded-md text-caption font-semibold bg-danger/20 text-danger hover:bg-danger/30"
          >
            {uiText('auto.components.1296')}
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
              className="fixed z-popover w-44 max-w-[calc(100vw-16px)] rounded-xl border border-border/50 bg-elevated shadow-2xl p-1.5"
              style={{ top: rect.bottom + 6, right: Math.max(8, window.innerWidth - rect.right) }}
              onClick={(e) => e.stopPropagation()}
            >
              <div className="px-2 py-1 text-microToken font-bold text-muted-text uppercase tracking-wider">
                {uiText('auto.components.1297')} {quote?.stockName || code}
              </div>
              <button
                type="button"
                onClick={openSettingsAlert}
                className="flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-caption font-semibold text-foreground/90 hover:bg-sky-500/10"
              >
                <Bell className="w-3 h-3 text-sky-400" />
                {uiText('auto.components.1298')}
                {hasActiveAlert ? <span className="ml-auto text-microToken text-amber-400">({activeAlertRules.length})</span> : null}
              </button>
              <button
                type="button"
                onClick={openSettingsExit}
                className="flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-caption font-semibold text-foreground/90 hover:bg-danger/10"
              >
                <ShieldCheck className="w-3 h-3 text-danger" />
                {uiText('auto.components.1299')} <span className="font-mono text-muted-text">±{effectiveExitPct}%</span>
              </button>
              <button
                type="button"
                onClick={openSettingsTurnover}
                className="flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-caption font-semibold text-foreground/90 hover:bg-amber-500/10"
              >
                <Activity className="w-3 h-3 text-amber-400" />
                {uiText('auto.components.1300')}
                {turnoverAlertPct != null ? <span className="ml-auto font-mono text-microToken text-muted-text">{turnoverAlertPct}%</span> : null}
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
    t0Watchlist, toggleT0, ensureT0, t0Collapsed, setT0Collapsed,
    turnoverAlertPct, setTurnoverAlertPct,
    getStockExitAlertPct, setStockExitAlertPct,
  } = useT0Store();
  // 「我的持仓」分区与其它三个盯盘模块共用同一份持仓快照（SWR 固定 key）
  const holdingsOverview = useHoldingsOverview();
  // 音效开关：默认开启，持久化到 localStorage（关闭后仅静音，不中断提醒与日志）
  const [muteAlerts, setMuteAlerts] = useState<boolean>(() => {
    if (typeof window === 'undefined') return false;
    try {
      return window.localStorage.getItem(T0_MUTE_STORAGE_KEY) === '1';
    } catch {
      return false;
    }
  });
  useEffect(() => {
    try {
      window.localStorage.setItem(T0_MUTE_STORAGE_KEY, muteAlerts ? '1' : '0');
    } catch {
      /* 隐私模式等写入失败：仅影响记忆，不影响本次提醒 */
    }
  }, [muteAlerts]);
  // 未确认的「预测 H/L 触及」提醒（新→旧）：卡片高亮与顶部悬浮层共用同一状态
  const [hlAlerts, setHlAlerts] = useState<T0HlAlert[]>([]);
  // 仅在卡片提醒（不弹顶部浮层）：默认开启；卡片高亮、音效与盯盘日志不受影响
  const [cardOnlyAlerts, setCardOnlyAlerts] = useState<boolean>(() => {
    if (typeof window === 'undefined') return true;
    try {
      return window.localStorage.getItem(T0_CARD_ONLY_STORAGE_KEY) !== '0';
    } catch {
      return true;
    }
  });
  useEffect(() => {
    try {
      window.localStorage.setItem(T0_CARD_ONLY_STORAGE_KEY, cardOnlyAlerts ? '1' : '0');
    } catch {
      /* 隐私模式等写入失败：仅影响记忆，不影响本次提醒 */
    }
  }, [cardOnlyAlerts]);
  // 已触发去重键：价格回到区间内才允许再次触发，目标交易日变化视为新一轮
  const hlTriggeredRef = useRef<Set<string>>(new Set());
  // 盯盘日志（预测 H/L 触发记录），首屏从 localStorage 恢复，供后续查询
  const [hlLog, setHlLog] = useState<T0HlHit[]>(() => loadT0HlAlertLog());
  const [hlLogOpen, setHlLogOpen] = useState(false);

  const acknowledgeHlAlert = useCallback((code: string, tone: T0HlAlert['tone']) => {
    setHlAlerts((prev) => prev.filter((alert) => !(alert.tone === tone && areStockCodesEquivalent(alert.code, code))));
  }, []);

  const acknowledgeAllHlAlerts = useCallback(() => setHlAlerts([]), []);
  // 持仓锁定列表（active）：锁定卡片排序优先展示
  const [lockedList, setLockedList] = useState<LockedStock[]>([]);
  const [sortMode, setSortMode] = useState<'locked' | 'alert'>('locked');
  // 卡片涨跌口径（默认预测 LC）：决定分栏、边框红绿与组内排序；写入 localStorage 记住用户选择。
  const [viewMode, setViewMode] = useState<T0ViewMode>(() => {
    if (typeof window === 'undefined') return 'predLC';
    const saved = window.localStorage.getItem(T0_VIEW_MODE_STORAGE_KEY);
    return saved && saved in T0_VIEW_MODES ? (saved as T0ViewMode) : 'predLC';
  });
  useEffect(() => {
    try {
      window.localStorage.setItem(T0_VIEW_MODE_STORAGE_KEY, viewMode);
    } catch {
      /* 隐私模式等写入失败：仅影响记忆，不影响本次展示 */
    }
  }, [viewMode]);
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

  // 持仓个股默认自动进入 T+0 盯盘矩阵；手动「解除监控」后在本次会话内不再自动加回。
  const dismissedLockedRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    if (lockedList.length === 0) return;
    lockedList.forEach((stock) => {
      const upper = stock.code.toUpperCase();
      if (dismissedLockedRef.current.has(upper)) return;
      if (t0Watchlist.some((code) => areStockCodesEquivalent(code, stock.code))) return;
      ensureT0(stock.code);
    });
  }, [lockedList, t0Watchlist, ensureT0]);

  const handleToggleT0 = useCallback((code: string) => {
    if (isLocked(code)) dismissedLockedRef.current.add(code.toUpperCase());
    toggleT0(code);
  }, [isLocked, toggleT0]);

  // 换手率预警设置弹窗
  const [turnoverSettingsOpen, setTurnoverSettingsOpen] = useState(false);
  const [turnoverAnchor, setTurnoverAnchor] = useState<{ top: number; right: number } | null>(null);
  const [turnoverInput, setTurnoverInput] = useState('');
  const turnoverSettingsRef = useRef<HTMLDivElement>(null);
  const turnoverPopupRef = useRef<HTMLDivElement>(null);

  // 默认全展开（含手机）：矩阵本身就是 T+0 盯盘的主内容，不该再点一次才看见。
  // 用户手动收起后仍按 t0Collapsed 记住选择。
  const collapsed = t0Collapsed ?? false;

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

  // 涨跌口径菜单（工具栏）：点外部关闭；锚点跟随触发按钮，避免窄屏被裁切。
  const [viewMenuOpen, setViewMenuOpen] = useState(false);
  const [viewAnchor, setViewAnchor] = useState<{ top: number; right: number } | null>(null);
  const viewTriggerRef = useRef<HTMLDivElement>(null);
  const viewPopupRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!viewMenuOpen) return;
    const onDocClick = (e: MouseEvent) => {
      const el = e.target as Node;
      if (viewPopupRef.current?.contains(el) || viewTriggerRef.current?.contains(el)) return;
      setViewMenuOpen(false);
    };
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [viewMenuOpen]);

  const openViewMenu = () => {
    if (viewTriggerRef.current) {
      const rect = viewTriggerRef.current.getBoundingClientRect();
      setViewAnchor({ top: rect.bottom + 8, right: Math.max(8, window.innerWidth - rect.right) });
    }
    setViewMenuOpen((prev) => !prev);
  };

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

  // 持仓快捷标记：复用「个股栏」的买入/补仓/清仓弹窗，标记后自动进入持仓锁定排序
  const [lockTarget, setLockTarget] = useState<{ code: string; name: string } | null>(null);
  const handleMarkLocked = useCallback((code: string) => {
    setLockTarget({ code, name: quotesMap.get(code)?.stockName || code });
  }, [quotesMap]);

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

  // 引擎评分列：本系统日线多周期信号。
  // 该数据只在卡片**展开后**才显示（见下方 expanded 区），且计算是 KLinePredictor 冷计算
  // （线上实测 20 只 4.1s）。因此只请求**已展开**的卡片，而不是整个盯盘池：
  // 旧实现按全量请求，500 只需 10 个「50 只」分片串行、每片最多 8s 预算，
  // 点开 tab 就触发全量冷计算，既抢占实时行情/预测的 CPU，也让展开区久等。
  const expandedCodesKey = useMemo(() => {
    if (expandedCodes.size === 0) return '';
    const watch = new Set(t0Watchlist);
    return [...expandedCodes].filter((code) => watch.has(code)).sort().join(',');
  }, [expandedCodes, t0Watchlist]);

  const { data: engineSignalsData } = useSWR(
    t0Watchlist.length > 0 && !effectiveCollapsed && expandedCodesKey
      ? ['t0-engine-signals', expandedCodesKey]
      : null,
    () => stocksApi.getEngineSignals(expandedCodesKey.split(',')),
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

  // 下一交易日固定预测四价：与「四价强弱榜」同源（评分快照只读，不触发推理）
  const { data: predictionLookup } = useSWR(
    t0Watchlist.length > 0 && !effectiveCollapsed
      ? ['t0-nextday-prediction', t0Watchlist.join(',')]
      : null,
    () => jiayiScoreApi.getStocks(t0Watchlist),
    {
      refreshInterval: 10 * 60 * 1000,
      keepPreviousData: true,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
    },
  );

  const predictionMap = useMemo(() => {
    const map = new Map<string, JiayiScoreItem>();
    if (predictionLookup?.items) {
      Object.entries(predictionLookup.items).forEach(([key, item]) => {
        const upper = key.toUpperCase();
        map.set(upper, item);
        map.set(
          upper.replace(/^(SH|SZ|HK|BJ)(?=\d)/, '').replace(/\.(SH|SZ|HK|BJ)$/, ''),
          item,
        );
      });
    }
    return map;
  }, [predictionLookup]);

  /**
   * 预测 H/L 触及检测：行情（WS 推送 / 兜底轮询）一落进 state 就同步判定，
   * 触发后立即弹悬浮层、卡片高亮、播放提示音并写入盯盘日志。
   * 去重键按「代码 + 方向 + 目标交易日」：同一次触及只记一条，价格回到区间内才允许再触发。
   */
  useEffect(() => {
    if (effectiveCollapsed || t0Watchlist.length === 0) return;
    const now = Date.now();
    const fired: T0HlHit[] = [];
    t0Watchlist.forEach((code) => {
      const q = quotesMap.get(code);
      const price = q?.price;
      if (price == null || price <= 0) return;
      const norm = normalizeT0HlCode(code);
      const item = predictionMap.get(norm);
      const hit = evaluateT0HlHit(price, item?.prediction);
      if (!hit) return;
      const targetDate = item?.prediction?.targetDate ?? null;
      // 去重键与提醒归属都用盯盘池原始 code（quotesMap 也按该 key），避免 'sh600519' 与 '600519' 互相错位
      const triggerKey = `${code}:${hit.tone}:${targetDate ?? ''}`;
      if (hlTriggeredRef.current.has(triggerKey)) return;
      hlTriggeredRef.current.add(triggerKey);
      fired.push({
        code,
        name: q?.stockName || item?.name || code,
        tone: hit.tone,
        threshold: hit.threshold,
        price,
        time: now,
        targetDate,
      });
    });

    // 价格回到预测区间内（或目标交易日已切换）：清空触发标记，允许下一轮再次提醒
    hlTriggeredRef.current.forEach((key) => {
      const [code, tone, targetDate = ''] = key.split(':');
      const q = quotesMap.get(code);
      const pred = predictionMap.get(normalizeT0HlCode(code))?.prediction;
      if (!q || q.price == null || pred?.high == null || pred?.low == null) {
        hlTriggeredRef.current.delete(key);
        return;
      }
      const stillOut = tone === 'high' ? q.price >= pred.high : q.price <= pred.low;
      const sameTarget = (pred.targetDate ?? '') === targetDate;
      if (!stillOut || !sameTarget) hlTriggeredRef.current.delete(key);
    });

    if (fired.length === 0) return;

    const alerts: T0HlAlert[] = fired.map((hit) => ({
      ...hit,
      id: `${hit.code}-${hit.tone}-${hit.time}`,
    }));
    setHlAlerts((prev) => {
      const next = [...prev];
      alerts.forEach((alert) => {
        const index = next.findIndex((item) => item.code === alert.code && item.tone === alert.tone);
        if (index >= 0) next.splice(index, 1);
        next.unshift(alert);
      });
      return next;
    });
    setHlLog(appendT0HlAlertLog(fired));
    if (!muteAlerts) {
      const tone = fired[0].tone;
      playBeep(tone === 'high'
        ? { frequency: 880, endFrequency: 1320, duration: 0.3 }
        : { frequency: 660, endFrequency: 330, duration: 0.3 });
    }
  }, [quotesMap, predictionMap, t0Watchlist, effectiveCollapsed, muteAlerts]);

  // 卡片按代码分组的未确认提醒（稳定引用，避免无关卡片重渲染）
  const hlAlertsByCode = useMemo(() => {
    const map = new Map<string, T0HlAlert[]>();
    hlAlerts.forEach((alert) => {
      const list = map.get(alert.code) || [];
      list.push(alert);
      map.set(alert.code, list);
    });
    return map;
  }, [hlAlerts]);

  // 持仓成本价（active 锁定持仓）：卡片「持股 LC（成本→现价）」口径。
  const costMap = useMemo(() => {
    const map = new Map<string, number>();
    lockedList.forEach((stock) => {
      if (!(stock.buy_price > 0)) return;
      const norm = stock.code.toUpperCase().replace(/^(SH|SZ|HK|BJ)(?=\d)/, '').replace(/\.(SH|SZ|HK|BJ)$/, '');
      map.set(norm, stock.buy_price);
    });
    return map;
  }, [lockedList]);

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

  // 所选口径的涨跌幅（组内排序用）：口径切换后，卡片顺序也按该口径的强弱重排。
  const viewPctFor = useCallback((code: string): number | null => {
    const q = quotesMap.get(code);
    if (viewMode === 'predLC') {
      const norm = code.toUpperCase().replace(/^(SH|SZ|HK|BJ)(?=\d)/, '').replace(/\.(SH|SZ|HK|BJ)$/, '');
      const p = predictionMap.get(norm)?.prediction;
      return pctVsBase(p?.low, p?.close);
    }
    if (viewMode === 'dayLC') return q?.changePct ?? pctVsBase(q?.prevClose, q?.price);
    if (viewMode === 'hc') return pctVsBase(q?.high, q?.price);
    return pctVsBase(q?.open, q?.price);
  }, [viewMode, predictionMap, quotesMap]);

  // 卡片排序：
  // - 预LC：L→C 恒不为负，强制按涨幅从高到低排列，不再插入锁定/预警分组；
  // - 其余口径：锁定优先（默认）或预警强弱优先；组内按预警级别降序、所选口径涨跌绝对值降序。
  // 预警级别、锁定标记与口径幅度先各算一遍（O(n)），避免在 sort 比较器里对同一只股票重复计算。
  const forceValueDesc = viewMode === 'predLC';
  const sortedCodes = useMemo(() => {
    const levels = new Map<string, number>();
    const lockedFlags = new Map<string, boolean>();
    const viewPcts = new Map<string, number | null>();
    t0Watchlist.forEach((code) => {
      levels.set(code, alertLevelFor(code));
      lockedFlags.set(code, isLocked(code));
      viewPcts.set(code, viewPctFor(code));
    });
    const codes = [...t0Watchlist];
    codes.sort((a, b) => {
      const pa = viewPcts.get(a) ?? null;
      const pb = viewPcts.get(b) ?? null;
      if (forceValueDesc) {
        // 缺失值的卡片排在末尾，避免脏数据占住榜首
        if (pa == null && pb == null) return a.localeCompare(b);
        if (pa == null) return 1;
        if (pb == null) return -1;
        if (pa !== pb) return pb - pa;
        return a.localeCompare(b);
      }
      const la = levels.get(a) ?? 0;
      const lb = levels.get(b) ?? 0;
      if (sortMode === 'locked') {
        const aLocked = lockedFlags.get(a) ? 1 : 0;
        const bLocked = lockedFlags.get(b) ? 1 : 0;
        if (aLocked !== bLocked) return bLocked - aLocked;
      } else if (la !== lb) {
        return lb - la;
      }
      if (la !== lb) return lb - la;
      const ma = Math.abs(pa ?? 0);
      const mb = Math.abs(pb ?? 0);
      if (ma !== mb) return mb - ma;
      return a.localeCompare(b);
    });
    return codes;
  }, [t0Watchlist, sortMode, isLocked, alertLevelFor, viewPctFor, forceValueDesc]);

  // 全部展开 / 收起：只要有未展开的就视为「未全开」，按钮一键切换
  const allExpanded = useMemo(
    () => sortedCodes.length > 0 && sortedCodes.every((c) => expandedCodes.has(c)),
    [sortedCodes, expandedCodes],
  );
  const toggleAllExpanded = useCallback(() => {
    setExpandedCodes(allExpanded ? new Set() : new Set(sortedCodes));
  }, [allExpanded, sortedCodes]);

  // 首屏只挂载前 N 张卡片，其余在浏览器空闲时按批补齐：
  // 500+ 盯盘一次性创建全部卡片 DOM 会把打开 tab 的首帧拖长，分批后首帧只受 N 影响。
  const [renderCount, setRenderCount] = useState(INITIAL_T0_CARDS);
  useEffect(() => {
    if (sortedCodes.length <= renderCount) return undefined;
    const extend = () => setRenderCount((n) => Math.min(sortedCodes.length, n + T0_CARD_BATCH));
    const scheduler = window as IdleScheduler;
    if (typeof scheduler.requestIdleCallback === 'function') {
      const idleId = scheduler.requestIdleCallback(extend, { timeout: 300 });
      return () => scheduler.cancelIdleCallback?.(idleId);
    }
    const timer = window.setTimeout(extend, 60);
    return () => window.clearTimeout(timer);
  }, [sortedCodes.length, renderCount]);

  const renderedCodes = useMemo(
    () => sortedCodes.slice(0, renderCount),
    [sortedCodes, renderCount],
  );

  if (t0Watchlist.length === 0) {
    // 盯盘池为空时不再静默空白（2026-10-16 全系统冒烟发现：中控台「T+0监控」TAB
    // 点进来只有一个 12px 高的空块，用户既看不出原因也找不到入口）。
    // 不在该 TAB 上时依旧零占用，保持原设计。
    if (!visible) return null;
    return (
      <div className="flex flex-col gap-3 md:gap-4">
        {/* 盯盘池为空时持仓仍然要能管理：同一份快照直接铺在这里 */}
        <HoldingsSummaryBar overview={holdingsOverview} title={uiText('auto.components.2693')} defaultOpen onSelectStock={onSelectStock} />
        <div
          data-testid="t0-watchlist-empty"
          className="rounded-2xl border border-border/50 bg-surface/60 p-3.5 shadow-sm backdrop-blur-xl md:p-4"
        >
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="flex h-6 w-6 items-center justify-center rounded-lg bg-primary/15 text-sm ring-1 ring-primary/30">
            🎯
          </span>
          <h2 className="text-sm font-bold tracking-wider text-primary">{uiText('auto.components.1301')}</h2>
          <span className="rounded-md bg-surface/80 px-2 py-0.5 text-labelToken font-semibold text-muted-text ring-1 ring-border/50">
            {uiText('auto.components.839')}
          </span>
        </div>
        <p className="mt-2 text-xs leading-5 text-muted-text">
          {uiText('auto.components.1302')}
        </p>
        </div>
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

      {/* 我的持仓：与四价强弱榜/多股盯盘/中控台同一份快照，展开即可直接加减仓或设阈值 */}
      <HoldingsSummaryBar overview={holdingsOverview} title={uiText('auto.components.2693')} className="relative z-10" defaultOpen onSelectStock={onSelectStock} />

      <div className="relative z-10 flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-3 text-sm font-medium">
          <div className="relative flex items-center justify-center">
            <span className="absolute w-3 h-3 rounded-full bg-primary/40 animate-ping"></span>
            <span className="relative w-2 h-2 rounded-full bg-primary"></span>
          </div>
          <span className="min-w-0 truncate text-primary text-base tracking-widest font-bold drop-shadow-sm uppercase">
            {uiText('auto.components.1301')}
          </span>
          <span className="px-2 py-0.5 rounded-md bg-primary/15 text-primary text-xs font-bold ring-1 ring-primary/30">
            {t0Watchlist.length} {uiText('auto.components.1303')}
          </span>
        </div>
        
        {/* 窄屏：工具图标独占一行横向滚动（不再换行成两排、也不会被卡片右边缘裁掉）；桌面端恢复换行 */}
        <div className="no-scrollbar flex w-full shrink-0 flex-nowrap items-center justify-end gap-1 overflow-x-auto md:w-auto md:flex-wrap md:gap-1.5 md:overflow-visible">
          {/* 行情刷新状态：最后更新时刻 + 手动刷新 + 断流提示（旧写法失败时完全静默） */}
          {lastQuoteLabel && (
            <Tooltip content={uiText('auto.components.1304')}>
              <span className="hidden sm:inline text-caption font-mono text-muted-text tabular-nums whitespace-nowrap">
                {uiText('auto.components.304')} {lastQuoteLabel}
              </span>
            </Tooltip>
          )}
          {quotesError && (
            <Tooltip content={`行情刷新失败：${quotesError}（点击重试）`}>
              <button
                type="button"
                onClick={handleManualRefresh}
                className="flex items-center gap-1 px-1.5 py-1 rounded-lg text-caption font-medium bg-rose-500/15 text-rose-400 hover:bg-rose-500/25 ring-1 ring-rose-500/30"
                aria-label={uiText('auto.components.1305')}
              >
                <TriangleAlert className="w-3.5 h-3.5" />
                <span className="hidden md:inline">{uiText('auto.components.1306')}</span>
              </button>
            </Tooltip>
          )}
          <Tooltip content={uiText('auto.components.1307')}>
            <button
              type="button"
              onClick={handleManualRefresh}
              className="flex items-center gap-1 px-1.5 py-1 rounded-lg text-caption font-medium bg-surface/60 text-muted-text hover:text-foreground border border-border/40 transition-all"
              aria-label={uiText('auto.components.1307')}
            >
              <RefreshCw className={`w-3.5 h-3.5 ${quotesRefreshing ? 'animate-spin' : ''}`} />
              <span className="hidden md:inline">{uiText('auto.components.547')}</span>
            </button>
          </Tooltip>
          {onToggleVisibility && (
            <button
              type="button"
              onClick={onToggleVisibility}
              aria-label={getVisibilityToggleAriaLabel(visibilityMode)}
              className={`flex items-center gap-1 px-1.5 py-1 rounded-lg text-caption font-medium transition-all ${getVisibilityToggleTone(visibilityMode)}`}
            >
              {visibilityMode === 'auto'
                ? <Sparkles className="w-3.5 h-3.5" />
                : visibilityMode === 'pinned-open'
                  ? <Pin className="w-3.5 h-3.5" />
                  : <PinOff className="w-3.5 h-3.5" />}
              <span className="hidden sm:inline">
                {visibilityMode === 'auto' ? uiText('auto.components.859') : visibilityMode === 'pinned-open' ? uiText('auto.components.860') : uiText('auto.components.861')}
              </span>
            </button>
          )}
          {/* 涨跌口径：一个开关同时决定幅度分栏、卡片红绿边框与组内排序强弱 */}
          <div ref={viewTriggerRef} className="relative">
            <Tooltip content={`卡片涨跌口径：${T0_VIEW_MODES[viewMode].label} —— ${T0_VIEW_MODES[viewMode].hint}（点击切换，分栏与红绿边框同口径）`}>
              <button
                type="button"
                onClick={openViewMenu}
                aria-label={`卡片涨跌口径：${T0_VIEW_MODES[viewMode].label}（点击切换）`}
                className={`flex items-center gap-1 px-1.5 py-1 rounded-lg text-caption font-medium transition-all ${
                  viewMode === 'predLC'
                    ? 'bg-primary/10 text-primary hover:bg-primary/20 ring-1 ring-primary/25'
                    : 'bg-amber-500/10 text-amber-400 hover:bg-amber-500/20 ring-1 ring-amber-500/25'
                }`}
              >
                <SlidersHorizontal className="w-3.5 h-3.5" />
                <span className="hidden md:inline">{T0_VIEW_MODES[viewMode].short}</span>
              </button>
            </Tooltip>
            {viewMenuOpen && viewAnchor && createPortal(
              <div
                ref={viewPopupRef}
                className="fixed z-popover w-64 max-w-[calc(100vw-16px)] rounded-xl border border-border/50 bg-elevated shadow-2xl p-2"
                style={{ top: viewAnchor.top, right: viewAnchor.right }}
              >
                <div className="px-1 pb-1.5 text-labelToken font-bold text-foreground">{uiText('auto.components.1308')}</div>
                <div className="px-1 pb-2 text-caption leading-snug text-muted-text">
                  {uiText('auto.components.1309')}
                </div>
                <div className="flex flex-col gap-0.5">
                  {T0_VIEW_MODE_ORDER.map((mode) => {
                    const option = T0_VIEW_MODES[mode];
                    const active = mode === viewMode;
                    return (
                      <button
                        key={mode}
                        type="button"
                        onClick={() => {
                          setViewMode(mode);
                          setViewMenuOpen(false);
                        }}
                        className={`flex items-start justify-between gap-2 rounded-lg px-2 py-1.5 text-left transition-colors ${
                          active ? 'bg-primary/10 text-primary ring-1 ring-primary/25' : 'text-foreground/85 hover:bg-surface/80'
                        }`}
                      >
                        <span className="min-w-0">
                          <span className="block text-caption font-semibold">{option.label}</span>
                          <span className="block text-microToken leading-snug text-muted-text">{option.hint}</span>
                        </span>
                        {active && <Check className="mt-0.5 w-3 h-3 shrink-0" />}
                      </button>
                    );
                  })}
                </div>
              </div>,
              document.body,
            )}
          </div>

          <button
            type="button"
            disabled={forceValueDesc}
            onClick={() => setSortMode((m) => (m === 'locked' ? 'alert' : 'locked'))}
            aria-label={
              forceValueDesc
                ? uiText('auto.components.2539')
                : `卡片排序：${sortMode === 'locked' ? uiText('auto.components.1310') : uiText('auto.components.1311')}（点击切换）`
            }
            className={`flex items-center gap-1 px-1.5 py-1 rounded-lg text-caption font-medium transition-all ${
              forceValueDesc ? 'opacity-40 cursor-default' : ''
            } ${
              sortMode === 'locked'
                ? 'bg-emerald-500/10 text-emerald-400 hover:bg-emerald-500/20 ring-1 ring-emerald-500/25'
                : 'bg-amber-500/10 text-amber-400 hover:bg-amber-500/20 ring-1 ring-amber-500/25'
            }`}
          >
            {sortMode === 'locked' ? <ArrowDownAZ className="w-3.5 h-3.5" /> : <ArrowUpAZ className="w-3.5 h-3.5" />}
            <span className="hidden md:inline">{sortMode === 'locked' ? uiText('auto.components.1310') : uiText('auto.components.1311')}</span>
          </button>

          {/* 卡片详情全部展开 / 收起（卡片默认缩小版，只到涨跌色条） */}
          <button
            type="button"
            onClick={toggleAllExpanded}
            aria-label={allExpanded ? uiText('auto.components.2540') : uiText('auto.components.2541')}
            className={`flex items-center gap-1 px-1.5 py-1 rounded-lg text-caption font-medium transition-all ${
              allExpanded
                ? 'bg-primary/15 text-primary hover:bg-primary/25 ring-1 ring-primary/30'
                : 'bg-surface/60 text-muted-text hover:text-foreground border border-border/40'
            }`}
          >
            {allExpanded ? <ChevronsDownUp className="w-3.5 h-3.5" /> : <ChevronsUpDown className="w-3.5 h-3.5" />}
            <span className="hidden md:inline">{allExpanded ? uiText('auto.components.1312') : uiText('auto.components.1313')}</span>
          </button>

          {/* 换手率预警设置 */}
          <div ref={turnoverSettingsRef} className="relative">
            <button
              type="button"
              onClick={openTurnoverSettings}
              className={`flex items-center gap-1 px-1.5 py-1 rounded-lg text-caption font-medium transition-all ${
                turnoverAlertPct != null
                  ? 'bg-amber-500/15 text-amber-400 hover:bg-amber-500/25 ring-1 ring-amber-500/30'
                  : 'bg-surface/60 text-muted-text hover:text-foreground border border-border/40'
              }`}
              aria-label={turnoverAlertPct != null ? `换手率预警 ${turnoverAlertPct}%（点击修改）` : uiText('auto.components.2542')}
            >
              <Settings2 className="w-3.5 h-3.5" />
              <span className="hidden md:inline">{turnoverAlertPct != null ? `换手预警 ${turnoverAlertPct}%` : uiText('auto.components.1314')}</span>
            </button>
            {turnoverSettingsOpen && turnoverAnchor && createPortal(
              <div
                ref={turnoverPopupRef}
                className="fixed z-popover w-56 max-w-[calc(100vw-16px)] rounded-xl border border-border/50 bg-elevated shadow-2xl p-3"
                style={{ top: turnoverAnchor.top, right: turnoverAnchor.right }}
              >
                <div className="text-labelToken font-bold text-foreground mb-2">{uiText('auto.components.1315')}</div>
                <div className="text-caption text-muted-text leading-snug mb-2.5">
                  {uiText('auto.components.1316')}
                </div>
                <div className="flex items-center gap-1.5">
                  <input
                    type="number"
                    min={0}
                    max={100}
                    step={0.5}
                    value={turnoverInput}
                    onChange={(e) => setTurnoverInput(e.target.value)}
                    placeholder={uiText('auto.components.1317')}
                    autoFocus
                    className="w-full rounded-lg border border-border/50 bg-background px-2 py-1.5 text-xs font-mono focus:border-primary/60 focus:outline-none"
                  />
                  <span className="text-caption text-muted-text shrink-0">%</span>
                </div>
                <div className="flex items-center justify-between gap-1.5 mt-2.5">
                  <button
                    type="button"
                    onClick={() => { setTurnoverAlertPct(null); setTurnoverSettingsOpen(false); }}
                    className="px-2 py-1 rounded-md text-caption text-muted-text hover:bg-surface"
                  >
                    {uiText('auto.components.207')}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      const v = parseFloat(turnoverInput);
                      setTurnoverAlertPct(Number.isFinite(v) && v > 0 ? v : null);
                      setTurnoverSettingsOpen(false);
                    }}
                    className="px-3 py-1 rounded-md text-caption font-semibold bg-amber-500/20 text-amber-400 hover:bg-amber-500/30"
                  >
                    {uiText('auto.components.1318')}
                  </button>
                </div>
              </div>,
              document.body,
            )}
          </div>
          {/* 仅卡片提醒开关：开启后不再弹顶部浮层，卡片高亮/音效/日志照旧 */}
          <Tooltip content={uiText('auto.components.2621')}>
            <button
              type="button"
              onClick={() => setCardOnlyAlerts((v) => !v)}
              className={`p-1.5 rounded-lg transition-all duration-300 ${cardOnlyAlerts ? 'text-primary bg-primary/10 hover:bg-primary/20' : 'text-muted-text hover:bg-surface'}`}
              aria-label={uiText('auto.components.2621')}
              aria-pressed={cardOnlyAlerts}
              data-testid="t0-hl-card-only-toggle"
            >
              {cardOnlyAlerts ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
            </button>
          </Tooltip>
          {/* 盯盘日志：预测 H/L 触发记录查询入口 */}
          <Tooltip content={uiText('auto.components.2619')}>
            <button
              type="button"
              onClick={() => setHlLogOpen((v) => !v)}
              className={`flex items-center gap-1 px-1.5 py-1 rounded-lg text-caption font-medium transition-all ${
                hlLogOpen
                  ? 'bg-primary/20 text-primary ring-1 ring-primary/35'
                  : 'bg-surface/60 text-muted-text hover:text-foreground border border-border/40'
              }`}
              aria-label={uiText('auto.components.2613')}
            >
              <History className="w-3.5 h-3.5" />
              <span className="hidden md:inline">
                {uiText('auto.components.2613')}{hlLog.length > 0 ? ` ${hlLog.length}` : ''}
              </span>
            </button>
          </Tooltip>
          <button
            onClick={() => setMuteAlerts(!muteAlerts)}
            className={`p-1.5 rounded-lg transition-all duration-300 ${muteAlerts ? 'text-muted-text hover:bg-surface' : 'text-primary bg-primary/10 hover:bg-primary/20 shadow-[0_0_10px_rgba(168,85,247,0.2)]'}`}
            aria-label={muteAlerts ? uiText('auto.components.2543') : uiText('auto.components.2544')}
          >
            <BellRing className={`w-4 h-4 ${muteAlerts ? 'opacity-50' : ''}`} />
            {muteAlerts && (
              <div className="absolute w-5 h-[1.5px] bg-muted-text rotate-45 -ml-0.5 mt-[-10px]"></div>
            )}
          </button>
          <button
            onClick={() => setT0Collapsed(!collapsed)}
            className="p-1.5 rounded-lg text-primary bg-primary/10 hover:bg-primary/20 transition-all"
            aria-label={collapsed ? uiText('auto.components.2545') : uiText('auto.components.2546')}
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
                  {renderedCodes.map((code) => {
                    const normCode = code.toUpperCase().replace(/^(SH|SZ|HK|BJ)(?=\d)/, '').replace(/\.(SH|SZ|HK|BJ)$/, '');
                    const rules = activeAlertsMap.get(normCode) ?? EMPTY_ALERT_RULES;
                    const predItem = predictionMap.get(normCode);
                    return (
                      <div key={code} className="snap-start shrink-0 w-[85%] min-w-[270px] max-w-[340px] md:w-auto md:min-w-0 md:max-w-none">
                        <T0StockCard
                          code={code}
                          quote={quotesMap.get(code)}
                          prediction={predItem?.prediction ?? null}
                          predictionDate={predItem?.prediction?.targetDate ?? null}
                          engineSignal={engineSignalsMap.get(code)}
                          expanded={expandedCodes.has(code)}
                          onToggleExpand={toggleCardExpanded}
                          viewMode={viewMode}
                          costPrice={costMap.get(normCode) ?? null}
                          tracked={isTracked?.(code)}
                          locked={isLocked(code)}
                          onMarkLocked={handleMarkLocked}
                          turnoverAlertPct={turnoverAlertPct}
                          exitAlertPct={getStockExitAlertPct(code)}
                          hasActiveAlert={rules.length > 0}
                          activeAlertRules={rules}
                          hlAlerts={hlAlertsByCode.get(code)}
                          onAcknowledgeHlAlert={acknowledgeHlAlert}
                          onAlertRuleChanged={mutateAlertRules}
                          onSetExitAlertPct={setStockExitAlertPct}
                          onOpenTurnoverSettings={openTurnoverSettingsAt}
                          onSelect={onSelectStock}
                          onToggle={handleToggleT0}
                          muteAlerts={muteAlerts}
                        />
                      </div>
                    );
                  })}
                </div>
              </motion.div>
            </div>

            {SHOW_T0_RULE_HINT && (
            <div className="flex items-center gap-3 text-xs text-muted-text/90 bg-black/20 dark:bg-black/40 px-3 py-2.5 rounded-lg border border-white/5 dark:border-white/5">
              <span className="flex-shrink-0 text-primary font-medium">{uiText('auto.components.1319')}</span>
              <div className="flex flex-wrap gap-2 items-center">
                <span>{uiText('auto.components.1320')}</span>
                <span className="flex items-center gap-1">{uiText('auto.components.1321')}<span className="text-danger font-mono font-bold">+{T0_GRID_PCT * 5}%</span>) <span className="bg-danger/20 text-danger px-1 rounded-sm">{uiText('auto.components.150')}</span>；</span>
                <span className="flex items-center gap-1">{uiText('auto.components.1322')}<span className="text-success font-mono font-bold">-{T0_GRID_PCT * 5}%</span>) <span className="bg-success/20 text-success px-1 rounded-sm">{uiText('auto.components.148')}</span>；</span>
                <span>{uiText('auto.components.1323')}</span>
                <span>{uiText('auto.components.1324')}</span>
                <span>
                  {viewMode === 'predLC'
                    ? uiText('auto.components.1325')
                    : uiText('auto.components.1326')}
                </span>
                <span className="opacity-60">{uiText('auto.components.1327')}</span>
              </div>
            </div>
            )}

        </div>
      )}

      {collapsed && (
        <div className="relative z-10 flex items-center gap-2 text-xs text-muted-text/80 px-1 pb-0.5">
          <span>{uiText('auto.components.1328')}{t0Watchlist.length} {uiText('auto.components.1329')}</span>
          <span className="opacity-50">{uiText('auto.components.1330')}</span>
        </div>
      )}

      {/* 预测 H/L 触及悬浮提醒：portal 到 body，固定屏幕顶层，不被矩阵容器裁切；开启「仅卡片提醒」时不渲染 */}
      {!cardOnlyAlerts && hlAlerts.length > 0 && createPortal(
        <div
          data-testid="t0-hl-overlay"
          className="pointer-events-none fixed inset-x-0 top-2 z-toast flex flex-col items-center gap-1.5 px-3"
        >
          {hlAlerts.map((alert) => (
            <div
              key={alert.id}
              data-testid="t0-hl-overlay-entry"
              role="alert"
              aria-live="assertive"
              className={`pointer-events-auto flex w-full max-w-[560px] items-center gap-2 rounded-xl border-2 px-3 py-2 text-white shadow-2xl animate-slide-in-up ${
                alert.tone === 'high'
                  ? 'border-red-300 bg-red-600'
                  : 'border-emerald-300 bg-emerald-600'
              }`}
            >
              <BellRing className="h-5 w-5 shrink-0 animate-pulse" />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-smToken font-bold leading-tight">
                  <span className="truncate">{alert.name}</span>
                  <span className="font-mono text-caption font-normal opacity-80">{alert.code}</span>
                  <span className="rounded bg-white/20 px-1.5 py-0.5 text-caption font-black">
                    {uiText('auto.components.2611')}{alert.tone === 'high' ? 'H' : 'L'} {alert.threshold.toFixed(2)}
                  </span>
                </div>
                <div className="mt-0.5 flex flex-wrap gap-x-3 text-labelToken font-mono opacity-95">
                  <span>{uiText('auto.components.2614')} {alert.price.toFixed(2)}</span>
                  <span>
                    {uiText('auto.components.2616')} {new Date(alert.time).toLocaleTimeString('zh-CN', { hour12: false, timeZone: QUOTE_TIME_ZONE })}
                  </span>
                </div>
              </div>
              <button
                type="button"
                onClick={() => acknowledgeHlAlert(alert.code, alert.tone)}
                className="shrink-0 rounded-lg bg-white/20 px-2.5 py-1 text-labelToken font-bold hover:bg-white/30"
              >
                {uiText('auto.components.2612')}
              </button>
            </div>
          ))}
          {hlAlerts.length > 1 && (
            <button
              type="button"
              onClick={acknowledgeAllHlAlerts}
              className="pointer-events-auto rounded-full bg-black/70 px-3 py-1 text-labelToken font-semibold text-white ring-1 ring-white/30 hover:bg-black"
            >
              {uiText('auto.components.2618')}
            </button>
          )}
        </div>,
        document.body,
      )}

      {/* 盯盘日志：所有预测 H/L 触发记录，供后续查询 */}
      {hlLogOpen && createPortal(
        <div
          data-testid="t0-hl-log"
          className="fixed right-3 top-14 z-toast flex max-h-[70dvh] w-[min(380px,calc(100vw-24px))] flex-col overflow-hidden rounded-xl border border-border/50 bg-elevated shadow-2xl"
        >
          <div className="flex items-center justify-between border-b border-border/40 px-3 py-2">
            <span className="flex items-center gap-1 text-xsToken font-bold text-foreground">
              <History className="h-3.5 w-3.5 text-primary" />
              {uiText('auto.components.2619')}
            </span>
            <button
              type="button"
              onClick={() => setHlLogOpen(false)}
              className="rounded px-1.5 py-0.5 text-caption text-muted-text hover:bg-surface hover:text-foreground"
            >
              {uiText('auto.components.2620')}
            </button>
          </div>
          <div className="flex-1 overflow-y-auto p-2">
            {hlLog.length === 0 ? (
              <div className="px-2 py-6 text-center text-labelToken text-muted-text/70">
                {uiText('auto.components.2617')}
              </div>
            ) : (
              <div className="flex flex-col gap-1">
                {hlLog.slice(0, 80).map((entry) => (
                  <div
                    key={`${entry.code}-${entry.tone}-${entry.time}`}
                    data-testid="t0-hl-log-entry"
                    className="flex items-center gap-1.5 rounded-md bg-black/5 px-2 py-1 text-caption dark:bg-white/5"
                  >
                    <span className={`shrink-0 font-bold ${entry.tone === 'high' ? 'text-danger' : 'text-success'}`}>
                      {uiText('auto.components.2611')}{entry.tone === 'high' ? 'H' : 'L'}
                    </span>
                    <span className="min-w-0 truncate font-semibold text-foreground">{entry.name}</span>
                    <span className="shrink-0 font-mono text-muted-text">
                      {uiText('auto.components.2614')} {entry.price.toFixed(2)}
                    </span>
                    <span className="ml-auto shrink-0 font-mono text-microToken text-muted-text/80">
                      {new Date(entry.time).toLocaleTimeString('zh-CN', { hour12: false, timeZone: QUOTE_TIME_ZONE })}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>,
        document.body,
      )}

      {lockTarget && (
        <Suspense fallback={null}>
          <StockLockActionModal
            visible={!!lockTarget}
            stockCode={lockTarget.code}
            stockName={lockTarget.name}
            currentPrice={quotesMap.get(lockTarget.code)?.price ?? null}
            onClose={() => setLockTarget(null)}
            onChanged={() => loadLockedStocks()}
          />
        </Suspense>
      )}
    </div>
  );
};
