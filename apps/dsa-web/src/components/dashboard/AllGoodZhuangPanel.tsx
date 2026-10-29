import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ArrowUpRight,
  BriefcaseBusiness,
  Building2,
  ExternalLink,
  Flame,
  RefreshCw,
  Search,
  UserRound,
} from 'lucide-react';
import type { MarketReviewAnalysis } from '../../api/preMarket';
import { dragonCatchApi } from '../../api/dragonCatch';
import { marketQuantApi, type MarketQuantOverview, type MarketQuantStock } from '../../api/marketQuant';
import {
  youziApi,
  type YouziCategoryKey,
  type YouziOverview,
  type YouziOverviewItem,
} from '../../api/youzi';
import type { DragonCatchCandidate } from '../../types/dragonCatch';
import { uiText } from '../../i18n/translate';

type CategoryKey = YouziCategoryKey;

interface AllGoodZhuangPanelProps {
  marketReview?: MarketReviewAnalysis | null;
  onSelectStock?: (code: string, name: string) => void;
}

const CATEGORIES: Array<{
  key: CategoryKey;
  label: string;
  shortLabel: string;
  icon: React.ReactNode;
  className: string;
}> = [
  {
    key: 'all',
    label: '全部',
    shortLabel: '全部',
    icon: <Flame className="h-3.5 w-3.5" />,
    className: 'border-primary/35 bg-primary/10 text-primary',
  },
  {
    key: 'hotMoney',
    label: '游资参与',
    shortLabel: '游资',
    icon: <Flame className="h-3.5 w-3.5" />,
    className: 'border-rose-500/30 bg-rose-500/10 text-rose-500',
  },
  {
    key: 'marketForce',
    label: '市场势力参与',
    shortLabel: '市场势力',
    icon: <Building2 className="h-3.5 w-3.5" />,
    className: 'border-amber-500/30 bg-amber-500/10 text-amber-500',
  },
  {
    key: 'veteran',
    label: '牛散参与',
    shortLabel: '牛散',
    icon: <UserRound className="h-3.5 w-3.5" />,
    className: 'border-violet-500/30 bg-violet-500/10 text-violet-500',
  },
  {
    key: 'privateFund',
    label: '私募参与',
    shortLabel: '私募',
    icon: <BriefcaseBusiness className="h-3.5 w-3.5" />,
    className: 'border-cyan-500/30 bg-cyan-500/10 text-cyan-500',
  },
  {
    key: 'consensus',
    label: '系统共识',
    shortLabel: '共识',
    icon: <Building2 className="h-3.5 w-3.5" />,
    className: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-500',
  },
  {
    key: 'divergence',
    label: '风险分歧',
    shortLabel: '分歧',
    icon: <Building2 className="h-3.5 w-3.5" />,
    className: 'border-red-500/30 bg-red-500/10 text-red-500',
  },
];

const EMPTY_COUNTS: Record<CategoryKey, number> = {
  all: 0,
  hotMoney: 0,
  marketForce: 0,
  veteran: 0,
  privateFund: 0,
  consensus: 0,
  divergence: 0,
};

function formatPct(value?: number | null): string {
  if (value == null || !Number.isFinite(value)) return '--';
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;
}

function fallbackItemFromQuant(
  stock: MarketQuantStock,
  category: Exclude<CategoryKey, 'all'>,
): YouziOverviewItem {
  const direction = (stock.nextDayProbabilityPct ?? 0) >= 58 ? '偏多' : '中性';
  return {
    code: stock.code,
    name: stock.name || stock.code,
    youzis: [],
    youziCount: 0,
    latestDate: stock.tradeDate || '',
    firstDate: '',
    changeRate: stock.changePct,
    holdings: [],
    categories: [category],
    system: {
      available: true,
      direction,
      score: stock.nextDayValueScore ?? null,
      probability: stock.nextDayProbabilityPct ?? null,
      valueScore: stock.nextDayValueScore ?? null,
      action: stock.action || '',
      reason: (stock.reasons || []).slice(0, 2).join(' · '),
    },
    score: stock.nextDayValueScore ?? stock.nextDayProbabilityPct ?? 0,
    direction,
    capitalDirection: '系统量化',
    consensus: false,
    divergence: false,
    reason: `次日概率 ${stock.nextDayProbabilityPct?.toFixed(1) ?? '--'}% · 系统量化雷达`,
    tags: [stock.riskLevel ? `风险 ${stock.riskLevel}` : '', stock.action || ''].filter(Boolean),
  };
}

function fallbackItemFromDragon(stock: DragonCatchCandidate): YouziOverviewItem {
  return {
    code: stock.stock_code,
    name: stock.stock_name || stock.stock_code,
    youzis: [],
    youziCount: 0,
    latestDate: '',
    firstDate: '',
    changeRate: null,
    holdings: [],
    categories: ['hotMoney'],
    system: {
      available: true,
      direction: '偏多',
      score: stock.dragon_score,
      probability: null,
      valueScore: stock.dragon_score,
      action: '',
      reason: '龙虎榜擒龙信号',
    },
    score: stock.dragon_score,
    direction: '偏多',
    capitalDirection: '龙虎榜',
    consensus: false,
    divergence: false,
    reason: `${stock.sector_name} · 封单占比 ${stock.seal_to_turnover_ratio.toFixed(1)}%`,
    tags: [
      stock.sector_limit_count ? `板块涨停 ${stock.sector_limit_count}` : '',
      stock.first_limit_time ? `首封 ${stock.first_limit_time.slice(0, 5)}` : '',
    ].filter(Boolean),
  };
}

/** 合并同一代码的多来源条目（如某只股票同时命中「牛散」与「私募」），避免「全部」列表重复渲染同一只股票。 */
function mergeItemsByCode(items: YouziOverviewItem[]): YouziOverviewItem[] {
  const merged = new Map<string, YouziOverviewItem>();
  items.forEach((item) => {
    const existing = merged.get(item.code);
    if (!existing) {
      merged.set(item.code, { ...item, categories: [...item.categories], tags: [...item.tags] });
      return;
    }
    const categories = Array.from(new Set([...existing.categories, ...item.categories]));
    const tags = Array.from(new Set([...existing.tags, ...item.tags]));
    const preferred = (item.score ?? 0) > (existing.score ?? 0) ? item : existing;
    merged.set(item.code, {
      ...preferred,
      categories,
      tags,
      consensus: existing.consensus || item.consensus,
      divergence: existing.divergence || item.divergence,
    });
  });
  return Array.from(merged.values());
}

function buildFallbackItems(
  dragonStocks: DragonCatchCandidate[],
  quantSnapshot: MarketQuantOverview | null,
  marketReview?: MarketReviewAnalysis | null,
): Record<CategoryKey, YouziOverviewItem[]> {
  const hotMoney = dragonStocks.slice(0, 20).map(fallbackItemFromDragon);
  const marketForce = (quantSnapshot?.rankings.nextDayProbability ?? [])
    .slice(0, 20)
    .map((stock) => fallbackItemFromQuant(stock, 'marketForce'));
  const reviewStocks = marketReview?.report?.stock_section?.stocks ?? [];
  const veteran = [...reviewStocks]
    .sort((a, b) => (b.medium_term.score + b.tech_score * 0.35) - (a.medium_term.score + a.tech_score * 0.35))
    .slice(0, 20)
    .map((stock) => {
      const item = fallbackItemFromQuant(
        {
          code: stock.code,
          name: stock.name,
          tradeDate: '',
          close: stock.close,
          changePct: undefined,
          nextDayProbabilityPct: stock.medium_term.score,
          nextDayValueScore: stock.medium_term.score + stock.tech_score * 0.35,
          reasons: [`${stock.medium_term.direction}趋势`, `技术面 ${stock.tech_score.toFixed(0)} 分`],
        } as MarketQuantStock,
        'veteran',
      );
      return {
        ...item,
        direction: stock.medium_term.direction === '看空'
          ? '偏空'
          : stock.medium_term.direction === '看多'
            ? '偏多'
            : '中性',
        reason: `${stock.medium_term.direction}趋势 ${stock.medium_term.score.toFixed(0)} 分 · 技术面 ${stock.tech_score.toFixed(0)} 分`,
      };
    });
  const privateFund = [...reviewStocks]
    .sort((a, b) => (b.tech_score + b.medium_term.score * 0.6 + b.news_impact) - (a.tech_score + a.medium_term.score * 0.6 + a.news_impact))
    .slice(0, 20)
    .map((stock) => ({
      ...fallbackItemFromQuant(
        {
          code: stock.code,
          name: stock.name,
          tradeDate: '',
          close: stock.close,
          changePct: undefined,
          nextDayProbabilityPct: stock.tech_score,
          nextDayValueScore: stock.tech_score + stock.medium_term.score * 0.6,
          reasons: [`技术面 ${stock.tech_score.toFixed(0)} 分`, `资讯影响 ${stock.news_impact > 0 ? '+' : ''}${stock.news_impact.toFixed(0)}`],
        } as MarketQuantStock,
        'privateFund',
      ),
      reason: `技术面 ${stock.tech_score.toFixed(0)} 分 · 资讯影响 ${stock.news_impact > 0 ? '+' : ''}${stock.news_impact.toFixed(0)}`,
    }));
  const all = mergeItemsByCode([...hotMoney, ...marketForce, ...veteran, ...privateFund]);
  return {
    all,
    hotMoney,
    marketForce,
    veteran,
    privateFund,
    consensus: all.filter((item) => item.consensus),
    divergence: all.filter((item) => item.divergence),
  };
}

export const AllGoodZhuangPanel: React.FC<AllGoodZhuangPanelProps> = ({ marketReview, onSelectStock }) => {
  const [activeCategory, setActiveCategory] = useState<CategoryKey>('all');
  const [overview, setOverview] = useState<YouziOverview | null>(null);
  const [dragonStocks, setDragonStocks] = useState<DragonCatchCandidate[]>([]);
  const [quantSnapshot, setQuantSnapshot] = useState<MarketQuantOverview | null>(null);
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [usingFallback, setUsingFallback] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const fetchData = useCallback(async (force = false) => {
    setLoading(true);
    try {
      const next = await youziApi.overview(force);
      if (!next.success) {
        throw new Error(next.error || 'youzi unavailable');
      }
      setOverview(next);
      setUsingFallback(false);
    } catch {
      try {
        const [dragon, quant] = await Promise.all([
          dragonCatchApi.getTop3Dragons(),
          marketQuantApi.getOverview(20),
        ]);
        setDragonStocks(dragon?.top3_dragons ?? []);
        setQuantSnapshot(quant?.success ? quant : null);
      } finally {
        setOverview(null);
        setUsingFallback(true);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void fetchData();
  }, [fetchData]);

  const rawItems = useMemo<Record<CategoryKey, YouziOverviewItem[]>>(() => {
    if (overview?.success) {
      return overview.items;
    }
    return buildFallbackItems(dragonStocks, quantSnapshot, marketReview);
  }, [dragonStocks, marketReview, overview, quantSnapshot]);

  const reviewByCode = useMemo(() => {
    const rows = marketReview?.report?.stock_section?.stocks ?? [];
    return new Map(rows.map((stock) => [stock.code, stock]));
  }, [marketReview]);

  const items = useMemo<Record<CategoryKey, YouziOverviewItem[]>>(() => {
    const enrich = (item: YouziOverviewItem): YouziOverviewItem => {
      const review = reviewByCode.get(item.code);
      if (!review) return item;
      const rawDirection = review.medium_term?.direction;
      const reviewDirection = rawDirection === '看多' ? '偏多' : rawDirection === '看空' ? '偏空' : '中性';
      const aligned = reviewDirection !== '中性' && item.direction !== '待核验' && reviewDirection === item.direction;
      const diverged = reviewDirection !== '中性' && item.direction !== '待核验' && reviewDirection !== item.direction;
      return {
        ...item,
        tags: [
          aligned ? '复盘共振' : diverged ? '复盘背离' : `复盘${reviewDirection}`,
          ...item.tags,
        ],
        reason: `复盘${reviewDirection} · 中期 ${review.medium_term.score.toFixed(0)} 分 · ${item.reason}`,
      };
    };
    return {
      all: rawItems.all.map(enrich),
      hotMoney: rawItems.hotMoney.map(enrich),
      marketForce: rawItems.marketForce.map(enrich),
      veteran: rawItems.veteran.map(enrich),
      privateFund: rawItems.privateFund.map(enrich),
      consensus: rawItems.consensus.map(enrich),
      divergence: rawItems.divergence.map(enrich),
    };
  }, [rawItems, reviewByCode]);

  const counts = useMemo<Record<CategoryKey, number>>(
    () => overview?.counts ?? {
      ...EMPTY_COUNTS,
      all: items.all.length,
      hotMoney: items.hotMoney.length,
      marketForce: items.marketForce.length,
      veteran: items.veteran.length,
      privateFund: items.privateFund.length,
      consensus: items.consensus.length,
      divergence: items.divergence.length,
    },
    [items, overview?.counts],
  );

  const activeItems = useMemo(() => {
    const clean = query.trim().toLowerCase();
    const rows = items[activeCategory] ?? [];
    if (!clean) return rows;
    return rows.filter((item) => {
      const haystack = [
        item.code,
        item.name,
        item.reason,
        item.direction,
        ...item.tags,
        ...item.youzis,
        ...item.holdings.flatMap((holding) => [holding.investor, holding.style, holding.change]),
      ].join(' ').toLowerCase();
      return haystack.includes(clean);
    });
  }, [activeCategory, items, query]);

  const activeMeta = CATEGORIES.find((item) => item.key === activeCategory) ?? CATEGORIES[0];
  const displayItems = expanded ? activeItems : activeItems.slice(0, 3);
  const totalCount = counts.all;
  const reviewAlignedCount = items.all.filter((item) => item.tags.includes('复盘共振')).length;
  const reviewDivergedCount = items.all.filter((item) => item.tags.includes('复盘背离')).length;

  const handleOpenStock = useCallback((item: YouziOverviewItem) => {
    onSelectStock?.(item.code, item.name);
  }, [onSelectStock]);

  return (
    <div className="rounded-xl border border-border/40 bg-background/35 overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border/30 px-3 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="flex h-6 w-6 items-center justify-center rounded-lg bg-amber-500/15 text-amber-500">
            <Flame className="h-3.5 w-3.5" />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-bold text-foreground">{uiText('auto.components.540')}</span>
              <span className="rounded-full border border-amber-500/25 bg-amber-500/10 px-1.5 py-0.5 text-[9px] font-semibold text-amber-500">
                {uiText('auto.components.541')} {totalCount} {uiText('auto.components.292')}
              </span>
              {overview?.activeYouziCount ? (
                <span className="text-[9px] text-muted-text">
                  {uiText('auto.components.542')} {overview.activeYouziCount} {uiText('auto.components.543')} {overview.totalLhbStocks}
                </span>
              ) : null}
              {usingFallback ? <span className="text-[9px] text-warning">{uiText('auto.components.544')}</span> : null}
            </div>
            <p className="text-[10px] text-muted-text">
              {uiText('auto.components.545')}
              {overview?.updateDate ? ` · 数据 ${overview.updateDate}` : ''}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          <a
            href="https://jiayiai.vip/youzi/"
            target="_blank"
            rel="noreferrer"
            className="flex h-6 items-center gap-1 rounded-full border border-border/50 bg-elevated px-2 text-[10px] text-muted-text transition-colors hover:border-amber-500/40 hover:text-amber-500"
          >
            <ExternalLink className="h-3 w-3" />
            {uiText('auto.components.546')}
          </a>
          <button
            type="button"
            onClick={() => void fetchData(true)}
            disabled={loading}
            className="flex h-6 items-center gap-1 rounded-full border border-border/50 bg-elevated px-2 text-[10px] text-muted-text transition-colors hover:border-amber-500/40 hover:text-amber-500 disabled:opacity-50"
          >
            <RefreshCw className={`h-3 w-3 ${loading ? 'animate-spin' : ''}`} />
            {uiText('auto.components.547')}
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-1.5 border-b border-border/25 px-3 py-2">
        {CATEGORIES.map((category) => (
          <button
            key={category.key}
            type="button"
            onClick={() => {
              setActiveCategory(category.key);
              setExpanded(false);
            }}
            className={`inline-flex items-center gap-1 rounded-full border px-2 py-1 text-[10px] font-semibold transition-colors ${
              activeCategory === category.key
                ? category.className
                : 'border-border/40 bg-surface/40 text-muted-text hover:text-foreground'
            }`}
          >
            {category.icon}
            {category.label}
            <span className="font-mono opacity-75">{counts[category.key]}</span>
          </button>
        ))}
        <label className="ml-auto flex h-7 min-w-[9rem] flex-1 items-center gap-1.5 rounded-lg border border-border/45 bg-surface/40 px-2 sm:max-w-[15rem]">
          <Search className="h-3 w-3 shrink-0 text-muted-text" />
          <input
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setExpanded(false);
            }}
            placeholder={uiText('auto.components.548')}
            className="min-w-0 flex-1 bg-transparent text-[10px] text-foreground outline-none placeholder:text-muted-text/70"
          />
        </label>
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border/20 bg-surface/20 px-3 py-1.5 text-[9px] text-muted-text">
        <span>{uiText('auto.components.549')} <b className="font-mono text-emerald-500">{counts.consensus}</b></span>
        <span>{uiText('auto.components.550')} <b className="font-mono text-red-500">{counts.divergence}</b></span>
        <span>{uiText('auto.components.551')} <b className="font-mono text-red-400">{reviewAlignedCount}</b></span>
        <span>{uiText('auto.components.552')} <b className="font-mono text-emerald-400">{reviewDivergedCount}</b></span>
        <span className="ml-auto">{uiText('auto.components.553')}</span>
      </div>

      {loading && totalCount === 0 ? (
        <div className="px-3 py-5 text-center text-xs text-muted-text animate-pulse">
          {uiText('auto.components.554')}
        </div>
      ) : activeItems.length === 0 ? (
        <div className="px-3 py-5 text-center text-xs text-muted-text/70">
          {query ? uiText('auto.components.555') : `当前暂无${activeMeta.shortLabel}参与个股`}
        </div>
      ) : (
        <div className={`divide-y divide-border/20 ${expanded ? 'max-h-[32rem] overflow-y-auto' : ''}`}>
          {displayItems.map((item, index) => (
            <button
              key={`${activeCategory}-${item.code}`}
              type="button"
              onClick={() => handleOpenStock(item)}
              className="group flex w-full items-start gap-2 px-3 py-1.5 text-left transition-colors hover:bg-surface/55"
            >
              <span className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-surface/70 font-mono text-[9px] font-bold text-muted-text">
                {index + 1}
              </span>
              <span className="min-w-0 flex-1">
                <span className="flex min-w-0 items-center gap-1.5">
                  <span className="truncate text-xs font-bold text-foreground min-w-0">{item.name}</span>
                  <span className="shrink-0 font-mono text-[10px] text-muted-text">{item.code}</span>
                  {item.direction !== '待核验' ? (
                    <span className={`rounded px-1 py-px text-[9px] font-semibold ${
                      item.direction === '偏多'
                        ? 'bg-red-500/10 text-red-500'
                        : item.direction === '偏空'
                          ? 'bg-emerald-500/10 text-emerald-500'
                          : 'bg-surface/70 text-muted-text'
                    }`}>
                      {item.direction}
                    </span>
                  ) : null}
                  {item.tags.slice(0, 2).map((tag) => (
                    <span key={tag} className="rounded border border-border/35 bg-surface/60 px-1 py-px text-[9px] text-muted-text">
                      {tag}
                    </span>
                  ))}
                  {item.tags.length > 2 ? (
                    <span className="text-[9px] text-muted-text">+{item.tags.length - 2}</span>
                  ) : null}
                </span>
                <span className="mt-0.5 flex min-w-0 items-center gap-1.5 text-[9px] text-muted-text">
                  <span className="truncate min-w-0">{item.reason}</span>
                  {item.system.available ? (
                    <>
                      <span className="shrink-0 font-mono">{uiText('auto.components.556')} {item.system.probability?.toFixed(1) ?? '--'}%</span>
                      <span className="shrink-0 font-mono">{uiText('auto.components.557')} {item.system.valueScore?.toFixed(1) ?? '--'}</span>
                    </>
                  ) : null}
                </span>
              </span>
              <span className="shrink-0 text-right">
                <span className="block font-mono text-xs font-bold text-amber-500">{item.score.toFixed(1)}</span>
                <span className={`block font-mono text-[9px] ${(item.changeRate ?? 0) >= 0 ? 'text-red-500' : 'text-emerald-500'}`}>
                  {formatPct(item.changeRate)}
                </span>
              </span>
              <ArrowUpRight className="mt-1 h-3.5 w-3.5 shrink-0 text-muted-text transition-colors group-hover:text-primary" />
            </button>
          ))}
        </div>
      )}
      {activeItems.length > 3 ? (
        <div className="border-t border-border/20 px-3 py-1.5 text-center">
          <button
            type="button"
            onClick={() => setExpanded((value) => !value)}
            className="text-[10px] font-medium text-muted-text transition-colors hover:text-amber-500"
          >
            {expanded ? uiText('auto.components.102') : `展开全部 ${activeItems.length} 条`}
          </button>
        </div>
      ) : null}
    </div>
  );
};

export default AllGoodZhuangPanel;
