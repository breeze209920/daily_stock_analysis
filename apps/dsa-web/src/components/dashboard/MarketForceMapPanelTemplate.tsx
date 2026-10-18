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
  X,
} from 'lucide-react';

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
import './industryForceTemplate.css';
import './industryForceTemplateOverrides.css';

const SANS = 'Inter, "PingFang SC", "Microsoft YaHei", "Noto Sans SC", system-ui, sans-serif';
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
type ViewMode = 'force' | 'heatmap';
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
  className?: string;
}

export const MarketForceMapPanel: React.FC<MarketForceMapPanelProps> = ({
  selectedStockCode,
  selectedStockName,
  className = '',
}) => {
  const [snapshot, setSnapshot] = useState<MarketForceSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState<string | null>(null);
  const [view, setView] = useState<ViewMode>('force');
  const [activeLayer, setActiveLayer] = useState<MarketForceLayer | 'all'>('all');
  const [flowFilter, setFlowFilter] = useState<FlowFilter>('all');
  const [minMembers, setMinMembers] = useState(3);
  const [selection, setSelection] = useState<Selection>({ kind: 'market', id: 'market' });
  const [hover, setHover] = useState<HoverState | null>(null);
  const [storyMode, setStoryMode] = useState(0);
  const [paused, setPaused] = useState(false);
  const [focusIndustry, setFocusIndustry] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [tick, setTick] = useState(0);
  const [fastQuote, setFastQuote] = useState<RealtimeQuote | null>(null);
  const [stageSize, setStageSize] = useState({ width: 1000, height: 620 });

  const stageRef = useRef<HTMLDivElement | null>(null);
  const lastQuoteAtRef = useRef(0);
  const fastInFlightRef = useRef(false);

  const load = useCallback(async () => {
    try {
      const response = await marketForceMapApi.get();
      if (!response.success || !response.data) {
        setMessage(response.message || '市场势力图快照尚未生成');
        return;
      }
      setSnapshot(response.data);
      setMessage(null);
    } catch {
      setMessage('市场势力图加载失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 5 * 60_000);
    return () => window.clearInterval(timer);
  }, [load]);

  useEffect(() => {
    const timer = window.setInterval(() => setTick((value) => value + 1), 250);
    return () => window.clearInterval(timer);
  }, []);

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

  useEffect(() => {
    if (!selectedStockCode || !quote?.isTrading) {
      setFastQuote(null);
      return undefined;
    }
    let cancelled = false;
    const poll = async () => {
      if (fastInFlightRef.current) return;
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
    const timer = window.setInterval(poll, 500);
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
  const stocks = snapshot?.stocks || {};
  const universe = toNumber(snapshot?.center.metrics?.universe) || Object.keys(stocks).length;
  const subIndustryCount = industries.reduce(
    (sum, industry) => sum + (industry.children?.length || 0),
    0,
  );

  const marketStats = useMemo(() => {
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
  }, [stocks]);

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
    for (const level1 of industries) {
      for (const level2 of level1.children || []) {
        if ((level2.members || []).includes(selectedStockCode)) {
          return { level1, level2 };
        }
      }
    }
    return null;
  }, [industries, selectedStockCode]);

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
  const industryRank = useMemo(() => {
    if (!stockIndustryRef) return 0;
    const sorted = [...industries].sort(
      (left, right) =>
        (toNumber(right.metrics?.changePct) || 0) -
        (toNumber(left.metrics?.changePct) || 0),
    );
    return sorted.findIndex((item) => item.code === stockIndustryRef.level1.code) + 1;
  }, [industries, stockIndustryRef]);
  const heatRank = useMemo(() => {
    if (!stockIndustryRef) return 0;
    const sorted = [...industries].sort((left, right) => heatScore(right) - heatScore(left));
    return sorted.findIndex((item) => item.code === stockIndustryRef.level1.code) + 1;
  }, [industries, stockIndustryRef]);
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
    ? Math.cos(stockPosition.angle) >= 0
      ? Math.max(8, stockPosition.x - stockCardWidth - 16)
      : Math.min(stageSize.width - stockCardWidth - 8, stockPosition.x + 16)
    : 0;
  const stockCardY = stockPosition
    ? Math.max(8, Math.min(stageSize.height - 92, stockPosition.y - 34))
    : 0;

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

  const topInflow =
    extremeIndustry(industries, 'mainNetInflowYi', 1) ||
    extremeIndustry(industries, 'hotMoneyNetBuyYi', 1);
  const topOutflow =
    extremeIndustry(industries, 'mainNetInflowYi', -1) ||
    extremeIndustry(industries, 'marginNetBuyYi', -1);
  const hottest = [...industries].sort((left, right) => heatScore(right) - heatScore(left))[0];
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
      return category ? (
        <div className="tip-body">
          <div className="tip-head">
            <div>
              <div className="tip-title">{category.label}</div>
              <div className="tip-parent">{category.layer}</div>
            </div>
            <span className="tip-change" style={{ color: layerColor(category.layer) }}>{category.status}</span>
          </div>
          <div className="tip-grid">
            <span>状态</span><b>{category.status}</b>
            <span>覆盖</span><b>{String(category.metrics?.coverage ?? category.metrics?.records ?? '--')}</b>
          </div>
          <div className="tip-foot">{category.note || '按当前快照覆盖口径展示'}</div>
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
              <div className="tip-parent">申万一级 · {industry.metrics?.memberCount || 0} 只</div>
            </div>
            <div className="tip-change" style={{ color: colorForTone(toneFor(industry.metrics?.changePct)) }}>
              {fmtPct(industry.metrics?.changePct)}
            </div>
          </div>
          <div className="tip-grid">
            <span>成交额</span><b>{fmtAmount(industry.metrics?.amountYi)}</b>
            <span>主力净流入</span><b>{fmtYi(industry.metrics?.mainNetInflowYi)}</b>
            <span>龙虎净买</span><b>{fmtYi(industry.metrics?.hotMoneyNetBuyYi)}</b>
            <span>融资余额</span><b>{fmtAmount(industry.metrics?.marginBalanceYi)}</b>
            <span>大宗成交</span><b>{fmtYi(industry.metrics?.blockTradeAmountYi)}</b>
          </div>
          <div className="tip-foot">点击查看行业档案；面积映射成交额，颜色映射涨跌。</div>
        </div>
      ) : null;
    }
    if (hover.kind === 'stock' && selectedStockCode) {
      return (
        <div className="tip-body">
          <div className="tip-head">
            <div>
              <div className="tip-title">{selectedStockName || liveQuote?.stockName || selectedStockCode}</div>
              <div className="tip-parent">{stockIndustryRef?.level2?.name || stockIndustryRef?.level1?.name || '未匹配行业'}</div>
            </div>
            <div className="tip-change" style={{ color: directionColor }}>{fmtPct(changePct)}</div>
          </div>
          <div className="tip-grid">
            <span>最新价</span><b>{price != null ? price.toFixed(2) : '--'}</b>
            <span>方向</span><b>{directionLabel}</b>
            <span>资金属性</span><b style={{ color: flow.positive ? 'var(--cyan)' : GOLD }}>{flowStateLabel}</b>
            <span>{flow.label}</span><b>{flow.value != null ? fmtYi(flow.value) : '--'}</b>
          </div>
          <div className="tip-foot">{isTrading ? `实时叠加 · ${latencyMs != null ? Math.min(latencyMs, 9999) : '--'}ms` : '休市 · 最近快照'}</div>
        </div>
      );
    }
    return null;
  }, [
    hover,
    categories,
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

  if (!snapshot) {
    return (
      <div
        className={`ifx-template is-embed ${className}`}
        data-testid="industry-force-map-frame"
        data-tick={tick}
      >
        <div className="page-frame">
          <div className="app-shell" style={{ display: 'grid', placeItems: 'center', minHeight: 420 }}>
            <div style={{ color: 'var(--muted)', fontSize: 12 }}>
              {loading ? '全维市场势力图加载中…' : message || '暂无全维市场势力图快照'}
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div
      className={`ifx-template is-embed ${className}`}
      data-testid="industry-force-map-frame"
      data-tick={tick}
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
                  <h1>全维市场势力图</h1>
                  <span className="live-dot" title={isTrading ? '实时行情已连接' : '当前为休市快照'} />
                  <span className="trade-date">{snapshot.tradeDate}</span>
                </div>
                <p>申万一级 → 二级 · {industries.length} / {subIndustryCount} · 全市场 {universe.toLocaleString()} 只标的</p>
              </div>
            </div>

            <div className="view-switch" role="group" aria-label="视图切换">
              <button
                className={`seg-btn ${view === 'force' ? 'is-active' : ''}`}
                type="button"
                onClick={() => setView('force')}
                aria-pressed={view === 'force'}
              >
                <Network />
                势力图
              </button>
              <button
                className={`seg-btn ${view === 'heatmap' ? 'is-active' : ''}`}
                type="button"
                onClick={() => setView('heatmap')}
                aria-pressed={view === 'heatmap'}
              >
                <Grid3X3 />
                热力图
              </button>
            </div>

            <div className="control-deck">
              <div className="control-group" aria-label="维度">
                <span className="control-label">维度</span>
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
              <div className="control-group" aria-label="行业数量">
                <span className="control-label">行业数量</span>
                <div className="segmented compact">
                  {[3, 5, 1].map((value) => (
                    <button
                      key={value}
                      type="button"
                      className={minMembers === value ? 'is-active' : ''}
                      onClick={() => setMinMembers(value)}
                    >
                      {value === 1 ? '全部' : `≥${value}`}
                    </button>
                  ))}
                </div>
              </div>
              <div className="control-group" aria-label="资金流向">
                <span className="control-label">资金流向</span>
                <div className="segmented compact">
                  <button type="button" className={flowFilter === 'all' ? 'is-active' : ''} onClick={() => setFlowFilter('all')}>全部</button>
                  <button type="button" className={flowFilter === 'inflow' ? 'is-active' : ''} onClick={() => setFlowFilter('inflow')}>净流入</button>
                  <button type="button" className={flowFilter === 'outflow' ? 'is-active' : ''} onClick={() => setFlowFilter('outflow')}>净流出</button>
                </div>
              </div>
              <div className="action-strip">
                <button className="icon-btn" type="button" title={paused ? '继续轮播' : '暂停轮播'} aria-label={paused ? '继续轮播' : '暂停轮播'} onClick={() => setPaused((value) => !value)}>
                  {paused ? <Play /> : <Pause />}
                </button>
                <button
                  className={`focus-btn ${focusIndustry ? 'is-active' : ''}`}
                  type="button"
                  title="聚焦当前个股行业"
                  aria-pressed={Boolean(focusIndustry)}
                  onClick={() => {
                    const code = selectedStockCode ? stockIndustryRef?.level1.code : selectedIndustryRef?.level1.code;
                    setFocusIndustry((current) => (current ? null : code || null));
                  }}
                >
                  <Crosshair />
                  <span>聚焦</span>
                </button>
                <button className="icon-btn" type="button" title="复位" aria-label="复位" onClick={() => { setSelection({ kind: 'market', id: 'market' }); setFocusIndustry(null); setFlowFilter('all'); setActiveLayer('all'); }}>
                  <RotateCcw />
                </button>
                <button className="icon-btn" type="button" title="刷新数据" aria-label="刷新数据" onClick={() => void handleRefresh()} disabled={refreshing}>
                  <RefreshCw className={refreshing ? 'animate-spin' : ''} />
                </button>
              </div>
            </div>
          </header>

          <section className="metric-ribbon" aria-label="市场统计">
            <div className="metric-cell rise">
              <span className="metric-label">上涨行业</span>
              <div className="metric-value">{upIndustries}<small>个</small></div>
            </div>
            <div className="metric-cell fall">
              <span className="metric-label">下跌行业</span>
              <div className="metric-value">{downIndustries}<small>个</small></div>
            </div>
            <div className="metric-cell gold">
              <span className="metric-label">主力净流入</span>
              <div className="metric-value">{fmtYi(mainInflow)}</div>
            </div>
            <div className="metric-cell rise">
              <span className="metric-label">龙虎榜净买</span>
              <div className="metric-value">{fmtYi(hotMoneyNet)}</div>
            </div>
            <div className="metric-cell gold">
              <span className="metric-label">大宗成交</span>
              <div className="metric-value">{fmtYi(blockTradeAmount)}</div>
            </div>
            <div className="metric-cell">
              <span className="metric-label">覆盖标的</span>
              <div className="metric-value">{universe.toLocaleString()}<small>只</small></div>
            </div>
          </section>

          {message ? (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '5px 12px', borderBottom: '1px solid color-mix(in srgb, var(--gold) 25%, transparent)', background: 'color-mix(in srgb, var(--gold) 10%, transparent)', color: GOLD, fontSize: 'var(--ifx-font-caption)' }}>
              <CircleAlert size={12} />
              {message}
            </div>
          ) : null}

          <main className="workspace">
            {view === 'force' ? (
              <section className="view-panel force-view" aria-label="全维市场势力图">
                <div className="visual-stage" ref={stageRef}>
                  <svg
                    className="force-canvas-svg"
                    viewBox={`0 0 ${stageSize.width} ${stageSize.height}`}
                    preserveAspectRatio="xMidYMid meet"
                    role="img"
                    aria-label="全维市场势力图"
                    onMouseLeave={() => setHover(null)}
                  >
                    <defs>
                      <marker id="ifx-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="4" markerHeight="4" orient="auto-start-reverse">
                        <path d="M 0 0 L 10 5 L 0 10 z" fill={MUTED} />
                      </marker>
                      <filter id="ifx-glow" x="-80%" y="-80%" width="260%" height="260%">
                        <feGaussianBlur stdDeviation="4" result="blur" />
                        <feMerge><feMergeNode in="blur" /><feMergeNode in="SourceGraphic" /></feMerge>
                      </filter>
                    </defs>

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
                          const active = selection.kind === 'category' && selection.id === category.id;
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
                              <rect x={position.x + 24} y={position.y - 16} width={110} height={32} rx={5} fill={active ? 'var(--cyan-soft)' : 'var(--surface)'} stroke={color} strokeOpacity={active ? 1 : 0.3} />
                              <text x={position.x + 32} y={position.y - 2} fill="var(--text)" fontSize={12} fontWeight={600} fontFamily={SANS}>{category.label}</text>
                              <text x={position.x + 32} y={position.y + 12} fill="var(--muted)" fontSize={11} fontFamily={SANS}>{category.status}</text>
                            </g>
                          );
                        })
                      : null}

                    {industries.map((industry, index) => {
                      const position = industryPositions[index];
                      const change = toNumber(industry.metrics?.changePct) || 0;
                      const amount = toNumber(industry.metrics?.amountYi) || 0;
                      const radius = 7 + Math.min(9, amount / 420);
                      const selected = selection.kind === 'industry' && (selection.id === industry.code || (selectedIndustryRef?.level1.code === industry.code));
                      const dimmed = (focusIndustry && focusIndustry !== industry.code) ||
                        (flowFilter === 'inflow' && (toNumber(industry.metrics?.mainNetInflowYi) || change) <= 0) ||
                        (flowFilter === 'outflow' && (toNumber(industry.metrics?.mainNetInflowYi) || change) >= 0);
                      const leftSide = position.x < 86;
                      const rightSide = position.x > stageSize.width - 86;
                      const anchor = leftSide ? 'start' : rightSide ? 'end' : Math.cos(position.angle) >= 0 ? 'start' : 'end';
                      const labelX = leftSide ? position.x + radius + 5 : rightSide ? position.x - radius - 5 : position.x + Math.cos(position.angle) * (radius + 6);
                      const labelY = Math.max(14, Math.min(stageSize.height - 8, position.y + Math.sin(position.angle) * (radius + 6) + 3));
                      const showLabel = index < (isDesktop ? 9 : 5) || selected;
                      return (
                        <g
                          key={industry.code}
                          style={{ cursor: 'pointer', opacity: dimmed ? 0.2 : 1 }}
                          onClick={() => setSelection({ kind: 'industry', id: industry.code })}
                          onMouseEnter={() => setHover({ kind: 'industry', id: industry.code, x: position.x + radius, y: position.y })}
                        >
                          <circle
                            cx={position.x}
                            cy={position.y}
                            r={radius + (selected ? 4 : 0)}
                            fill={change > 0 ? 'var(--rise)' : change < 0 ? 'var(--fall)' : 'var(--flat)'}
                            fillOpacity={change === 0 ? 0.75 : 0.82}
                            stroke={selected ? 'var(--text)' : 'var(--line-strong)'}
                            strokeWidth={selected ? 1.8 : 0.8}
                          />
                          {showLabel ? (
                            <text x={labelX} y={labelY} textAnchor={anchor} fill={selected ? 'var(--text)' : 'var(--text-soft)'} fontSize={12} fontFamily={SANS}>
                              {shortName(industry.name)}
                            </text>
                          ) : null}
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
                          <text x={10} y={18} fill="var(--text)" fontSize={13} fontWeight={650} fontFamily={SANS}>{shortName(selectedStockName || liveQuote?.stockName || selectedStockCode, 14)}</text>
                          <text x={10} y={38} fill={directionColor} fontSize={13} fontFamily={MONO}>{price != null ? price.toFixed(2) : '--'} · {fmtPct(changePct)} · {directionLabel}</text>
                          <text x={10} y={58} fill={flow.positive ? 'var(--cyan)' : GOLD} fontSize={12} fontFamily={SANS}>资金{flowStateLabel} · {flow.label} {flow.value != null ? fmtYi(flow.value) : '--'}</text>
                          <text x={10} y={74} fill="var(--muted)" fontSize={12} fontFamily={SANS}>{isTrading ? 'UI 250ms · 行情 500ms' : '休市 · 最近快照'}</text>
                        </g>
                      </g>
                    ) : null}
                  </svg>

                  <div className="zone-label zone-up">
                    <span className="zone-arrow">↑</span>
                    <span>上涨区</span>
                    <strong>{upIndustries}</strong>
                  </div>
                  <div className="zone-label zone-down">
                    <span className="zone-arrow">↓</span>
                    <span>下跌区</span>
                    <strong>{downIndustries}</strong>
                  </div>
                  <div className="migration-label">
                    <span className="migration-line" />
                    资金迁移 · 净流出 → 净流入
                  </div>

                  <section className={`market-core ${dossier ? 'has-dossier' : ''}`} data-story-tone={story.tone}>
                    {dossier ? (
                      <div className="category-dossier">
                        <div className="dossier-head">
                          <div>
                            <span className="dossier-kicker">类别披露线索</span>
                            <strong>{dossier.title}</strong>
                            <small>{dossier.parent}</small>
                          </div>
                          <span className="dossier-ranking">{dossier.ranking}</span>
                          <button type="button" aria-label="关闭类别详情" onClick={() => setSelection({ kind: 'market', id: 'market' })}>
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
                    ) : (
                      <>
                        <div className="core-topline">
                          <span className="core-eyebrow"><i />全市场核心</span>
                          <span className="coverage-badge">覆盖 {Math.round(coveragePct)}%</span>
                        </div>
                        <div className="core-universe">
                          <strong>{universe.toLocaleString()}</strong>
                          <span>只标的</span>
                        </div>
                        <div className="breadth-track" aria-hidden="true">
                          <span className="breadth-up" style={{ width: `${universe ? (marketStats.up / universe) * 100 : 0}%` }} />
                          <span className="breadth-flat" style={{ width: `${universe ? (marketStats.flat / universe) * 100 : 0}%` }} />
                          <span className="breadth-down" style={{ width: `${universe ? (marketStats.down / universe) * 100 : 0}%` }} />
                        </div>
                        <div className="breadth-labels">
                          <span><b>{marketStats.up.toLocaleString()}</b> 上涨</span>
                          <span><b>{marketStats.flat.toLocaleString()}</b> 平盘</span>
                          <span><b>{marketStats.down.toLocaleString()}</b> 下跌</span>
                        </div>
                        <div className="core-metrics">
                          <div><span>总成交</span><strong>{fmtAmount(marketStats.totalAmount)}</strong></div>
                          <div><span>主力净流入</span><strong style={{ color: colorForTone(toneFor(mainInflow)) }}>{fmtYi(mainInflow)}</strong></div>
                          <div><span>等权涨跌</span><strong style={{ color: colorForTone(toneFor(marketStats.avgChange)) }}>{fmtPct(marketStats.avgChange)}</strong></div>
                          <div><span>申万覆盖</span><strong>{matchedCount} / {universe}</strong></div>
                        </div>
                        <div className="core-foot">
                          <span>{snapshot.tradeDate} 快照</span>
                          <span>{Math.max(0, universe - matchedCount)} 未归 · 板块归集</span>
                        </div>
                        <div className="market-story">
                          <div className="story-topline">
                            <span className="story-label">{story.label}</span>
                            <span className="story-counter">{storyMode + 1} / {storyModes.length}</span>
                          </div>
                          <div className="story-headline">{story.headline}</div>
                          <div className="story-value-row">
                            <strong className="story-value" data-tone={story.tone}>{story.value}</strong>
                            <span className="story-tag">{story.tag}</span>
                          </div>
                          <p className="story-summary">{story.summary}</p>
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
                          <div className="story-modes" aria-label="市场核心轮播">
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
                          <div className="story-timeline">
                            <span style={{ width: `${((storyMode + 1) / storyModes.length) * 100}%`, animationPlayState: paused ? 'paused' : 'running' }} />
                          </div>
                        </div>
                      </>
                    )}
                  </section>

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
                    <span>{isTrading ? 'LIVE' : 'SNAPSHOT'} · {snapshot.tradeDate}</span>
                    <span className="status-divider" />
                    <span>{isTrading ? `UI 250ms · ${latencyMs != null ? Math.min(latencyMs, 9999) : '--'}ms` : '休市快照'}</span>
                    <span className="status-divider" />
                    <span>{industries.length} 一级 / {subIndustryCount} 二级</span>
                  </div>
                  <div className="stage-legend">
                    <span><i className="legend-dot rise" />涨</span>
                    <span><i className="legend-dot fall" />跌</span>
                    <span><i className="legend-ring" />动能</span>
                    <span><i className="legend-area" />面积 ∝ 成交额</span>
                    <span className="legend-note">悬停查看行业 · 点击打开档案</span>
                  </div>
                </div>
                <section className="market-dock" data-story-tone={story.tone} aria-label="市场核心 Dock">
                  <div className="dock-topline">
                    <span className="story-label">{story.label}</span>
                    <span className="story-counter">{storyMode + 1} / {storyModes.length}</span>
                    <div className="story-modes" aria-label="市场核心轮播">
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
                    </div>
                    <p className="story-summary">{story.summary}</p>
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
                  <section className="current-stock-dock" data-testid="current-stock-dock">
                    <div className="stock-dock-head">
                      <span className="stock-live-dot" />
                      <strong>{selectedStockName || liveQuote?.stockName || selectedStockCode}</strong>
                      <span className="stock-dock-code">{selectedStockCode}</span>
                      <span className="stock-dock-industry">
                        {stockIndustryRef?.level2?.name || stockIndustryRef?.level1?.name || '未匹配申万行业'}
                      </span>
                      <span className="stock-dock-price">{price != null ? price.toFixed(2) : '--'}</span>
                      <span className="stock-dock-change" style={{ color: directionColor }}>{fmtPct(changePct)}</span>
                      <span className="stock-dock-direction" style={{ color: directionColor }}>{directionLabel}</span>
                      <span className="stock-dock-status">
                        {isTrading ? `实时 · ${latencyMs != null ? Math.min(latencyMs, 9999) : '--'}ms` : '休市快照'}
                      </span>
                    </div>
                    <div className="stock-dock-metrics">
                      <div>
                        <span>资金属性</span>
                        <strong style={{ color: flow.positive ? 'var(--cyan)' : GOLD }}>{flowStateLabel}</strong>
                        <small>{flow.label}</small>
                      </div>
                      <div>
                        <span>行业涨跌</span>
                        <strong style={{ color: colorForTone(toneFor(industryChange)) }}>{stockIndustryRef ? fmtPct(industryChange) : '--'}</strong>
                        <small>相对 {stockIndustryRef ? fmtPct(relativeStrength) : '--'}</small>
                      </div>
                      <div>
                        <span>行业排名</span>
                        <strong>{stockIndustryRef ? `#${industryRank} / ${industries.length}` : '--'}</strong>
                        <small>{stockIndustryRef ? `热度 #${heatRank}` : '未匹配'}</small>
                      </div>
                      <div>
                        <span>主力净流入</span>
                        <strong>{fmtYi(linkage.main.value)}</strong>
                        <small>{linkageSourceLabel(linkage.main.source)}</small>
                      </div>
                      <div>
                        <span>龙虎净买</span>
                        <strong>{fmtYi(linkage.hot.value)}</strong>
                        <small>{linkageSourceLabel(linkage.hot.source)} · {stockMetrics?.hotMoneyOnList ? '上榜' : '未上榜'}</small>
                      </div>
                      <div>
                        <span>融资余额</span>
                        <strong>{fmtAmount(linkage.margin.value)}</strong>
                        <small>{linkageSourceLabel(linkage.margin.source)} · 净买 {fmtYi(stockMetrics?.marginNetBuyYi)}</small>
                      </div>
                      <div>
                        <span>大宗成交</span>
                        <strong>{fmtYi(linkage.block.value)}</strong>
                        <small>{linkageSourceLabel(linkage.block.source)} · {stockMetrics?.blockTradePremiumPct != null ? `折溢 ${fmtPct(stockMetrics.blockTradePremiumPct)}` : '无折溢率'}</small>
                      </div>
                      <div>
                        <span>基本面 / 次日</span>
                        <strong>{fmtPlain(linkage.fundamental.value)}</strong>
                        <small>{linkageSourceLabel(linkage.fundamental.source)} · 次日 {fmtPlain(linkage.probability.value)}%</small>
                      </div>
                    </div>
                    <div className={`stock-linkage-line ${stockIndustryRef ? '' : 'is-warning'}`}>
                      <span>连动</span>
                      <b style={{ color: directionColor }}>{directionLabel}</b>
                      <b style={{ color: flow.positive ? 'var(--cyan)' : GOLD }}>资金{flowStateLabel}</b>
                      {stockIndustryRef ? (
                        <>
                          <span>行业 {stockIndustryRef.level1.name} · {fmtPct(industryChange)}</span>
                          <span>相对强弱 {fmtPct(relativeStrength)}</span>
                          <span>与中控台当前标的同步</span>
                        </>
                      ) : (
                        <span>当前标的未匹配 A 股申万行业；个股行情仍与中控台同步，行业连动暂不显示。</span>
                      )}
                    </div>
                  </section>
                ) : (
                  <section className="current-stock-dock is-empty" data-testid="current-stock-dock">
                    <div className="stock-dock-head">
                      <span className="stock-live-dot" />
                      <strong>中控台尚未选择个股</strong>
                      <span className="stock-dock-status">选择个股后，这里单独显示个股与行业的连动动态</span>
                    </div>
                  </section>
                )}
              </section>
            ) : (
              <section className="view-panel heatmap-view" aria-label="行业热力图">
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
            <span><Database size={12} />数据基准 {snapshot.tradeDate} · 全市场 {universe} 只 · 申万 2021 层级</span>
            <span>{snapshot.methodology || '参与主体 / 交易行为 / 异动 / 基本面 → 行业关联'}</span>
            <span>数据源 {availableSources}/{statusEntries.length} 可用 · 部分覆盖 {partialCategories} 项</span>
          </footer>
        </div>
      </div>
    </div>
  );
};

export default MarketForceMapPanel;
