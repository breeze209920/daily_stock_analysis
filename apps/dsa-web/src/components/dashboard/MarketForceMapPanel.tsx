import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  ArrowLeftRight,
  BarChart3,
  CircleAlert,
  Database,
  Layers,
  Radio,
  RefreshCw,
  Users,
} from 'lucide-react';

import { useRealtimeQuote } from '../../hooks/useRealtimeQuote';
import { klineApi, type RealtimeQuote } from '../../api/kline';
import {
  marketForceMapApi,
  type MarketForceLayer,
  type MarketForceSnapshot,
  type MarketForceStockMetrics,
} from '../../api/marketForceMap';

const WIDTH = 1000;
const HEIGHT = 720;
const CENTER_X = 500;
const CENTER_Y = 360;
const CATEGORY_RADIUS = 150;
const INDUSTRY_RADIUS = 292;
const STOCK_OFFSET = 52;

const LAYER_META: Record<MarketForceLayer | 'all', { label: string; color: string; icon: React.ReactNode }> = {
  all: { label: '全维', color: '#7dd3fc', icon: <Layers className="h-3 w-3" /> },
  participant: { label: '参与主体', color: '#38bdf8', icon: <Users className="h-3 w-3" /> },
  transaction: { label: '交易行为', color: '#fbbf24', icon: <ArrowLeftRight className="h-3 w-3" /> },
  anomaly: { label: '异动联动', color: '#fb7185', icon: <Activity className="h-3 w-3" /> },
  fundamental: { label: '基本面', color: '#34d399', icon: <BarChart3 className="h-3 w-3" /> },
};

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

function fmtPlain(value: unknown, digits = 2): string {
  const number = toNumber(value);
  if (number == null) return '--';
  return number.toFixed(digits);
}

function shortName(value: string, limit = 6): string {
  return value.length > limit ? `${value.slice(0, limit)}…` : value;
}

function layerColor(layer: string): string {
  return LAYER_META[(layer as MarketForceLayer) || 'all']?.color ?? '#94a3b8';
}

function statusColor(available: boolean): string {
  return available ? '#34d399' : '#64748b';
}

function categoryPosition(index: number, total: number) {
  const angle = -Math.PI / 2 + (Math.PI * 2 * index) / Math.max(total, 1);
  return {
    angle,
    x: CENTER_X + Math.cos(angle) * CATEGORY_RADIUS,
    y: CENTER_Y + Math.sin(angle) * CATEGORY_RADIUS,
  };
}

function industryPosition(index: number, total: number) {
  const angle = -Math.PI / 2 + Math.PI / Math.max(total, 1) + (Math.PI * 2 * index) / Math.max(total, 1);
  return {
    angle,
    x: CENTER_X + Math.cos(angle) * INDUSTRY_RADIUS,
    y: CENTER_Y + Math.sin(angle) * INDUSTRY_RADIUS,
  };
}

const MetricRow: React.FC<{ label: string; value: React.ReactNode; tone?: 'up' | 'down' | 'muted' }> = ({
  label,
  value,
  tone = 'muted',
}) => (
  <div className="flex items-baseline justify-between gap-2">
    <span className="text-muted-text">{label}</span>
    <span
      className={`text-right font-mono ${
        tone === 'up' ? 'text-danger' : tone === 'down' ? 'text-success' : 'text-foreground'
      }`}
    >
      {value}
    </span>
  </div>
);

function scalarMetrics(metrics?: Record<string, unknown>): Array<[string, string]> {
  if (!metrics) return [];
  return Object.entries(metrics)
    .filter(([, value]) => ['number', 'string', 'boolean'].includes(typeof value))
    .slice(0, 8)
    .map(([key, value]) => [key, String(value)]);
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
  const [activeLayer, setActiveLayer] = useState<MarketForceLayer | 'all'>('all');
  const [selection, setSelection] = useState<Selection>({ kind: 'market', id: 'market' });
  const [hover, setHover] = useState<HoverState | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [tick, setTick] = useState(0);
  const [fastQuote, setFastQuote] = useState<RealtimeQuote | null>(null);
  const lastQuoteAtRef = useRef(0);
  const fastInFlightRef = useRef(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);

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
        // Keep the WebSocket quote when the fast snapshot is transiently unavailable.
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

  const stockMetrics: MarketForceStockMetrics | undefined = selectedStockCode
    ? snapshot?.stocks?.[selectedStockCode]
    : undefined;

  const stockIndustry = useMemo(() => {
    if (!snapshot || !selectedStockCode) return null;
    for (const level1 of snapshot.industries) {
      for (const level2 of level1.children || []) {
        if ((level2.members || []).includes(selectedStockCode)) {
          return { level1, level2 };
        }
      }
    }
    return null;
  }, [snapshot, selectedStockCode]);

  const categories = snapshot?.categories || [];
  const industries = snapshot?.industries || [];
  const categoryPositions = useMemo(
    () => categories.map((_, index) => categoryPosition(index, categories.length)),
    [categories],
  );
  const industryPositions = useMemo(
    () => industries.map((_, index) => industryPosition(index, industries.length)),
    [industries],
  );

  const industryPositionByCode = useMemo(() => {
    const map = new Map<string, { x: number; y: number; angle: number }>();
    industries.forEach((industry, index) => {
      map.set(industry.code, industryPositions[index]);
    });
    return map;
  }, [industries, industryPositions]);

  const stockPosition = useMemo(() => {
    if (!stockIndustry) return null;
    const position = industryPositionByCode.get(stockIndustry.level1.code);
    if (!position) return null;
    return {
      x: position.x + Math.cos(position.angle) * STOCK_OFFSET,
      y: position.y + Math.sin(position.angle) * STOCK_OFFSET,
    };
  }, [stockIndustry, industryPositionByCode]);

  const visibleEdges = useMemo(() => {
    const edges = snapshot?.edges || [];
    if (activeLayer === 'all') return edges;
    return edges.filter((edge) => edge.type === activeLayer);
  }, [snapshot?.edges, activeLayer]);

  const maxEdgeValue = useMemo(
    () => Math.max(1, ...visibleEdges.map((edge) => Math.abs(toNumber(edge.value) || 0))),
    [visibleEdges],
  );

  const changePct = toNumber(liveQuote?.changePct) ?? toNumber(stockMetrics?.changePct) ?? 0;
  const price = toNumber(liveQuote?.price);
  const directionLabel = changePct > 0 ? '上涨' : changePct < 0 ? '下跌' : '平盘';
  const directionColor = changePct > 0 ? '#f87171' : changePct < 0 ? '#34d399' : '#94a3b8';

  const flow = useMemo(() => {
    const candidates: Array<[string, unknown]> = [
      ['个股主力净流入', stockMetrics?.mainNetInflowYi],
      ['游资净买', stockMetrics?.hotMoneyNetBuyYi],
      ['机构净买', stockMetrics?.institutionNetBuyYi],
      ['融资净买入', stockMetrics?.marginNetBuyYi],
      ['行业主力净流入', stockIndustry?.level1.metrics?.mainNetInflowYi],
      ['行业融资余额变化', stockIndustry?.level1.metrics?.marginNetBuyYi],
    ];
    for (const [label, value] of candidates) {
      const number = toNumber(value);
      if (number != null && Math.abs(number) > 0.0001) {
        return { label, value: number, positive: number > 0 };
      }
    }
    return { label: '资金流向待接入', value: null, positive: true };
  }, [stockMetrics, stockIndustry]);
  const flowStateLabel = flow.value == null ? '待接入' : flow.positive ? '流入' : '流出';

  const latencyMs = lastQuoteAtRef.current ? Date.now() - lastQuoteAtRef.current : null;
  const isTrading = Boolean(liveQuote?.isTrading);
  const selectedCategory = selection.kind === 'category'
    ? categories.find((item) => item.id === selection.id) || null
    : null;
  const selectedIndustry = selection.kind === 'industry'
    ? industries.find((item) => item.code === selection.id) || null
    : null;
  const selectedStockCodeValue = selection.kind === 'stock' ? selection.id : null;
  const selectedStockMetrics = selectedStockCodeValue
    ? snapshot?.stocks?.[selectedStockCodeValue]
    : null;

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
      if (!category) return null;
      return (
        <div className="space-y-1">
          <div className="font-semibold">{category.label}</div>
          <div className="flex items-center gap-1 text-[9px] text-muted-text">
            <span className="h-1.5 w-1.5 rounded-full" style={{ background: statusColor(category.status !== 'unavailable') }} />
            {category.status}
          </div>
          {category.note ? <div className="max-w-[180px] text-[9px] text-muted-text">{category.note}</div> : null}
        </div>
      );
    }
    if (hover.kind === 'industry') {
      const industry = industries.find((item) => item.code === hover.id);
      if (!industry) return null;
      return (
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-2">
            <span className="font-semibold">{industry.name}</span>
            <span className="font-mono" style={{ color: (toNumber(industry.metrics?.changePct) || 0) >= 0 ? '#f87171' : '#34d399' }}>
              {fmtPct(industry.metrics?.changePct)}
            </span>
          </div>
          <div className="text-[9px] text-muted-text">
            {industry.metrics?.memberCount || 0} 只 · 成交 {fmtYi(industry.metrics?.amountYi)}
          </div>
          <div className="text-[9px] text-muted-text">
            主力 {fmtYi(industry.metrics?.mainNetInflowYi)} · 龙虎 {fmtYi(industry.metrics?.hotMoneyNetBuyYi)}
          </div>
        </div>
      );
    }
    if (hover.kind === 'stock' && selectedStockCode) {
      return (
        <div className="space-y-1">
          <div className="font-semibold">{selectedStockName || liveQuote?.stockName || selectedStockCode}</div>
          <div className="font-mono text-[10px]" style={{ color: directionColor }}>
            {price != null ? price.toFixed(2) : '--'} · {fmtPct(changePct)} · {directionLabel}
          </div>
          <div className="text-[9px] text-muted-text">
            资金{flowStateLabel} · {flow.label} {flow.value != null ? fmtYi(flow.value) : '--'}
          </div>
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
    price,
    changePct,
    directionColor,
    directionLabel,
    flow,
    flowStateLabel,
    isTrading,
  ]);

  return (
    <div
      className={`overflow-hidden rounded-xl border border-border/40 bg-[#060a10] ${className}`}
      data-testid="industry-force-map-frame"
      data-tick={tick}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/30 px-3 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-sky-500/15 text-sky-400">
            <Layers className="h-4 w-4" />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-bold text-foreground">全维市场势力图</span>
              {snapshot?.tradeDate ? (
                <span className="rounded-full border border-sky-500/25 bg-sky-500/10 px-1.5 py-0.5 text-[9px] text-sky-400">
                  {snapshot.tradeDate}
                </span>
              ) : null}
              <span className="flex items-center gap-1 text-[9px] text-emerald-400">
                <Radio className="h-2.5 w-2.5" />
                {isTrading ? '实时叠加' : '休市快照'}
                {isTrading && latencyMs != null ? ` · ${Math.min(latencyMs, 9999)}ms` : ''}
              </span>
            </div>
            <p className="text-[9px] text-muted-text">
              参与主体 → 交易行为 → 行业异动 → 个股基本面 · 当前浏览个股实时挂载
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1">
          {(Object.keys(LAYER_META) as Array<MarketForceLayer | 'all'>).map((key) => {
            const meta = LAYER_META[key];
            return (
              <button
                key={key}
                type="button"
                onClick={() => setActiveLayer(key)}
                className={`flex h-6 items-center gap-1 rounded-full border px-2 text-[9px] transition-colors ${
                  activeLayer === key
                    ? 'border-sky-500/40 bg-sky-500/10 font-semibold text-sky-300'
                    : 'border-border/50 bg-elevated text-muted-text hover:text-foreground'
                }`}
              >
                {meta.icon}
                {meta.label}
              </button>
            );
          })}
          <button
            type="button"
            onClick={() => void handleRefresh()}
            disabled={refreshing}
            className="flex h-6 items-center gap-1 rounded-full border border-border/50 bg-elevated px-2 text-[9px] text-muted-text hover:text-foreground disabled:opacity-50"
          >
            <RefreshCw className={`h-3 w-3 ${refreshing ? 'animate-spin' : ''}`} />
            刷新
          </button>
        </div>
      </div>

      {message ? (
        <div className="flex items-center gap-2 border-b border-amber-500/20 bg-amber-500/10 px-3 py-1.5 text-[10px] text-amber-400">
          <CircleAlert className="h-3 w-3" />
          {message}
        </div>
      ) : null}

      <div className="grid gap-2 p-2 xl:grid-cols-[minmax(0,1fr)_320px]">
        <div
          ref={wrapRef}
          className="relative min-h-[420px] overflow-hidden rounded-lg border border-border/30 bg-[radial-gradient(circle_at_50%_45%,rgba(14,116,144,0.16),transparent_55%)] sm:min-h-[520px] xl:min-h-[640px]"
        >
          {loading && !snapshot ? (
            <div className="flex h-full items-center justify-center text-xs text-muted-text">全维势力图加载中…</div>
          ) : !snapshot ? (
            <div className="flex h-full flex-col items-center justify-center gap-2 text-xs text-muted-text">
              <Database className="h-5 w-5" />
              暂无全维势力图快照
            </div>
          ) : (
            <svg
              viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
              preserveAspectRatio="xMidYMid meet"
              className="h-full w-full"
              role="img"
              aria-label="全维市场势力图"
              onMouseLeave={() => setHover(null)}
            >
              <defs>
                <marker id="force-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
                  <path d="M 0 0 L 10 5 L 0 10 z" fill="#64748b" />
                </marker>
                <filter id="stock-glow" x="-80%" y="-80%" width="260%" height="260%">
                  <feGaussianBlur stdDeviation="4" result="blur" />
                  <feMerge>
                    <feMergeNode in="blur" />
                    <feMergeNode in="SourceGraphic" />
                  </feMerge>
                </filter>
              </defs>

              <circle cx={CENTER_X} cy={CENTER_Y} r={CATEGORY_RADIUS} fill="none" stroke="rgba(148,163,184,0.12)" strokeDasharray="3 7" />
              <circle cx={CENTER_X} cy={CENTER_Y} r={INDUSTRY_RADIUS} fill="none" stroke="rgba(148,163,184,0.10)" strokeDasharray="2 8" />

              {visibleEdges.map((edge, index) => {
                const sourceIndex = categories.findIndex((item) => item.id === edge.source);
                const targetPosition = industryPositionByCode.get(edge.target);
                const sourcePosition = sourceIndex >= 0 ? categoryPositions[sourceIndex] : null;
                if (!sourcePosition || !targetPosition) return null;
                const value = Math.abs(toNumber(edge.value) || 0);
                const strength = Math.sqrt(value / maxEdgeValue);
                const controlX = (sourcePosition.x + targetPosition.x) / 2 + (targetPosition.y - sourcePosition.y) * 0.08;
                const controlY = (sourcePosition.y + targetPosition.y) / 2 - (targetPosition.x - sourcePosition.x) * 0.08;
                return (
                  <path
                    key={`${edge.source}-${edge.target}-${index}`}
                    d={`M ${sourcePosition.x} ${sourcePosition.y} Q ${controlX} ${controlY} ${targetPosition.x} ${targetPosition.y}`}
                    fill="none"
                    stroke={layerColor(edge.type)}
                    strokeOpacity={0.18 + strength * 0.42}
                    strokeWidth={0.8 + strength * 2.2}
                    strokeDasharray={edge.status === 'proxy' ? '4 4' : undefined}
                    markerEnd="url(#force-arrow)"
                  />
                );
              })}

              <circle cx={CENTER_X} cy={CENTER_Y} r={54} fill="rgba(8,47,73,0.82)" stroke="rgba(56,189,248,0.45)" strokeWidth={1.5} />
              <text x={CENTER_X} y={CENTER_Y - 5} textAnchor="middle" fill="#e2e8f0" fontSize={15} fontWeight={700}>
                A股市场
              </text>
              <text x={CENTER_X} y={CENTER_Y + 14} textAnchor="middle" fill="#94a3b8" fontSize={9}>
                {snapshot.center.metrics?.universe ? `${snapshot.center.metrics.universe} 只` : '全市场'}
              </text>

              {categories.map((category, index) => {
                const position = categoryPositions[index];
                const color = layerColor(category.layer);
                const active = selection.kind === 'category' && selection.id === category.id;
                return (
                  <g
                    key={category.id}
                    transform={`translate(${position.x - 48}, ${position.y - 16})`}
                    className="cursor-pointer"
                    onClick={() => setSelection({ kind: 'category', id: category.id })}
                    onMouseEnter={() => setHover({ kind: 'category', id: category.id, x: position.x, y: position.y })}
                  >
                    <rect
                      width={96}
                      height={32}
                      rx={8}
                      fill={active ? 'rgba(14,165,233,0.22)' : 'rgba(9,20,32,0.92)'}
                      stroke={active ? color : `${color}88`}
                      strokeWidth={active ? 1.8 : 1}
                    />
                    <circle cx={12} cy={16} r={3} fill={statusColor(category.status !== 'unavailable')} />
                    <text x={22} y={13} fill="#e2e8f0" fontSize={9.5} fontWeight={600}>
                      {category.label}
                    </text>
                    <text x={22} y={25} fill="#64748b" fontSize={7.5}>
                      {category.status}
                    </text>
                  </g>
                );
              })}

              {industries.map((industry, index) => {
                const position = industryPositions[index];
                const change = toNumber(industry.metrics?.changePct) || 0;
                const radius = 8 + Math.min(9, Math.max(0, toNumber(industry.metrics?.amountYi) || 0) / 420);
                const active = selection.kind === 'industry' && selection.id === industry.code;
                const showLabel = index < 13 || active;
                return (
                  <g
                    key={industry.code}
                    className="cursor-pointer"
                    onClick={() => setSelection({ kind: 'industry', id: industry.code })}
                    onMouseEnter={() => setHover({ kind: 'industry', id: industry.code, x: position.x, y: position.y })}
                  >
                    <circle
                      cx={position.x}
                      cy={position.y}
                      r={radius + (active ? 4 : 0)}
                      fill={change > 0 ? 'rgba(229,57,53,0.82)' : change < 0 ? 'rgba(0,137,123,0.82)' : 'rgba(100,116,139,0.75)'}
                      stroke={active ? '#f8fafc' : 'rgba(255,255,255,0.22)'}
                      strokeWidth={active ? 2 : 0.8}
                    />
                    {showLabel ? (
                      <text
                        x={position.x + Math.cos(position.angle) * (radius + 7)}
                        y={position.y + Math.sin(position.angle) * (radius + 7) + 3}
                        textAnchor={Math.cos(position.angle) >= 0 ? 'start' : 'end'}
                        fill="#cbd5e1"
                        fontSize={8.5}
                      >
                        {shortName(industry.name)}
                      </text>
                    ) : null}
                  </g>
                );
              })}

              {stockPosition && selectedStockCode ? (
                <g
                  className="cursor-pointer"
                  onClick={() => setSelection({ kind: 'stock', id: selectedStockCode })}
                  onMouseEnter={() => setHover({ kind: 'stock', id: selectedStockCode, x: stockPosition.x, y: stockPosition.y })}
                >
                  <line
                    x1={stockIndustry ? industryPositionByCode.get(stockIndustry.level1.code)?.x : stockPosition.x}
                    y1={stockIndustry ? industryPositionByCode.get(stockIndustry.level1.code)?.y : stockPosition.y}
                    x2={stockPosition.x}
                    y2={stockPosition.y}
                    stroke="rgba(56,189,248,0.55)"
                    strokeWidth={1.5}
                    strokeDasharray="3 3"
                  />
                  <circle
                    cx={stockPosition.x}
                    cy={stockPosition.y}
                    r={17}
                    fill="none"
                    stroke={flow.positive ? '#22d3ee' : '#fbbf24'}
                    strokeOpacity={0.35}
                    className="animate-ping"
                  />
                  <circle
                    cx={stockPosition.x}
                    cy={stockPosition.y}
                    r={10}
                    fill={directionColor}
                    stroke="#f8fafc"
                    strokeWidth={1.6}
                    filter="url(#stock-glow)"
                  />
                  <g
                    transform={`translate(${
                      Math.cos(Math.atan2(stockPosition.y - CENTER_Y, stockPosition.x - CENTER_X)) >= 0
                        ? stockPosition.x - 194
                        : stockPosition.x + 16
                    }, ${Math.max(8, Math.min(HEIGHT - 62, stockPosition.y - 28))})`}
                  >
                    <rect width={178} height={54} rx={7} fill="rgba(4,14,24,0.94)" stroke="rgba(56,189,248,0.38)" />
                    <text x={8} y={13} fill="#f8fafc" fontSize={9.5} fontWeight={700}>
                      {shortName(selectedStockName || liveQuote?.stockName || selectedStockCode, 12)}
                    </text>
                    <text x={8} y={26} fill={directionColor} fontSize={9}>
                      {price != null ? price.toFixed(2) : '--'} · {fmtPct(changePct)} · {directionLabel}
                    </text>
                    <text x={8} y={39} fill={flow.positive ? '#67e8f9' : '#fbbf24'} fontSize={7.8}>
                      资金{flowStateLabel} · {flow.label} {flow.value != null ? fmtYi(flow.value) : '--'}
                    </text>
                    <text x={8} y={49} fill="#64748b" fontSize={7.2}>
                      {isTrading ? 'UI 250ms · 行情 500ms' : '休市 · 最近快照'}
                    </text>
                  </g>
                </g>
              ) : null}
            </svg>
          )}

          {hover && hoverContent ? (
            <div
              className="pointer-events-none absolute z-20 w-56 rounded-md border border-border/60 bg-background/95 p-2 text-[10px] shadow-xl backdrop-blur"
              style={{
                left: Math.min(Math.max((hover.x / WIDTH) * (wrapRef.current?.clientWidth || WIDTH) + 10, 8), (wrapRef.current?.clientWidth || WIDTH) - 232),
                top: Math.min(Math.max((hover.y / HEIGHT) * (wrapRef.current?.clientHeight || HEIGHT) + 10, 8), (wrapRef.current?.clientHeight || HEIGHT) - 110),
              }}
            >
              {hoverContent}
            </div>
          ) : null}

          <div className="pointer-events-none absolute bottom-2 left-2 flex flex-wrap items-center gap-2 text-[8px] text-muted-text">
            <span className="flex items-center gap-1"><span className="h-1.5 w-1.5 rounded-full bg-red-400" />上涨</span>
            <span className="flex items-center gap-1"><span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />下跌</span>
            <span className="flex items-center gap-1"><span className="h-1.5 w-1.5 rounded-full bg-cyan-400" />资金流入</span>
            <span className="flex items-center gap-1"><span className="h-1.5 w-1.5 rounded-full bg-amber-400" />资金流出</span>
            <span>虚线 = 代理口径</span>
          </div>
        </div>

        <div className="min-h-0 space-y-2 overflow-y-auto rounded-lg border border-border/30 bg-background/40 p-2.5 xl:max-h-[640px]">
          <div className="flex items-center justify-between gap-2">
            <div className="text-xs font-semibold text-foreground">
              {selection.kind === 'market'
                ? '市场总览'
                : selection.kind === 'category'
                ? selectedCategory?.label || '参与主体'
                : selection.kind === 'industry'
                ? selectedIndustry?.name || '行业'
                : selectedStockName || selectedStockCodeValue || '个股'}
            </div>
            <span className="text-[9px] text-muted-text">{snapshot?.generatedAt?.replace('T', ' ').slice(0, 19)}</span>
          </div>

          {selection.kind === 'market' ? (
            <div className="space-y-1 text-[10px]">
              <MetricRow label="覆盖标的" value={`${snapshot?.center.metrics?.universe || 0} 只`} />
              <MetricRow label="龙虎榜个股" value={`${snapshot?.center.metrics?.hotMoneyStocks || 0} 只`} />
              <MetricRow label="大宗交易个股" value={`${snapshot?.center.metrics?.blockTradeStocks || 0} 只`} />
              <MetricRow label="两融个股" value={`${snapshot?.center.metrics?.marginStocks || 0} 只`} />
              <MetricRow label="高管变动个股" value={`${snapshot?.center.metrics?.executiveStocks || 0} 只`} />
              <div className="mt-2 rounded-md border border-sky-500/20 bg-sky-500/5 p-2 text-[9px] text-muted-text">
                点击外围节点查看参与主体、交易行为、异动和基本面；点击行业查看资金/两融/大宗/游资/机构/高管/业绩明细。
              </div>
            </div>
          ) : null}

          {selectedCategory ? (
            <div className="space-y-1 text-[10px]">
              <MetricRow label="状态" value={selectedCategory.status} />
              <MetricRow label="层级" value={selectedCategory.layer} />
              {selectedCategory.note ? (
                <p className="rounded-md border border-border/30 bg-elevated/50 p-2 text-[9px] leading-relaxed text-muted-text">
                  {selectedCategory.note}
                </p>
              ) : null}
              {scalarMetrics(selectedCategory.metrics).map(([key, value]) => (
                <MetricRow key={key} label={key} value={value} />
              ))}
            </div>
          ) : null}

          {selectedIndustry ? (
            <div className="space-y-1 text-[10px]">
              <MetricRow label="涨跌幅" value={fmtPct(selectedIndustry.metrics?.changePct)} tone={(toNumber(selectedIndustry.metrics?.changePct) || 0) >= 0 ? 'up' : 'down'} />
              <MetricRow label="成交额" value={fmtYi(selectedIndustry.metrics?.amountYi)} />
              <MetricRow label="主力净流入" value={fmtYi(selectedIndustry.metrics?.mainNetInflowYi)} tone={(toNumber(selectedIndustry.metrics?.mainNetInflowYi) || 0) >= 0 ? 'up' : 'down'} />
              <MetricRow label="融资余额" value={fmtYi(selectedIndustry.metrics?.marginBalanceYi)} />
              <MetricRow label="融资净买入" value={fmtYi(selectedIndustry.metrics?.marginNetBuyYi)} tone={(toNumber(selectedIndustry.metrics?.marginNetBuyYi) || 0) >= 0 ? 'up' : 'down'} />
              <MetricRow label="大宗成交" value={fmtYi(selectedIndustry.metrics?.blockTradeAmountYi)} />
              <MetricRow label="龙虎榜净买" value={fmtYi(selectedIndustry.metrics?.hotMoneyNetBuyYi)} tone={(toNumber(selectedIndustry.metrics?.hotMoneyNetBuyYi) || 0) >= 0 ? 'up' : 'down'} />
              <MetricRow label="机构净买" value={fmtYi(selectedIndustry.metrics?.institutionNetBuyYi)} tone={(toNumber(selectedIndustry.metrics?.institutionNetBuyYi) || 0) >= 0 ? 'up' : 'down'} />
              <MetricRow label="机构持仓" value={selectedIndustry.metrics?.institutionHoldingRatioPct != null ? `${fmtPlain(selectedIndustry.metrics.institutionHoldingRatioPct)}%` : '--'} />
              <MetricRow label="高管净变动" value={fmtYi(selectedIndustry.metrics?.executiveNetAmountYi)} tone={(toNumber(selectedIndustry.metrics?.executiveNetAmountYi) || 0) >= 0 ? 'up' : 'down'} />
              <MetricRow label="基本面评分" value={fmtPlain(selectedIndustry.metrics?.fundamentalScore)} />
              <MetricRow label="次日概率" value={selectedIndustry.metrics?.nextDayProbabilityPct != null ? `${fmtPlain(selectedIndustry.metrics.nextDayProbabilityPct)}%` : '--'} />
              <MetricRow label="涨停家数" value={selectedIndustry.metrics?.limitUpCount || 0} />
              <p className="pt-1 text-[8px] leading-relaxed text-muted-text/80">
                覆盖：主力 {selectedIndustry.metrics?.mainCapitalCoverage || 0} / 两融 {selectedIndustry.metrics?.marginCoverage || 0} / 机构 {selectedIndustry.metrics?.institutionCoverage || 0} / 基本面 {selectedIndustry.metrics?.fundamentalCoverage || 0}
              </p>
            </div>
          ) : null}

          {selectedStockCodeValue ? (
            <div className="space-y-1 text-[10px]">
              <MetricRow label="最新价" value={price != null ? price.toFixed(2) : '--'} />
              <MetricRow label="涨跌幅" value={fmtPct(changePct)} tone={changePct >= 0 ? 'up' : 'down'} />
              <MetricRow label="方向" value={directionLabel} tone={changePct >= 0 ? 'up' : 'down'} />
              <MetricRow label="资金属性" value={flowStateLabel} tone={flow.positive ? 'up' : 'down'} />
              <MetricRow label={flow.label} value={flow.value != null ? fmtYi(flow.value) : '--'} tone={flow.positive ? 'up' : 'down'} />
              <MetricRow label="所属行业" value={stockIndustry?.level2.name || stockIndustry?.level1.name || '未匹配'} />
              <MetricRow label="行业涨跌" value={fmtPct(stockIndustry?.level1.metrics?.changePct)} />
              <MetricRow label="主力净流入" value={fmtYi(selectedStockMetrics?.mainNetInflowYi)} />
              <MetricRow label="龙虎榜净买" value={fmtYi(selectedStockMetrics?.hotMoneyNetBuyYi)} />
              <MetricRow label="融资余额" value={fmtYi(selectedStockMetrics?.marginBalanceYi)} />
              <MetricRow label="大宗成交" value={fmtYi(selectedStockMetrics?.blockTradeAmountYi)} />
              <MetricRow label="基本面评分" value={fmtPlain(selectedStockMetrics?.fundamentalScore)} />
              <MetricRow
                label={isTrading ? '行情延迟' : '行情状态'}
                value={isTrading && latencyMs != null ? `${Math.min(latencyMs, 9999)}ms` : '休市快照'}
              />
            </div>
          ) : null}

          <div className="mt-2 border-t border-border/30 pt-2">
            <div className="mb-1 flex items-center gap-1 text-[9px] font-semibold text-muted-text">
              <Database className="h-3 w-3" />
              数据源
            </div>
            <div className="space-y-1">
              {Object.entries(snapshot?.dataSources || {}).slice(0, 14).map(([key, value]) => {
                const available = Boolean(value?.available);
                const note = typeof value?.note === 'string' ? value.note : '';
                const coverage = toNumber(value?.coverage ?? value?.rows);
                return (
                  <div key={key} className="flex items-start gap-1.5 text-[8.5px] leading-relaxed">
                    <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: statusColor(available) }} />
                    <span className="min-w-0 flex-1">
                      <span className={available ? 'text-foreground' : 'text-muted-text'}>{key}</span>
                      {coverage != null ? <span className="ml-1 text-muted-text">({coverage})</span> : null}
                      {note ? <span className="block truncate text-muted-text/80">{note}</span> : null}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default MarketForceMapPanel;
