import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  CircleAlert,
  Crosshair,
  Database,
  Grid3X3,
  Network,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Waypoints,
  X,
} from 'lucide-react';

import { FactorForceCanvas } from './FactorForceCanvas';
import { klineApi, type RealtimeQuote } from '../../api/kline';
import {
  marketForceMapApi,
  type MarketForceCategory,
  type MarketForceIndustry,
  type MarketForceLayer,
  type MarketForceSnapshot,
  type MarketForceStockMetrics,
} from '../../api/marketForceMap';
import { useRealtimeQuote } from '../../hooks/useRealtimeQuote';
import { parseQuoteTime } from '../../utils/realtime';
import {
  buildFactorModel,
  factorAssociationCoverageLabel,
} from '../../utils/forceFactorModel';
import {
  estimateTextWidth,
  resolveLabelPlacements,
  type LabelRect,
} from '../../utils/svgLabelLayout';
import './industryForceTemplate.css';
import './industryForceTemplateOverrides.css';
import { uiText } from '../../i18n/translate';
import { DataFreshnessBadge, evaluateDataFreshness } from '../common';

const SANS = 'Inter, "PingFang SC", "Microsoft YaHei", "Noto Sans SC", system-ui, sans-serif';

/**
 * 上次成功拿到的势力图快照（模块级，页面会话内有效）。
 * 面板在切 TAB 时会被卸载重挂，而快照接口本身较慢（4MB 量级），
 * 有了这份缓存就能先秒开上次的图，再在后台刷新，避免每次切回来都卡「加载中」。
 */
let lastForceSnapshot: MarketForceSnapshot | null = null;
const MONO = '"SFMono-Regular", "Cascadia Code", "Roboto Mono", Consolas, monospace';
const RISE = 'var(--rise)';
const FALL = 'var(--fall)';
const CYAN = 'var(--cyan)';
const GOLD = 'var(--gold)';
const MUTED = 'var(--muted)';

const LAYER_META: Record<MarketForceLayer | 'all', { label: string; color: string }> = {
  all: { label: '全维', color: CYAN },
  participant: { label: '参与主体', color: CYAN },
  transaction: { label: '交易行为', color: GOLD },
  anomaly: { label: '异动联动', color: RISE },
  fundamental: { label: '基本面', color: FALL },
};

type FlowFilter = 'all' | 'inflow' | 'outflow';
type ViewMode = 'force' | 'factor' | 'heatmap';
type Selection =
  | { kind: 'market'; id: 'market' }
  | { kind: 'category'; id: string }
  | { kind: 'industry'; id: string }
  | { kind: 'stock'; id: string };

interface HoverState {
  kind: Selection['kind'];
  id: string;
  x: number;
  y: number;
}

interface StoryMode {
  label: string;
  headline: string;
  value: string;
  tag: string;
  summary: string;
  tone: 'up' | 'down' | 'hot' | 'neutral';
  extremes: Array<{ label: string; value: string; tone?: 'up' | 'down' }>;
  facts: Array<{ label: string; value: string }>;
}

type DossierTone = 'up' | 'down' | 'neutral';

interface DossierFact {
  label: string;
  value: string;
  tone?: DossierTone;
}

interface DossierSeat {
  title: string;
  meta: string;
  value: string;
  tone?: DossierTone;
}

interface DossierData {
  title: string;
  parent: string;
  ranking: string;
  tags: string[];
  facts: DossierFact[];
  seats: DossierSeat[];
  note: string;
}

interface BoardQuote {
  code?: string;
  name?: string;
  changePct?: number;
}

function toNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function fmtPct(value: unknown): string {
  const number = toNumber(value);
  if (number == null) return '--';
  return `${number > 0 ? '+' : ''}${number.toFixed(2)}%`;
}

function fmtYi(value: unknown): string {
  const number = toNumber(value);
  if (number == null) return '--';
  return `${number > 0 ? '+' : ''}${number.toFixed(2)} 亿`;
}

function fmtAmount(value: unknown): string {
  const number = toNumber(value);
  if (number == null) return '--';
  if (Math.abs(number) >= 10000) return `${(number / 10000).toFixed(2)} 万亿`;
  return `${number.toFixed(number >= 100 ? 0 : 2)} 亿`;
}

function fmtPlain(value: unknown, digits = 2): string {
  const number = toNumber(value);
  return number == null ? '--' : number.toFixed(digits);
}

function shortName(value: string, limit = 7): string {
  return value.length > limit ? `${value.slice(0, limit)}…` : value;
}

function layerColor(layer: string): string {
  return LAYER_META[(layer as MarketForceLayer) || 'all']?.color || CYAN;
}

function toneFor(value: unknown): 'up' | 'down' | 'neutral' {
  const number = toNumber(value);
  if (number == null || number === 0) return 'neutral';
  return number > 0 ? 'up' : 'down';
}

function colorForTone(tone?: 'up' | 'down' | 'neutral'): string {
  if (tone === 'up') return RISE;
  if (tone === 'down') return FALL;
  return 'var(--text-soft)';
}

function heatScore(industry: MarketForceIndustry): number {
  const change = toNumber(industry.metrics?.changePct) || 0;
  const limit = toNumber(industry.metrics?.limitUpCount) || 0;
  const hot = toNumber(industry.metrics?.hotCount) || 0;
  const amount = toNumber(industry.metrics?.amountYi) || 0;
  return change * 3 + limit * 2 + hot * 0.4 + Math.min(18, amount / 320);
}

function extremeIndustry(
  industries: MarketForceIndustry[],
  metric: string,
  direction: 1 | -1,
): MarketForceIndustry | null {
  const rows = industries.filter((item) => toNumber(item.metrics?.[metric]) != null);
  rows.sort(
    (left, right) =>
      direction *
      ((toNumber(right.metrics?.[metric]) || 0) - (toNumber(left.metrics?.[metric]) || 0)),
  );
  return rows[0] || null;
}

function sumMetric(industries: MarketForceIndustry[], metric: string): number | null {
  const values = industries
    .map((item) => toNumber(item.metrics?.[metric]))
    .filter((value): value is number => value != null);
  return values.length ? values.reduce((sum, value) => sum + value, 0) : null;
}

function findIndustry(
  industries: MarketForceIndustry[],
  code: string,
): { level1: MarketForceIndustry; level2?: MarketForceIndustry } | null {
  for (const level1 of industries) {
    if (level1.code === code) return { level1 };
    const level2 = (level1.children || []).find((item) => item.code === code);
    if (level2) return { level1, level2 };
  }
  return null;
}

function scalarMetrics(metrics?: Record<string, unknown>): Array<[string, string]> {
  if (!metrics) return [];
  return Object.entries(metrics)
    .filter(([, value]) => ['number', 'string', 'boolean'].includes(typeof value))
    .slice(0, 10)
    .map(([key, value]) => [key, String(value)]);
}

function stockOrIndustry(
  stockValue: unknown,
  industryValue: unknown,
): { value: number | null; source: 'stock' | 'industry' | 'none' } {
  const stockNumber = toNumber(stockValue);
  if (stockNumber != null) return { value: stockNumber, source: 'stock' };
  const industryNumber = toNumber(industryValue);
  if (industryNumber != null) return { value: industryNumber, source: 'industry' };
  return { value: null, source: 'none' };
}

function linkageSourceLabel(source: 'stock' | 'industry' | 'none'): string {
  if (source === 'stock') return '个股';
  if (source === 'industry') return '行业代理';
  return '未覆盖';
}

export interface MarketForceMapPanelProps {
  selectedStockCode?: string;
  selectedStockName?: string;
  onSelectStock?: (code: string, name?: string) => void;
  className?: string;
}

export const MarketForceMapPanel: React.FC<MarketForceMapPanelProps> = ({
  selectedStockCode,
  selectedStockName,
  onSelectStock,
  className = '',
}) => {
  const [snapshot, setSnapshot] = useState<MarketForceSnapshot | null>(() => lastForceSnapshot);
  const [loading, setLoading] = useState(() => !lastForceSnapshot);
  const [message, setMessage] = useState<string | null>(null);
  const [view, setView] = useState<ViewMode>('force');
  /** 按需拉取的个股明细：首屏快照只下行业层（stocks 占整包 ~89%） */
  const [stockDetails, setStockDetails] = useState<Record<string, MarketForceStockMetrics>>({});
  const [factorStocksLoaded, setFactorStocksLoaded] = useState(false);
  const [activeLayer, setActiveLayer] = useState<MarketForceLayer | 'all'>('all');
  const [flowFilter, setFlowFilter] = useState<FlowFilter>('all');
  const [minMembers, setMinMembers] = useState(3);
  const [selection, setSelection] = useState<Selection>({ kind: 'market', id: 'market' });
  const [hover, setHover] = useState<HoverState | null>(null);
  const [storyMode, setStoryMode] = useState(0);
  const [paused, setPaused] = useState(false);
  const [focusIndustry, setFocusIndustry] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [fastQuote, setFastQuote] = useState<RealtimeQuote | null>(null);
  const [stageSize, setStageSize] = useState({ width: 1000, height: 620 });

  const stageRef = useRef<HTMLDivElement | null>(null);
  const lastQuoteAtRef = useRef(0);
  const fastInFlightRef = useRef(false);

  // ── 视图缩放 / 平移 / 单节点拖拽 ─────────────────────────────────────
  // 全部通过直接写 transform 属性实现：不走 React state，避免每帧重渲染整棵 SVG，
  // 同时保证 React 的常规重渲染不会把用户的手势结果冲掉（这些属性不由 JSX 声明）。
  const svgRef = useRef<SVGSVGElement | null>(null);
  const graphGroupRef = useRef<SVGGElement | null>(null);
  const nodeLayerRef = useRef(new Map<string, SVGGElement>());
  const viewRef = useRef({ scale: 1, x: 0, y: 0 });
  const panStateRef = useRef<{ pointerId: number; startX: number; startY: number; originX: number; originY: number } | null>(null);
  const nodeDragStateRef = useRef<{ code: string; pointerId: number; startX: number; startY: number; moved: number } | null>(null);
  const suppressNodeClickRef = useRef(false);

  const applyGraphTransform = useCallback(() => {
    const element = graphGroupRef.current;
    if (!element) return;
    const { scale, x, y } = viewRef.current;
    element.setAttribute('transform', `translate(${x} ${y}) scale(${scale})`);
  }, []);

  const resetGraphView = useCallback(() => {
    viewRef.current = { scale: 1, x: 0, y: 0 };
    applyGraphTransform();
  }, [applyGraphTransform]);

  // 势力图按产品要求**禁用鼠标滚轮缩放**：滚轮交还给页面正常滚动。
  // 平移（拖空白）、节点拖拽回弹、双击复位保持不变。

  const handleStagePointerDown = useCallback((event: React.PointerEvent<SVGSVGElement>) => {
    panStateRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      originX: viewRef.current.x,
      originY: viewRef.current.y,
    };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  }, []);

  const handleStagePointerMove = useCallback(
    (event: React.PointerEvent<SVGSVGElement>) => {
      const nodeDrag = nodeDragStateRef.current;
      if (nodeDrag) {
        const dxScreen = event.clientX - nodeDrag.startX;
        const dyScreen = event.clientY - nodeDrag.startY;
        nodeDrag.moved += Math.abs(dxScreen) + Math.abs(dyScreen);
        const layer = nodeLayerRef.current.get(nodeDrag.code);
        if (layer) {
          const ratio = (() => {
            const svg = svgRef.current;
            if (!svg) return 1;
            const rect = svg.getBoundingClientRect();
            const vb = svg.viewBox.baseVal;
            if (!rect.width || !vb?.width) return 1;
            return Math.min(rect.width / vb.width, rect.height / vb.height) * viewRef.current.scale;
          })();
          const dx = dxScreen / ratio;
          const dy = dyScreen / ratio;
          layer.setAttribute('transform', `translate(${dx} ${dy})`);
        }
        return;
      }

      const pan = panStateRef.current;
      if (!pan) return;
      const dxScreen = event.clientX - pan.startX;
      const dyScreen = event.clientY - pan.startY;
      const ratio = (() => {
        const svg = svgRef.current;
        if (!svg) return 1;
        const rect = svg.getBoundingClientRect();
        const vb = svg.viewBox.baseVal;
        if (!rect.width || !vb?.width) return 1;
        return Math.min(rect.width / vb.width, rect.height / vb.height) * viewRef.current.scale;
      })();
      viewRef.current = {
        ...viewRef.current,
        x: pan.originX + dxScreen / ratio,
        y: pan.originY + dyScreen / ratio,
      };
      applyGraphTransform();
    },
    [applyGraphTransform],
  );

  const handleStagePointerUp = useCallback(
    (event: React.PointerEvent<SVGSVGElement>) => {
      if (event.currentTarget.hasPointerCapture?.(event.pointerId)) {
        event.currentTarget.releasePointerCapture(event.pointerId);
      }
      panStateRef.current = null;
      const nodeDrag = nodeDragStateRef.current;
      if (nodeDrag) {
        nodeDragStateRef.current = null;
        suppressNodeClickRef.current = nodeDrag.moved > 6;
        // 松手回弹：先开过渡，再把位移归零，节点滑回原本的簇位置
        const layer = nodeLayerRef.current.get(nodeDrag.code);
        if (layer) {
          layer.style.transition = 'transform 380ms cubic-bezier(0.2, 0.8, 0.2, 1)';
          layer.setAttribute('transform', 'translate(0 0)');
          window.setTimeout(() => {
            layer.style.transition = '';
          }, 420);
        }
      }
    },
    [],
  );

  const handleNodePointerDown = useCallback((event: React.PointerEvent<SVGGElement>, code: string) => {
    event.stopPropagation();
    // 每次按下都重置「拖拽吞掉点击」标记，避免上次拖拽结束时没触发 click 导致标记残留
    suppressNodeClickRef.current = false;
    nodeDragStateRef.current = {
      code,
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      moved: 0,
    };
    svgRef.current?.setPointerCapture?.(event.pointerId);
  }, []);

  // 面板只在「行业势力图」tab 激活后挂载，此时用户必然要看到它：不再用
  // inViewport 做二次门槛，否则面板滚出视口 240px 时会一直停在加载态。
  const panelRef = useRef<HTMLDivElement | null>(null);

  const load = useCallback(async () => {
    try {
      // 首屏只要行业层：stocks 占整包 ~89%（5800 只），个股明细在选中/切到因子视图时按需拉。
      // 后端快照是全市场共享的、不随所选个股变化：这里不传 stock_code，避免每换一只票
      // 就把同一份快照重拉一遍（线上实测一次 5-8s）。
      const response = await marketForceMapApi.get(undefined, { slimStocks: true });
      if (!response.success || !response.data) {
        setMessage(response.message || '市场势力图快照尚未生成');
        return;
      }
      setSnapshot(response.data);
      lastForceSnapshot = response.data;
      setMessage(null);
    } catch {
      setMessage('市场势力图加载失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => {
      // 标签页在后台时不轮询（快照 30 分钟才重建一次，后台刷新没有意义）
      if (document.hidden) return;
      void load();
    }, 5 * 60_000);
    return () => window.clearInterval(timer);
  }, [load]);

  // 选中个股的明细：首屏快照不再带 stocks，这里按代码单独补齐（走 api 层会话缓存）
  useEffect(() => {
    if (!selectedStockCode) return undefined;
    if (stockDetails[selectedStockCode]) return undefined;
    let cancelled = false;
    void marketForceMapApi
      .getStocks([selectedStockCode])
      .then((fetched) => {
        if (!cancelled && Object.keys(fetched).length) {
          setStockDetails((previous) => ({ ...previous, ...fetched }));
        }
      })
      .catch(() => {
        // 明细拉取失败时退回行业口径展示，不阻塞面板
      });
    return () => {
      cancelled = true;
    };
  }, [selectedStockCode, stockDetails]);

  // 因子图谱需要全市场节点：切到该视图时才拉前 1000 只（按成交额）
  useEffect(() => {
    if (view !== 'factor' || factorStocksLoaded) return undefined;
    let cancelled = false;
    void marketForceMapApi
      .getTopStocks(1000)
      .then((fetched) => {
        if (cancelled) return;
        setFactorStocksLoaded(true);
        if (Object.keys(fetched).length) {
          setStockDetails((previous) => ({ ...previous, ...fetched }));
        }
      })
      .catch(() => {
        if (!cancelled) setFactorStocksLoaded(false);
      });
    return () => {
      cancelled = true;
    };
  }, [view, factorStocksLoaded]);

  useEffect(() => {
    const element = stageRef.current;
    if (!element || view !== 'force') return undefined;
    const update = () => {
      const rect = element.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        setStageSize({ width: Math.round(rect.width), height: Math.round(rect.height) });
      }
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(element);
    window.addEventListener('resize', update);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', update);
    };
  }, [view, snapshot]);

  const { quote } = useRealtimeQuote(selectedStockCode || null, {
    enabled: Boolean(selectedStockCode),
  });
  // 最新行情镜像：供定时器闭包读取。若把 updatedAt 直接放进 effect 依赖，
  // WS 每 0.5s 推一次就会不停重建定时器。
  const quoteRef = useRef(quote);
  useEffect(() => {
    quoteRef.current = quote;
  }, [quote]);

  useEffect(() => {
    if (!selectedStockCode || !quote?.isTrading) {
      setFastQuote(null);
      return undefined;
    }
    let cancelled = false;
    const poll = async () => {
      if (fastInFlightRef.current || document.hidden) return;
      // WS 每 0.5s 已在推同一只票，这里只在推送明显断档时才补一次（原来固定 500ms 强刷上游，
      // 交易时段等于 2 req/s 的额外负载，与 WS 完全重复）。
      const pushedAt = parseQuoteTime(quoteRef.current?.updatedAt);
      if (Number.isFinite(pushedAt) && Date.now() - pushedAt < 4_000) return;
      fastInFlightRef.current = true;
      try {
        const next = await klineApi.getRealtimeQuote(selectedStockCode, true);
        if (!cancelled) setFastQuote(next);
      } catch {
        // Keep the WebSocket quote when the fast snapshot is unavailable.
      } finally {
        fastInFlightRef.current = false;
      }
    };
    void poll();
    const timer = window.setInterval(poll, 3_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [selectedStockCode, quote?.isTrading]);

  const liveQuote = fastQuote ?? quote;

  useEffect(() => {
    if (liveQuote) lastQuoteAtRef.current = Date.now();
  }, [liveQuote]);

  const categories = snapshot?.categories || [];
  const industries = snapshot?.industries || [];
  const stocks = useMemo(
    () => ({ ...(snapshot?.stocks || {}), ...stockDetails }),
    [snapshot?.stocks, stockDetails],
  );
  const universe = toNumber(snapshot?.center?.metrics?.universe) || Object.keys(stocks).length;
  const subIndustryCount = industries.reduce(
    (sum, industry) => sum + (industry.children?.length || 0),
    0,
  );
  const factorModel = useMemo(
    () => buildFactorModel(industries),
    [industries],
  );

  const marketStats = useMemo(() => {
    if (snapshot?.marketStats) {
      return {
        up: snapshot.marketStats.up,
        down: snapshot.marketStats.down,
        flat: snapshot.marketStats.flat,
        totalAmount: toNumber(snapshot.marketStats.totalAmountYi) || 0,
        avgChange: toNumber(snapshot.marketStats.avgChangePct) || 0,
      };
    }
    let up = 0;
    let down = 0;
    let flat = 0;
    let totalAmount = 0;
    let changeSum = 0;
    let changeCount = 0;
    for (const stock of Object.values(stocks)) {
      const change = toNumber(stock.changePct);
      if (change != null) {
        if (change > 0) up += 1;
        else if (change < 0) down += 1;
        else flat += 1;
        changeSum += change;
        changeCount += 1;
      }
      const amount = toNumber(stock.amountYi);
      if (amount != null) totalAmount += amount;
    }
    return {
      up,
      down,
      flat,
      totalAmount,
      avgChange: changeCount ? changeSum / changeCount : 0,
    };
  }, [snapshot?.marketStats, stocks]);
  const breadthRatio = marketStats.down
    ? marketStats.up / marketStats.down
    : marketStats.up > 0
      ? Infinity
      : 1;

  const matchedCount = industries.reduce(
    (sum, industry) => sum + (toNumber(industry.metrics?.memberCount) || 0),
    0,
  );
  const coveragePct = universe ? Math.min(100, (matchedCount / universe) * 100) : 0;
  const upIndustries = industries.filter(
    (industry) => (toNumber(industry.metrics?.changePct) || 0) > 0,
  ).length;
  const downIndustries = industries.filter(
    (industry) => (toNumber(industry.metrics?.changePct) || 0) < 0,
  ).length;
  const mainInflow = sumMetric(industries, 'mainNetInflowYi');
  const hotMoneyNet = sumMetric(industries, 'hotMoneyNetBuyYi');
  const blockTradeAmount = sumMetric(industries, 'blockTradeAmountYi');
  const marginBalance = sumMetric(industries, 'marginBalanceYi');

  const stockMetrics: MarketForceStockMetrics | undefined = selectedStockCode
    ? stocks[selectedStockCode]
    : undefined;
  const stockIndustryRef = useMemo(() => {
    if (!selectedStockCode) return null;
    if (stockMetrics?.industryCode) {
      const matched = findIndustry(industries, String(stockMetrics.industryCode));
      if (matched) return matched;
    }
    for (const level1 of industries) {
      for (const level2 of level1.children || []) {
        if ((level2.members || []).includes(selectedStockCode)) {
          return { level1, level2 };
        }
      }
    }
    return null;
  }, [industries, selectedStockCode, stockMetrics?.industryCode]);

  const changePct =
    toNumber(liveQuote?.changePct) ?? toNumber(stockMetrics?.changePct) ?? 0;
  const price = toNumber(liveQuote?.price);
  const directionLabel = changePct > 0 ? '上涨' : changePct < 0 ? '下跌' : '平盘';
  const directionColor = changePct > 0 ? RISE : changePct < 0 ? FALL : MUTED;
  const isTrading = Boolean(liveQuote?.isTrading);
  const latencyMs = lastQuoteAtRef.current ? Date.now() - lastQuoteAtRef.current : null;

  const flow = useMemo(() => {
    const candidates: Array<[string, unknown]> = [
      ['个股主力净流入', stockMetrics?.mainNetInflowYi],
      ['游资净买', stockMetrics?.hotMoneyNetBuyYi],
      ['机构净买', stockMetrics?.institutionNetBuyYi],
      ['融资净买入', stockMetrics?.marginNetBuyYi],
      ['行业主力净流入', stockIndustryRef?.level1.metrics?.mainNetInflowYi],
      ['行业融资余额变化', stockIndustryRef?.level1.metrics?.marginNetBuyYi],
    ];
    for (const [label, value] of candidates) {
      const number = toNumber(value);
      if (number != null && Math.abs(number) > 0.0001) {
        return { label, value: number, positive: number > 0 };
      }
    }
    return { label: '资金流向待接入', value: null, positive: true };
  }, [stockMetrics, stockIndustryRef]);
  const flowStateLabel = flow.value == null ? '待接入' : flow.positive ? '流入' : '流出';
  const industryChange = toNumber(stockIndustryRef?.level1.metrics?.changePct) ?? 0;
  const relativeStrength = changePct - industryChange;
  const linkage = {
    main: stockOrIndustry(
      stockMetrics?.mainNetInflowYi,
      stockIndustryRef?.level1.metrics?.mainNetInflowYi,
    ),
    hot: stockOrIndustry(
      stockMetrics?.hotMoneyNetBuyYi,
      stockIndustryRef?.level1.metrics?.hotMoneyNetBuyYi,
    ),
    margin: stockOrIndustry(
      stockMetrics?.marginBalanceYi,
      stockIndustryRef?.level1.metrics?.marginBalanceYi,
    ),
    block: stockOrIndustry(
      stockMetrics?.blockTradeAmountYi,
      stockIndustryRef?.level1.metrics?.blockTradeAmountYi,
    ),
    fundamental: stockOrIndustry(
      stockMetrics?.fundamentalScore,
      stockIndustryRef?.level1.metrics?.fundamentalScore,
    ),
    probability: stockOrIndustry(
      stockMetrics?.nextDayProbabilityPct,
      stockIndustryRef?.level1.metrics?.nextDayProbabilityPct,
    ),
  };
  const institutionStock = toNumber(stockMetrics?.institutionNetBuyYi);
  const institutionIndustry = toNumber(stockIndustryRef?.level1.metrics?.institutionNetBuyYi);
  const institutionValue = institutionStock ?? institutionIndustry;
  const holdingStock = toNumber(stockMetrics?.institutionHoldingRatioPct);
  const holdingIndustry = toNumber(stockIndustryRef?.level1.metrics?.institutionHoldingRatioPct);
  const holdingValue = holdingStock ?? holdingIndustry;
  const holdingCoverage =
    stockMetrics?.institutionCoverage ??
    toNumber(stockIndustryRef?.level1.metrics?.institutionCoverage);
  const executiveValue = stockOrIndustry(
    stockMetrics?.executiveNetAmountYi,
    stockIndustryRef?.level1.metrics?.executiveNetAmountYi,
  );
  const capitalLordRows = [
    {
      key: 'main',
      label: '主力资金',
      value: fmtYi(linkage.main.value),
      detail: linkageSourceLabel(linkage.main.source),
      tone: toneFor(linkage.main.value),
    },
    {
      key: 'hot',
      label: '游资热钱',
      value: fmtYi(linkage.hot.value),
      detail: `${linkageSourceLabel(linkage.hot.source)} · ${stockMetrics?.hotMoneyOnList ? '龙虎上榜' : '未上榜'}`,
      tone: toneFor(linkage.hot.value),
    },
    {
      key: 'institution',
      label: '机构席位',
      value: fmtYi(institutionValue),
      detail:
        institutionStock != null
          ? `个股 · 买${stockMetrics?.institutionBuyCount || 0} 卖${stockMetrics?.institutionSellCount || 0}`
          : '行业代理 · 席位合计',
      tone: toneFor(institutionValue),
    },
    {
      key: 'fund',
      label: '公募/私募',
      value: holdingValue != null ? `${holdingValue.toFixed(2)}%` : '--',
      detail:
        holdingValue != null
          ? `${holdingStock != null ? '个股披露' : '行业代理'} · 覆盖 ${holdingCoverage ?? '--'}`
          : '机构持仓口径待接入',
      tone: 'neutral' as const,
    },
    {
      key: 'foreign',
      label: '外资/北向',
      value: '--',
      detail: '个股北向明细待接入',
      tone: 'neutral' as const,
    },
    {
      key: 'executive',
      label: '高管/股东',
      value: fmtYi(executiveValue.value),
      detail: `${linkageSourceLabel(executiveValue.source)} · ${stockMetrics?.executiveEventCount || 0} 条变动`,
      tone: toneFor(executiveValue.value),
    },
    {
      key: 'margin',
      label: '融资盘',
      value: fmtAmount(linkage.margin.value),
      detail: `净买 ${fmtYi(stockMetrics?.marginNetBuyYi)} · ${linkageSourceLabel(linkage.margin.source)}`,
      tone: toneFor(stockMetrics?.marginNetBuyYi),
    },
    {
      key: 'block',
      label: '大宗交易',
      value: fmtYi(linkage.block.value),
      detail: `${linkageSourceLabel(linkage.block.source)} · ${
        stockMetrics?.blockTradePremiumPct != null
          ? `折溢 ${fmtPct(stockMetrics.blockTradePremiumPct)}`
          : '无折溢率'
      }`,
      tone: toneFor(linkage.block.value),
    },
  ];
  const categoryAlignmentById = useMemo(() => {
    const industryMetrics = stockIndustryRef?.level1.metrics || {};
    const make = (
      stockValue: unknown,
      industryValue: unknown,
      formatter: (value: number) => string,
    ) => {
      const stockNumber = toNumber(stockValue);
      const number = stockNumber ?? toNumber(industryValue);
      return {
        valueLabel: number == null ? '--' : formatter(number),
        sourceLabel: stockNumber != null ? '个股' : number != null ? '行业代理' : '未接入',
        direct: stockNumber != null,
        tone: toneFor(number),
      };
    };
    const result = new Map<string, ReturnType<typeof make>>();
    result.set(
      'public_fund',
      make(
        stockMetrics?.institutionHoldingRatioPct,
        industryMetrics.institutionHoldingRatioPct,
        (value) => `${value.toFixed(1)}%`,
      ),
    );
    result.set(
      'private_fund',
      make(
        stockMetrics?.institutionHoldingRatioPct,
        industryMetrics.institutionHoldingRatioPct,
        (value) => `${value.toFixed(1)}%`,
      ),
    );
    result.set(
      'executive',
      make(
        stockMetrics?.executiveNetAmountYi,
        industryMetrics.executiveNetAmountYi,
        fmtYi,
      ),
    );
    result.set(
      'foreign',
      make(
        undefined,
        industryMetrics.institutionNetBuyYi,
        fmtYi,
      ),
    );
    result.set(
      'hot_money',
      make(
        stockMetrics?.hotMoneyNetBuyYi,
        industryMetrics.hotMoneyNetBuyYi,
        fmtYi,
      ),
    );
    result.set(
      'block_trade',
      make(
        stockMetrics?.blockTradeAmountYi,
        industryMetrics.blockTradeAmountYi,
        fmtYi,
      ),
    );
    result.set(
      'margin',
      make(
        stockMetrics?.marginBalanceYi,
        industryMetrics.marginBalanceYi,
        fmtAmount,
      ),
    );
    result.set(
      'industry_anomaly',
      make(
        undefined,
        industryMetrics.changePct,
        fmtPct,
      ),
    );
    result.set(
      'external',
      make(
        undefined,
        industryMetrics.changePct,
        (value) => `${value >= 0 ? '+' : ''}${value.toFixed(2)}%`,
      ),
    );
    result.set(
      'fundamentals',
      make(
        stockMetrics?.fundamentalScore,
        industryMetrics.fundamentalScore,
        (value) => value.toFixed(1),
      ),
    );
    return result;
  }, [stockMetrics, stockIndustryRef]);
  const quoteUpdatedAt = liveQuote?.updatedAt ? Date.parse(liveQuote.updatedAt) : NaN;
  const quoteDataAgeMs = Number.isFinite(quoteUpdatedAt)
    ? Math.max(0, Date.now() - quoteUpdatedAt)
    : null;
  const outflowRisks = industries
    .filter((industry) => (toNumber(industry.metrics?.mainNetInflowYi) || 0) < 0)
    .sort(
      (left, right) =>
        (toNumber(left.metrics?.mainNetInflowYi) || 0) -
        (toNumber(right.metrics?.mainNetInflowYi) || 0),
    )
    .slice(0, 3);
  const maxMarketContribution = Math.max(
    1,
    ...factorModel.marketContributions.map((factor) => Math.abs(factor.contribution)),
  );
  const estimatedGraphNodes =
    1 +
    industries.length +
    subIndustryCount +
    Math.min(1000, Math.max(0, universe - 1));

  const isDesktop = stageSize.width >= 720;
  const centerX = stageSize.width / 2;
  const centerY = stageSize.height / 2;
  const industryRadius = Math.max(
    112,
    Math.min(stageSize.width * 0.39, stageSize.height * 0.42),
  );
  const industryPositions = useMemo(
    () =>
      industries.map((_, index) => {
        const angle = -Math.PI / 2 + (Math.PI * 2 * index) / Math.max(industries.length, 1);
        return {
          angle,
          x: centerX + Math.cos(angle) * industryRadius,
          y: centerY + Math.sin(angle) * industryRadius,
        };
      }),
    [industries, centerX, centerY, industryRadius],
  );
  const industryPositionByCode = useMemo(() => {
    const map = new Map<string, { x: number; y: number; angle: number }>();
    industries.forEach((industry, index) => map.set(industry.code, industryPositions[index]));
    return map;
  }, [industries, industryPositions]);
  const categoryPositions = useMemo(() => {
    if (!isDesktop) return [];
    const gap = (stageSize.height - 120) / Math.max(categories.length, 1);
    return categories.map((_, index) => ({ x: 54, y: 54 + gap * index + gap / 2 }));
  }, [categories, isDesktop, stageSize.height]);

  const stockPosition = useMemo(() => {
    if (!stockIndustryRef) return null;
    const parent = industryPositionByCode.get(stockIndustryRef.level1.code);
    if (!parent) return null;
    return {
      angle: parent.angle,
      x: parent.x + Math.cos(parent.angle) * 48,
      y: parent.y + Math.sin(parent.angle) * 48,
    };
  }, [stockIndustryRef, industryPositionByCode]);
  const stockCardWidth = Math.min(230, Math.max(160, stageSize.width - 16));
  const stockCardX = stockPosition
    ? (() => {
        const preferred =
          Math.cos(stockPosition.angle) >= 0
            ? stockPosition.x - stockCardWidth - 16
            : stockPosition.x + 16;
        const maxX = Math.max(8, stageSize.width - stockCardWidth - 8);
        const minX = isDesktop ? 246 : 8;
        return Math.min(maxX, Math.max(minX, preferred));
      })()
    : 0;
  const stockCardY = stockPosition
    ? Math.max(8, Math.min(stageSize.height - 92, stockPosition.y - 34))
    : 0;

  /**
   * 行业标签避让：原实现固定按半径外推，31 个行业里相邻两个只差约 11°，
   * 9 个标签很容易压在一起，视觉上就是「文字重影」。这里在保持「沿半径朝外」
   * 规则不变的前提下，为每个标签找最近的不冲突落点，实在放不下才不画。
   */
  const industryLabelPlacements = useMemo(() => {
    const obstacles: LabelRect[] = [];
    // 中心文字块
    obstacles.push({
      left: centerX - 52,
      top: centerY - 14,
      right: centerX + 52,
      bottom: centerY + 24,
    });
    // 四个分类卡片（桌面端才有）
    if (isDesktop) {
      categories.forEach((_, index) => {
        const position = categoryPositions[index];
        if (!position) return;
        obstacles.push({
          left: position.x + 22,
          top: position.y - 18,
          right: position.x + 180,
          bottom: position.y + 18,
        });
      });
    }
    // 选中的个股卡片
    if (stockPosition) {
      obstacles.push({
        left: stockCardX,
        top: stockCardY,
        right: stockCardX + stockCardWidth,
        bottom: stockCardY + 86,
      });
    }
    // 所有行业节点本身：标签不能压在别的节点上
    industries.forEach((industry, index) => {
      const position = industryPositions[index];
      const amount = toNumber(industry.metrics?.amountYi) || 0;
      const radius = 7 + Math.min(9, amount / 420);
      obstacles.push({
        left: position.x - radius - 1,
        top: position.y - radius - 1,
        right: position.x + radius + 1,
        bottom: position.y + radius + 1,
      });
    });

    const candidates = industries
      .map((industry, index) => {
        const position = industryPositions[index];
        // 选中的是二级行业时，同样给它的一级行业标签留出位置（与原有高亮口径一致）。
        // 这里不能用 selectedIndustryRef：它在本组件的更后面才声明，提前引用会触发 TDZ。
        const selectedIndustryCode = selection.kind === 'industry' ? selection.id : null;
        const selectedLevel1Code = (() => {
          if (!selectedIndustryCode) return null;
          if (industries.some((item) => item.code === selectedIndustryCode)) return selectedIndustryCode;
          const parent = industries.find((item) =>
            (item.children ?? []).some((child) => child.code === selectedIndustryCode),
          );
          return parent?.code ?? null;
        })();
        const selected =
          selection.kind === 'industry' &&
          (selection.id === industry.code || selectedLevel1Code === industry.code);
        const showLabel = index < (isDesktop ? 9 : 5) || selected;
        if (!showLabel) return null;
        const change = toNumber(industry.metrics?.changePct) || 0;
        const amount = toNumber(industry.metrics?.amountYi) || 0;
        const radius = 7 + Math.min(9, amount / 420);
        const width =
          estimateTextWidth(shortName(industry.name), 12) + 6 + estimateTextWidth(fmtPct(change), 10);
        return {
          id: industry.code,
          x: position.x + Math.cos(position.angle) * (radius + 6),
          y: position.y + Math.sin(position.angle) * (radius + 6) + 3,
          anchor: Math.cos(position.angle) >= 0 ? ('start' as const) : ('end' as const),
          width,
          // 实测 12px 中文字在 SVG 里的文字盒高度约 16px
          height: 16,
          angle: position.angle,
          radius,
          selected,
        };
      })
      .filter((item): item is NonNullable<typeof item> => Boolean(item))
      // 选中的优先占位，其余保持环上原有顺序
      .sort((a, b) => Number(b.selected) - Number(a.selected));

    return resolveLabelPlacements(candidates, obstacles, {
      width: stageSize.width,
      height: stageSize.height,
    });
  }, [
    industries,
    industryPositions,
    centerX,
    centerY,
    isDesktop,
    categories,
    categoryPositions,
    stockPosition,
    stockCardX,
    stockCardY,
    stockCardWidth,
    stageSize.width,
    stageSize.height,
    selection,
  ]);

  const visibleEdges = useMemo(() => {
    const edges = snapshot?.edges || [];
    return edges.filter((edge) => {
      if (activeLayer !== 'all' && edge.type !== activeLayer) return false;
      const value = toNumber(edge.value) || 0;
      if (flowFilter === 'inflow' && value <= 0) return false;
      if (flowFilter === 'outflow' && value >= 0) return false;
      return true;
    });
  }, [snapshot?.edges, activeLayer, flowFilter]);
  const maxEdgeValue = useMemo(
    () => Math.max(1, ...visibleEdges.map((edge) => Math.abs(toNumber(edge.value) || 0))),
    [visibleEdges],
  );
  const industryFlows = useMemo(() => {
    const rows = industries.map((industry) => {
      const main = toNumber(industry.metrics?.mainNetInflowYi);
      const hot = toNumber(industry.metrics?.hotMoneyNetBuyYi);
      const change = toNumber(industry.metrics?.changePct) || 0;
      const amount = toNumber(industry.metrics?.amountYi) || 0;
      return {
        code: industry.code,
        name: industry.name,
        value: main ?? hot ?? (change * amount) / 100,
      };
    });
    const sinks = rows
      .filter((row) => row.value > 0)
      .sort((left, right) => right.value - left.value)
      .slice(0, 6);
    const sources = rows
      .filter((row) => row.value < 0)
      .sort((left, right) => left.value - right.value)
      .slice(0, 6);
    const totalIn = sinks.reduce((sum, row) => sum + row.value, 0);
    if (!sinks.length || !sources.length || totalIn <= 0) return [];
    const flows: Array<{ source: string; target: string; value: number }> = [];
    for (const source of sources) {
      for (const sink of sinks) {
        const value = Math.abs(source.value) * (sink.value / totalIn);
        if (value > 0) flows.push({ source: source.code, target: sink.code, value });
      }
    }
    return flows.sort((left, right) => right.value - left.value).slice(0, 12);
  }, [industries]);
  const maxIndustryFlow = useMemo(
    () => Math.max(1, ...industryFlows.map((flow) => flow.value)),
    [industryFlows],
  );

  const topInflow =
    extremeIndustry(industries, 'mainNetInflowYi', 1) ||
    extremeIndustry(industries, 'hotMoneyNetBuyYi', 1);
  const topOutflow =
    extremeIndustry(industries, 'mainNetInflowYi', -1) ||
    extremeIndustry(industries, 'marginNetBuyYi', -1);
  const hottest = [...industries].sort((left, right) => heatScore(right) - heatScore(left))[0];
  const maxIndustryHeat = Math.max(1, ...industries.map(heatScore));
  const bestIndustry = extremeIndustry(industries, 'changePct', 1);
  const worstIndustry = extremeIndustry(industries, 'changePct', -1);

  const storyModes: StoryMode[] = useMemo(
    () => [
      {
        label: '市场方向',
        headline: '全市场核心',
        value: fmtPct(marketStats.avgChange),
        tag: marketStats.up >= marketStats.down ? '偏强' : '偏弱',
        tone: marketStats.avgChange >= 0 ? 'up' : 'down',
        summary: `上涨 ${marketStats.up} 只 / 下跌 ${marketStats.down} 只，行业层面 ${upIndustries} 涨 ${downIndustries} 跌。`,
        extremes: [
          { label: '最强行业', value: bestIndustry ? `${bestIndustry.name} ${fmtPct(bestIndustry.metrics?.changePct)}` : '--', tone: 'up' },
          { label: '最弱行业', value: worstIndustry ? `${worstIndustry.name} ${fmtPct(worstIndustry.metrics?.changePct)}` : '--', tone: 'down' },
        ],
        facts: [
          { label: '总成交', value: fmtAmount(marketStats.totalAmount) },
          { label: '申万覆盖', value: `${Math.round(coveragePct)}%` },
          { label: '一级行业', value: String(industries.length) },
          { label: '二级行业', value: String(subIndustryCount) },
        ],
      },
      {
        label: '资金流入主线',
        headline: topInflow?.name || '暂无主线',
        value: fmtYi(topInflow?.metrics?.mainNetInflowYi ?? topInflow?.metrics?.hotMoneyNetBuyYi),
        tag: '主力净流入',
        tone: 'up',
        summary: topInflow
          ? `${topInflow.name}主力资金相对领先，龙虎榜净买 ${fmtYi(topInflow.metrics?.hotMoneyNetBuyYi)}。`
          : '当前快照没有可用的主力净流入数据。',
        extremes: [
          { label: '主力覆盖', value: `${topInflow?.metrics?.mainCapitalCoverage || 0} 只`, tone: 'up' },
          { label: '涨停家数', value: String(topInflow?.metrics?.limitUpCount || 0), tone: 'up' },
        ],
        facts: [
          { label: '全市场主力', value: fmtYi(mainInflow) },
          { label: '龙虎净买', value: fmtYi(hotMoneyNet) },
          { label: '大宗成交', value: fmtYi(blockTradeAmount) },
          { label: '两融余额', value: fmtAmount(marginBalance) },
        ],
      },
      {
        label: '资金流出风险',
        headline: topOutflow?.name || '暂无风险',
        value: fmtYi(topOutflow?.metrics?.mainNetInflowYi ?? topOutflow?.metrics?.marginNetBuyYi),
        tag: '净流出',
        tone: 'down',
        summary: topOutflow
          ? `${topOutflow.name}处于资金流出侧，融资净买入 ${fmtYi(topOutflow.metrics?.marginNetBuyYi)}。`
          : '当前快照没有可用的流出数据。',
        extremes: [
          { label: '两融覆盖', value: `${topOutflow?.metrics?.marginCoverage || 0} 只`, tone: 'down' },
          { label: '弱势家数', value: String(topOutflow?.metrics?.coldCount || 0), tone: 'down' },
        ],
        facts: [
          { label: '全市场主力', value: fmtYi(mainInflow) },
          { label: '融资净买', value: fmtYi(sumMetric(industries, 'marginNetBuyYi')) },
          { label: '大宗成交', value: fmtYi(blockTradeAmount) },
          { label: '下跌行业', value: String(downIndustries) },
        ],
      },
      {
        label: '高热度板块',
        headline: hottest?.name || '暂无热度',
        value: hottest ? `热度 ${heatScore(hottest).toFixed(1)}` : '--',
        tag: '量价 + 涨停',
        tone: 'hot',
        summary: hottest
          ? `${hottest.name}成交 ${fmtAmount(hottest.metrics?.amountYi)}，涨停 ${hottest.metrics?.limitUpCount || 0} 家，龙虎净买 ${fmtYi(hottest.metrics?.hotMoneyNetBuyYi)}。`
          : '当前快照没有可用的热度数据。',
        extremes: [
          { label: '涨停结构', value: `${hottest?.metrics?.limitUpCount || 0} 家`, tone: 'up' },
          { label: '热度家数', value: String(hottest?.metrics?.hotCount || 0), tone: 'up' },
        ],
        facts: [
          { label: '全市场成交', value: fmtAmount(marketStats.totalAmount) },
          { label: '上涨行业', value: String(upIndustries) },
          { label: '下跌行业', value: String(downIndustries) },
          { label: '覆盖标的', value: String(universe) },
        ],
      },
    ],
    [
      marketStats,
      upIndustries,
      downIndustries,
      bestIndustry,
      worstIndustry,
      topInflow,
      topOutflow,
      hottest,
      industries,
      subIndustryCount,
      coveragePct,
      mainInflow,
      hotMoneyNet,
      blockTradeAmount,
      marginBalance,
      universe,
    ],
  );
  const story = (storyModes[storyMode] || storyModes[0]) as StoryMode;

  useEffect(() => {
    if (paused || selection.kind !== 'market') return undefined;
    const timer = window.setInterval(
      () => setStoryMode((current) => (current + 1) % storyModes.length),
      5200,
    );
    return () => window.clearInterval(timer);
  }, [paused, selection.kind, storyModes.length]);

  const selectedIndustryRef =
    selection.kind === 'industry' ? findIndustry(industries, selection.id) : null;
  const selectedCategory: MarketForceCategory | null =
    selection.kind === 'category'
      ? categories.find((category) => category.id === selection.id) || null
      : null;
  const selectedStock = selection.kind === 'stock' ? selection.id : null;

  const dossier: DossierData | null = useMemo(() => {
    if (selection.kind === 'industry' && selectedIndustryRef) {
      const row = selectedIndustryRef.level2 || selectedIndustryRef.level1;
      const metrics = row.metrics || {};
      const leader = (metrics.leader || null) as BoardQuote | null;
      const laggard = (metrics.laggard || null) as BoardQuote | null;
      const parent = selectedIndustryRef.level2 ? selectedIndustryRef.level1.name : '申万一级';
      return {
        title: row.name,
        parent,
        ranking: selectedIndustryRef.level2 ? 'L2' : 'L1',
        tags: [
          `成分 ${metrics.memberCount || 0}`,
          `主力 ${metrics.mainCapitalCoverage || 0}`,
          `两融 ${metrics.marginCoverage || 0}`,
          `机构 ${metrics.institutionCoverage || 0}`,
          `基本面 ${metrics.fundamentalCoverage || 0}`,
        ],
        facts: [
          { label: '涨跌幅', value: fmtPct(metrics.changePct), tone: toneFor(metrics.changePct) },
          { label: '成交额', value: fmtAmount(metrics.amountYi) },
          { label: '主力净流入', value: fmtYi(metrics.mainNetInflowYi), tone: toneFor(metrics.mainNetInflowYi) },
          { label: '融资余额', value: fmtAmount(metrics.marginBalanceYi) },
          { label: '融资净买入', value: fmtYi(metrics.marginNetBuyYi), tone: toneFor(metrics.marginNetBuyYi) },
          { label: '大宗成交', value: fmtYi(metrics.blockTradeAmountYi) },
          { label: '龙虎榜净买', value: fmtYi(metrics.hotMoneyNetBuyYi), tone: toneFor(metrics.hotMoneyNetBuyYi) },
          { label: '机构净买', value: fmtYi(metrics.institutionNetBuyYi), tone: toneFor(metrics.institutionNetBuyYi) },
          { label: '高管净变动', value: fmtYi(metrics.executiveNetAmountYi), tone: toneFor(metrics.executiveNetAmountYi) },
          { label: '基本面评分', value: fmtPlain(metrics.fundamentalScore) },
          { label: '次日概率', value: metrics.nextDayProbabilityPct != null ? `${fmtPlain(metrics.nextDayProbabilityPct)}%` : '--' },
          { label: '涨停家数', value: String(metrics.limitUpCount || 0) },
        ],
        seats: [
          leader ? { title: `领涨 ${leader.name || leader.code}`, meta: '成分股', value: fmtPct(leader.changePct), tone: 'up' as const } : null,
          laggard ? { title: `领跌 ${laggard.name || laggard.code}`, meta: '成分股', value: fmtPct(laggard.changePct), tone: 'down' as const } : null,
          ...(selectedIndustryRef.level1.children || [])
            .filter((child) => child.code !== row.code)
            .sort((left, right) => (toNumber(right.metrics?.amountYi) || 0) - (toNumber(left.metrics?.amountYi) || 0))
            .slice(0, 2)
            .map((child) => ({
              title: child.name,
              meta: `二级 · 成交 ${fmtAmount(child.metrics?.amountYi)}`,
              value: fmtPct(child.metrics?.changePct),
              tone: toneFor(child.metrics?.changePct) === 'down' ? 'down' as const : 'up' as const,
            })),
        ].filter((item) => item !== null) as DossierSeat[],
        note: '主力/两融/机构/基本面覆盖为当前快照覆盖只数；公募与私募当前共用机构持仓代理，未拆分。',
      };
    }
    if (selection.kind === 'category' && selectedCategory) {
      const metrics = selectedCategory.metrics || {};
      return {
        title: selectedCategory.label,
        parent: `${selectedCategory.layer} · ${selectedCategory.status}`,
        ranking: selectedCategory.status === 'ok' ? 'READY' : 'PARTIAL',
        tags: [selectedCategory.layer, selectedCategory.status],
        facts: scalarMetrics(metrics).map(([label, value]) => ({ label, value })),
        seats: Array.isArray(metrics.top_branches)
          ? (metrics.top_branches as Array<Record<string, unknown>>).slice(0, 3).map((branch) => ({
              title: String(branch.name || '营业部'),
              meta: `买入 ${fmtAmount(branch.buy_amount_yi ?? branch.buyAmountYi)}`,
              value: fmtYi(branch.net_buy_yi ?? branch.netBuyYi),
              tone: toneFor(branch.net_buy_yi ?? branch.netBuyYi) === 'down' ? 'down' as const : 'up' as const,
            }))
          : [],
        note: selectedCategory.note || '当前类别按可得数据聚合，未接入部分已在数据源状态中标出。',
      };
    }
    if (selection.kind === 'stock' && selectedStock) {
      const metrics = stocks[selectedStock] || {};
      const industryName = stockIndustryRef?.level2?.name || stockIndustryRef?.level1?.name || '未匹配';
      return {
        title: selectedStockName || liveQuote?.stockName || metrics.name || selectedStock,
        parent: `${selectedStock} · ${industryName}`,
        ranking: directionLabel,
        tags: [directionLabel, `资金${flowStateLabel}`, industryName],
        facts: [
          { label: '最新价', value: price != null ? price.toFixed(2) : '--' },
          { label: '涨跌幅', value: fmtPct(changePct), tone: changePct >= 0 ? 'up' : 'down' },
          { label: '资金属性', value: flowStateLabel, tone: flow.positive ? 'up' : 'down' },
          { label: flow.label, value: flow.value != null ? fmtYi(flow.value) : '--', tone: flow.positive ? 'up' : 'down' },
          { label: '个股主力', value: fmtYi(metrics.mainNetInflowYi) },
          { label: '龙虎净买', value: fmtYi(metrics.hotMoneyNetBuyYi) },
          { label: '融资余额', value: fmtAmount(metrics.marginBalanceYi) },
          { label: '大宗成交', value: fmtYi(metrics.blockTradeAmountYi) },
          { label: '基本面评分', value: fmtPlain(metrics.fundamentalScore) },
          { label: '次日概率', value: metrics.nextDayProbabilityPct != null ? `${fmtPlain(metrics.nextDayProbabilityPct)}%` : '--' },
        ],
        seats: [
          stockIndustryRef?.level1
            ? { title: stockIndustryRef.level1.name, meta: '所属一级行业', value: fmtPct(stockIndustryRef.level1.metrics?.changePct), tone: toneFor(stockIndustryRef.level1.metrics?.changePct) === 'down' ? 'down' as const : 'up' as const }
            : null,
        ].filter((item) => item !== null) as DossierSeat[],
        note: '个股资金优先使用个股主力/游资/机构/融资口径；未覆盖时回退到行业口径，标签已注明来源。',
      };
    }
    return null;
  }, [
    selection,
    selectedIndustryRef,
    selectedCategory,
    selectedStock,
    stocks,
    selectedStockName,
    liveQuote?.stockName,
    stockIndustryRef,
    directionLabel,
    flowStateLabel,
    price,
    changePct,
    flow,
  ]);

  const handleRefresh = useCallback(async () => {
    setRefreshing(true);
    setMessage('正在后台重建全维势力图，通常需要 30-60 秒…');
    try {
      await marketForceMapApi.refresh();
      window.setTimeout(() => void load(), 5000);
      window.setTimeout(() => setRefreshing(false), 7000);
    } catch {
      setMessage('刷新请求失败');
      setRefreshing(false);
    }
  }, [load]);

  const hoverContent = useMemo(() => {
    if (!hover) return null;
    if (hover.kind === 'category') {
      const category = categories.find((item) => item.id === hover.id);
      const alignment = categoryAlignmentById.get(hover.id);
      return category ? (
        <div className="tip-body">
          <div className="tip-head">
            <div>
              <div className="tip-title">{category.label}</div>
              <div className="tip-parent">{category.layer}</div>
            </div>
            <span className="tip-change" style={{ color: layerColor(category.layer) }}>{alignment?.sourceLabel || category.status}</span>
          </div>
          <div className="tip-grid">
            <span>{uiText('auto.components.15')}</span><b>{category.status}</b>
            <span>{uiText('auto.components.194')}</span><b>{String(category.metrics?.coverage ?? category.metrics?.records ?? '--')}</b>
            <span>{uiText('auto.components.875')}</span><b>{alignment ? `${alignment.valueLabel} · ${alignment.sourceLabel}` : '--'}</b>
          </div>
          <div className="tip-foot">{category.note || uiText('auto.components.876')}</div>
        </div>
      ) : null;
    }
    if (hover.kind === 'industry') {
      const industry = industries.find((item) => item.code === hover.id);
      return industry ? (
        <div className="tip-body">
          <div className="tip-head">
            <div>
              <div className="tip-title">{industry.name}</div>
              <div className="tip-parent">{uiText('auto.components.877')} {industry.metrics?.memberCount || 0} {uiText('auto.components.292')}</div>
            </div>
            <div className="tip-change" style={{ color: colorForTone(toneFor(industry.metrics?.changePct)) }}>
              {fmtPct(industry.metrics?.changePct)}
            </div>
          </div>
          <div className="tip-grid">
            <span>{uiText('auto.components.696')}</span><b>{fmtAmount(industry.metrics?.amountYi)}</b>
            <span>{uiText('auto.components.878')}</span><b>{fmtYi(industry.metrics?.mainNetInflowYi)}</b>
            <span>{uiText('auto.components.879')}</span><b>{fmtYi(industry.metrics?.hotMoneyNetBuyYi)}</b>
            <span>{uiText('auto.components.880')}</span><b>{fmtAmount(industry.metrics?.marginBalanceYi)}</b>
            <span>{uiText('auto.components.881')}</span><b>{fmtYi(industry.metrics?.blockTradeAmountYi)}</b>
          </div>
          <div className="tip-foot">{uiText('auto.components.882')}</div>
        </div>
      ) : null;
    }
    if (hover.kind === 'stock' && selectedStockCode) {
      return (
        <div className="tip-body">
          <div className="tip-head">
            <div>
              <div className="tip-title">{selectedStockName || liveQuote?.stockName || selectedStockCode}</div>
              <div className="tip-parent">{stockIndustryRef?.level2?.name || stockIndustryRef?.level1?.name || uiText('auto.components.883')}</div>
            </div>
            <div className="tip-change" style={{ color: directionColor }}>{fmtPct(changePct)}</div>
          </div>
          <div className="tip-grid">
            <span>{uiText('auto.components.884')}</span><b>{price != null ? price.toFixed(2) : '--'}</b>
            <span>{uiText('auto.components.764')}</span><b>{directionLabel}</b>
            <span>{uiText('auto.components.885')}</span><b style={{ color: flow.positive ? 'var(--cyan)' : GOLD }}>{flowStateLabel}</b>
            <span>{flow.label}</span><b>{flow.value != null ? fmtYi(flow.value) : '--'}</b>
          </div>
          <div className="tip-foot">{isTrading ? `实时叠加 · ${latencyMs != null ? Math.min(latencyMs, 9999) : '--'}ms` : uiText('auto.components.886')}</div>
        </div>
      );
    }
    return null;
  }, [
    hover,
    categories,
    categoryAlignmentById,
    industries,
    selectedStockCode,
    selectedStockName,
    liveQuote?.stockName,
    stockIndustryRef,
    directionColor,
    changePct,
    price,
    directionLabel,
    flow,
    flowStateLabel,
    isTrading,
    latencyMs,
  ]);

  const statusEntries = Object.entries(snapshot?.dataSources || {});
  const availableSources = statusEntries.filter(([, value]) => Boolean(value?.available)).length;
  const partialCategories = categories.filter(
    (category) => category.status === 'partial',
  ).length;
  // 统一过期口径（与量化雷达、行业热力图共用 DataFreshnessBadge 阈值）
  const snapshotFreshness = evaluateDataFreshness(snapshot?.tradeDate);
  const snapshotStaleDays = snapshotFreshness.days;
  const snapshotIsStale = snapshotFreshness.stale;

  if (!snapshot) {
    return (
      <div
        ref={panelRef}
        className={`ifx-template is-embed ${className}`}
        data-testid="industry-force-map-frame"
      >
        <div className="page-frame">
          <div className="app-shell" style={{ display: 'grid', placeItems: 'center', minHeight: 420 }}>
            <div style={{ color: 'var(--muted)', fontSize: 12 }}>
              {loading ? uiText('auto.components.887') : message || uiText('auto.components.888')}
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div
      ref={panelRef}
      className={`ifx-template is-embed ${className}`}
      data-testid="industry-force-map-frame"
    >
      <div className="page-frame">
        <div className="app-shell">
          <header className="topbar">
            <div className="brand-block">
              <span className="brand-mark" aria-hidden="true">
                <Network />
              </span>
              <div className="brand-copy">
                <div className="title-line">
                  <h1>{uiText('auto.components.889')}</h1>
                  <span
                    className="live-dot"
                    data-tooltip={isTrading ? '实时行情已连接' : '当前为休市快照'}
                    role="img"
                    aria-label={isTrading ? uiText('auto.components.2521') : uiText('auto.components.2522')}
                  />
                  <span className="trade-date">{snapshot.tradeDate}</span>
                  <DataFreshnessBadge
                    date={snapshot.tradeDate}
                    testId="industry-force-map-stale-badge"
                    className="trade-date-stale"
                  />
                </div>
                <p>{uiText('auto.components.890')} {industries.length} / {subIndustryCount} {uiText('auto.components.891')} {universe.toLocaleString()} {uiText('auto.components.74')}</p>
              </div>
            </div>

            <div className="view-switch" role="group" aria-label={uiText('auto.components.892')}>
              <button
                className={`seg-btn ${view === 'force' ? 'is-active' : ''}`}
                type="button"
                onClick={() => setView('force')}
                aria-pressed={view === 'force'}
              >
                <Network />
                {uiText('auto.components.893')}
              </button>
              <button
                className={`seg-btn ${view === 'factor' ? 'is-active' : ''}`}
                type="button"
                onClick={() => setView('factor')}
                aria-pressed={view === 'factor'}
              >
                <Waypoints />
                {uiText('auto.components.894')}
              </button>
              <button
                className={`seg-btn ${view === 'heatmap' ? 'is-active' : ''}`}
                type="button"
                onClick={() => setView('heatmap')}
                aria-pressed={view === 'heatmap'}
              >
                <Grid3X3 />
                {uiText('auto.components.895')}
              </button>
            </div>

            <div className="control-deck">
              <div className="control-group" aria-label={uiText('auto.components.896')}>
                <span className="control-label">{uiText('auto.components.896')}</span>
                <div className="segmented compact">
                  {(Object.keys(LAYER_META) as Array<MarketForceLayer | 'all'>).map((key) => (
                    <button
                      key={key}
                      type="button"
                      className={activeLayer === key ? 'is-active' : ''}
                      onClick={() => setActiveLayer(key)}
                    >
                      {LAYER_META[key].label}
                    </button>
                  ))}
                </div>
              </div>
              <div className="control-group" aria-label={uiText('auto.components.897')}>
                <span className="control-label">{uiText('auto.components.897')}</span>
                <div className="segmented compact">
                  {[3, 5, 1].map((value) => (
                    <button
                      key={value}
                      type="button"
                      className={minMembers === value ? 'is-active' : ''}
                      onClick={() => setMinMembers(value)}
                    >
                      {value === 1 ? uiText('auto.components.79') : `≥${value}`}
                    </button>
                  ))}
                </div>
              </div>
              <div className="control-group" aria-label={uiText('auto.components.898')}>
                <span className="control-label">{uiText('auto.components.898')}</span>
                <div className="segmented compact">
                  <button type="button" className={flowFilter === 'all' ? 'is-active' : ''} onClick={() => setFlowFilter('all')}>{uiText('auto.components.79')}</button>
                  <button type="button" className={flowFilter === 'inflow' ? 'is-active' : ''} onClick={() => setFlowFilter('inflow')}>{uiText('auto.components.781')}</button>
                  <button type="button" className={flowFilter === 'outflow' ? 'is-active' : ''} onClick={() => setFlowFilter('outflow')}>{uiText('auto.components.782')}</button>
                </div>
              </div>
              <div className="action-strip">
                <button className="icon-btn" type="button" data-tooltip={paused ? '继续轮播' : '暂停轮播'} aria-label={paused ? uiText('auto.components.2523') : uiText('auto.components.2524')} onClick={() => setPaused((value) => !value)}>
                  {paused ? <Play /> : <Pause />}
                </button>
                <button
                  className={`focus-btn ${focusIndustry ? 'is-active' : ''}`}
                  type="button"
                  data-tooltip="聚焦当前个股行业"
                  aria-pressed={Boolean(focusIndustry)}
                  onClick={() => {
                    const code = selectedStockCode ? stockIndustryRef?.level1.code : selectedIndustryRef?.level1.code;
                    setFocusIndustry((current) => (current ? null : code || null));
                  }}
                >
                  <Crosshair />
                  <span>{uiText('auto.components.787')}</span>
                </button>
                <button className="icon-btn" type="button" data-tooltip="复位" aria-label={uiText('auto.components.786')} onClick={() => { setSelection({ kind: 'market', id: 'market' }); setFocusIndustry(null); setFlowFilter('all'); setActiveLayer('all'); }}>
                  <RotateCcw />
                </button>
                <button className="icon-btn" type="button" data-tooltip="刷新数据" aria-label={uiText('auto.components.899')} onClick={() => void handleRefresh()} disabled={refreshing}>
                  <RefreshCw className={refreshing ? 'animate-spin' : ''} />
                </button>
              </div>
            </div>
          </header>

          <section className="metric-ribbon" aria-label={uiText('auto.components.900')}>
            <div className="metric-cell rise">
              <span className="metric-label">{uiText('auto.components.812')}</span>
              <div className="metric-value">{upIndustries}<small>{uiText('auto.components.901')}</small></div>
            </div>
            <div className="metric-cell fall">
              <span className="metric-label">{uiText('auto.components.813')}</span>
              <div className="metric-value">{downIndustries}<small>{uiText('auto.components.901')}</small></div>
            </div>
            <div className="metric-cell gold">
              <span className="metric-label">{uiText('auto.components.878')}</span>
              <div className="metric-value">{fmtYi(mainInflow)}</div>
            </div>
            <div className="metric-cell rise">
              <span className="metric-label">{uiText('auto.components.902')}</span>
              <div className="metric-value">{fmtYi(hotMoneyNet)}</div>
            </div>
            <div className="metric-cell gold">
              <span className="metric-label">{uiText('auto.components.881')}</span>
              <div className="metric-value">{fmtYi(blockTradeAmount)}</div>
            </div>
            <div className="metric-cell">
              <span className="metric-label">{uiText('auto.components.903')}</span>
              <div className="metric-value">{universe.toLocaleString()}<small>{uiText('auto.components.292')}</small></div>
            </div>
          </section>

          {message ? (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '5px 12px', borderBottom: '1px solid color-mix(in srgb, var(--gold) 25%, transparent)', background: 'color-mix(in srgb, var(--gold) 10%, transparent)', color: GOLD, fontSize: 'var(--ifx-font-caption)' }}>
              <CircleAlert size={12} />
              {message}
            </div>
          ) : null}

          <main className="workspace">
            <div className="mobile-view-switch" role="group" aria-label={uiText('auto.components.904')}>
              <button
                type="button"
                className={view === 'force' ? 'is-active' : ''}
                onClick={() => setView('force')}
                aria-pressed={view === 'force'}
              >
                <Network size={13} />
                {uiText('auto.components.893')}
              </button>
              <button
                type="button"
                className={view === 'factor' ? 'is-active' : ''}
                onClick={() => setView('factor')}
                aria-pressed={view === 'factor'}
              >
                <Waypoints size={13} />
                {uiText('auto.components.894')}
              </button>
              <button
                type="button"
                className={view === 'heatmap' ? 'is-active' : ''}
                onClick={() => setView('heatmap')}
                aria-pressed={view === 'heatmap'}
              >
                <Grid3X3 size={13} />
                {uiText('auto.components.895')}
              </button>
            </div>
            {view === 'force' || view === 'factor' ? (
              <section className="view-panel force-view" aria-label={uiText('auto.components.889')}>
                {view === 'force' ? (
                  <div className="visual-stage" ref={stageRef}>
                  <svg
                    ref={svgRef}
                    className="force-canvas-svg"
                    viewBox={`0 0 ${stageSize.width} ${stageSize.height}`}
                    preserveAspectRatio="xMidYMid meet"
                    role="img"
                    aria-label={uiText('auto.components.889')}
                    onMouseLeave={() => setHover(null)}
                    onPointerDown={handleStagePointerDown}
                    onPointerMove={handleStagePointerMove}
                    onPointerUp={handleStagePointerUp}
                    onPointerCancel={handleStagePointerUp}
                    onDoubleClick={resetGraphView}
                  >
                    <defs>
                      <marker id="ifx-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="4" markerHeight="4" orient="auto-start-reverse">
                        <path d="M 0 0 L 10 5 L 0 10 z" fill={MUTED} />
                      </marker>
                      <filter id="ifx-glow" x="-80%" y="-80%" width="260%" height="260%">
                        <feGaussianBlur stdDeviation="4" result="blur" />
                        <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
                      </filter>
                      <radialGradient id="ifx-flow-mote">
                        <stop offset="0" stopColor="var(--cyan)" stopOpacity="0.9" />
                        <stop offset="0.32" stopColor="var(--cyan)" stopOpacity="0.28" />
                        <stop offset="1" stopColor="var(--cyan)" stopOpacity="0" />
                      </radialGradient>
                    </defs>

                    {/* 缩放/平移容器：transform 由手势直接写属性，React 不声明它，避免被重渲染冲掉 */}
                    <g ref={graphGroupRef} data-force-graph>

                    {industryFlows.map((flow, index) => {
                      const source = industryPositionByCode.get(flow.source);
                      const target = industryPositionByCode.get(flow.target);
                      if (!source || !target) return null;
                      const strength = Math.sqrt(flow.value / maxIndustryFlow);
                      const controlX =
                        (source.x + target.x) / 2 + (target.y - source.y) * 0.12;
                      const controlY =
                        (source.y + target.y) / 2 - (target.x - source.x) * 0.12;
                      const path = `M ${source.x} ${source.y} Q ${controlX} ${controlY} ${target.x} ${target.y}`;
                      return (
                        <g key={`industry-flow-${index}`}>
                          <path
                            id={`ifx-industry-flow-${index}`}
                            d={path}
                            fill="none"
                            stroke="var(--cyan)"
                            strokeOpacity={0.08 + strength * 0.18}
                            strokeWidth={0.55 + strength * 1.15}
                          />
                          <path
                            d={path}
                            className="industry-flow-guide"
                            fill="none"
                            stroke="var(--cyan)"
                            strokeLinecap="round"
                            strokeOpacity={0.32 + strength * 0.28}
                            strokeWidth={0.75 + strength * 0.8}
                            style={{
                              animationDuration: `${Math.max(2.6, 4.8 - strength * 1.4)}s`,
                              animationPlayState: paused ? 'paused' : 'running',
                            }}
                          />
                          {!paused
                            ? Array.from({ length: strength >= 0.5 ? 3 : 2 }).map((_, particleIndex, particles) => (
                                <g
                                  key={`industry-flow-particle-${index}-${particleIndex}`}
                                  className="industry-flow-mote"
                                >
                                  <animateMotion
                                    dur={`${Math.max(3.4, 6.2 - strength * 2.4)}s`}
                                    begin={`${particleIndex * (5 / particles.length)}s`}
                                    repeatCount="indefinite"
                                    rotate="auto"
                                  >
                                    <mpath href={`#ifx-industry-flow-${index}`} />
                                  </animateMotion>
                                  <ellipse
                                    rx={2.4 + strength * 2.2}
                                    ry={0.55 + strength * 0.38}
                                    fill="var(--cyan)"
                                    opacity={0.22 + strength * 0.18}
                                  />
                                  <circle
                                    r={2.9 + strength * 1.9}
                                    fill="url(#ifx-flow-mote)"
                                  />
                                  <circle
                                    r={0.75 + strength * 0.8}
                                    fill="var(--cyan)"
                                    opacity={0.62 + strength * 0.24}
                                  >
                                    {!paused ? (
                                      <animate
                                        attributeName="opacity"
                                        values={`${0.52 + strength * 0.2};${0.9};${0.52 + strength * 0.2}`}
                                        dur={`${1.8 + (1 - strength) * 1.4}s`}
                                        repeatCount="indefinite"
                                      />
                                    ) : null}
                                  </circle>
                                </g>
                              ))
                            : null}
                        </g>
                      );
                    })}

                    {visibleEdges.map((edge, index) => {
                      if (!isDesktop) return null;
                      const categoryIndex = categories.findIndex((item) => item.id === edge.source);
                      const target = industryPositionByCode.get(edge.target);
                      const start = categoryPositions[categoryIndex];
                      if (!start || !target) return null;
                      const signedValue = toNumber(edge.value) || 0;
                      const value = Math.abs(signedValue);
                      const strength = Math.sqrt(value / maxEdgeValue);
                      const controlX = (start.x + target.x) / 2 + (target.y - start.y) * 0.08;
                      const controlY = (start.y + target.y) / 2 - (target.x - start.x) * 0.08;
                      const edgePath = `M ${start.x + 134} ${start.y} Q ${controlX} ${controlY} ${target.x} ${target.y}`;
                      const showParticles = !paused && strength >= 0.16;
                      const particleCount = strength >= 0.45 ? 2 : 1;
                      return (
                        <g key={`${edge.source}-${edge.target}-${index}`}>
                          <path
                            id={`ifx-edge-${index}`}
                            d={edgePath}
                            fill="none"
                            stroke={layerColor(edge.type)}
                            strokeOpacity={0.18 + strength * 0.42}
                            strokeWidth={0.8 + strength * 2.1}
                            strokeDasharray={edge.status === 'proxy' ? '4 4' : undefined}
                            markerEnd="url(#ifx-arrow)"
                          />
                          {showParticles
                            ? Array.from({ length: particleCount }).map((_, particleIndex) => (
                                <circle
                                  key={`${edge.source}-${edge.target}-particle-${particleIndex}`}
                                  r={1.2 + strength * 1.8}
                                  fill={layerColor(edge.type)}
                                  opacity={0.55 + strength * 0.35}
                                >
                                  <animateMotion
                                    dur={`${Math.max(1.4, 3 - strength * 1.2)}s`}
                                    begin={`${particleIndex * 0.45}s`}
                                    repeatCount="indefinite"
                                    keyPoints={signedValue < 0 ? '1;0' : '0;1'}
                                    keyTimes="0;1"
                                    calcMode="linear"
                                  >
                                    <mpath href={`#ifx-edge-${index}`} />
                                  </animateMotion>
                                </circle>
                              ))
                            : null}
                        </g>
                      );
                    })}

                    {isDesktop
                      ? categories.map((category, index) => {
                          const position = categoryPositions[index];
                          const color = layerColor(category.layer);
                          const alignment = categoryAlignmentById.get(category.id);
                          const active =
                            (selection.kind === 'category' && selection.id === category.id) ||
                            Boolean(selectedStockCode && alignment?.direct);
                          const statusText =
                            selectedStockCode && alignment
                              ? `${alignment.valueLabel} · ${alignment.sourceLabel}`
                              : category.status;
                          return (
                            <g
                              key={category.id}
                              style={{ cursor: 'pointer' }}
                              onClick={() => setSelection({ kind: 'category', id: category.id })}
                              onMouseEnter={() => setHover({ kind: 'category', id: category.id, x: position.x + 160, y: position.y })}
                            >
                              <circle cx={position.x} cy={position.y} r={22} fill="none" stroke={color} strokeOpacity={0.18}>
                                {!paused ? (
                                  <>
                                    <animate attributeName="r" values="20;26;20" dur="3.4s" repeatCount="indefinite" />
                                    <animate attributeName="stroke-opacity" values="0.35;0.06;0.35" dur="3.4s" repeatCount="indefinite" />
                                  </>
                                ) : null}
                              </circle>
                              <g>
                                {!paused ? (
                                  <animateTransform
                                    attributeName="transform"
                                    type="rotate"
                                    from={`0 ${position.x} ${position.y}`}
                                    to={`360 ${position.x} ${position.y}`}
                                    dur="11s"
                                    repeatCount="indefinite"
                                  />
                                ) : null}
                                <circle cx={position.x} cy={position.y} r={20} fill="none" stroke={color} strokeOpacity={0.5} strokeDasharray="2 5" />
                              </g>
                              <circle cx={position.x} cy={position.y} r={15} fill="var(--surface)" stroke={color} strokeOpacity={active ? 1 : 0.55} strokeWidth={active ? 1.6 : 1} />
                              <circle cx={position.x} cy={position.y} r={6} fill={color} opacity={0.9} filter="url(#ifx-glow)" />
                              <line x1={position.x + 16} y1={position.y} x2={position.x + 24} y2={position.y} stroke={color} strokeOpacity={0.55} />
                              <rect x={position.x + 24} y={position.y - 16} width={154} height={32} rx={5} fill={active ? 'var(--cyan-soft)' : 'var(--surface)'} stroke={color} strokeOpacity={active ? 1 : 0.3} />
                              {selectedStockCode && alignment ? (
                                <line
                                  x1={position.x + 28}
                                  y1={position.y - 10}
                                  x2={position.x + 28}
                                  y2={position.y + 10}
                                  stroke={alignment.direct ? 'var(--cyan)' : 'var(--line-strong)'}
                                  strokeWidth={alignment.direct ? 2 : 1}
                                />
                              ) : null}
                              <text x={position.x + 34} y={position.y - 2} fill="var(--text)" fontSize={12} fontWeight={500} fontFamily={SANS}>{category.label}</text>
                              <text x={position.x + 34} y={position.y + 12} fill={alignment?.direct ? 'var(--cyan)' : 'var(--muted)'} fontSize={10} fontFamily={SANS}>{statusText}</text>
                            </g>
                          );
                        })
                      : null}

                    <g className="ifx-center-orbit" pointerEvents="none" aria-hidden="true">
                      <g>
                        {!paused ? (
                          <animateTransform
                            attributeName="transform"
                            type="rotate"
                            from={`0 ${centerX} ${centerY}`}
                            to={`360 ${centerX} ${centerY}`}
                            dur="28s"
                            repeatCount="indefinite"
                          />
                        ) : null}
                        <circle
                          cx={centerX}
                          cy={centerY}
                          r={57}
                          fill="none"
                          stroke="var(--cyan)"
                          strokeOpacity={0.12}
                          strokeDasharray="1 9"
                          strokeLinecap="round"
                        />
                      </g>
                      <g>
                        {!paused ? (
                          <animateTransform
                            attributeName="transform"
                            type="rotate"
                            from={`360 ${centerX} ${centerY}`}
                            to={`0 ${centerX} ${centerY}`}
                            dur="16s"
                            repeatCount="indefinite"
                          />
                        ) : null}
                        <circle
                          cx={centerX}
                          cy={centerY}
                          r={49}
                          fill="none"
                          stroke="var(--cyan)"
                          strokeOpacity={0.3}
                          strokeWidth={1.1}
                          strokeDasharray="54 254"
                          strokeLinecap="round"
                        />
                        <circle
                          cx={centerX}
                          cy={centerY}
                          r={49}
                          fill="none"
                          stroke="var(--cyan)"
                          strokeOpacity={0.12}
                          strokeDasharray="2 18"
                          strokeLinecap="round"
                        />
                      </g>
                      <circle
                        cx={centerX}
                        cy={centerY}
                        r={35}
                        fill="var(--surface)"
                        fillOpacity={0.76}
                        stroke="var(--line-strong)"
                        strokeWidth={0.75}
                      />
                      <circle
                        cx={centerX}
                        cy={centerY - 24}
                        r={2}
                        fill="var(--cyan)"
                        opacity={0.58}
                      />
                      <text x={centerX} y={centerY + 1} textAnchor="middle" fill="var(--text)" fontSize={13} fontWeight={500} fontFamily={SANS}>
                        {uiText('auto.components.905')}
                      </text>
                      <text x={centerX} y={centerY + 17} textAnchor="middle" fill="var(--muted)" fontSize={10} fontFamily={SANS}>
                        {universe.toLocaleString()} {uiText('auto.components.292')}
                      </text>
                    </g>

                    {industries.map((industry, index) => {
                      const position = industryPositions[index];
                      const change = toNumber(industry.metrics?.changePct) || 0;
                      const amount = toNumber(industry.metrics?.amountYi) || 0;
                      const radius = 7 + Math.min(9, amount / 420);
                      const heatNorm = heatScore(industry) / maxIndustryHeat;
                      const selected = selection.kind === 'industry' && (selection.id === industry.code || (selectedIndustryRef?.level1.code === industry.code));
                      const dimmed = (focusIndustry && focusIndustry !== industry.code) ||
                        (flowFilter === 'inflow' && (toNumber(industry.metrics?.mainNetInflowYi) || change) <= 0) ||
                        (flowFilter === 'outflow' && (toNumber(industry.metrics?.mainNetInflowYi) || change) >= 0);
                      const showLabel = index < (isDesktop ? 9 : 5) || selected;
                      const labelPlacement = showLabel ? industryLabelPlacements.get(industry.code) : undefined;
                      return (
                        <g
                          key={industry.code}
                          ref={(element) => {
                            if (element) nodeLayerRef.current.set(industry.code, element);
                            else nodeLayerRef.current.delete(industry.code);
                          }}
                          style={{ cursor: 'pointer', opacity: dimmed ? 0.2 : 1 }}
                          onPointerDown={(event) => handleNodePointerDown(event, industry.code)}
                          onClick={() => {
                            // 拖拽过（位移超过阈值）就不再当成点击，避免误选中
                            if (suppressNodeClickRef.current) {
                              suppressNodeClickRef.current = false;
                              return;
                            }
                            setSelection({ kind: 'industry', id: industry.code });
                          }}
                          onMouseEnter={() => setHover({ kind: 'industry', id: industry.code, x: position.x + radius, y: position.y })}
                        >
                          {heatNorm >= 0.58 ? (
                            <circle
                              className="industry-heat-ring"
                              cx={position.x}
                              cy={position.y}
                              r={radius + 5 + heatNorm * 5}
                              fill="none"
                              stroke="var(--gold)"
                              strokeOpacity={0.14 + heatNorm * 0.18}
                              strokeWidth={0.8 + heatNorm * 0.7}
                              strokeDasharray="2 4"
                            >
                              {!paused ? (
                                <animate
                                  attributeName="r"
                                  values={`${radius + 4};${radius + 8 + heatNorm * 5};${radius + 4}`}
                                  dur={`${2.8 + (1 - heatNorm) * 1.8}s`}
                                  repeatCount="indefinite"
                                />
                              ) : null}
                            </circle>
                          ) : null}
                          {Math.abs(change) >= 2.4 ? (
                            <circle
                              cx={position.x}
                              cy={position.y}
                              r={radius + 3}
                              fill={change > 0 ? 'var(--rise)' : 'var(--fall)'}
                              fillOpacity={0.08}
                              stroke={change > 0 ? 'var(--rise)' : 'var(--fall)'}
                              strokeOpacity={0.28}
                              strokeWidth={1}
                            />
                          ) : null}
                          <circle
                            cx={position.x}
                            cy={position.y}
                            r={radius + (selected ? 4 : 0)}
                            fill={change > 0 ? 'var(--rise)' : change < 0 ? 'var(--fall)' : 'var(--flat)'}
                            fillOpacity={change === 0 ? 0.75 : 0.82}
                            stroke={selected ? 'var(--text)' : 'var(--line-strong)'}
                            strokeWidth={selected ? 1.8 : 0.8}
                          />
                          {labelPlacement ? (
                            <text
                              x={labelPlacement.x}
                              y={labelPlacement.y}
                              textAnchor={labelPlacement.anchor}
                              fill={selected ? 'var(--text)' : 'var(--text-soft)'}
                              fontSize={12}
                              fontFamily={SANS}
                            >
                              {shortName(industry.name)}
                              <tspan
                                dx={5}
                                fill={change > 0 ? 'var(--rise-bright)' : change < 0 ? 'var(--fall-bright)' : 'var(--muted)'}
                                fontSize={10}
                              >
                                {fmtPct(change)}
                              </tspan>
                            </text>
                          ) : null}
                          <title>{`${industry.name} ${fmtPct(change)} · 热度 ${Math.round(heatNorm * 100)}`}</title>
                        </g>
                      );
                    })}

                    {stockPosition && selectedStockCode ? (
                      <g
                        style={{ cursor: 'pointer' }}
                        onClick={() => setSelection({ kind: 'stock', id: selectedStockCode })}
                        onMouseEnter={() => setHover({ kind: 'stock', id: selectedStockCode, x: stockPosition.x + 16, y: stockPosition.y - 26 })}
                      >
                        <line
                          x1={stockIndustryRef ? industryPositionByCode.get(stockIndustryRef.level1.code)?.x : stockPosition.x}
                          y1={stockIndustryRef ? industryPositionByCode.get(stockIndustryRef.level1.code)?.y : stockPosition.y}
                          x2={stockPosition.x}
                          y2={stockPosition.y}
                          stroke="var(--cyan)"
                          strokeOpacity={0.55}
                          strokeWidth={1.4}
                          strokeDasharray="3 3"
                        />
                        <circle cx={stockPosition.x} cy={stockPosition.y} r={17} fill="none" stroke={flow.positive ? CYAN : GOLD} strokeOpacity={0.3} className="animate-ping" />
                        <circle cx={stockPosition.x} cy={stockPosition.y} r={9} fill={directionColor} stroke="var(--text)" strokeWidth={1.4} filter="url(#ifx-glow)" />
                        <g transform={`translate(${stockCardX}, ${stockCardY})`}>
                          <rect width={stockCardWidth} height={82} rx={5} fill="var(--surface)" stroke="var(--cyan)" strokeOpacity={0.45} />
                          <text x={10} y={18} fill="var(--text)" fontSize={13} fontWeight={500} fontFamily={SANS}>{shortName(selectedStockName || liveQuote?.stockName || selectedStockCode, 14)}</text>
                          <text x={10} y={38} fill={directionColor} fontSize={13} fontFamily={MONO}>{price != null ? price.toFixed(2) : '--'} · {fmtPct(changePct)} · {directionLabel}</text>
                          <text x={10} y={58} fill={flow.positive ? 'var(--cyan)' : GOLD} fontSize={12} fontFamily={SANS}>{uiText('auto.components.906')}{flowStateLabel} · {flow.label} {flow.value != null ? fmtYi(flow.value) : '--'}</text>
                          <text x={10} y={74} fill="var(--muted)" fontSize={12} fontFamily={SANS}>{isTrading ? uiText('auto.components.907') : uiText('auto.components.886')}</text>
                        </g>
                      </g>
                    ) : null}
                    </g>
                  </svg>

                  {/* 上涨区与资金迁移说明排在同一行、整体靠左，避免原来居中的
                      「资金迁移 · 净流出 → 净流入」压住中间的子类目标签 */}
                  <div className="zone-row">
                    <div className="zone-label zone-up">
                      <span className="zone-arrow">↑</span>
                      <span>{uiText('auto.components.908')}</span>
                      <strong>{upIndustries}</strong>
                    </div>
                    <div className="migration-label">
                      <span className="migration-line" />
                      {uiText('auto.components.909')}
                    </div>
                  </div>
                  <div className="zone-label zone-down">
                    <span className="zone-arrow">↓</span>
                    <span>{uiText('auto.components.910')}</span>
                    <strong>{downIndustries}</strong>
                  </div>
                  <aside
                    className="factor-inspector"
                    aria-label={uiText('auto.components.911')}
                    data-testid="factor-inspector"
                    data-compute-ms={factorModel.computedInMs.toFixed(2)}
                    data-factor-coverage={factorModel.factorCoverage.toFixed(4)}
                    data-association-coverage={factorModel.associationCoverage.toFixed(4)}
                  >
                    <div className="factor-inspector-head">
                      <span><Waypoints size={13} />{uiText('auto.components.912')}</span>
                      <em>{factorModel.computedInMs.toFixed(1)}ms</em>
                    </div>
                    <div className="factor-contribution-list">
                      {factorModel.marketContributions.map((factor) => (
                        <div className="factor-contribution-row" key={factor.key}>
                          <div>
                            <span>{factor.label}</span>
                            <b style={{ color: factor.color }}>
                              {factor.contribution >= 0 ? '+' : ''}
                              {factor.contribution.toFixed(2)}
                            </b>
                          </div>
                          <i
                            style={{
                              width: `${(Math.abs(factor.contribution) / maxMarketContribution) * 100}%`,
                              background: factor.color,
                            }}
                          />
                        </div>
                      ))}
                    </div>
                    <div className="alignment-summary">
                      <span><ShieldCheck size={12} />{uiText('auto.components.913')}</span>
                      <b>{factorAssociationCoverageLabel(factorModel.associationCoverage)}</b>
                      <span>{uiText('auto.components.914')}</span>
                      <b>{factorAssociationCoverageLabel(factorModel.factorCoverage)}</b>
                    </div>
                    <div className="compute-align-grid">
                      <div>
                        <span><Waypoints size={11} />{uiText('auto.components.915')}</span>
                        <b>{estimatedGraphNodes.toLocaleString()} {uiText('auto.components.643')}</b>
                        <small>{factorModel.computedInMs.toFixed(1)}{uiText('auto.components.916')}</small>
                      </div>
                      <div>
                        <span><ShieldCheck size={11} />{uiText('auto.components.917')}</span>
                        <b>{factorAssociationCoverageLabel(factorModel.associationCoverage)} {uiText('auto.components.644')}</b>
                        <small>
                          {quoteDataAgeMs != null
                            ? `${Math.min(quoteDataAgeMs, 9999)}ms 行情`
                            : uiText('auto.components.918')}
                        </small>
                      </div>
                    </div>
                    <div className="risk-mini-list">
                      <div className="risk-mini-head">
                        <span>{uiText('auto.components.919')}</span>
                        <em>{downIndustries} {uiText('auto.components.920')}</em>
                      </div>
                      {outflowRisks.length ? outflowRisks.map((industry) => (
                        <button
                          type="button"
                          key={industry.code}
                          onClick={() => setSelection({ kind: 'industry', id: industry.code })}
                        >
                          <span>{industry.name}</span>
                          <b>{fmtYi(industry.metrics?.mainNetInflowYi)}</b>
                        </button>
                      )) : (
                        <span className="risk-mini-empty">{uiText('auto.components.921')}</span>
                      )}
                    </div>
                  </aside>

                  {dossier ? (
                    <section className="market-core has-dossier" data-story-tone={story.tone}>
                      <div className="category-dossier">
                        <div className="dossier-head">
                          <div>
                            <span className="dossier-kicker">{uiText('auto.components.922')}</span>
                            <strong>{dossier.title}</strong>
                            <small>{dossier.parent}</small>
                          </div>
                          <span className="dossier-ranking">{dossier.ranking}</span>
                          <button type="button" aria-label={uiText('auto.components.923')} onClick={() => setSelection({ kind: 'market', id: 'market' })}>
                            <X />
                          </button>
                        </div>
                        <div className="dossier-tags">
                          {dossier.tags.map((tag) => <span key={tag}>{tag}</span>)}
                        </div>
                        <div className="dossier-facts">
                          {dossier.facts.map((fact) => (
                            <div key={fact.label}>
                              <span>{fact.label}</span>
                              <strong style={{ color: colorForTone(fact.tone) }}>{fact.value}</strong>
                            </div>
                          ))}
                        </div>
                        <div className="dossier-seats">
                          {dossier.seats.map((seat) => (
                            <div className="seat-card" key={`${seat.title}-${seat.meta}`}>
                              <strong>{seat.title}</strong>
                              <span>{seat.meta}</span>
                              <b style={{ color: colorForTone(seat.tone) }}>{seat.value}</b>
                            </div>
                          ))}
                        </div>
                        <div className="dossier-note">{dossier.note}</div>
                      </div>
                    </section>
                  ) : null}

                  {hover && hoverContent ? (
                    <div
                      className="canvas-tooltip"
                      role="status"
                      style={{
                        left: Math.min(Math.max(hover.x + 12, 8), Math.max(8, stageSize.width - 296)),
                        top: Math.min(Math.max(hover.y + 12, 8), Math.max(8, stageSize.height - 200)),
                      }}
                    >
                      {hoverContent}
                    </div>
                  ) : null}

                  <div className={`stage-status ${isTrading ? 'is-live' : ''}`}>
                    <span className="status-dot" />
                    <span>{isTrading ? 'LIVE' : 'SNAPSHOT'} · {snapshot.tradeDate}{snapshotIsStale ? `（距今 ${snapshotStaleDays} 天）` : ''}</span>
                    <span className="status-divider" />
                    <span>{isTrading ? `UI 250ms · ${latencyMs != null ? Math.min(latencyMs, 9999) : '--'}ms` : uiText('auto.components.918')}</span>
                    <span className="status-divider" />
                    <span>{industries.length} {uiText('auto.components.924')} {subIndustryCount} {uiText('auto.components.925')}</span>
                  </div>
                  <div className="stage-legend">
                    <span><i className="legend-dot rise" />{uiText('auto.components.806')}</span>
                    <span><i className="legend-dot fall" />{uiText('auto.components.807')}</span>
                    <span><i className="legend-ring" />{uiText('auto.components.926')}</span>
                    <span><i className="legend-ring is-heat" />{uiText('auto.components.927')}</span>
                    <span><i className="legend-area" />{uiText('auto.components.928')}</span>
                    <span className="legend-note">{uiText('auto.components.929')}</span>
                  </div>
                  </div>
                ) : (
                  <FactorForceCanvas
                    industries={industries}
                    stocks={stocks}
                    factorModel={factorModel}
                    selectedStockCode={selectedStockCode}
                    onSelectStock={onSelectStock}
                    onSelectIndustry={(code) => {
                      setSelection({ kind: 'industry', id: code });
                      setView('force');
                    }}
                  />
                )}
                <section className="market-dock" data-story-tone={story.tone} aria-label={uiText('auto.components.930')}>
                  <div className="dock-topline">
                    <span className="story-label">{story.label}</span>
                    <span className="story-counter">{storyMode + 1} / {storyModes.length}</span>
                    <div className="story-modes" aria-label={uiText('auto.components.931')}>
                      {storyModes.map((mode, index) => (
                        <button
                          key={mode.label}
                          type="button"
                          className={storyMode === index ? 'is-active' : ''}
                          aria-label={mode.label}
                          onClick={() => setStoryMode(index)}
                        />
                      ))}
                    </div>
                  </div>
                  <div className="dock-grid">
                    <div className="dock-lead">
                      <div className="story-headline">{story.headline}</div>
                      <div className="story-value-row">
                        <strong className="story-value" data-tone={story.tone}>{story.value}</strong>
                        <span className="story-tag">{story.tag}</span>
                      </div>
                      <div className="market-breadth-row">
                        <div className="market-breadth-track" aria-hidden="true">
                          <span
                            className="is-up"
                            style={{
                              width: `${(marketStats.up / Math.max(1, marketStats.up + marketStats.flat + marketStats.down)) * 100}%`,
                            }}
                          />
                          <span
                            className="is-flat"
                            style={{
                              width: `${(marketStats.flat / Math.max(1, marketStats.up + marketStats.flat + marketStats.down)) * 100}%`,
                            }}
                          />
                          <span
                            className="is-down"
                            style={{
                              width: `${(marketStats.down / Math.max(1, marketStats.up + marketStats.flat + marketStats.down)) * 100}%`,
                            }}
                          />
                        </div>
                        <span>
                          {uiText('auto.components.932')} <b>{Number.isFinite(breadthRatio) ? breadthRatio.toFixed(2) : '∞'}</b>
                        </span>
                        <span>
                          {uiText('auto.components.933')} <b>{fmtYi(mainInflow)}</b>
                        </span>
                      </div>
                    </div>
                    <div className="dock-middle">
                      <p className="story-summary">{story.summary}</p>
                    </div>
                    <div className="dock-side">
                      <div className="story-extremes">
                        {story.extremes.map((item) => (
                          <div className={`story-extreme ${item.tone === 'up' ? 'story-extreme-best' : item.tone === 'down' ? 'story-extreme-worst' : ''}`} key={item.label}>
                            <span>{item.label}</span>
                            <strong>{item.value}</strong>
                          </div>
                        ))}
                      </div>
                      <div className="story-facts">
                        {story.facts.map((fact) => (
                          <div key={fact.label}><span>{fact.label}</span><strong>{fact.value}</strong></div>
                        ))}
                      </div>
                    </div>
                  </div>
                  <div className="story-timeline">
                    <span style={{ width: `${((storyMode + 1) / storyModes.length) * 100}%`, animationPlayState: paused ? 'paused' : 'running' }} />
                  </div>
                </section>
                {selectedStockCode ? (
                  <section
                    className="current-stock-dock"
                    data-testid="current-stock-dock"
                    data-align-ms={quoteDataAgeMs ?? ''}
                  >
                    <div className="stock-dock-head">
                      <span className="stock-live-dot" />
                      <strong>{selectedStockName || liveQuote?.stockName || selectedStockCode}</strong>
                      <span className="stock-dock-code">{selectedStockCode}</span>
                      <span className="stock-dock-industry">
                        {stockIndustryRef?.level2?.name || stockIndustryRef?.level1?.name || uiText('auto.components.934')}
                      </span>
                      <span className="stock-dock-price">{price != null ? price.toFixed(2) : '--'}</span>
                      <span className="stock-dock-change" style={{ color: directionColor }}>{fmtPct(changePct)}</span>
                      <span className="stock-dock-direction" style={{ color: directionColor }}>{directionLabel}</span>
                      <span className={`stock-dock-status ${(quoteDataAgeMs ?? latencyMs ?? 0) > 1000 ? 'is-lagging' : ''}`}>
                        {isTrading ? `实时 · ${quoteDataAgeMs != null ? Math.min(quoteDataAgeMs, 9999) : latencyMs != null ? Math.min(latencyMs, 9999) : '--'}ms` : uiText('auto.components.918')}
                      </span>
                    </div>
                    <div
                      className="capital-lords"
                      data-testid="capital-lords"
                      aria-label={uiText('auto.components.935')}
                    >
                      <div className="capital-lords-grid">
                        {capitalLordRows.map((row) => (
                          <div className={`capital-lord-card is-${row.tone}`} key={row.key}>
                            <span>{row.label}</span>
                            <strong>{row.value}</strong>
                            <small>{row.detail}</small>
                          </div>
                        ))}
                      </div>
                    </div>
                    <div className={`stock-linkage-line ${stockIndustryRef ? '' : 'is-warning'}`}>
                      <span>{uiText('auto.components.870')}</span>
                      <b style={{ color: directionColor }}>{directionLabel}</b>
                      <b style={{ color: flow.positive ? 'var(--cyan)' : GOLD }}>{uiText('auto.components.906')}{flowStateLabel}</b>
                      {stockIndustryRef ? (
                        <>
                          <span>{uiText('auto.components.738')} {stockIndustryRef.level1.name} · {fmtPct(industryChange)}</span>
                          <span>{uiText('auto.components.873')} {fmtPct(relativeStrength)}</span>
                          <span>{uiText('auto.components.936')}</span>
                        </>
                      ) : (
                        <span>{uiText('auto.components.937')}</span>
                      )}
                    </div>
                  </section>
                ) : (
                  <section className="current-stock-dock is-empty" data-testid="current-stock-dock">
                    <div className="stock-dock-head">
                      <span className="stock-live-dot" />
                      <strong>{uiText('auto.components.938')}</strong>
                      <span className="stock-dock-status">{uiText('auto.components.939')}</span>
                    </div>
                  </section>
                )}
              </section>
            ) : (
              <section className="view-panel heatmap-view" aria-label={uiText('auto.components.940')}>
                <div className="heatmap-scroll">
                  <div className="heat-grid">
                    {industries
                      .filter((industry) => (toNumber(industry.metrics?.memberCount) || 0) >= 1)
                      .map((industry) => {
                        const change = toNumber(industry.metrics?.changePct) || 0;
                        const children = (industry.children || []).filter(
                          (child) => (toNumber(child.metrics?.memberCount) || 0) >= minMembers,
                        );
                        const dimmed = Boolean(focusIndustry && focusIndustry !== industry.code);
                        return (
                          <div
                            className={`heat-group ${change > 0 ? 'is-up' : change < 0 ? 'is-down' : ''} ${dimmed ? 'is-dimmed' : ''} ${selection.kind === 'industry' && selectedIndustryRef?.level1.code === industry.code ? 'is-focused' : ''}`}
                            key={industry.code}
                          >
                            <div className="heat-group-head" style={{ cursor: 'pointer' }} onClick={() => setSelection({ kind: 'industry', id: industry.code })}>
                              <span className="heat-group-name">{industry.name}</span>
                              <span className="heat-group-meta" style={{ color: colorForTone(toneFor(change)) }}>
                                {fmtPct(change)}
                                <span>{fmtAmount(industry.metrics?.amountYi)}</span>
                              </span>
                            </div>
                            <div className="heat-children">
                              {children.map((child) => {
                                const childChange = toNumber(child.metrics?.changePct) || 0;
                                const intensity = Math.min(32, (Math.abs(childChange) / 25) * 32);
                                const bg = childChange > 0
                                  ? `color-mix(in srgb, var(--rise) ${18 + intensity}%, transparent)`
                                  : childChange < 0
                                  ? `color-mix(in srgb, var(--fall) ${16 + intensity}%, transparent)`
                                  : 'color-mix(in srgb, var(--flat) 16%, transparent)';
                                const line = childChange > 0 ? RISE : childChange < 0 ? FALL : MUTED;
                                return (
                                  <button
                                    className="heat-child"
                                    key={child.code}
                                    type="button"
                                    style={{ '--tile-bg': bg, '--tile-line': line } as React.CSSProperties}
                                    onClick={() => {
                                      setSelection({ kind: 'industry', id: child.code });
                                      setView('force');
                                    }}
                                  >
                                    <span>{child.name}</span>
                                    <span style={{ color: line, fontFamily: MONO }}>{fmtPct(childChange)}</span>
                                  </button>
                                );
                              })}
                            </div>
                          </div>
                        );
                      })}
                  </div>
                </div>
              </section>
            )}
          </main>

          <footer className="method-foot">
            <span><Database size={12} />{uiText('auto.components.941')} {snapshot.tradeDate}{snapshotIsStale ? `（距今 ${snapshotStaleDays} 天，已过期）` : ''} {uiText('auto.components.891')} {universe} {uiText('auto.components.942')}</span>
            <span>{snapshot.methodology || uiText('auto.components.943')}</span>
            <span>{uiText('auto.components.20')} {availableSources}/{statusEntries.length} {uiText('auto.components.944')} {partialCategories} {uiText('auto.components.192')}</span>
          </footer>
        </div>
      </div>
    </div>
  );
};

export default MarketForceMapPanel;
