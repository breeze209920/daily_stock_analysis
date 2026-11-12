import React, { useEffect, useMemo, useState } from 'react';
import useSWR from 'swr';
import { AlertTriangle, Download, Maximize2, Minimize2, RefreshCw, ShieldCheck, TrendingDown, TrendingUp } from 'lucide-react';
import { Tooltip } from '../common';
import { cn } from '../../utils/cn';
import {
  fourPriceRankCsvUrl,
  getFourPriceRank,
  type FourPriceRank,
  type FourPriceRankBasis,
  type FourPriceRankItem,
  type FourPriceSelfCheckLevel,
  type FourPriceTier,
} from '../../api/jiayiScore';
import { poolAnalysisApi } from '../../api/poolAnalysis';
import { useStockPoolStore } from '../../stores/stockPoolStore';
import { useHoldingsOverview, normalizeHoldingCode } from '../../hooks/useHoldingsOverview';
import { HoldingsSummaryBar } from '../holdings/HoldingsSummaryBar';
import { HoldingBadge } from '../holdings/HoldingBadge';
import { PositionQuickActions } from '../holdings/PositionQuickActions';
import { uiText } from '../../i18n/translate';

const SELF_CHECK_LABEL: Record<FourPriceSelfCheckLevel, string> = {
  ok: '通过',
  warn: '告警',
  fail: '未通过',
};

interface FourPriceRankPanelProps {
  /**
   * 点击个股：直达该股控制台**浏览**（行情 / 凯利 / 引擎信号）。
   *
   * 刻意不带"未分析就先跑深度分析"的副作用（2026-10-16 用户反馈）：
   * 榜单里的样本本来就在公共池里，点开只是想看看；要不要生成报告由用户在中控台里点。
   */
  onSelectStock?: (code: string, name?: string) => void;
  /** 刷新节奏（毫秒）：跟着台账写入节奏即可，默认 60s */
  refreshInterval?: number;
  className?: string;
}

/**
 * 台账的档位 → 徽标文案 / 配色 / 悬停解释。
 *
 * 三种档位的关系（2026-10-17 线上实测 5373 只：引擎 5265 / 面板 97 / 兜底 11）：
 *   · engine  = 确定性引擎（主力档，台账实测 close MAPE 2.16%）
 *   · kronos  = Kronos 面板档（实测 MAPE 4.9%、高低包住率 38%，只作参考）
 *   · fallback= **兜底档**：台账里有预测、但没有全市场量化快照的票（次新 / 北交所等），
 *               精度最低 —— 以前前端把它和"老批次没写档位"一起显示成「未标档」，
 *               读者误以为只是标签缺失，看不出这行最不可信。
 */
const TIER_META: Record<string, { label: string; className: string; tip: string }> = {
  engine: {
    label: '引擎',
    className: 'border-primary/30 bg-primary/10 text-primary',
    tip: '引擎档（确定性引擎）｜预期涨幅按 (预测收盘−锚定价)/锚定价 计',
  },
  kronos: {
    label: '面板',
    className: 'border-amber-500/30 bg-amber-500/10 text-amber-500',
    tip: '面板档（Kronos）｜台账实测 close MAPE 4.9%、高低包住率 38%，仅作参考',
  },
  fallback: {
    label: '兜底',
    className: 'border-border/60 bg-surface/40 text-muted-text',
    tip: '兜底档｜该标的没有全市场量化快照（次新/北交所等），预测走兜底通道，精度最低',
  },
};
const UNKNOWN_TIER = {
  label: '未标档',
  className: 'border-border/60 bg-surface/40 text-muted-text',
  tip: '台账没写档位（老批次写入）｜预期涨幅按 (预测收盘−锚定价)/锚定价 计',
};

type GainDisplayMode = 'day-ohlc' | 'low-ohlc' | 'prev-close';

/**
 * 三种排序口径互相独立：开→收 / 低→收（预LC）/ 前收→收。
 *
 * 每条榜单都在后端全量样本上按各自 basis 排序后再截取，前端不做二次重排；
 * 因此「开→收 TOP1」行里的低→收读数不能当低→收榜第一名用（两者是不同榜单）。
 */
const GAIN_MODE_BASIS: Record<GainDisplayMode, FourPriceRankBasis> = {
  'day-ohlc': 'open_to_close',
  'low-ohlc': 'low_to_close',
  'prev-close': 'prev_close',
};

/** 榜单默认展示条数 / 展开后的条数（排名始终在后端全量样本上完成，这里只截取展示） */
const DEFAULT_VISIBLE = 5;
const EXPANDED_VISIBLE = 10;

const formatPct = (value: number | null | undefined) => {
  if (value == null || !Number.isFinite(value)) return '--';
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;
};

const pctBetween = (value: number | null, reference: number | null) => {
  if (
    value == null
    || reference == null
    || !Number.isFinite(value)
    || !Number.isFinite(reference)
    || reference <= 0
  ) {
    return null;
  }
  return ((value - reference) / reference) * 100;
};

/**
 * 「四价强弱榜」：从生产台账里挑出四价**预期涨幅前 5** 与**预期跌幅前 5**。
 *
 * 口径（与后端 `ledger_four_price_rank` 一致，前端只展示不另算）：
 *   · 默认取台账**最新目标交易日**；每只票只取**最新一次写入**（盘中重算的旧批次不参与排名）；
 *   · 「开→收」按 (预测收盘 − 预测开盘) / 预测开盘排序；
 *   · 「低→收（预LC）」按 (预测收盘 − 预测最低) / 预测最低排序；
 *   · 「前收→收盘」按 (预测收盘 − 锚定价) / 锚定价排序；
 *   · 三种口径各自在后端全量样本上独立排序、独立成榜，切换时整榜换数据；
 *     行内只展示当前口径那一条路径，不再把另一口径的读数并排展示造成误读；
 *   · 默认展示「低→收（预LC）」，与 T+0 监控的预LC同口径，首屏即可直接对照。
 *
 * 两档都收，但**逐行标档位**、并在顶部标明面板档的实测精度——因为面板档（kronos）在台账上
 * 实测 close MAPE 4.9%、高低包住率仅 38%（engine 档 2.16% / 63%），不标注会让读者把
 * 最不可靠的预测当结论用。
 */
export const FourPriceRankPanel: React.FC<FourPriceRankPanelProps> = ({
  onSelectStock,
  refreshInterval = 60_000,
  className,
}) => {
  /**
   * 档位口径：默认「全部」（榜单完整，兜底行带徽标）；切成「引擎+面板」时后端把
   * 兜底/未标档整行剔除——那批票没有全市场量化快照，跌幅榜前 5 里经常占 3 席。
   */
  const [tierFilter, setTierFilter] = useState<FourPriceTier>('all');
  // 默认与 T+0 监控的「预LC」同口径：低→收，避免首屏把开→收强度误读成低收强度
  const [gainMode, setGainMode] = useState<GainDisplayMode>('low-ohlc');
  /** TOP10 展开开关：默认关闭 → 首屏只展示 TOP5 */
  const [expanded, setExpanded] = useState(false);
  /** 只看持仓：仅做展示过滤，不改变后端排序与 basis 口径 */
  const [holdingOnly, setHoldingOnly] = useState(false);
  const holdingsOverview = useHoldingsOverview();
  const { byCode: holdingByCode, accountId, positions, account, refresh: refreshHoldings } = holdingsOverview;
  /** 「只看持仓」与计数同时覆盖模拟与真实两段 */
  const holdingCount = holdingsOverview.summary.count + holdingsOverview.realSummary.count;
  const availableCash = account?.cashAvailable ?? 0;
  const visibleCount = expanded ? EXPANDED_VISIBLE : DEFAULT_VISIBLE;
  const rankBasis = GAIN_MODE_BASIS[gainMode];
  const gainModeLabel = gainMode === 'day-ohlc' ? '开→收' : gainMode === 'low-ohlc' ? '低→收' : '收盘';
  // 低→收按原始涨幅排名（与 T+0 预LC 同口径），行内另给「LC × 可成交概率」加权值供参考
  // 一次取满 TOP10，展开/收起只是本地截取 → 切换零请求、零等待
  const { data, error, isLoading, isValidating, mutate } = useSWR<FourPriceRank>(
    ['four-price-rank:latest', tierFilter, rankBasis],
    () => getFourPriceRank({ limit: EXPANDED_VISIBLE, tier: tierFilter, basis: rankBasis }),
    { refreshInterval, revalidateOnFocus: false, keepPreviousData: false, shouldRetryOnError: false },
  );

  /**
   * 台账不可用的语义码 → 文案：把「还没生成」和「真的读坏了」分开。
   * 否则首次部署、批次尚未落库时，用户会把正常等待误判成系统故障。
   */
  const ledgerErrorMessage = data?.errorCode === 'ledger_missing'
    ? '台账尚未生成（首个批次写入后自动出现），稍后自动刷新（不影响其它模块）'
    : data?.errorCode === 'ledger_unreadable' || data?.errorCode === 'ledger_corrupt'
      ? '台账暂时不可读（文件被占用或损坏），稍后自动重试（不影响其它模块）'
      : '台账读取失败，稍后自动重试（不影响其它模块）';

  /**
   * 双口径预取：首屏回来后再把另一种口径取进**同一个 SWR 缓存**。
   *
   * 为什么不在切换时才请求：切换口径是高频交互（每天看榜都会来回切），
   * 而 `keepPreviousData: false` 会让列表在等待往返时短暂空掉；
   * 预取后切换直接命中缓存（后端按台账版本缓存，热态 ~15ms），视觉上即时。
   * 用 useSWR 而不是全局 `preload`，是为了让预取与本组件共用同一个 provider，
   * 不会绕开 SWRConfig 写进全局缓存（测试与多实例场景都会互相污染）。
   */
  const otherBases = (Object.values(GAIN_MODE_BASIS) as FourPriceRankBasis[])
    .filter((basis) => basis !== rankBasis);
  useSWR(
    data ? ['four-price-rank:latest', tierFilter, otherBases[0]] : null,
    () => getFourPriceRank({ limit: EXPANDED_VISIBLE, tier: tierFilter, basis: otherBases[0] }),
    { revalidateOnFocus: false, shouldRetryOnError: false, refreshInterval: 0 },
  );
  useSWR(
    data ? ['four-price-rank:latest', tierFilter, otherBases[1]] : null,
    () => getFourPriceRank({ limit: EXPANDED_VISIBLE, tier: tierFilter, basis: otherBases[1] }),
    { revalidateOnFocus: false, shouldRetryOnError: false, refreshInterval: 0 },
  );

  // 公共池覆盖率：点开榜单里的票能否"直接看到报告"，取决于池子铺到多少
  const { data: poolStats } = useSWR(
    'pool-analysis:stats',
    () => poolAnalysisApi.stats(),
    { refreshInterval: 60_000, revalidateOnFocus: false, shouldRetryOnError: false },
  );

  // 后端已按全量样本排好序，这里只做展示截取：默认 TOP5，展开 TOP10
  const allGainers = useMemo(() => data?.gainers ?? [], [data]);
  const allLosers = useMemo(() => data?.losers ?? [], [data]);
  /** 只看持仓：保留后端名次顺序，仅筛出在持仓里的行（不重排） */
  const filterHoldings = useMemo(
    () => (rows: FourPriceRankItem[]) =>
      holdingOnly ? rows.filter((item) => holdingByCode.has(normalizeHoldingCode(item.stockCode))) : rows,
    [holdingByCode, holdingOnly],
  );
  const gainers = filterHoldings(allGainers).slice(0, visibleCount);
  const losers = filterHoldings(allLosers).slice(0, visibleCount);
  const hasRows = allGainers.length > 0 || allLosers.length > 0;
  const canExpand = allGainers.length > DEFAULT_VISIBLE || allLosers.length > DEFAULT_VISIBLE;

  /**
   * 榜单前几只的池报告预热（2026-10-17）：用户在榜单里点开个股时，
   * 缓存里已经有池里那份 → 直接上屏，不用等一次往返。
   *
   * 串行取（上一份回来再取下一份）：慢链路上并发多份会把用户真正点开的那只挤在后面。
   * 只预热前 6 只（涨/跌榜合计），其余仍靠悬停预取。
   */
  const poolWarmKey = useMemo(
    () =>
      Array.from(new Set([...allGainers, ...allLosers].map((item) => item.stockCode)))
        .filter(Boolean)
        .slice(0, expanded ? 12 : 6)
        .join(','),
    [allGainers, allLosers, expanded],
  );
  useEffect(() => {
    if (!poolWarmKey) return;
    let cancelled = false;
    const run = async () => {
      await new Promise((resolve) => window.setTimeout(resolve, 800));
      for (const code of poolWarmKey.split(',')) {
        if (cancelled) return;
        await useStockPoolStore.getState().loadPoolReport(code);
        await new Promise((resolve) => window.setTimeout(resolve, 150));
      }
    };
    void run();
    return () => {
      cancelled = true;
    };
  }, [poolWarmKey]);

  // 样本 / 台账自检：后端算好回传，这里只负责把结果写在脸上（有告警/未通过就把明细直接铺开）
  const selfCheck = data?.selfCheck ?? null;
  const selfCheckProblems = selfCheck ? selfCheck.checks.filter((c) => c.level !== 'ok') : [];
  const selfCheckPassed = selfCheck ? selfCheck.checks.filter((c) => c.level === 'ok').length : 0;
  // 覆盖率展示"能与本次样本对上"的只数：池表行数会把带 `.SZ` 后缀的回填行、
  // 同一只票的重复行都算进去（线上实测 284 行 → 实际只对上 279 只），直接拿来当分子会虚高。
  const poolMatched = poolStats?.matchedTotal ?? poolStats?.total ?? 0;
  const poolOutsideSample = poolStats?.outsideSample ?? 0;
  /**
   * 目标日批次完成度（进度条）：最新台账目标日已写入多少只 / 全市场门槛。
   *
   * 回退时最新日还没达到门槛，用后端算好的 `latestLedger*` 三项；未回退时最新日即当前
   * 目标日，用样本数 / universe。低于 90%（UNIVERSE_MIN_RATIO）用琥珀色，提醒该批次
   * 不完整、榜单会自动回退到上一个达标批次。
   */
  const batchProgress = useMemo(() => {
    if (!data) return null;
    if (data.targetDateFallback && data.latestLedgerTargetDate) {
      if (typeof data.latestLedgerProgressPct !== 'number') return null;
      return {
        date: data.latestLedgerTargetDate,
        done: data.latestLedgerCohortSize ?? null,
        total: data.latestLedgerThreshold ?? null,
        pct: data.latestLedgerProgressPct,
      };
    }
    if (!data.targetDate || typeof data.coveragePct !== 'number') return null;
    return {
      date: data.targetDate,
      done: data.cohortSize,
      total: data.universeSize ?? null,
      pct: data.coveragePct,
    };
  }, [data]);
  // 该目标日被「引擎+面板」口径排除掉的只数（兜底 + 未标档），给开关的悬停解释用
  const excludedFallback = data?.excludedFallback ?? 0;
  // 全市场分布 + 榜单聚合：后端与名次同源算好，这里只做展示（旧后端不返回时整行不渲染）
  const stats = data?.stats ?? null;
  const statsBasisLabel = stats
    ? stats.basis === 'open_to_close'
      ? '开→收'
      : stats.basis === 'low_to_close'
        ? '低→收'
        : '前收→收'
    : '';
  const ledgerControls = (
    <div className="ml-auto flex flex-wrap items-center justify-end gap-1.5">
      <Tooltip
        content={
          expanded
            ? uiText('auto.components.2503')
            : uiText('auto.components.2504')
        }
      >
        <button
          type="button"
          role="switch"
          aria-checked={expanded}
          aria-label={expanded ? uiText('auto.components.2505') : uiText('auto.components.2506')}
          data-testid="four-price-top10-toggle"
          data-state={expanded ? 'expanded' : 'collapsed'}
          disabled={!canExpand}
          onClick={() => setExpanded((value) => !value)}
          className={cn(
            'flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-bold transition-colors disabled:cursor-not-allowed disabled:opacity-40',
            expanded
              ? 'border-primary/40 bg-primary/15 text-primary'
              : 'border-border/50 text-muted-text hover:text-foreground',
          )}
        >
          {expanded ? <Minimize2 className="h-3 w-3" /> : <Maximize2 className="h-3 w-3" />}
          <span className="md:hidden">{expanded ? '📋TOP5' : '📋TOP10'}</span>
          <span className="hidden md:inline">{expanded ? uiText('auto.components.649') : uiText('auto.components.650')}</span>
        </button>
      </Tooltip>
      <Tooltip content="只显示当前持仓个股（保留后端名次顺序，不改变排序口径）">
        <button
          type="button"
          role="switch"
          aria-checked={holdingOnly}
          aria-label="只看持仓"
          data-testid="four-price-holding-only"
          disabled={holdingCount === 0}
          onClick={() => setHoldingOnly((value) => !value)}
          className={cn(
            'flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-bold transition-colors disabled:cursor-not-allowed disabled:opacity-40',
            holdingOnly
              ? 'border-cyan/40 bg-cyan/15 text-cyan'
              : 'border-border/50 text-muted-text hover:text-foreground',
          )}
        >
          💼<span className="md:hidden">持仓</span>
          <span className="hidden md:inline">只看持仓{holdingCount > 0 ? `（${holdingCount}）` : ''}</span>
        </button>
      </Tooltip>
      <div
        className="flex flex-wrap items-center gap-0.5 rounded border border-border/50"
        data-testid="four-price-tier-filter"
        role="group"
        aria-label={uiText('auto.components.651')}
      >
        {[
          { value: 'all' as FourPriceTier, label: '同时全部', short: '全部', tip: '引擎 / 面板 / 兜底同时展示（兜底行带徽标）' },
          {
            value: 'strict' as FourPriceTier,
            label: '引擎+面板',
            short: '双档',
            tip: `只收引擎与面板两档${
              excludedFallback > 0 ? `，剔除兜底/未标档 ${excludedFallback} 只` : ''
            }`,
          },
        ].map((option) => (
          <Tooltip key={option.value} content={option.tip}>
            <button
              type="button"
              aria-pressed={tierFilter === option.value}
              data-testid={`four-price-tier-${option.value}`}
              onClick={() => setTierFilter(option.value)}
              className={cn(
                'whitespace-nowrap px-1.5 py-0.5 text-[10px] font-bold transition-colors',
                tierFilter === option.value
                  ? 'bg-primary/15 text-primary'
                  : 'text-muted-text hover:text-foreground',
              )}
            >
              <span className="md:hidden">{option.short}</span>
              <span className="hidden md:inline">{option.label}</span>
            </button>
          </Tooltip>
        ))}
      </div>
      <div
        className="flex flex-wrap items-center gap-0.5 rounded border border-border/50"
        data-testid="four-price-gain-mode"
        role="group"
        aria-label={uiText('auto.components.652')}
      >
        {([
          {
            value: 'day-ohlc' as GainDisplayMode,
            label: '日内 开→收',
            short: '📈开→收',
            tip: '日内开→收：按预测开盘到预测收盘的全市场涨幅独立排序（不与低→收混排）',
          },
          {
            value: 'low-ohlc' as GainDisplayMode,
            label: '日内 低→收（预LC）',
            short: '📉低→收',
            tip: '日内低→收（预LC）：按预测最低→预测收盘涨幅（原始 LC）独立排序，行内另给「LC × 可成交概率」加权值，提示这个低点大概率的可成交性',
          },
          {
            value: 'prev-close' as GainDisplayMode,
            label: '持仓 前收→收盘',
            short: '💼前收→收',
            tip: '持仓口径：按锚定前收到预测收盘的全市场涨幅排序，用于持仓盈亏判断',
          },
        ]).map((option) => (
          <Tooltip key={option.value} content={option.tip}>
            <button
              type="button"
              aria-pressed={gainMode === option.value}
              data-testid={`four-price-gain-${option.value}`}
              onClick={() => setGainMode(option.value)}
              className={cn(
                'whitespace-nowrap px-1.5 py-0.5 text-[10px] font-bold transition-colors',
                gainMode === option.value
                  ? 'bg-primary/15 text-primary'
                  : 'text-muted-text hover:text-foreground',
              )}
            >
              <span className="md:hidden">{option.short}</span>
              <span className="hidden md:inline">{option.label}</span>
            </button>
          </Tooltip>
        ))}
      </div>
    </div>
  );

  const renderRow = (item: FourPriceRankItem, tone: 'up' | 'down') => {
    const pct = item.expectedPct ?? 0;
    const openToClosePct = item.openToClosePct ?? pctBetween(item.close, item.open);
    const lowToClosePct = item.lowToClosePct ?? pctBetween(item.close, item.low);
    // 开→收 / 低→收 共用同一套渲染，靠 path* 决定当前榜单展示哪条路径
    const pathLabel = gainMode === 'day-ohlc' ? '开→收' : '低→收';
    const pathPrice = gainMode === 'day-ohlc' ? item.open : item.low;
    const pathPct = gainMode === 'day-ohlc' ? openToClosePct : lowToClosePct;
    // 名次按原始 LC；加权值（LC × 可成交概率）只提示这个低点大概率买不买得到。
    const lowToCloseAdjPct =
      item.lowToCloseAdjPct ??
      (lowToClosePct != null && item.fillProb != null ? lowToClosePct * item.fillProb : null);
    const tier = (item.engineTier || '').toLowerCase();
    const tierMeta = TIER_META[tier] ?? UNKNOWN_TIER;
    // 低价待核：锚定价过低（<1 元）常见于面值退市风险股或行情错价，只标注不删除
    const lowPriceSuspect = item.anchorClose != null && item.anchorClose < 1;
    const holding = holdingByCode.get(normalizeHoldingCode(item.stockCode)) ?? null;
    return (
      <div key={`${tone}-${item.stockCode}`} className="group relative">
        {/* 单行不换行：名称列 flex-1 自适应收缩（超出省略），右侧价格/概率列 shrink-0 保持完整 */}
        <button
          type="button"
          onClick={() => onSelectStock?.(item.stockCode, item.stockName ?? undefined)}
          // 悬停即预取公共池报告：点开时命中缓存"秒开"，不用等一次网络往返（2026-10-17）
          onMouseEnter={() => useStockPoolStore.getState().prefetchPoolReport(item.stockCode)}
          onTouchStart={() => useStockPoolStore.getState().prefetchPoolReport(item.stockCode)}
          onFocus={() => useStockPoolStore.getState().prefetchPoolReport(item.stockCode)}
          // 持仓行左侧色条 + 阈值告警底色：榜单里不点开也能一眼看到自己的票
          className={cn(
            'flex w-full min-w-0 flex-nowrap items-center gap-x-1.5 overflow-hidden rounded-md border border-border/40 bg-background/40 px-2 py-1 text-left transition-colors hover:border-primary/40 hover:bg-primary/[0.06]',
            holding && 'border-l-2 border-l-cyan/70',
            holding?.alertState === 'breach'
              ? 'ring-1 ring-danger/50'
              : holding?.alertState === 'near'
                ? 'ring-1 ring-warning/40'
                : '',
          )}
        >
          <span className="flex min-w-0 flex-1 items-center gap-1">
            <span className="truncate text-[11px] font-bold text-foreground">{item.stockName || item.stockCode}</span>
            <span className="shrink-0 font-mono text-[10px] text-muted-text">{item.stockCode}</span>
            <Tooltip content={tierMeta.tip}>
              <span className={cn('shrink-0 rounded border px-1 py-px text-[9px] font-bold', tierMeta.className)}>
                {tierMeta.label}
              </span>
            </Tooltip>
            {lowPriceSuspect ? (
              <Tooltip content={`锚定价 ${item.anchorClose?.toFixed(2)} 元偏低，可能是面值退市风险股或行情错价，请人工核对`}>
                <span className="shrink-0 rounded border border-amber-500/40 bg-amber-500/10 px-1 py-px text-[9px] font-bold text-amber-500">
                  {uiText('auto.components.653')}
                </span>
              </Tooltip>
            ) : null}
            {holding ? (
              <HoldingBadge holding={holding} compact className="hidden shrink-0 sm:inline-flex" />
            ) : null}
          </span>
          {gainMode !== 'prev-close' ? (
            // 开→收 / 低→收 各自独立成榜：只展示当前排序依据那一条路径，避免把另一口径的读数误当名次。
            <Tooltip
              content={
                gainMode === 'day-ohlc'
                  ? '日内开→收：(预测收盘 − 预测开盘) / 预测开盘'
                  : '日内低→收（预LC）：(预测收盘 − 预测最低) / 预测最低'
              }
              className="shrink-0"
            >
              <span
                data-testid={`four-price-day-gains-${item.stockCode}`}
                className="flex shrink-0 flex-nowrap items-center gap-x-1 whitespace-nowrap font-mono text-[9px] tabular-nums"
              >
                <span className="text-muted-text">{pathLabel}</span>
                {/* 窄屏（<640px）只留涨跌幅，价格数值让位给股票名，避免右侧列被 overflow-hidden 裁掉 */}
                <span className="hidden text-foreground sm:inline">
                  {pathPrice != null ? pathPrice.toFixed(2) : '--'}
                </span>
                <span
                  className={cn(
                    'font-bold',
                    pathPct == null || pathPct === 0
                      ? 'text-muted-text'
                      : pathPct > 0
                        ? 'text-danger'
                        : 'text-success',
                  )}
                >
                  {formatPct(pathPct)}
                </span>
                {/* 可成交性参考（低→收时）：原始 LC 挂得深的票，加权值会明显缩水 */}
                {gainMode === 'low-ohlc' && lowToCloseAdjPct != null ? (
                  <Tooltip
                    content={`可成交性参考：低→收 × 可成交概率 = ${formatPct(lowToClosePct)} × ${
                      item.fillProb != null ? `${Math.round(item.fillProb * 100)}%` : '--'
                    } = ${formatPct(lowToCloseAdjPct)}（名次仍按左侧原始低→收排序）`}
                    className="shrink-0"
                  >
                    <span
                      data-testid={`four-price-lc-weighted-${item.stockCode}`}
                      className="hidden text-muted-text sm:inline"
                    >
                      {`加权 ${formatPct(lowToCloseAdjPct)}`}
                    </span>
                  </Tooltip>
                ) : null}
              </span>
            </Tooltip>
          ) : (
            <>
              <span className="shrink-0 whitespace-nowrap font-mono text-[10px] tabular-nums text-muted-text">
                {item.anchorClose != null ? item.anchorClose.toFixed(2) : '--'}
                <span className="mx-0.5">→</span>
                <span className="text-foreground">{item.expectedClose != null ? item.expectedClose.toFixed(2) : '--'}</span>
              </span>
              <span
                className={cn(
                  'shrink-0 whitespace-nowrap font-mono text-[11px] font-bold tabular-nums',
                  tone === 'up' ? 'text-danger' : 'text-success',
                )}
              >
                {pct > 0 ? '+' : ''}
                {pct.toFixed(2)}%
              </span>
            </>
          )}
          {/* 回看列：该目标日**收盘后**才知道的真实涨跌（后端 dev_close_pct），只有历史目标日才有。
              未收盘时整列不渲染，避免在行内留出一段永久空白。 */}
          {item.devClosePct != null ? (
            <Tooltip content={`收盘后回看：当日实际涨跌 ${item.devClosePct > 0 ? '+' : ''}${item.devClosePct.toFixed(2)}%`}>
              <span
                data-testid={`four-price-rank-actual-${item.stockCode}`}
                className={cn(
                  // 窄屏隐藏回看列（<640px），把宽度留给股票名与收涨概率，避免整列被裁
                  'hidden shrink-0 whitespace-nowrap font-mono text-[10px] tabular-nums sm:inline',
                  item.devClosePct > 0 ? 'text-danger' : 'text-success',
                )}
              >
                {`${item.devClosePct > 0 ? '+' : ''}${item.devClosePct.toFixed(2)}%`}
              </span>
            </Tooltip>
          ) : null}
          <Tooltip content={item.probUp != null ? `模型给出的收涨概率 ${item.probUp.toFixed(1)}%` : uiText('auto.components.2507')}>
            <span
              className="shrink-0 whitespace-nowrap text-right font-mono text-[10px] tabular-nums text-muted-text"
            >
              {item.probUp != null ? `${Math.round(item.probUp)}%` : '--'}
            </span>
          </Tooltip>
        </button>
        {/* 持仓行的快捷操作：悬停浮在行右端，避免把加减仓按钮塞进不可嵌套的 button 里 */}
        {holding && holding.source === 'sim' && accountId != null ? (
          <div className="pointer-events-none absolute inset-y-0 right-0 hidden items-center pr-1 opacity-0 transition-opacity group-hover:pointer-events-auto group-hover:opacity-100 group-focus-within:pointer-events-auto group-focus-within:opacity-100 sm:flex">
            <div className="rounded-md border border-border/70 bg-card/95 px-1 py-0.5 shadow-lg">
              <PositionQuickActions
                compact
                holding={holding}
                accountId={accountId}
                positions={positions}
                availableCash={availableCash}
                onChanged={() => void refreshHoldings()}
              />
            </div>
          </div>
        ) : null}
      </div>
    );
  };

  return (
    <div className={cn('dashboard-card p-2.5 md:p-3', className)} data-testid="four-price-rank-panel">
      {/* 头两行：第一行标题 + 目标日 + 右侧图标；样本/覆盖/时间放第二行。
          窄屏下如果全塞一行，时间串会把下载/刷新图标挤到下一行左侧，看起来像浮着一颗圆点。 */}
      <div className="flex items-center gap-2">
        <span className="min-w-0 truncate text-sm font-bold text-foreground">{uiText('auto.components.655')}</span>
        <span className="shrink-0 rounded border border-border/50 bg-surface/40 px-1.5 py-0.5 font-mono text-[10px] text-muted-text">
          {uiText('auto.components.289')} {data?.targetDate ?? '--'}
        </span>
        <div className="ml-auto flex shrink-0 items-center gap-1">
          <Tooltip content={uiText('auto.components.661')}>
            <a
              href={fourPriceRankCsvUrl(data?.targetDate, tierFilter, rankBasis)}
              download
              data-testid="four-price-rank-csv"
              aria-label={uiText('auto.components.662')}
              className="rounded-md border border-border/50 bg-background/60 p-1 text-muted-text transition-colors hover:text-foreground"
            >
              <Download className="h-3 w-3" />
            </a>
          </Tooltip>
          <button
            type="button"
            onClick={() => void mutate()}
            aria-label={uiText('auto.components.663')}
            className="rounded-md border border-border/50 bg-background/60 p-1 text-muted-text transition-colors hover:text-foreground"
          >
            <RefreshCw className={cn('h-3 w-3', isValidating && 'animate-spin')} />
          </button>
        </div>
      </div>
      {/* 持仓汇总：与其它三个面板同一数据源（useHoldingsOverview），展开即是持仓管理表 */}
      <HoldingsSummaryBar overview={holdingsOverview} className="mt-2" />
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 font-mono text-[10px] text-muted-text">
        <Tooltip content={uiText('auto.components.656')}>
          <span>
            {uiText('auto.components.657')} {data?.cohortSize ?? 0} {uiText('auto.components.292')}
            {typeof data?.rankedSize === 'number' ? ` · 排名 ${data.rankedSize} 只` : ''}
            {/* 台账写入时刻在窄屏收起：字数太长，会把「样本 / 排名」本身挤断 */}
            <span className="hidden sm:inline">
              {' · '}{uiText('auto.components.658')} {data?.asOf ? data.asOf.slice(5, 16).replace('T', ' ') : '--'}
            </span>
          </span>
        </Tooltip>
        {poolStats?.universeSize ? (
          <Tooltip
            content={
              `全市场口径：台账 ∪ 全量四价同目标日共 ${poolStats.universeSize} 只（已按去后缀去重），`
              + `公共池已铺 ${poolMatched} 只`
              + `（池表共 ${poolStats.total} 行`
              + `${poolOutsideSample > 0 ? `，另有 ${poolOutsideSample} 只不在本次样本` : ''}）`
              + '；池里有的票点开直接看报告，不用等分析；其余按「一次性全量回填 + 滚动刷新」补齐'
            }
          >
            <span
              data-testid="four-price-pool-coverage"
              className="rounded border border-primary/30 bg-primary/10 px-1.5 py-0.5 font-mono text-[10px] font-bold text-primary"
            >
              {uiText('auto.components.660')} {poolMatched}/{poolStats.universeSize}
              {typeof poolStats.coveragePct === 'number' ? `（${poolStats.coveragePct}%）` : ''}
            </span>
          </Tooltip>
        ) : null}
        {batchProgress ? (
          <Tooltip
            content={
              `${batchProgress.date} 目标日批次完成度：可用样本 ${batchProgress.done ?? '—'}/${batchProgress.total ?? '—'}`
              + `（门槛约为全市场 90%）；低于门槛时榜单会回退到最近一个达标批次。`
            }
          >
            <span data-testid="four-price-batch-progress" className="flex items-center gap-1.5">
              <span className="relative h-1 w-12 shrink-0 overflow-hidden rounded-full bg-border/60">
                <span
                  className={cn(
                    'absolute inset-y-0 left-0 rounded-full transition-[width]',
                    batchProgress.pct >= 90 ? 'bg-success' : 'bg-amber-500',
                  )}
                  style={{ width: `${Math.min(100, Math.max(0, batchProgress.pct))}%` }}
                />
              </span>
              <span
                className={cn(
                  'whitespace-nowrap font-mono tabular-nums',
                  batchProgress.pct >= 90 ? 'text-success' : 'text-amber-400',
                )}
              >
                {`${batchProgress.date.slice(5)} 批次 ${batchProgress.done ?? '—'}/${batchProgress.total ?? '—'} · 完成度 ${batchProgress.pct}%`}
              </span>
            </span>
          </Tooltip>
        ) : null}
      </div>

      {/* 样本 / 台账自检：把"这张榜凭什么可信"显示出来（悬停看 9 项明细，有问题的直接铺在行内） */}
      {selfCheck ? (
        <div
          data-testid="four-price-self-check"
          className={cn(
            'mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border px-2 py-1 text-[10px] leading-snug',
            selfCheck.status === 'ok'
              ? 'border-success/25 bg-success/[0.06]'
              : selfCheck.status === 'warn'
                ? 'border-amber-500/30 bg-amber-500/[0.07]'
                : 'border-danger/30 bg-danger/5',
          )}
        >
          <Tooltip
            content={
              <div className="max-w-[440px] space-y-0.5">
                {selfCheck.checks.map((check) => (
                  <div key={check.key}>
                    {check.level === 'ok' ? '✓' : check.level === 'warn' ? '⚠' : '✗'} {check.label}：
                    {check.detail}
                  </div>
                ))}
                <div className="pt-0.5 text-muted-text">
                  {uiText('auto.components.2508')} {selfCheck.checkedAt.replace('T', ' ')} {uiText('auto.components.2509')} {selfCheck.rawRows} {uiText('auto.components.2510')}{' '}
                  {selfCheck.usableRows} {uiText('auto.components.2511')}
                </div>
              </div>
            }
          >
            <span
              className={cn(
                'inline-flex shrink-0 items-center gap-1 rounded px-1.5 py-0.5 font-bold ring-1',
                selfCheck.status === 'ok'
                  ? 'bg-success/10 text-success ring-success/25'
                  : selfCheck.status === 'warn'
                    ? 'bg-amber-500/10 text-amber-400 ring-amber-500/25'
                    : 'bg-danger/10 text-danger ring-danger/25',
              )}
            >
              <ShieldCheck className="h-3 w-3" />
              {uiText('auto.components.664')} {SELF_CHECK_LABEL[selfCheck.status]} {selfCheckPassed}/{selfCheck.checks.length}
            </span>
          </Tooltip>
          {selfCheckProblems.length > 0 ? (
            selfCheckProblems.map((check) => (
              <span
                key={check.key}
                className={check.level === 'fail' ? 'font-medium text-danger' : 'font-medium text-amber-400'}
              >
                {check.label}：{check.detail}
              </span>
            ))
          ) : (
            <span className="text-muted-text">{selfCheck.summary}</span>
          )}
          {ledgerControls}
        </div>
      ) : (
        <div className="mt-2 flex justify-end">{ledgerControls}</div>
      )}

      {/* 精度提示：两档都收，但面板档实测精度明显更差，必须写在脸上 */}
      <div className="mt-2 flex items-start gap-1.5 rounded-md border border-amber-500/25 bg-amber-500/[0.06] px-2 py-1 text-[10px] leading-snug text-muted-text">
        <AlertTriangle className="mt-px h-3 w-3 shrink-0 text-amber-500" />
        <span>
          {uiText('auto.components.665')}
        </span>
      </div>

      {/* 全市场口径说明（2026-10-31 升级）：合并台账 + 全量四价文件后按 universe 报覆盖率；
          默认目标日会自动跳过盘中监控小批次，回退到最近的全市场批次。
          同时点明与 T+0「低→收 / 预LC」涨幅并非同一口径，避免把 13%~15% 误读成榜单漏排。 */}
      {data?.cohortSize ? (
        <div
          data-testid="four-price-scope-note"
          className="mt-1.5 space-y-0.5 rounded-md border border-border/50 bg-surface/40 px-2 py-1 text-[10px] leading-snug text-muted-text"
        >
          <div>
            {data.universeSize
              ? uiText('dashboard.fourPrice.scopeFull', {
                  count: data.cohortSize,
                  universe: data.universeSize,
                  pct: data.coveragePct != null ? data.coveragePct.toFixed(2) : '—',
                })
              : uiText('dashboard.fourPrice.scopePartial', { count: data.cohortSize })}
          </div>
          {data.targetDateFallback && data.latestLedgerTargetDate ? (
            <div className="text-amber-500/90">
              {uiText('dashboard.fourPrice.scopeFallback', {
                date: data.targetDate ?? '—',
                latest: data.latestLedgerTargetDate,
                samples: data.latestLedgerCohortSize ?? '—',
                threshold: data.latestLedgerThreshold ?? '—',
                progress: data.latestLedgerProgressPct ?? '—',
              })}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* 全市场分布 + 榜单聚合（2026-11-11）：只给榜单不给分布，会把"榜头 +5%"误读成全市场普涨。
          分布与名次同源（后端按当前 basis 在同一批可排名行上算），所以切换口径时两者永远对齐。 */}
      {stats && stats.n > 0 ? (
        <Tooltip
          content={
            <div className="max-w-[460px] space-y-0.5">
              <div className="font-bold">
                {`${statsBasisLabel}全市场分布（n=${stats.n}）：均值 ${formatPct(stats.meanPct)} · 中位 ${formatPct(stats.medianPct)} · p90 ${formatPct(stats.p90Pct)} · p10 ${formatPct(stats.p10Pct)}`}
              </div>
              <div>
                {`预测振幅中位 ${formatPct(stats.amplitudeMedianPct)} · 可成交概率中位 ${
                  stats.fillProbMedian != null ? `${Math.round(stats.fillProbMedian * 100)}%` : '--'
                }`}
              </div>
              <div>
                {`档位构成：引擎 ${stats.tierCounts?.engine ?? 0} / 面板 ${stats.tierCounts?.kronos ?? 0} / 兜底 ${stats.tierCounts?.fallback ?? 0}`}
              </div>
              <div>
                {`榜单聚合（TOP${stats.topN}）：涨榜中位 ${formatPct(stats.gainersMedianPct)}（均值 ${formatPct(stats.gainersMeanPct)}）· 跌榜中位 ${formatPct(stats.losersMedianPct)}（均值 ${formatPct(stats.losersMeanPct)}）`}
              </div>
              <div>
                {`涨榜相对全市场中位 ${stats.gainersExcessPct != null ? `${stats.gainersExcessPct > 0 ? '+' : ''}${stats.gainersExcessPct.toFixed(2)}pp` : '--'}${
                  stats.gainersMultiple != null ? `（${stats.gainersMultiple}×）` : ''
                }`}
              </div>
              <div className="pt-0.5 text-muted-text">
                涨/跌/平 固定按前收→收；中位、分位按当前排序口径；可成交概率、振幅是口径无关的旁路读数；行内加权值（LC × 可成交概率）只提示可成交性，不参与排名。
              </div>
            </div>
          }
        >
          <div
            data-testid="four-price-aggregate"
            className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-md border border-border/40 bg-background/30 px-2 py-1 font-mono text-[10px] leading-snug text-muted-text"
          >
            <span className="text-foreground/80">
              {`全市场 ${stats.n} 只：`}
              <span className="text-danger">{`涨 ${stats.up}`}</span>
              {' / '}
              <span className="text-success">{`跌 ${stats.down}`}</span>
              {' / '}
              <span>{`平 ${stats.flat}`}</span>
            </span>
            <span>{`${statsBasisLabel}中位 ${formatPct(stats.medianPct)}`}</span>
            <span className="hidden sm:inline">
              {`p90 ${formatPct(stats.p90Pct)} / p10 ${formatPct(stats.p10Pct)}`}
            </span>
            <span className="hidden md:inline">
              {`可成交中位 ${
                stats.fillProbMedian != null ? `${Math.round(stats.fillProbMedian * 100)}%` : '--'
              }`}
            </span>
          </div>
        </Tooltip>
      ) : null}

      {error || data?.error ? (
        <div className="mt-2 rounded-md border border-danger/30 bg-danger/5 px-2 py-1.5 text-[10px] text-danger">
          {ledgerErrorMessage}
        </div>
      ) : isLoading && !hasRows ? (
        <div className="mt-2 px-2 py-3 text-center text-[10px] text-muted-text">{uiText('auto.components.666')}</div>
      ) : !hasRows ? (
        <div className="mt-2 px-2 py-3 text-center text-[10px] text-muted-text">
          {uiText('auto.components.667')}
        </div>
      ) : holdingOnly && gainers.length === 0 && losers.length === 0 ? (
        <div className="mt-2 px-2 py-3 text-center text-[10px] text-muted-text">
          当前「{gainModeLabel}」TOP{visibleCount} 内没有你的持仓标的（持仓只做叠加标识，不参与排名计算）
        </div>
      ) : (
        <div className="mt-2 flex flex-col gap-2 lg:flex-row lg:items-start lg:gap-3">
          <div className="min-w-0 flex-1">
            <div className="mb-1 flex items-center gap-1.5 text-[10px] font-bold text-danger">
              <TrendingUp className="h-3 w-3" />
              {`${gainModeLabel}预期涨幅前 ${visibleCount}`}
            </div>
            <div className="space-y-1" data-testid="four-price-rank-gainers">
              {gainers.length > 0 ? gainers.map((item) => renderRow(item, 'up')) : (
                <div className="px-2 py-2 text-center text-[10px] text-muted-text">
                  {holdingOnly ? `TOP${visibleCount} 内无持仓` : uiText('auto.components.668')}
                </div>
              )}
            </div>
          </div>
          <div className="min-w-0 flex-1">
            <div className="mb-1 flex items-center gap-1.5 text-[10px] font-bold text-success">
              <TrendingDown className="h-3 w-3" />
              {`${gainModeLabel}预期跌幅前 ${visibleCount}`}
            </div>
            <div className="space-y-1" data-testid="four-price-rank-losers">
              {losers.length > 0 ? losers.map((item) => renderRow(item, 'down')) : (
                <div className="px-2 py-2 text-center text-[10px] text-muted-text">
                  {holdingOnly ? `TOP${visibleCount} 内无持仓` : uiText('auto.components.668')}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {data?.caliber ? (
        <div className="mt-2 text-[9px] leading-snug text-muted-text">{uiText('auto.components.669')}{data.caliber}</div>
      ) : null}
    </div>
  );
};

export default FourPriceRankPanel;
