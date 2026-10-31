import React, { useEffect, useMemo, useState } from 'react';
import useSWR from 'swr';
import {
  Activity,
  AlertTriangle,
  ArrowUpRight,
  BarChart3,
  ChevronDown,
  ChevronUp,
  Flame,
  Gauge,
  Radar,
  RefreshCw,
  Sparkles,
} from 'lucide-react';
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { marketQuantApi, type MarketQuantOverview, type MarketQuantStock } from '../../api/marketQuant';
import { shortTermReviewApi, type BoardStock } from '../../api/shortTermReview';
import { inlineScoreToItem } from '../../api/jiayiScore';
import { Button, Tooltip as UiTooltip } from '../common';
import { JiayiPredictionLine, JiayiRoeCell, JiayiScoreCard } from '../common/JiayiScoreCard';
import { formatAmountScale, formatDateTimeIntl, formatNumber as formatNumberShared } from '../../utils/format';
import { BOARD_LADDER_EXPANDED_KEY, readPersistedFlag, writePersistedFlag } from '../../utils/persistedFlag';
import { uiText } from '../../i18n/translate';

type RankingKey = keyof MarketQuantOverview['rankings'];
type PricePreset = 'all' | 'custom' | 'under5' | '5to10' | '10to20' | '20to50' | '50to100' | 'over100';
/** 打板个股筛选维度：全部 / 连板 / 首板 / 炸板回封 */
type BoardFilter = 'all' | 'continuous' | 'first' | 'resealed';

const BOARD_FILTERS: Array<{ key: BoardFilter; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'continuous', label: '连板' },
  { key: 'first', label: '首板' },
  { key: 'resealed', label: '炸板回封' },
];

/** 潜力分档位配色：高 / 中 / 低 */
const promoteClass = (level: string) =>
  level === '高' ? 'text-red-500' : level === '中' ? 'text-amber-500' : 'text-muted-text';

/** 涨停概率配色：≥60 偏强 / 30~60 中性 / <30 偏弱 */
const limitUpProbClass = (value: number | null | undefined) =>
  value == null
    ? 'text-muted-text'
    : value >= 60
      ? 'text-red-500'
      : value >= 30
        ? 'text-amber-500'
        : 'text-emerald-500';

interface MarketQuantPanelProps {
  onSelectStock?: (code: string) => void;
}

const RANKING_OPTIONS: Array<{ key: RankingKey; label: string; metricLabel: string }> = [
  { key: 'strictOpportunity', label: '严格机会', metricLabel: '价值分' },
  { key: 'overnightValue', label: '隔日价值', metricLabel: '价值分' },
  { key: 'nextDayProbability', label: '次日冲高', metricLabel: '冲高概率' },
  { key: 'pctChange', label: '当日涨幅', metricLabel: '涨跌幅' },
  { key: 'volume', label: '成交量', metricLabel: '成交量' },
  { key: 'amplitude', label: '振幅', metricLabel: '振幅' },
];

const PRICE_PRESETS: Array<{
  key: PricePreset;
  label: string;
  minPrice?: number;
  maxPrice?: number;
}> = [
  { key: 'all', label: '全部价格' },
  { key: 'custom', label: '自定义' },
  { key: 'under5', label: '5 元以下', maxPrice: 5 },
  { key: '5to10', label: '5–10 元', minPrice: 5, maxPrice: 10 },
  { key: '10to20', label: '10–20 元', minPrice: 10, maxPrice: 20 },
  { key: '20to50', label: '20–50 元', minPrice: 20, maxPrice: 50 },
  { key: '50to100', label: '50–100 元', minPrice: 50, maxPrice: 100 },
  { key: 'over100', label: '100 元以上', minPrice: 100 },
];

const RISK_STYLE: Record<string, string> = {
  低: 'bg-emerald-500/12 text-emerald-500',
  中: 'bg-amber-500/12 text-amber-500',
  高: 'bg-red-500/12 text-red-500',
};

const REFRESH_STAGE_LABELS: Record<string, string> = {
  checking_warehouse: '检查数据仓',
  refreshing_warehouse: '更新全市场日线',
  computing_quant: '重算量化榜单',
};

const formatNumber = (value: number | null | undefined, digits = 2, suffix = '') =>
  formatNumberShared(value, digits, { empty: '--', suffix });

const formatVolume = (value: number | null | undefined) =>
  formatAmountScale(value, { empty: '--', bigDigits: 2, smallDigits: 1, unitDigits: 0 });

const MiniSparkline: React.FC<{ points: MarketQuantStock['priceHistory']; positive: boolean }> = ({
  points,
  positive,
}) => {
  const values = (points || []).map((point) => point.close).filter((value): value is number => Number.isFinite(value));
  if (values.length < 2) {
    return <div className="h-6 w-16 rounded bg-muted/30" aria-hidden="true" />;
  }
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = max - min || 1;
  const path = values
    .map((value, index) => {
      const x = (index / (values.length - 1)) * 64;
      const y = 24 - ((value - min) / range) * 22;
      return `${x},${y}`;
    })
    .join(' ');
  const color = positive ? '#ef4444' : '#10b981';
  return (
    <svg width="64" height="26" viewBox="0 0 64 26" aria-hidden="true" className="overflow-visible">
      <polyline
        points={path}
        fill="none"
        stroke={color}
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
};

function metricText(stock: MarketQuantStock, ranking: RankingKey) {
  if (ranking === 'strictOpportunity' || ranking === 'overnightValue') return formatNumber(stock.nextDayValueScore, 1);
  if (ranking === 'nextDayProbability') return formatNumber(stock.nextDayProbabilityPct, 1, '%');
  if (ranking === 'pctChange') return formatNumber(stock.changePct, 2, '%');
  if (ranking === 'volume') return formatVolume(stock.volume);
  return formatNumber(stock.amplitudePct, 2, '%');
}

function metricClass(stock: MarketQuantStock, ranking: RankingKey) {
  if (ranking === 'pctChange') {
    return (stock.changePct ?? 0) >= 0 ? 'text-red-500' : 'text-emerald-500';
  }
  if (ranking === 'nextDayProbability') {
    return (stock.nextDayProbabilityPct ?? 0) >= 50 ? 'text-red-500' : 'text-emerald-500';
  }
  return 'text-foreground';
}

export const MarketQuantPanel: React.FC<MarketQuantPanelProps> = ({ onSelectStock }) => {
  // 默认条数由 5 改为 10：老 key 在挂载时就会被写入、无法与「用户显式选择」区分，
  // 因此换版本化 key，让旧值一次性失效、新默认真正生效（用户的显式选择仍会正常持久化）。
  const [topN, setTopN] = useState(() => {
    if (typeof window === 'undefined') return 10;
    const stored = Number(window.localStorage.getItem('dsa_market_quant_top_n_v2'));
    return [3, 5, 10, 20].includes(stored) ? stored : 10;
  });
  const [ranking, setRanking] = useState<RankingKey>('overnightValue');
  const [pricePreset, setPricePreset] = useState<PricePreset>(() => {
    if (typeof window === 'undefined') return 'all';
    const stored = window.localStorage.getItem('dsa_market_quant_price_preset') as PricePreset | null;
    return PRICE_PRESETS.some((item) => item.key === stored) ? stored as PricePreset : 'all';
  });
  // 自定义价格区间输入：input 立即响应；debounce 后再传给 SWR 避免每次按键触发请求
  const [customMinInput, setCustomMinInput] = useState<string>(() => {
    if (typeof window === 'undefined') return '';
    return window.localStorage.getItem('dsa_market_quant_custom_min') || '';
  });
  const [customMaxInput, setCustomMaxInput] = useState<string>(() => {
    if (typeof window === 'undefined') return '';
    return window.localStorage.getItem('dsa_market_quant_custom_max') || '';
  });
  const [customMinPrice, setCustomMinPrice] = useState<string>(customMinInput);
  const [customMaxPrice, setCustomMaxPrice] = useState<string>(customMaxInput);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [refreshStage, setRefreshStage] = useState('');

  useEffect(() => {
    window.localStorage.setItem('dsa_market_quant_top_n_v2', String(topN));
  }, [topN]);

  useEffect(() => {
    window.localStorage.setItem('dsa_market_quant_price_preset', pricePreset);
  }, [pricePreset]);

  useEffect(() => {
    window.localStorage.setItem('dsa_market_quant_custom_min', customMinInput);
  }, [customMinInput]);

  useEffect(() => {
    window.localStorage.setItem('dsa_market_quant_custom_max', customMaxInput);
  }, [customMaxInput]);

  // 输入 debounce：用户停止输入 400ms 后才把值同步给 SWR 触发请求
  useEffect(() => {
    const t = window.setTimeout(() => setCustomMinPrice(customMinInput), 400);
    return () => window.clearTimeout(t);
  }, [customMinInput]);

  useEffect(() => {
    const t = window.setTimeout(() => setCustomMaxPrice(customMaxInput), 400);
    return () => window.clearTimeout(t);
  }, [customMaxInput]);

  const priceOption = useMemo(() => {
    if (pricePreset === 'custom') {
      const min = customMinPrice !== '' && Number.isFinite(Number(customMinPrice)) ? Number(customMinPrice) : undefined;
      const max = customMaxPrice !== '' && Number.isFinite(Number(customMaxPrice)) ? Number(customMaxPrice) : undefined;
      const minLabel = min != null ? String(min) : '0';
      const maxLabel = max != null ? String(max) : '∞';
      return { key: 'custom' as const, label: `自定义 ${minLabel}~${maxLabel} 元`, minPrice: min, maxPrice: max };
    }
    return PRICE_PRESETS.find((item) => item.key === pricePreset) ?? PRICE_PRESETS[0];
  }, [pricePreset, customMinPrice, customMaxPrice]);

  const { data, error, isLoading, mutate } = useSWR(
    ['market-quant-overview', topN, priceOption.minPrice, priceOption.maxPrice],
    () => marketQuantApi.getOverview(topN, false, priceOption.minPrice, priceOption.maxPrice),
    {
      refreshInterval: 15 * 60 * 1000,
      revalidateOnFocus: false,
    },
  );

  const activeRanking = useMemo(() => data?.rankings?.[ranking] ?? [], [data, ranking]);
  const option = RANKING_OPTIONS.find((item) => item.key === ranking) ?? RANKING_OPTIONS[0];

  // ── 打板个股（连板梯队）：数据源东财涨停池，连板数 ≥ 2 ─────────────
  // 该接口需实时抓取涨停池，成本高于量化雷达快照；每 5 分钟刷新一次，
  // 让综合评分/预测四价随后台评分快照一起更新（数据时间见 compositeMeta.generatedAt）。
  const { data: ladder } = useSWR(
    'short-term-limit-up-ladder',
    () => shortTermReviewApi.getLimitUpLadder(),
    { refreshInterval: 5 * 60 * 1000, revalidateOnFocus: false, dedupingInterval: 5 * 60 * 1000 },
  );
  const boardStocks: BoardStock[] = ladder?.boardStocks ?? [];
  const ladderEntries = useMemo(
    () =>
      Object.entries(ladder?.ladder ?? {})
        .map(([board, count]) => ({ board: Number(board), count }))
        .sort((a, b) => a.board - b.board),
    [ladder],
  );
  const [boardFilter, setBoardFilter] = useState<BoardFilter>('all');
  // 打板梯队默认只露 4~5 行（超长会顶掉下方内容），可滚动查看，也可一键展开全部；偏好持久化。
  const [boardExpanded, setBoardExpanded] = useState(() => readPersistedFlag(BOARD_LADDER_EXPANDED_KEY, false));
  const toggleBoardExpanded = () => {
    setBoardExpanded((prev) => {
      writePersistedFlag(BOARD_LADDER_EXPANDED_KEY, !prev);
      return !prev;
    });
  };
  const filteredBoardStocks = useMemo(() => {
    if (boardFilter === 'first') return boardStocks.filter((s) => s.boardCount === 1);
    if (boardFilter === 'continuous') return boardStocks.filter((s) => s.boardCount >= 2);
    if (boardFilter === 'resealed') return boardStocks.filter((s) => s.resealed);
    return boardStocks;
  }, [boardStocks, boardFilter]);

  const refresh = async () => {
    setIsRefreshing(true);
    setRefreshStage('checking_warehouse');
    try {
      await marketQuantApi.refresh();
      const startedAt = Date.now();
      const timeoutMs = 45 * 60 * 1000;
      let lastObservedTradeDate = data?.tradeDate;
      while (Date.now() - startedAt < timeoutMs) {
        await new Promise((resolve) => window.setTimeout(resolve, 2000));
        const status = await marketQuantApi.status();
        setRefreshStage(status.refreshing ? status.stage || 'computing_quant' : '');
        if (status.tradeDate && status.tradeDate !== lastObservedTradeDate) {
          lastObservedTradeDate = status.tradeDate;
          await mutate();
        }
        if (!status.refreshing) break;
      }
      await mutate();
    } finally {
      setRefreshStage('');
      setIsRefreshing(false);
    }
  };

  if (isLoading && !data) {
    return (
      <div className="rounded-xl border border-border/60 bg-background/60 p-4">
        <div className="flex items-center gap-2 text-sm text-secondary-text">
          <RefreshCw className="h-4 w-4 animate-spin" />
          {uiText('auto.components.949')}
        </div>
      </div>
    );
  }

  if (error || !data?.success) {
    return (
      <div className="rounded-xl border border-danger/30 bg-danger/5 p-4 text-sm text-danger">
        {uiText('auto.components.950')}{data?.error || (error instanceof Error ? error.message : uiText('auto.components.951'))}
      </div>
    );
  }

  const modelAccuracy = data.model?.evaluation?.hitAccuracy;
  const dataStale = data.dataStaleDays ?? 0;
  const standard = data.dataStandard;

  return (
    <section className="overflow-hidden rounded-xl border border-border/60 bg-background/65">
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-border/50 px-2.5 py-2 md:gap-3 md:px-4 md:py-3">
        <div className="flex min-w-0 items-start gap-3">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/12 text-primary">
            <Radar className="h-4.5 w-4.5" />
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-semibold text-foreground">{uiText('auto.components.952')}</h3>
              <span className="rounded bg-primary/10 px-1.5 py-0.5 text-[10px] font-medium text-primary">
                {uiText('auto.components.953')}
              </span>
              <span className="rounded bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-medium text-emerald-500">
                {uiText('auto.components.954')} {standard?.strictOpportunityCount ?? 0}
              </span>
              {dataStale > 3 ? (
                <span className="rounded bg-amber-500/12 px-1.5 py-0.5 text-[10px] text-amber-500">
                  {uiText('auto.components.955')} {dataStale} {uiText('auto.components.313')}
                </span>
              ) : null}
            </div>
            <p className="mt-0.5 text-xs text-secondary-text">
              {uiText('auto.components.956')} {data.universeSize ?? 0} {uiText('auto.components.957')} {data.tradeDate ?? '--'} {uiText('auto.components.958')} {data.targetTradeDate ?? '--'}
              {pricePreset !== 'all' ? ` · ${priceOption.label} · 命中 ${data.priceFilter?.matched ?? 0} 只` : ''}
              {modelAccuracy != null ? ` · 留出集冲高命中率 ${(modelAccuracy * 100).toFixed(1)}%` : ''}
              {standard?.qualityPassRatioPct != null ? ` · 数据质量通过率 ${standard.qualityPassRatioPct.toFixed(1)}%` : ''}
            </p>
          </div>
        </div>
        <div className="no-scrollbar flex w-full shrink-0 flex-nowrap items-center justify-end gap-1 overflow-x-auto md:w-auto md:flex-wrap md:gap-1.5 md:overflow-visible">
          <select
            value={pricePreset}
            onChange={(event) => setPricePreset(event.target.value as PricePreset)}
            className="h-8 rounded-md border border-border/60 bg-background px-1.5 text-xs text-foreground outline-none focus:border-primary/50"
            aria-label={uiText('auto.components.959')}
          >
            {PRICE_PRESETS.map((item) => (
              <option key={item.key} value={item.key}>{item.label}</option>
            ))}
          </select>
          {pricePreset === 'custom' && (
            <div className="flex items-center gap-1">
              <input
                type="number"
                inputMode="decimal"
                min="0"
                step="0.1"
                value={customMinInput}
                onChange={(event) => setCustomMinInput(event.target.value)}
                placeholder={uiText('auto.components.269')}
                aria-label={uiText('auto.components.960')}
                className="h-8 w-14 rounded-md border border-border/60 bg-background px-1.5 text-xs text-foreground outline-none focus:border-primary/50"
              />
              <span className="text-xs text-secondary-text">~</span>
              <input
                type="number"
                inputMode="decimal"
                min="0"
                step="0.1"
                value={customMaxInput}
                onChange={(event) => setCustomMaxInput(event.target.value)}
                placeholder={uiText('auto.components.268')}
                aria-label={uiText('auto.components.961')}
                className="h-8 w-14 rounded-md border border-border/60 bg-background px-1.5 text-xs text-foreground outline-none focus:border-primary/50"
              />
            </div>
          )}
          <select
            value={topN}
            onChange={(event) => setTopN(Number(event.target.value))}
            className="h-8 rounded-md border border-border/60 bg-background px-1.5 text-xs text-foreground outline-none focus:border-primary/50"
            aria-label={uiText('auto.components.962')}
          >
            {[3, 5, 10, 20].map((value) => (
              <option key={value} value={value}>TOP {value}</option>
            ))}
          </select>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => void refresh()}
            isLoading={isRefreshing}
            className="h-8 px-2.5"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">
              {refreshStage ? REFRESH_STAGE_LABELS[refreshStage] || refreshStage : uiText('auto.components.547')}
            </span>
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-px border-b border-border/50 bg-border/40 md:grid-cols-4">
        {[
          { label: '市场情绪', value: data.market?.sentimentLabel || '--', hint: `${formatNumber(data.market?.sentimentScore, 1)} 分`, icon: Gauge },
          { label: '上涨家数', value: `${data.market?.upCount ?? 0} / ${data.market?.downCount ?? 0}`, hint: `上涨宽度 ${formatNumber(data.market?.upRatioPct, 1, '%')}`, icon: Activity },
          { label: '全市场成交额', value: `${formatNumber(data.market?.totalAmountYi, 0, ' ' + uiText('auto.components.237'))}`, hint: `均涨跌 ${formatNumber(data.market?.avgChangePct, 2, '%')}`, icon: BarChart3 },
          {
            label: '严格机会',
            value: `${standard?.strictOpportunityCount ?? 0}`,
            hint: `候选率 ${formatNumber(standard?.strictOpportunityRatioPct, 2, '%')}`,
            icon: Sparkles,
          },
        ].map(({ label, value, hint, icon: Icon }) => (
          <div key={label} className="bg-background/80 px-3 py-2">
            <div className="flex items-center gap-1.5 text-[11px] text-muted-text">
              <Icon className="h-3.5 w-3.5" />
              {label}
            </div>
            <div className="mt-1 text-sm font-semibold text-foreground">{value}</div>
            <div className="mt-0.5 text-[10px] text-muted-text">{hint}</div>
          </div>
        ))}
      </div>

      <div className="grid gap-0 xl:grid-cols-[minmax(0,1fr)_280px]">
        <div className="min-w-0 border-b border-border/50 xl:border-b-0 xl:border-r">
          <div className="flex flex-wrap items-center justify-between gap-1.5 px-3 py-2">
            <div>
              <div className="text-sm font-semibold text-foreground">
                {ranking === 'strictOpportunity'
                  ? uiText('auto.components.963')
                  : ranking === 'overnightValue'
                    ? uiText('auto.components.964')
                    : `${option.label} TOP ${topN}`}
              </div>
              <div className="mt-0.5 text-[11px] text-muted-text">
                {ranking === 'strictOpportunity'
                  ? uiText('auto.components.965')
                  : ranking === 'overnightValue'
                    ? uiText('auto.components.966')
                    : `按${option.metricLabel}排序，点击股票可查看个股分析`}
              </div>
            </div>
            <div className="flex flex-wrap gap-1">
              {RANKING_OPTIONS.map((item) => (
                <button
                  key={item.key}
                  type="button"
                  onClick={() => setRanking(item.key)}
                  className={`rounded-md px-1.5 py-0.5 text-[11px] transition-colors ${
                    ranking === item.key
                      ? 'bg-primary/15 text-primary ring-1 ring-primary/30'
                      : 'text-secondary-text hover:bg-hover hover:text-foreground'
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>
          </div>

          {activeRanking.length === 0 ? (
            <div className="flex flex-col items-center gap-2 border-t border-border/40 px-3 py-8 text-center sm:px-4">
              <Sparkles className="h-5 w-5 text-muted-text/70" />
              <div className="text-xs font-medium text-foreground">
                {ranking === 'strictOpportunity' ? uiText('auto.components.967') : uiText('auto.components.968')}
              </div>
              <p className="max-w-sm text-[11px] leading-relaxed text-muted-text">
                {ranking === 'strictOpportunity'
                  ? uiText('auto.components.969')
                  : uiText('auto.components.970')}
              </p>
              <div className="mt-1 flex flex-wrap justify-center gap-2">
                {ranking === 'strictOpportunity' ? (
                  <button
                    type="button"
                    onClick={() => setRanking('overnightValue')}
                    className="rounded-md bg-primary/15 px-2.5 py-1 text-[11px] font-medium text-primary ring-1 ring-primary/30 transition-colors hover:bg-primary/25"
                  >
                    {uiText('auto.components.971')}
                  </button>
                ) : null}
                {pricePreset !== 'all' ? (
                  <button
                    type="button"
                    onClick={() => setPricePreset('all')}
                    className="rounded-md border border-border/60 px-2.5 py-1 text-[11px] text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
                  >
                    {uiText('auto.components.972')}
                  </button>
                ) : null}
              </div>
            </div>
          ) : (
          <div className="overflow-x-auto border-t border-border/40">
            <table className="w-full table-fixed text-left text-xs">
              <colgroup>
                <col className="w-[36px]" />
                <col className="w-[108px]" />
                <col className="w-[78px]" />
                <col className="w-[92px]" />
                <col className="w-[100px]" />
                <col className="w-[80px]" />
                <col className="w-[74px]" />
                <col className="w-[78px]" />
              </colgroup>
              <thead className="bg-surface/35 text-[10px] text-muted-text">
                <tr>
                  <th className="px-2 py-1.5 font-medium">#</th>
                  <th className="px-2 py-1.5 font-medium">{uiText('auto.components.702')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{option.metricLabel}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.973')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.974')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.975')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.976')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.977')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/35">
                {activeRanking.map((stock, index) => {
                  const change = stock.changePct ?? 0;
                  return (
                    <tr
                      key={`${ranking}-${stock.code}`}
                      className="cursor-pointer transition-colors hover:bg-hover/35"
                      onClick={() => onSelectStock?.(stock.code)}
                    >
                      <td className="px-2 py-2 font-mono text-[11px] text-muted-text">{index + 1}</td>
                      <td className="px-2 py-2">
                        <div className="truncate font-medium text-foreground">{stock.name}</div>
                        <div className="mt-0.5 flex items-center gap-1.5 font-mono text-[10px] text-muted-text">
                          <span>{stock.code}</span>
                          <span className={change >= 0 ? 'text-red-500' : 'text-emerald-500'}>
                            {formatNumber(change, 2, '%')}
                          </span>
                        </div>
                      </td>
                      <td className={`px-2 py-2 text-right font-mono font-semibold ${metricClass(stock, ranking)}`}>
                        {metricText(stock, ranking)}
                      </td>
                      <td className="px-2 py-2 text-right">
                        <span className={`font-mono font-semibold ${(stock.nextDayProbabilityPct ?? 0) >= 50 ? 'text-red-500' : 'text-emerald-500'}`}>
                          {formatNumber(stock.nextDayProbabilityPct, 1, '%')}
                        </span>
                        <div className="text-[10px] text-muted-text">{uiText('auto.components.593')} {formatNumber(stock.confidence, 0)}</div>
                      </td>
                      <td className="px-2 py-2 text-right">
                        <div className={`font-mono ${(stock.expectedReturnPct ?? 0) >= 0 ? 'text-red-500' : 'text-emerald-500'}`}>
                          {formatNumber(stock.expectedReturnPct, 2, '%')}
                        </div>
                        <div className="text-[10px] text-muted-text">
                          +{formatNumber(stock.expectedUpsidePct, 1)} / -{formatNumber(stock.expectedDownsidePct, 1)}
                        </div>
                      </td>
                      <td className="px-2 py-2">
                        <div className="flex justify-center">
                          <MiniSparkline points={stock.priceHistory} positive={change >= 0} />
                        </div>
                      </td>
                      <td className="px-2 py-2 text-right">
                        <div className={`font-mono font-semibold ${
                          (stock.dataQualityScore ?? 0) >= 80
                            ? 'text-emerald-500'
                            : (stock.dataQualityScore ?? 0) >= 65
                              ? 'text-amber-500'
                              : 'text-red-500'
                        }`}>
                          {formatNumber(stock.dataQualityScore, 0)}
                        </div>
                        <UiTooltip
                          content={(stock.hardFilterReasons || []).join('、') || uiText('auto.components.2525')}
                          className="w-full justify-center"
                        >
                          <div className="text-[10px] text-muted-text">
                            {stock.opportunityGrade || stock.dataQualityStatus || '--'}
                          </div>
                        </UiTooltip>
                      </td>
                      <td className="px-2 py-2 text-right">
                        <div className="text-[11px] font-medium text-foreground">{stock.opportunityGrade || stock.action}</div>
                        <span className={`mt-1 inline-flex rounded px-1.5 py-0.5 text-[10px] ${RISK_STYLE[stock.riskLevel || '中'] || RISK_STYLE['中']}`}>
                          {stock.riskLevel || uiText('auto.components.978')}{uiText('auto.components.979')}
                        </span>
                        {stock.entryCondition ? (
                          <UiTooltip content={stock.entryCondition} className="w-full justify-end">
                            <div className="mt-1 max-w-[96px] text-[9px] leading-tight text-muted-text">
                              {stock.entryReady ? uiText('auto.components.980') : stock.entryCondition}
                            </div>
                          </UiTooltip>
                        ) : null}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          )}
        </div>

        <div className="min-w-0 px-4 py-3">
          <div className="rounded-xl border border-border/45 bg-background/35 p-3">
            <div className="flex items-center justify-between gap-2">
              <div className="text-xs font-semibold text-foreground">{uiText('auto.components.981')}</div>
              <span className="rounded bg-emerald-500/10 px-1.5 py-0.5 text-[10px] text-emerald-500">
                {standard?.version || 'market-data-standard-v1'}
              </span>
            </div>
            <div className="mt-2 grid grid-cols-2 gap-2 text-[10px]">
              <div className="rounded-lg bg-background/50 p-2">
                <div className="text-muted-text">{uiText('auto.components.982')}</div>
                <div className="mt-0.5 font-mono text-sm font-bold text-foreground">
                  {standard?.qualityPassCount ?? 0}
                </div>
              </div>
              <div className="rounded-lg bg-background/50 p-2">
                <div className="text-muted-text">{uiText('auto.components.983')}</div>
                <div className="mt-0.5 font-mono text-sm font-bold text-emerald-500">
                  {standard?.strictOpportunityCount ?? 0}
                </div>
              </div>
              <div className="rounded-lg bg-background/50 p-2">
                <div className="text-muted-text">{uiText('auto.components.984')}</div>
                <div className="mt-0.5 font-mono text-xs font-semibold text-foreground">
                  {standard?.freshnessDays == null ? '--' : `${standard.freshnessDays} 天`}
                </div>
              </div>
              <div className="rounded-lg bg-background/50 p-2">
                <div className="text-muted-text">{uiText('auto.components.985')}</div>
                <div className="mt-0.5 font-mono text-xs font-semibold text-foreground">
                  {formatNumber(standard?.qualityPassRatioPct, 1, '%')}
                </div>
              </div>
            </div>
            {standard?.rejectedReasons ? (
              <div className="mt-2 text-[9px] leading-relaxed text-muted-text">
                {uiText('auto.components.986')}
                {Object.entries(standard.rejectedReasons).slice(0, 4).map(([reason, count]) => (
                  <span key={reason} className="ml-1 rounded bg-red-500/10 px-1 py-0.5 text-red-400">
                    {reason} {count}
                  </span>
                ))}
              </div>
            ) : null}
          </div>

          <div className="flex items-center justify-between gap-2">
            <div>
              <div className="text-sm font-semibold text-foreground">{uiText('auto.components.987')}</div>
              <div className="mt-0.5 text-[11px] text-muted-text">{uiText('auto.components.988')}</div>
            </div>
            <ArrowUpRight className="h-4 w-4 text-primary" />
          </div>
          <div className="mt-3 h-[170px] w-full">
            {data.market?.breadthSeries?.length ? (
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={data.market.breadthSeries} margin={{ top: 8, right: 4, left: -22, bottom: 0 }}>
                  <CartesianGrid stroke="rgba(148,163,184,0.14)" vertical={false} />
                  <XAxis
                    dataKey="date"
                    tickFormatter={(value: string) => value.slice(5)}
                    tick={{ fontSize: 9, fill: '#94a3b8' }}
                    axisLine={false}
                    tickLine={false}
                    minTickGap={20}
                  />
                  <YAxis
                    domain={[0, 100]}
                    tick={{ fontSize: 9, fill: '#94a3b8' }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    contentStyle={{
                      background: 'rgba(15,23,42,0.94)',
                      border: '1px solid rgba(148,163,184,0.2)',
                      borderRadius: 8,
                      fontSize: 11,
                    }}
                    formatter={(value) => [`${Number(value).toFixed(1)}%`, '上涨宽度']}
                  />
                  <Line
                    type="monotone"
                    dataKey="upRatioPct"
                    stroke="#38bdf8"
                    strokeWidth={2}
                    dot={false}
                    activeDot={{ r: 3 }}
                  />
                </LineChart>
              </ResponsiveContainer>
            ) : (
              <div className="flex h-full items-center justify-center text-xs text-muted-text">
                {uiText('auto.components.989')}
              </div>
            )}
          </div>

          <div className="mt-4 border-t border-border/40 pt-3">
            <div className="text-xs font-medium text-foreground">{uiText('auto.components.990')}</div>
            <div className="mt-2 space-y-1.5 text-[11px] leading-relaxed text-secondary-text">
              <p><span className="font-semibold text-foreground">{uiText('auto.components.954')}</span>{uiText('auto.components.991')}</p>
              <p>{uiText('auto.components.992')}</p>
              <p>{uiText('auto.components.993')}</p>
              <p>{uiText('auto.components.994')}</p>
              <p>{data.dataSource === 'warehouse.duckdb' ? uiText('auto.components.995') : uiText('auto.components.996')}</p>
            </div>
          </div>
        </div>
      </div>

      {/* 打板个股：全量涨停梯队（数据源东财涨停池，供模拟盘按涨停价打板） */}
      <div className="border-t border-border/50">
        <div className="flex flex-wrap items-start justify-between gap-2 px-4 py-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <Flame className="h-4 w-4 text-red-500" />
            <span className="text-sm font-semibold text-foreground">{uiText('auto.components.997')}</span>
            {ladder?.boardStats ? (
              <>
                <span className="rounded bg-red-500/12 px-1.5 py-0.5 text-[10px] font-medium text-red-500">
                  {uiText('auto.components.268')} {ladder.maxContinuousLimit} {uiText('auto.components.728')}
                </span>
                <span className="rounded bg-amber-500/12 px-1.5 py-0.5 text-[10px] font-medium text-amber-500">
                  {uiText('auto.components.728')} {ladder.boardStats.continuous}
                </span>
                <span className="rounded bg-sky-500/12 px-1.5 py-0.5 text-[10px] font-medium text-sky-500">
                  {uiText('auto.components.729')} {ladder.boardStats.firstBoard}
                </span>
                <UiTooltip
                  content={uiText('auto.components.730')}
                  className="rounded bg-primary/10 px-1.5 py-0.5 text-[10px] font-medium text-primary"
                >
                  {uiText('auto.components.731')} {ladder.boardStats.resealed}
                </UiTooltip>
                {ladder.gaps?.length ? (
                  <UiTooltip
                    content={`梯队断层：${ladder.gaps.join('、')} 板`}
                    className="rounded bg-hover px-1.5 py-0.5 text-[10px] text-secondary-text"
                  >
                    {uiText('auto.components.998')} {ladder.gaps.join('、')} {uiText('auto.components.734')}
                  </UiTooltip>
                ) : null}
              </>
            ) : null}
          </div>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-muted-text">
            <span>{uiText('auto.components.999')}</span>
            {ladder?.compositeMeta?.generatedAt ? (
              <span>
                {uiText('auto.components.1000')}{' '}
                <span className="font-mono font-semibold text-foreground/90">
                  {formatDateTimeIntl(ladder.compositeMeta.generatedAt, {
                    locale: 'zh-CN',
                    fields: {
                      timeZone: 'Asia/Shanghai',
                      month: '2-digit',
                      day: '2-digit',
                      hour: '2-digit',
                      minute: '2-digit',
                      hour12: false,
                    },
                    empty: '',
                  })}
                </span>
              </span>
            ) : null}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-4 pb-2.5">
          {ladderEntries.length ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-[10px] text-muted-text">{uiText('auto.components.1001')}</span>
              {ladderEntries.map(({ board, count }) => {
                const broken = (ladder?.gaps ?? []).includes(board);
                return (
                  <span
                    key={board}
                    className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                      broken
                        ? 'bg-amber-500/12 text-amber-500'
                        : board >= 3
                          ? 'bg-red-500/12 text-red-500'
                          : 'bg-hover text-secondary-text'
                    }`}
                  >
                    {board === 1 ? uiText('auto.components.729') : `${board}板`} {count}
                  </span>
                );
              })}
            </div>
          ) : null}
          {ladder?.promotionStats?.length ? (
            <div className="flex flex-wrap items-center gap-1.5">
              <UiTooltip
                content={uiText('auto.components.732')}
                className="text-[10px] text-muted-text"
              >
                {uiText('auto.components.733')}
              </UiTooltip>
              {ladder.promotionStats.map((item) => (
                <span
                  key={item.fromBoard}
                  className="rounded bg-background/60 px-1.5 py-0.5 text-[10px] text-secondary-text ring-1 ring-border/50"
                >
                  {item.fromBoard}→{item.fromBoard + 1}{uiText('auto.components.734')} {item.ratePct.toFixed(1)}%（{item.promoted}/{item.total}）
                </span>
              ))}
            </div>
          ) : null}
        </div>

        <div className="flex flex-wrap items-center gap-1 px-4 pb-2.5">
          {BOARD_FILTERS.map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={() => setBoardFilter(item.key)}
              className={`rounded-md px-1.5 py-0.5 text-[11px] transition-colors ${
                boardFilter === item.key
                  ? 'bg-primary/15 text-primary ring-1 ring-primary/30'
                  : 'text-secondary-text hover:bg-hover hover:text-foreground'
              }`}
            >
              {item.label}
            </button>
          ))}
          <span className="ml-1 text-[10px] text-muted-text">{uiText('auto.components.541')} {filteredBoardStocks.length} {uiText('auto.components.292')}</span>
          <button
            type="button"
            onClick={toggleBoardExpanded}
            aria-expanded={boardExpanded}
            aria-controls="market-quant-board-table"
            className="ml-1 flex items-center gap-0.5 rounded-md px-1.5 py-0.5 text-[10px] font-medium text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
          >
            {boardExpanded ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
            {boardExpanded ? uiText('auto.components.102') : `展开全部 ${filteredBoardStocks.length} 只`}
          </button>
        </div>

        {filteredBoardStocks.length === 0 ? (
          <div className="px-4 pb-3 text-[11px] text-muted-text">
            {ladder ? uiText('auto.components.735') : uiText('auto.components.736')}
          </div>
        ) : (
          <div
            id="market-quant-board-table"
            className={boardExpanded ? 'overflow-x-auto' : 'max-h-[236px] overflow-auto'}
          >
            <table className="w-full table-fixed text-left text-xs">
              <colgroup>
                <col className="w-[72px]" />
                <col className="w-[118px]" />
                <col className="w-[86px]" />
                <col className="w-[58px]" />
                <col className="w-[86px]" />
                <col className="w-[60px]" />
                <col className="w-[72px]" />
                <col className="w-[150px]" />
                <col className="w-[86px]" />
                <col className="w-[82px]" />
                <col className="w-[52px]" />
                <col className="w-[64px]" />
                <col className="w-[62px]" />
              </colgroup>
              <thead className={`${boardExpanded ? 'bg-surface/35' : 'sticky top-0 z-10 bg-card'} text-[10px] text-muted-text`}>
                <tr>
                  <th className="px-2 py-1.5 font-medium">{uiText('auto.components.737')}</th>
                  <th className="px-2 py-1.5 font-medium">{uiText('auto.components.702')}</th>
                  <th className="px-2 py-1.5 font-medium">{uiText('auto.components.738')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.739')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.740')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">ROE</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.741')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.742')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.744')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.1002')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.746')}</th>
                  <th className="px-2 py-1.5 text-center font-medium">{uiText('auto.components.747')}</th>
                  <th className="px-2 py-1.5 text-right font-medium">{uiText('auto.components.827')}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/35">
                {filteredBoardStocks.map((stock) => (
                  <tr
                    key={stock.code}
                    className={`transition-colors hover:bg-hover/35 ${onSelectStock ? 'cursor-pointer' : ''}`}
                    onClick={() => onSelectStock?.(stock.code)}
                  >
                    <td className="px-2 py-2 align-top">
                      <span
                        className={`inline-flex rounded px-1.5 py-0.5 text-[10px] font-bold ${
                          stock.boardCount >= 5
                            ? 'bg-red-500/15 text-red-500'
                            : stock.boardCount >= 2
                              ? 'bg-amber-500/15 text-amber-500'
                              : 'bg-sky-500/15 text-sky-500'
                        }`}
                      >
                        {stock.boardCount === 1 ? uiText('auto.components.729') : `${stock.boardCount} 连板`}
                      </span>
                      {stock.resealed ? (
                        <div className="mt-0.5">
                          <UiTooltip content={uiText('auto.components.749')} className="text-[9px] text-amber-500">
                            {uiText('auto.components.731')}
                          </UiTooltip>
                        </div>
                      ) : null}
                    </td>
                    <td className="px-2 py-2">
                      <div className="truncate font-medium text-foreground">{stock.name}</div>
                      <div className="mt-0.5 font-mono text-[10px] text-muted-text">{stock.code}</div>
                    </td>
                    <td className="px-2 py-2">
                      <div className="truncate text-[11px] text-secondary-text">{stock.industry || '--'}</div>
                      {stock.sectorZtCount >= 2 ? (
                        <div className="text-[9px] text-muted-text">{uiText('auto.components.750')} {stock.sectorZtCount} {uiText('auto.components.292')}</div>
                      ) : null}
                    </td>
                    <td className="px-2 py-2 text-right">
                      <UiTooltip
                        content={stock.promoteReasons?.join('；') || uiText('auto.components.239')}
                        className="w-full justify-end"
                      >
                        <span className={`font-mono text-[13px] font-bold ${promoteClass(stock.promoteLevel)}`}>
                          {stock.promoteScore.toFixed(0)}
                        </span>
                      </UiTooltip>
                      <div className={`text-[9px] ${promoteClass(stock.promoteLevel)}`}>
                        {stock.promoteLevel}{uiText('auto.components.739')}
                      </div>
                    </td>
                    <td className="px-2 py-2 text-right">
                      <JiayiScoreCard
                        item={inlineScoreToItem(stock, stock.code, stock.name)}
                        compact
                        className="items-end"
                      />
                    </td>
                    <td className="px-2 py-2 text-right">
                      <JiayiRoeCell fundamentals={stock.fundamentals} />
                    </td>
                    <td className="px-2 py-2 text-right">
                      {stock.limitUpProb == null ? (
                        <span className="text-muted-text">--</span>
                      ) : (
                        <UiTooltip
                          className="w-full justify-end"
                          content={
                            <div className="space-y-1">
                              <div className="font-semibold">{uiText('auto.components.741')} {stock.limitUpProb.toFixed(1)}%</div>
                              {stock.limitUpProbFactors?.length ? (
                                <div>
                                  {stock.limitUpProbFactors.map((factor) => (
                                    <div key={factor.name}>
                                      · {factor.name} {factor.value} ×{factor.multiplier}
                                      {factor.source === 'fitted' ? uiText('auto.components.2512') : ''}
                                    </div>
                                  ))}
                                </div>
                              ) : null}
                              {stock.limitUpProbReasons?.length ? (
                                <div className="text-muted-text">{stock.limitUpProbReasons.join('；')}</div>
                              ) : null}
                            </div>
                          }
                        >
                          <span className={`font-mono font-semibold ${limitUpProbClass(stock.limitUpProb)}`}>
                            {stock.limitUpProb.toFixed(1)}%
                          </span>
                        </UiTooltip>
                      )}
                      {stock.fourPriceCheck?.level ? (
                        <UiTooltip content={stock.fourPriceCheck.note}>
                          <AlertTriangle
                            aria-label={uiText('auto.components.751')}
                            className={`ml-1 inline-block h-3 w-3 align-[-2px] ${
                              stock.fourPriceCheck.level === 'conflict' ? 'text-danger' : 'text-amber-400'
                            }`}
                          />
                        </UiTooltip>
                      ) : null}
                    </td>
                    <td className="px-2 py-2 text-center">
                      <JiayiPredictionLine prediction={stock.prediction} compact showUpside boardMode />
                    </td>
                    <td className="px-2 py-2 text-right font-mono text-[11px] text-foreground">
                      {stock.sealAmountYi != null ? `${stock.sealAmountYi.toFixed(2)} 亿` : '--'}
                      {stock.sealStrengthPct != null ? (
                        <div className="text-[9px] text-muted-text">{uiText('auto.components.1003')} {stock.sealStrengthPct.toFixed(2)}%</div>
                      ) : null}
                    </td>
                    <td className="px-2 py-2 text-center font-mono text-[11px] text-secondary-text">
                      <div>{stock.firstSealTime || '--'}</div>
                      {stock.lastSealTime && stock.lastSealTime !== stock.firstSealTime ? (
                        <div className="text-[9px] text-amber-500">{uiText('auto.components.752')} {stock.lastSealTime}</div>
                      ) : null}
                    </td>
                    <td className="px-2 py-2 text-center font-mono text-[11px]">
                      <span className={stock.brokenCount > 0 ? 'text-amber-500' : 'text-muted-text'}>
                        {stock.brokenCount}
                      </span>
                    </td>
                    <td className="px-2 py-2 text-center font-mono text-[11px] text-secondary-text">
                      {stock.limitStat || '--'}
                    </td>
                    <td className="px-2 py-2 text-right font-mono text-[11px] text-red-500">
                      {formatNumber(stock.pctChg, 2, '%')}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="px-4 py-2 text-[10px] leading-relaxed text-muted-text">
          {uiText('auto.components.1004')}
        </div>
        {ladder?.limitUpProbNote ? (
          <div className="px-4 pb-2 text-[10px] leading-relaxed text-muted-text">
            <span className="font-medium text-secondary-text">{uiText('auto.components.760')}</span>
            {ladder.limitUpProbNote}
          </div>
        ) : null}
      </div>
    </section>
  );
};

export default MarketQuantPanel;
