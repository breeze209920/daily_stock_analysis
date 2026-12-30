import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { LayoutGrid, Network, RefreshCw, X } from 'lucide-react';

import { Tooltip } from '../common/Tooltip';
import { DataFreshnessBadge } from '../common/DataFreshnessBadge';
import { IndustryCapitalFlowGraph } from './IndustryCapitalFlowGraph';

import {
  industryHeatmapApi,
  type IndustryHeatmapData,
  type IndustryHeatmapItem,
} from '../../api/industryHeatmap';
import {
  industryFlowApi,
  type IndustryFlowData,
  type IndustryFlowPeriod,
} from '../../api/industryFlow';
import { uiText } from '../../i18n/translate';

/** 成分股下限口径：默认 ≥3 只，避免 1~2 只票的行业制造噪声；「全部」= 1 只。 */
const MEMBER_FILTERS: Array<{ value: number; label: string }> = [
  { value: 3, label: '≥3 只' },
  { value: 5, label: '≥5 只' },
  { value: 1, label: '全部行业' },
];

/**
 * 方块跨列数按「成交额排名」分档，而不是按绝对值分档。
 * 行业成交额分布极度右偏（头部行业上万亿、尾部只有几亿），绝对值分档会让
 * 除头部以外全部退化成 1 列，看不出大小差异；按排名分档能稳定拉开层次。
 */
const SPAN_BY_RANK = (rank: number): number => (rank < 6 ? 3 : rank < 18 ? 2 : 1);

function formatPct(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '--';
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;
}

function formatAmountYi(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '--';
  if (value >= 10000) return `${(value / 10000).toFixed(2)} 万亿`;
  return `${value.toFixed(0)} 亿`;
}

/** 中国红涨 / 绿跌；透明度随涨跌幅绝对值放大。 */
function tileColor(changePct: number): string {
  const intensity = Math.min(Math.abs(changePct) / 4, 1);
  const alpha = 0.34 + 0.6 * intensity;
  if (changePct > 0) return `rgba(229, 57, 53, ${alpha})`;
  if (changePct < 0) return `rgba(0, 137, 123, ${alpha})`;
  return 'rgba(128, 128, 128, 0.28)';
}

function tileTooltip(item: IndustryHeatmapItem): string {
  const lines = [
    item.name,
    `涨跌幅 ${formatPct(item.changePct)}（等权 ${item.memberCount} 只：涨 ${item.upCount} / 跌 ${item.downCount} / 平 ${item.flatCount}）`,
    `成交额 ${formatAmountYi(item.amountYi)}`,
  ];
  if (item.leader) lines.push(`领涨 ${item.leader.name} ${formatPct(item.leader.changePct)}`);
  if (item.laggard) lines.push(`领跌 ${item.laggard.name} ${formatPct(item.laggard.changePct)}`);
  return lines.join('\n');
}

const IndustryTile: React.FC<{
  item: IndustryHeatmapItem;
  span: number;
  selected: boolean;
  onSelect: (name: string) => void;
}> = ({ item, span, selected, onSelect }) => {
  const up = item.changePct > 0;
  // grid 定位必须落在 grid item 上，而 Tooltip 的触发器是 inline-flex、不能承担 gridColumn，
  // 故外层 div 只负责 grid 定位，视觉方块与其悬浮说明交给 Tooltip（替代原生 title）。
  return (
    <div className="min-w-0" style={{ gridColumn: `span ${span}` }}>
      <Tooltip content={tileTooltip(item)} className="h-full w-full">
        <button
          type="button"
          aria-pressed={selected}
          onClick={() => onSelect(item.name)}
          style={{ backgroundColor: tileColor(item.changePct) }}
          className={`relative flex h-full min-w-0 flex-col justify-center overflow-hidden rounded-lg border px-2 py-1 text-left transition-[transform,border-color,box-shadow] duration-200 hover:z-10 hover:scale-[1.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300 ${
            selected
              ? 'z-10 scale-[1.02] border-sky-200/90 shadow-[0_0_0_2px_rgba(125,211,252,0.42)]'
              : 'border-white/10'
          }`}
        >
          <div className="pointer-events-none absolute inset-0 bg-gradient-to-b from-white/10 to-transparent" />
          <span className="line-clamp-2 text-caption font-medium leading-tight text-white drop-shadow-md">
            {item.name}
          </span>
          <span className="mt-0.5 text-sm font-bold leading-none tracking-tight text-white drop-shadow-md">
            {up ? '+' : ''}
            {item.changePct.toFixed(2)}%
          </span>
          <span className="mt-0.5 truncate text-microToken leading-none text-white/85 drop-shadow-md">
            {item.memberCount} {uiText('auto.components.809')} {formatAmountYi(item.amountYi)}
          </span>
        </button>
      </Tooltip>
    </div>
  );
};

interface IndustryHeatmapPanelProps {
  /** 外部（测试）注入的初始口径；默认 ≥3 只。 */
  initialMinMembers?: number;
  /** 点势力图圆心「大盘」时交给上层打开大盘视图。 */
  onOpenMarket?: () => void;
}

/**
 * 全行业分类热力图：仓库日线全市场逐票行情按 stock_basic 行业等权聚合。
 *
 * 布局约定（与「板块方向」的等宽方块区分开，这里是一张真正的热力图）：
 * - 方块面积 ∝ 成交额（按成交额降序 + 跨列分档），所以行业位置逐日稳定，便于纵向对比；
 * - 方块颜色 = 行业等权涨跌幅（红涨绿跌，透明度随幅度放大）；
 * - 全部取数由组件内部完成，与「全善庄名单」一致，避免给 HomePage 增加取数分支。
 */
export const IndustryHeatmapPanel: React.FC<IndustryHeatmapPanelProps> = ({
  initialMinMembers = 3,
  onOpenMarket,
}) => {
  const [minMembers, setMinMembers] = useState(initialMinMembers);
  /** 势力图（申万两级，可展开收起）为主视图；热力图保留为并列视图。 */
  const [view, setView] = useState<'force' | 'grid'>('force');
  const [data, setData] = useState<IndustryHeatmapData | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  /** 动态资金流图的周期（今日 / 5日 / 20日） */
  const [period, setPeriod] = useState<IndustryFlowPeriod>('1d');
  const [forceData, setForceData] = useState<IndustryFlowData | null>(null);
  const [forceMessage, setForceMessage] = useState<string | null>(null);
  const [forceLoading, setForceLoading] = useState(false);
  const [selectedIndustryName, setSelectedIndustryName] = useState<string | null>(null);
  const heatmapRequestRef = useRef(0);
  const forceRequestRef = useRef(0);
  const hasHeatmapDataRef = useRef(false);
  const hasForceDataRef = useRef(false);

  const fetchData = useCallback(async (members: number) => {
    const requestId = ++heatmapRequestRef.current;
    setLoading(true);
    try {
      const response = await industryHeatmapApi.get(members);
      if (requestId !== heatmapRequestRef.current) return;
      if (!response.success || !response.data) {
        setMessage(response.message || '行业热力图数据不可用');
        return;
      }
      setData(response.data);
      hasHeatmapDataRef.current = true;
      setMessage(null);
    } catch {
      if (requestId === heatmapRequestRef.current) {
        setMessage(hasHeatmapDataRef.current ? '行业热力图刷新失败，继续显示上次数据' : '行业热力图加载失败');
      }
    } finally {
      if (requestId === heatmapRequestRef.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchData(minMembers);
  }, [fetchData, minMembers]);

  // 与个股栏分类 chip 保持同一份数据、同一刷新节奏（60s），避免两处红绿各算各的
  useEffect(() => {
    const timer = window.setInterval(() => { void fetchData(minMembers); }, 60_000);
    return () => window.clearInterval(timer);
  }, [fetchData, minMembers]);

  const fetchForce = useCallback(async (members: number, periodValue: IndustryFlowPeriod) => {
    const requestId = ++forceRequestRef.current;
    setForceLoading(true);
    try {
      const response = await industryFlowApi.get(periodValue, members);
      if (requestId !== forceRequestRef.current) return;
      if (!response.success || !response.data) {
        setForceMessage(response.message || '行业资金流数据不可用');
        return;
      }
      setForceData(response.data);
      hasForceDataRef.current = true;
      setForceMessage(null);
    } catch {
      if (requestId === forceRequestRef.current) {
        setForceMessage(hasForceDataRef.current ? '行业资金流刷新失败，继续显示上次数据' : '行业资金流加载失败');
      }
    } finally {
      if (requestId === forceRequestRef.current) setForceLoading(false);
    }
  }, []);

  // 资金流图按需取数：切到该视图才拉；15s 轮询，数据变了节点/流量平滑过渡
  useEffect(() => {
    if (view !== 'force') return undefined;
    void fetchForce(minMembers, period);
    const timer = window.setInterval(() => { void fetchForce(minMembers, period); }, 15_000);
    return () => window.clearInterval(timer);
  }, [view, minMembers, period, fetchForce]);

  const refreshActive = useCallback(() => {
    if (view === 'force') void fetchForce(minMembers, period);
    else void fetchData(minMembers);
  }, [view, minMembers, period, fetchForce, fetchData]);

  // 按成交额降序：行业位置逐日稳定，颜色变化才是「今天发生了什么」
  const industries = useMemo(
    () => [...(data?.industries ?? [])].sort((left, right) => right.amountYi - left.amountYi),
    [data],
  );

  const forceIndustries = forceData?.industries ?? [];
  const selectedIndustry = selectedIndustryName
    ? industries.find((item) => item.name === selectedIndustryName) ?? null
    : null;
  const forceStats = forceData?.stats;
  const gridStats = data?.stats;
  const activeStats = view === 'force' ? forceStats : gridStats;
  const badgeText = view === 'force'
    ? (forceStats ? `${forceStats.industryCount} 一级 · ${forceStats.subIndustryCount} 二级` : '--')
    : (gridStats ? `${gridStats.industryCount} 个行业` : '--');
  const activeTradeDate = (view === 'force' ? forceData?.tradeDate : data?.tradeDate) ?? '';
  const activeUniverse = (view === 'force' ? forceData?.universeSize : data?.universeSize) ?? 0;
  const refreshing = view === 'force' ? forceLoading : loading;

  return (
    <div
      id="industry-force-map-frame"
      data-testid="industry-heatmap-panel"
      className="overflow-hidden rounded-xl border border-border/40 bg-background/35"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/30 px-2.5 py-2 md:px-3 md:py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="flex h-6 w-6 items-center justify-center rounded-lg bg-sky-500/15 text-sky-500">
            {view === 'force' ? <Network className="h-3.5 w-3.5" /> : <LayoutGrid className="h-3.5 w-3.5" />}
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-bold text-foreground">
                {view === 'force' ? uiText('auto.components.798') : uiText('auto.components.810')}
              </span>
              <span className="rounded-full border border-sky-500/25 bg-sky-500/10 px-1.5 py-0.5 text-microToken font-semibold text-sky-500">
                {badgeText}
              </span>
              {activeTradeDate ? (
                <>
                  <span className="text-microToken text-muted-text">{uiText('auto.components.811')} {activeTradeDate}</span>
                  <DataFreshnessBadge date={activeTradeDate} testId="industry-heatmap-stale-badge" />
                </>
              ) : null}
            </div>
            <p className="text-caption text-muted-text">
              {view === 'force'
                ? `申万一级 → 二级两层层级 · 圆面积 ∝ 成交额 · 颜色 = 等权涨跌幅 · 全市场 ${activeUniverse} 只`
                : `方块面积 ∝ 成交额（按成交额排序） · 颜色 = 行业等权涨跌幅 · 全市场 ${activeUniverse} 只`}
            </p>
          </div>
        </div>
        <div className="no-scrollbar flex w-full shrink-0 flex-nowrap items-center justify-end gap-1 overflow-x-auto md:w-auto md:flex-wrap md:gap-1.5 md:overflow-visible">
          <div className="flex items-center rounded-full border border-border/50 bg-elevated p-0.5">
            {([
              { key: 'force' as const, label: '势力图', Icon: Network },
              { key: 'grid' as const, label: '热力图', Icon: LayoutGrid },
            ]).map(({ key, label, Icon }) => (
              <button
                key={key}
                type="button"
                onClick={() => setView(key)}
                aria-pressed={view === key}
                data-testid={`industry-view-${key}`}
                className={`flex h-5 items-center gap-1 rounded-full px-2 text-caption transition-colors ${
                  view === key
                    ? 'bg-sky-500/15 font-semibold text-sky-500'
                    : 'text-muted-text hover:text-foreground'
                }`}
              >
                <Icon className="h-3 w-3" />
                {label}
              </button>
            ))}
          </div>
          {MEMBER_FILTERS.map((filter) => (
            <button
              key={filter.value}
              type="button"
              onClick={() => setMinMembers(filter.value)}
              className={`flex h-6 items-center rounded-full border px-2 text-caption transition-colors ${
                minMembers === filter.value
                  ? 'border-sky-500/40 bg-sky-500/10 font-semibold text-sky-500'
                  : 'border-border/50 bg-elevated text-muted-text hover:text-foreground'
              }`}
            >
              {filter.label}
            </button>
          ))}
          <button
            type="button"
            onClick={refreshActive}
            disabled={refreshing}
            className="flex h-6 items-center gap-1 rounded-full border border-border/50 bg-elevated px-2 text-caption text-muted-text transition-colors hover:border-sky-500/40 hover:text-sky-500 disabled:opacity-50"
          >
            <RefreshCw className={`h-3 w-3 ${refreshing ? 'animate-spin' : ''}`} />
            {uiText('auto.components.547')}
          </button>
        </div>
      </div>

      {activeStats ? (
        <div className="flex flex-wrap items-center gap-1.5 border-b border-border/25 px-3 py-2 text-caption">
          {/* 语义色与个股栏分类 chip 对齐：danger=涨（红）、success=跌（绿），两处读同一种红绿 */}
          <span className="rounded-full border border-danger/30 bg-danger/10 px-2 py-0.5 font-semibold text-danger">
            {uiText('auto.components.812')} {activeStats.upIndustries}
          </span>
          <span className="rounded-full border border-success/30 bg-success/10 px-2 py-0.5 font-semibold text-success">
            {uiText('auto.components.813')} {activeStats.downIndustries}
          </span>
          <span className="rounded-full border border-border/45 bg-surface/40 px-2 py-0.5 text-muted-text">
            {uiText('auto.components.814')} <span className="font-mono">{formatPct(activeStats.avgChangePct)}</span>
          </span>
          <span className="rounded-full border border-border/45 bg-surface/40 px-2 py-0.5 text-muted-text">
            {uiText('auto.components.815')} <span className="font-mono">{formatPct(activeStats.medianChangePct)}</span>
          </span>
          <span className="rounded-full border border-border/45 bg-surface/40 px-2 py-0.5 text-muted-text">
            {uiText('auto.components.816')} <span className="font-mono">{formatAmountYi((view === 'force' ? forceData : data)?.totalAmountYi)}</span>
          </span>
          {(view === 'force' ? forceData?.unmatchedCount : data?.unmatchedCount) ? (
            <span className="text-microToken text-muted-text/80">
              {view === 'force'
                ? `未归行业 ${forceData?.unmatchedCount} 只（不在申万分类内）`
                : `未归行业 ${data?.unmatchedCount} 只（stock_basic 缺行业字段）`}
            </span>
          ) : null}
        </div>
      ) : null}

      {message && view === 'grid' && industries.length > 0 ? (
        <div className="border-b border-amber-500/20 bg-amber-500/10 px-3 py-1.5 text-caption text-amber-600">
          {message}
        </div>
      ) : null}
      {forceMessage && view === 'force' && forceIndustries.length > 0 ? (
        <div className="border-b border-amber-500/20 bg-amber-500/10 px-3 py-1.5 text-caption text-amber-600">
          {forceMessage}
        </div>
      ) : null}

      <div className="p-3">
        {view === 'force' ? (
          forceLoading && forceIndustries.length === 0 ? (
            <p className="py-6 text-center text-xs text-muted-text">{uiText('auto.components.817')}</p>
          ) : forceIndustries.length === 0 || !forceData ? (
            <p className="py-6 text-center text-xs text-muted-text">
              {forceMessage || uiText('auto.components.818')}
            </p>
          ) : (
            <IndustryCapitalFlowGraph
              data={forceData}
              period={period}
              onPeriodChange={setPeriod}
              onOpenMarket={onOpenMarket}
            />
          )
        ) : loading && industries.length === 0 ? (
          <p className="py-6 text-center text-xs text-muted-text">{uiText('auto.components.819')}</p>
        ) : industries.length === 0 ? (
          <p className="py-6 text-center text-xs text-muted-text">
            {message || uiText('auto.components.820')}
          </p>
        ) : (
          <>
            <div
              data-testid="industry-heatmap-grid"
              className="grid grid-flow-row-dense auto-rows-[62px] grid-cols-[repeat(auto-fill,minmax(96px,1fr))] gap-1.5"
            >
              {industries.map((item, rank) => (
                <IndustryTile
                  key={item.name}
                  item={item}
                  span={SPAN_BY_RANK(rank)}
                  selected={selectedIndustry?.name === item.name}
                  onSelect={(name) => setSelectedIndustryName((current) => current === name ? null : name)}
                />
              ))}
            </div>
            {selectedIndustry ? (
              <div
                data-testid="industry-heatmap-selection"
                className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 rounded-lg border border-border/40 bg-elevated/60 px-3 py-2 text-caption text-muted-text"
              >
                <span className="font-semibold text-foreground">{selectedIndustry.name}</span>
                <span>{uiText('auto.components.821')} {formatPct(selectedIndustry.changePct)}</span>
                <span>{uiText('auto.components.806')} {selectedIndustry.upCount} {uiText('auto.components.822')} {selectedIndustry.downCount} {uiText('auto.components.823')} {selectedIndustry.flatCount}</span>
                <span>{uiText('auto.components.695')} {formatAmountYi(selectedIndustry.amountYi)}</span>
                {selectedIndustry.leader ? (
                  <span>{uiText('auto.components.791')} {selectedIndustry.leader.name} {formatPct(selectedIndustry.leader.changePct)}</span>
                ) : null}
                {selectedIndustry.laggard ? (
                  <span>{uiText('auto.components.824')} {selectedIndustry.laggard.name} {formatPct(selectedIndustry.laggard.changePct)}</span>
                ) : null}
                <button
                  type="button"
                  onClick={() => setSelectedIndustryName(null)}
                  aria-label={uiText('auto.components.825')}
                  className="ml-auto rounded p-0.5 text-muted-text transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300"
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              </div>
            ) : null}
            <div className="mt-2.5 flex items-center gap-2 text-microToken text-muted-text">
              <span>{uiText('auto.components.826')}</span>
              <span
                className="h-1.5 w-28 rounded-full"
                style={{ background: 'linear-gradient(90deg, rgba(0,137,123,0.94), rgba(0,137,123,0.34), rgba(128,128,128,0.28), rgba(229,57,53,0.34), rgba(229,57,53,0.94))' }}
              />
              <span>{uiText('auto.components.827')}</span>
              <span className="ml-1">{uiText('auto.components.828')}</span>
            </div>
          </>
        )}
      </div>
    </div>
  );
};

export default IndustryHeatmapPanel;
