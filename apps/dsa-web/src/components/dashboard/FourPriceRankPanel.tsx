import React, { useEffect, useMemo, useRef, useState } from 'react';
import useSWR from 'swr';
import { ChevronDown, Download, Maximize2, Minimize2, RefreshCw, ShieldCheck, TrendingDown, TrendingUp } from 'lucide-react';
import { AnchoredPortal, DataFreshnessBadge, Tooltip } from '../common';
import { cn } from '../../utils/cn';
import { readFourPriceRankFirst, readPersistedFlag, writeFourPriceRankFirst, writePersistedFlag } from '../../utils/persistedFlag';
import {
  fourPriceRankCsvUrl,
  getFourPriceRank,
  type FourPriceRank,
  type FourPriceRankBasis,
  type FourPriceRankItem,
  type FourPriceRecentAccuracy,
  type FourPriceAccuracyFilter,
  type FourPriceSelfCheckLevel,
} from '../../api/jiayiScore';
import { poolAnalysisApi } from '../../api/poolAnalysis';
import { useStockPoolStore } from '../../stores/stockPoolStore';
import { useHoldingsOverview, normalizeHoldingCode } from '../../hooks/useHoldingsOverview';
import { useRealtimeQuotesBatch } from '../../hooks/useRealtimeQuote';
import { evaluateOhlcTouch, ohlcTouchClass, OHLC_TOUCH_TOLERANCE_PCT, type OhlcTouchEval } from '../../utils/ohlcTouch';
import { useHoldingsOhlcForecast } from '../../hooks/useHoldingsOhlcForecast';
import {
  buildHoldingDecision,
  buildHoldingDecisionFromRankless,
  sortHoldingDecisions,
  HOLDING_ACTION_TONE,
  type HoldingDecision,
} from '../../utils/holdingDecision';
import { HoldingsSummaryBar } from '../holdings/HoldingsSummaryBar';
import { TempHoldingsPanel } from '../holdings/TempHoldingsPanel';
import { CandidateScorePanel } from '../holdings/CandidateScorePanel';
import { FourPriceRankHelpButton } from './FourPriceRankHelpButton';
import { HoldingBadge } from '../holdings/HoldingBadge';
import { PositionQuickActions } from '../holdings/PositionQuickActions';
import { uiText } from '../../i18n/translate';

const SELF_CHECK_LABEL: Record<FourPriceSelfCheckLevel, string> = {
  ok: '通过',
  warn: '告警',
  fail: '未通过',
};

/** 「只看高精度」默认开启，并记住用户最后一次选择（关闭后下次仍保持全量）。 */
const ACCURACY_HIGH_KEY = 'dsa_four_price_accuracy_high';
/** 「HL 触价闪烁提醒」默认开启；用户可关掉 quiesce 闪烁，记住最后一次选择。 */
const HL_TOUCH_ALERT_KEY = 'dsa_four_price_hl_touch_alert';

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
const TIER_META: Record<string, { label: string; className: string; tip: string; hideInRow?: boolean }> = {
  engine: {
    label: '引擎',
    className: 'text-primary',
    tip: '历史台账来源标注：引擎档（确定性引擎）｜预期涨幅按 (预测收盘−锚定价)/锚定价 计；当前预测口径由系统单选决定，徽标不代表可切换口径',
  },
  kronos: {
    label: '面板',
    className: 'text-amber-500',
    // 系统已收敛为单一口径（默认面板级 Kronos），逐行标「面板」无区分价值，行内不再显示；
    // 该档来源与历史实测仍保留在顶部说明与档位构成统计里（2026-12-14 用户要求）。
    hideInRow: true,
    tip: '历史台账来源标注：面板档（Kronos）｜历史实测 close MAPE 4.9%、高低包住率 38%，仅供对照，不是精度推荐也不代表可切换口径',
  },
  random: {
    label: '随机',
    className: 'text-purple-500',
    tip: '历史台账来源标注：随机游走｜按 EWMA 波动率随机生成次日路径，仅作基线对照',
  },
  fallback: {
    label: '兜底',
    className: 'text-muted-text',
    tip: '历史台账来源标注：兜底档｜该标的没有全市场量化快照（次新/北交所等），精度最低；当前口径单选严格，不按徽标换档',
  },
};
const UNKNOWN_TIER = {
  label: '未标档',
  className: 'text-muted-text',
  tip: '台账没写档位（老批次写入）｜预期涨幅按 (预测收盘−锚定价)/锚定价 计',
};

type GainDisplayMode = 'composite' | 'day-ohlc' | 'low-ohlc' | 'prev-close';

/**
 * 四种排序依据（**不是预测来源口径**）：综合强度 / 开→收 / 低→收（预LC）/ 前收→收。
 *
 * 系统只有一个预测来源口径（FORECAST_ENGINE_MODE 单选严格），这四项只是同一批样本的
 * 排序键。三条涨幅各自的「名次」不能直接比大小（开→收第 1 与低→收第 1 不是同一把尺子），
 * 后端把每条依据先归一成**该依据全样本百分位（0~100）**，再等权平均得到综合分：
 * 综合榜与单依据榜都基于同一份全量样本，行内同时带三条百分位与综合名次，因此可横向对照。
 */
const GAIN_MODE_BASIS: Record<GainDisplayMode, FourPriceRankBasis> = {
  composite: 'composite',
  'day-ohlc': 'open_to_close',
  'low-ohlc': 'low_to_close',
  'prev-close': 'prev_close',
};

/**
 * 口径去重（2026-12-13）：系统当前只有一个预测来源口径（FORECAST_ENGINE_MODE 单选严格，
 * 默认面板级 Kronos），选中口径不可用直接报缺失、不静默降级。行内徽标只标历史台账行的
 * 来源档位，不再是可切换口径；四个排序依据只是同一批样本的排序键，也不再单独铺一排按钮
 * 跟「档位口径」重复。工具条上只留**一个下拉入口**，点开后再选，功能不丢但视觉干净。
 */
const GAIN_MODE_OPTIONS: Array<{
  value: GainDisplayMode;
  label: string;
  short: string;
  tip: string;
}> = [
  {
    value: 'composite',
    label: '综合 全口径',
    short: '综合',
    tip: '排序依据（非预测来源口径）：前收→收 / 开→收 / 低→收 三条涨幅先各自归一成全量百分位（0~100），再等权平均后排序；三条依据的名次在同一份全量样本上可横向对照；行内并列展示「低→收」原始涨幅，便于直接对照买点路径',
  },
  {
    value: 'day-ohlc',
    label: '日内 开→收',
    short: '开→收',
    tip: '排序依据（非预测来源口径）：按预测开盘到预测收盘的全市场涨幅独立排序；行内同时给出综合分，便于与其它排序依据对照',
  },
  {
    value: 'low-ohlc',
    label: '日内 低→收（预LC）',
    short: '低→收',
    tip: '排序依据（非预测来源口径）：按预测最低→预测收盘涨幅（原始 LC）独立排序，直接展示原始涨幅数值；行内同时给出综合分',
  },
  {
    value: 'prev-close',
    label: '持仓 前收→收盘',
    short: '前收→收',
    tip: '排序依据（非预测来源口径）：按锚定前收到预测收盘的全市场涨幅排序，用于持仓盈亏判断',
  },
];

/** 榜单默认展示条数 / 展开后的条数（排名始终在后端全量样本上完成，这里只截取展示） */
const DEFAULT_VISIBLE = 5;
const EXPANDED_VISIBLE = 10;

/**
 * 持仓决策动作的徽标配色（涨红跌绿：加仓红、减/清绿、观察灰、回避琥珀）。
 * 2026-12-14 角标统一精简：去掉 border/bg/padding，只留语义文字色，与触价 EMOJI 角标同款紧凑。
 */
const DECISION_TONE_CLASS: Record<'danger' | 'success' | 'warning' | 'muted', string> = {
  danger: 'text-danger',
  success: 'text-success',
  warning: 'text-warning',
  muted: 'text-secondary-text',
};

/**
 * 决策动作的 EMOJI 前缀，与触价角标（🔺/🔻）统一走「信号型角标 EMOJI 化」。
 * 放在 aria-hidden 的独立 span 里，actionLabel 文字照常可读，读屏与测试断言不受影响。
 */
const DECISION_ACTION_EMOJI: Record<string, string> = {
  add: '📈',
  hold: '✋',
  reduce: '📉',
  sell: '🚪',
  watch: '👀',
  avoid: '🚫',
};

const formatPct = (value: number | null | undefined) => {
  if (value == null || !Number.isFinite(value)) return '--';
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;
};

/** 精度摘要里的数值：不带正负号，缺失时显示 -- */
const formatRate = (value: number | null | undefined, digits = 1) => (
  value == null || !Number.isFinite(value) ? '--' : `${value.toFixed(digits)}%`
);

/**
 * 行内「最近 3 期」精度摘要的悬停说明。
 *
 * 行内只放四档定级计数（极简，不撑高榜单），其余指标全部收进这里：
 * 待核对 / 停牌、收盘 MAPE、≤1% 命中率、区间覆盖率，以及统计所用的目标日区间。
 */
const recentAccuracyTip = (acc: FourPriceRecentAccuracy) => {
  const grades = acc.grades ?? {};
  const dates = acc.targetDates ?? [];
  const span = dates.length > 1 ? `${dates[dates.length - 1]} ~ ${dates[0]}` : dates[0];
  return (
    <div className="max-w-[280px] space-y-0.5">
      <div className="font-bold">
        {`最近 ${acc.periods} 期预测精度${span ? `（${span}）` : ''}`}
      </div>
      <div>
        {`精准 ${grades['精准'] ?? 0} · 标准 ${grades['标准'] ?? 0} · 偏离 ${grades['偏离'] ?? 0} · 错误 ${grades['错误'] ?? 0}`}
      </div>
      <div>
        {`已核对 ${acc.verified} · 待核对 ${acc.pending}`}
        {acc.unavailable ? ` · 停牌/不可用 ${acc.unavailable}` : ''}
      </div>
      {acc.verified > 0 ? (
        <div>
          {`收盘 MAPE ${formatRate(acc.mapeClosePct, 2)} · ≤1% ${formatRate(acc.hit1Pct)}`}
          {acc.rangeCoveragePct != null ? ` · 区间覆盖 ${formatRate(acc.rangeCoveragePct)}` : ''}
        </div>
      ) : (
        <div className="text-muted-text">{`最近 ${acc.periods} 期暂无可核对样本`}</div>
      )}
      {acc.excludedQuality ? (
        <div className="text-muted-text">{`另有 ${acc.excludedQuality} 期因除权/行情错位剔除`}</div>
      ) : null}
    </div>
  );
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
 *   · 「综合强度」= 三条涨幅各自的全量百分位（0~100）等权平均，默认展示；
 *   · 「开→收」按 (预测收盘 − 预测开盘) / 预测开盘排序；
 *   · 「低→收（预LC）」按 (预测收盘 − 预测最低) / 预测最低排序；
 *   · 「前收→收盘」按 (预测收盘 − 锚定价) / 锚定价排序；
 *   · 四种排序依据都在后端同一份全量样本上排序、再截取前 N；单依据榜行内也带综合分与
 *     三条百分位，因此「开→收第 1」和「低→收第 1」可以按同一把尺子（百分位）对照，
 *     不再出现"换个依据名次就不可比"的断层。
 *
 * 预测来源口径只有一个（单选严格），逐行徽标仅标注历史台账行的来源档位；顶部把
 * 历史分层实测（面板档 close MAPE 4.9%、高低包住率 38%；引擎档 2.16% / 63%）作为
 * 对照保留，并明确判断以当前生效口径、实盘行情与「只看高精度」过滤为准，不按徽标换档。
 */
export const FourPriceRankPanel: React.FC<FourPriceRankPanelProps> = ({
  onSelectStock,
  refreshInterval = 60_000,
  className,
}) => {
  // 预测来源口径由 FORECAST_ENGINE_MODE 单选严格决定（默认面板级 Kronos），不再提供
  // 「同时全部 / 引擎+面板」档位切换；徽标只标历史台账行的来源档位。
  // 请求固定 tier='all' 以保持后端契约与既有调用一致。
  // 默认「综合强度」：三条涨幅百分位等权平均；要盯单一排序依据时从下拉入口切换。
  const [gainMode, setGainMode] = useState<GainDisplayMode>('composite');
  const gainMenuRef = useRef<HTMLDetailsElement>(null);
  const gainSummaryRef = useRef<HTMLElement | null>(null);
  /** 内容顺序：默认「先看榜单」，持仓汇总 / 候选池 / 临时持仓排到榜后；可一键切回先看持仓并记忆。 */
  const [rankFirst, setRankFirst] = useState<boolean>(() => readFourPriceRankFirst());
  const toggleViewOrder = () => {
    const next = !rankFirst;
    setRankFirst(next);
    writeFourPriceRankFirst(next);
  };
  const [gainMenuOpen, setGainMenuOpen] = useState(false);
  const currentGainMode = GAIN_MODE_OPTIONS.find((option) => option.value === gainMode) ?? GAIN_MODE_OPTIONS[0];
  /** TOP10 展开开关：默认关闭 → 首屏只展示 TOP5 */
  const [expanded, setExpanded] = useState(false);
  /** 只看持仓：仅做展示过滤，不改变后端排序与 basis 口径 */
  const [holdingOnly, setHoldingOnly] = useState(false);
  /**
   * 精度口径：**默认只看高精度**（用户已将「只看高精度」设为默认显示），并记住最后一次选择。
   * 开启后**后端**只在近 3 期准确率 + 精准率都达标的票里排名。
   *
   * 不能在前端对 TOP10 二次过滤：精度高的票与涨幅最高的票几乎不重合，
   * 那样筛完经常只剩 0~1 行，看起来像功能坏了。门槛文案由后端 `accuracyRule`
   * 下发，前端只展示，避免两处口径漂移。
   */
  const [accuracyFilter, setAccuracyFilter] = useState<FourPriceAccuracyFilter>(
    () => (readPersistedFlag(ACCURACY_HIGH_KEY, true) ? 'high' : 'all'),
  );
  const toggleAccuracyFilter = () => {
    setAccuracyFilter((value) => {
      const next: FourPriceAccuracyFilter = value === 'high' ? 'all' : 'high';
      writePersistedFlag(ACCURACY_HIGH_KEY, next === 'high');
      return next;
    });
  };
  /**
   * HL 触价提醒：实时价触及榜单行预测高/低位时整行闪烁（H 红 / L 绿）。
   * 默认开启并可关闭——闪烁对部分用户是干扰，尊重其选择（持久化）。
   */
  const [hlTouchAlert, setHlTouchAlert] = useState(() => readPersistedFlag(HL_TOUCH_ALERT_KEY, true));
  const toggleHlTouchAlert = () => {
    setHlTouchAlert((value) => {
      const next = !value;
      writePersistedFlag(HL_TOUCH_ALERT_KEY, next);
      return next;
    });
  };
  const holdingsOverview = useHoldingsOverview();
  const { byCode: holdingByCode, accountId, positions, account, refresh: refreshHoldings } = holdingsOverview;
  /** 每行持仓的实时 OHLC 四价预测：按代码批量取，失败票静默缺失，空仓零请求 */
  const holdingOhlc = useHoldingsOhlcForecast(Array.from(holdingByCode.keys()));
  /** 「只看持仓」与计数同时覆盖模拟与真实两段 */
  const holdingCount = holdingsOverview.summary.count + holdingsOverview.realSummary.count;
  const availableCash = account?.cashAvailable ?? 0;
  const visibleCount = expanded ? EXPANDED_VISIBLE : DEFAULT_VISIBLE;
  const rankBasis = GAIN_MODE_BASIS[gainMode];
  const gainModeLabel = gainMode === 'composite'
    ? '综合强度'
    : gainMode === 'day-ohlc' ? '开→收' : gainMode === 'low-ohlc' ? '低→收' : '收盘';
  // 低→收按原始涨幅排名（与 T+0 预LC 同口径）；一次取满 TOP10，展开/收起只是本地截取 → 切换零请求、零等待
  const { data, error, isLoading, isValidating, mutate } = useSWR<FourPriceRank>(
    ['four-price-rank:latest', 'all', rankBasis, accuracyFilter],
    () => getFourPriceRank({
      limit: EXPANDED_VISIBLE,
      tier: 'all',
      basis: rankBasis,
      // 只有开着高精度才多带 accuracy 字段；切回全量时请求对象与旧契约逐字一致
      ...(accuracyFilter === 'high' ? { accuracy: 'high' as const } : {}),
    }),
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
   * 多口径预取：首屏回来后再把其余三个口径取进**同一个 SWR 缓存**。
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
    data ? ['four-price-rank:latest', 'all', otherBases[0], accuracyFilter] : null,
    () => getFourPriceRank({
      limit: EXPANDED_VISIBLE,
      tier: 'all',
      basis: otherBases[0],
      ...(accuracyFilter === 'high' ? { accuracy: 'high' as const } : {}),
    }),
    { revalidateOnFocus: false, shouldRetryOnError: false, refreshInterval: 0 },
  );
  useSWR(
    data ? ['four-price-rank:latest', 'all', otherBases[1], accuracyFilter] : null,
    () => getFourPriceRank({
      limit: EXPANDED_VISIBLE,
      tier: 'all',
      basis: otherBases[1],
      ...(accuracyFilter === 'high' ? { accuracy: 'high' as const } : {}),
    }),
    { revalidateOnFocus: false, shouldRetryOnError: false, refreshInterval: 0 },
  );
  useSWR(
    data ? ['four-price-rank:latest', 'all', otherBases[2], accuracyFilter] : null,
    () => getFourPriceRank({
      limit: EXPANDED_VISIBLE,
      tier: 'all',
      basis: otherBases[2],
      ...(accuracyFilter === 'high' ? { accuracy: 'high' as const } : {}),
    }),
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

  /**
   * HL 触价提醒的行情源：只为当前实际渲染的行订阅实时价（最多 2×visibleCount 只，
   * 展开时也不超过 40 只），避免为整份榜单开订阅。缓存与 WS 分摊由批量 hook 统一处理。
   * 静态模式 / 无后端时批量请求失败会静默降级为无实时价 → 不闪，不影响榜单本身。
   */
  const touchCodes = useMemo(
    () => Array.from(new Set([...gainers, ...losers].map((item) => normalizeHoldingCode(item.stockCode)).filter(Boolean))),
    [gainers, losers],
  );
  const { quotes: touchQuotes } = useRealtimeQuotesBatch(hlTouchAlert ? touchCodes : [], {
    enabled: hlTouchAlert && hasRows,
  });

  /**
   * 持仓决策：把榜单里命中的持仓行喂给决策层，得到加/减/持/走指令。
   * 数据源全部现成 —— 四价来自台账行，股数/成本/盈亏来自 useHoldingsOverview，账户资金来自 account。
   * 覆盖全部真实持仓：入榜的用四价决策，未入榜的用持仓风控决策（否则真实场景决策区恒为空）。
   */
  const holdingDecisions = useMemo(() => {
    const byCode = new Map<string, HoldingDecision>();
    // ① 榜单命中的持仓：用四价数据做完整决策
    for (const item of [...allGainers, ...allLosers]) {
      const code = normalizeHoldingCode(item.stockCode);
      const holding = holdingByCode.get(code);
      if (!holding || !code) continue;
      if (byCode.has(code)) continue;
      byCode.set(code, buildHoldingDecision(item, holding, { availableCash: account?.cashAvailable ?? null }));
    }
    // ② 未入榜的持仓（真实场景的大多数）：只用真实持仓风控给决策，不让决策区恒为空
    for (const [code, holding] of holdingByCode) {
      if (!code || byCode.has(code)) continue;
      byCode.set(code, buildHoldingDecisionFromRankless(holding, { availableCash: account?.cashAvailable ?? null }));
    }
    return sortHoldingDecisions([...byCode.values()]);
  }, [allGainers, allLosers, holdingByCode, account?.cashAvailable]);
  /** 精度门槛文案：后端下发优先；旧后端未返回时用同一套规则兜底（仅展示，不参与判定） */
  const accuracyRule = data?.accuracyRule
    ?? '近 3 期已核对 ≥2 期，准确率（精准+标准）≥2/3，精准率（精准）≥1/2';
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
  /**
   * 帮助弹窗的三段全文（2026-12-14 用户要求减少页面占位）：
   * 原文逐字来自 i18n，只把展示从常驻横幅收进标题栏「?」弹窗，页面留一行动态摘要。
   */
  const helpCaliberText = uiText('auto.components.665');
  const helpScopeText = data?.universeSize
    ? uiText('dashboard.fourPrice.scopeFull', {
        count: data.cohortSize,
        universe: data.universeSize,
        pct: data.coveragePct != null ? data.coveragePct.toFixed(2) : '—',
      })
    : uiText('dashboard.fourPrice.scopePartial', { count: data?.cohortSize ?? 0 });
  const helpFallbackText = data?.targetDateFallback && data.latestLedgerTargetDate
    ? uiText('dashboard.fourPrice.scopeFallback', {
        date: data.targetDate ?? '—',
        latest: data.latestLedgerTargetDate,
        samples: data.latestLedgerCohortSize ?? '—',
        threshold: data.latestLedgerThreshold ?? '—',
        progress: data.latestLedgerProgressPct ?? '—',
      })
    : null;

  // 全市场分布 + 榜单聚合：后端与名次同源算好，这里只做展示（旧后端不返回时整行不渲染）
  const stats = data?.stats ?? null;
  const statsBasisLabel = stats
    ? stats.basis === 'open_to_close'
      ? '开→收'
      : stats.basis === 'low_to_close'
        ? '低→收'
        : stats.basis === 'composite'
          ? '综合强度'
          : '前收→收'
    : '';
  /** 综合口径的分布是 0~100 分，不是涨跌幅：带 % 会把"百分位"误读成"收益"。 */
  const statsIsComposite = stats?.basis === 'composite';
  /**
   * 涨/跌/平的口径由后端固定为「前收→收」的次日预测方向，不随排序 basis 变化。
   * 综合强度视图下两者并列，必须在行内标出来，否则会被读成"综合强度口径的涨跌"。
   */
  const statsBreadthLabel = stats?.breadthBasis === 'prev_close' || !stats?.breadthBasis ? '前收→收' : '';
  const showBreadthHint = !!stats && stats.breadthBasis !== stats.basis;
  const formatStat = (value: number | null | undefined) => (
    statsIsComposite
      ? (value == null || !Number.isFinite(value) ? '--' : value.toFixed(1))
      : formatPct(value)
  );
  const ledgerControls = (
    <div
      className="ml-auto flex flex-wrap items-center justify-end gap-1.5"
      data-testid="four-price-ledger-controls"
    >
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
            'flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption font-bold transition-colors disabled:cursor-not-allowed disabled:opacity-40',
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
      <Tooltip content={uiText('auto.components.2641')}>
        <button
          type="button"
          role="switch"
          aria-checked={holdingOnly}
          aria-label={uiText('auto.components.2642')}
          data-testid="four-price-holding-only"
          disabled={holdingCount === 0}
          onClick={() => setHoldingOnly((value) => !value)}
          className={cn(
            'flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption font-bold transition-colors disabled:cursor-not-allowed disabled:opacity-40',
            holdingOnly
              ? 'border-cyan/40 bg-cyan/15 text-cyan'
              : 'border-border/50 text-muted-text hover:text-foreground',
          )}
        >
          💼<span className="md:hidden">{uiText('auto.components.1197')}</span>
          <span className="hidden md:inline">{uiText('auto.components.2642')}{holdingCount > 0 ? `（${holdingCount}）` : ''}</span>
        </button>
      </Tooltip>
      <Tooltip
        content={
          accuracyFilter === 'high'
            ? `${accuracyRule}；已剔除低精度 ${data?.accuracyExcluded ?? 0} 只，剩 ${data?.accuracyFilteredSize ?? 0} 只可排名`
            : `只显示近 3 期「准确率 + 精准率」都达标的标的（${accuracyRule}）`
        }
      >
        <button
          type="button"
          role="switch"
          aria-checked={accuracyFilter === 'high'}
          aria-label={uiText('auto.components.2643')}
          data-testid="four-price-accuracy-high"
          onClick={toggleAccuracyFilter}
          className={cn(
            'flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption font-bold transition-colors',
            accuracyFilter === 'high'
              ? 'border-success/40 bg-success/15 text-success'
              : 'border-border/50 text-muted-text hover:text-foreground',
          )}
        >
          🎯<span className="md:hidden">{uiText('auto.components.2644')}</span>
          <span className="hidden md:inline">
            {uiText('auto.components.2643')}
            {accuracyFilter === 'high' && data?.accuracyFilteredSize != null
              ? `（${data.accuracyFilteredSize}）`
              : ''}
          </span>
        </button>
      </Tooltip>
      <Tooltip
        content={`仅当行情交易日与预测目标日为同一天、且实时价触及预测高(H)/低(L)时整行闪烁：红闪=触高、绿闪=触低（容差 ±${OHLC_TOUCH_TOLERANCE_PCT}%）。跨日不比对、无行情不闪。点击可开关。`}
      >
        <button
          type="button"
          role="switch"
          aria-checked={hlTouchAlert}
          aria-label="HL 触价闪烁提醒"
          data-testid="four-price-hl-touch-alert"
          onClick={toggleHlTouchAlert}
          className={cn(
            'flex items-center gap-1 rounded border px-1.5 py-0.5 text-caption font-bold transition-colors',
            hlTouchAlert
              ? 'border-danger/40 bg-danger/10 text-danger'
              : 'border-border/50 text-muted-text hover:text-foreground',
          )}
        >
          ⚡<span className="md:hidden">触价</span>
          <span className="hidden md:inline">HL触价提醒</span>
        </button>
      </Tooltip>
      {/*
       * 口径去重：预测来源只有一个（FORECAST_ENGINE_MODE 单选严格，徽标只标历史台账来源），
       * 档位切换「同时全部 / 引擎+面板」已移除；四个排序依据也不再铺成一排，
       * 统一收进这一枚下拉入口，工具条只留一个开关。
       */}
      <details
        ref={gainMenuRef}
        className="relative"
        data-testid="four-price-gain-mode"
        aria-label={`${uiText('auto.components.651')} · ${uiText('auto.components.652')}`}
        onToggle={(event) => setGainMenuOpen(event.currentTarget.open)}
      >
        <summary
          ref={gainSummaryRef}
          className="flex cursor-pointer list-none items-center gap-1 rounded border border-border/50 px-1.5 py-0.5 text-caption font-bold text-muted-text transition-colors hover:text-foreground"
          data-testid="four-price-basis-menu"
          title="切换涨幅排序口径"
        >
          <span>口径 · {currentGainMode.short}</span>
          <ChevronDown className="h-3 w-3" />
        </summary>
        {/* portal 到 body：根节点是 dashboard-card（overflow:hidden），绝对定位菜单会被裁剪 */}
        <AnchoredPortal
          open={gainMenuOpen}
          anchorRef={gainSummaryRef}
          align="right"
          offset={4}
          keepMounted
          className="z-dropdown min-w-[190px] rounded border border-border/60 bg-card p-1"
        >
          {GAIN_MODE_OPTIONS.map((option) => (
            <button
              type="button"
              key={option.value}
              aria-pressed={gainMode === option.value}
              data-testid={`four-price-gain-${option.value}`}
              data-tooltip={option.tip}
              onClick={() => {
                setGainMode(option.value);
                if (gainMenuRef.current) gainMenuRef.current.open = false;
              }}
              className={cn(
                'block w-full whitespace-nowrap rounded px-1.5 py-1 text-left text-caption transition-colors',
                gainMode === option.value
                  ? 'bg-primary/15 text-primary'
                  : 'text-muted-text hover:bg-muted/40 hover:text-foreground',
              )}
            >
              {option.label}
            </button>
          ))}
        </AnchoredPortal>
      </details>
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
    // 综合分是 0~100 的百分位均值，不是收益：悬停里把三条涨幅百分位与综合名次一次说清，
    // 让单依据榜的行也能读到"同一把尺子"下的位置（用户 2026-11-24 要求跨依据可比较）。
    const compositeTip = (
      <div className="max-w-[260px] space-y-0.5">
        <div className="font-bold">
          {item.compositeScore != null
            ? `综合分 ${item.compositeScore.toFixed(1)} / 100（三口径百分位等权平均）`
            : uiText('auto.components.2645')}
        </div>
        <div>{`前收→收 ${item.pctPrevClose?.toFixed(1) ?? '--'} · 开→收 ${item.pctOpenToClose?.toFixed(1) ?? '--'} · 低→收 ${item.pctLowToClose?.toFixed(1) ?? '--'}`}</div>
        {item.compositeRank != null ? (
          <div>{`综合名次 第 ${item.compositeRank}${typeof data?.rankedSize === 'number' ? ` / ${data.rankedSize}` : ''} 名（全量样本内）`}</div>
        ) : null}
        <div className="text-muted-text">{uiText('auto.components.2646')}</div>
      </div>
    );
    // 名次按原始 LC；不再随行展示加权值（历史字段 low_to_close_adj_pct 已废弃）。
    const tier = (item.engineTier || '').toLowerCase();
    const tierMeta = TIER_META[tier] ?? UNKNOWN_TIER;
    // 低价待核：锚定价过低（<1 元）常见于面值退市风险股或行情错价，只标注不删除
    const lowPriceSuspect = item.anchorClose != null && item.anchorClose < 1;
    const code = normalizeHoldingCode(item.stockCode);
    const holding = holdingByCode.get(code) ?? null;
    const decision = holding ? holdingDecisions.find((d) => d.code === code) ?? null : null;
    /**
     * HL 触价：用实时价与该行的预测高/低比较，且必须「预测目标日 == 行情交易日」才闪。
     * 绝不拿上一交易日的收盘价去比对下一交易日的预测（2026-12-12 BUG）。
     * 无实时价（休市/静态/接口失败）/ 日期缺失或不一致 → level=null 不闪。
     * 判定、容差与日期对齐集中在 evaluateOhlcTouch，行内只消费结果，保证「说的」和「闪的」一致。
     */
    const touchQuote = touchQuotes.get(code);
    // 行情日优先取后端明确的交易日；兜底用数据实际采集时刻（updatedAt），
    // 这样休市后拿到的旧快照会被判为错日，不会用旧价误触新预测。
    const quoteTradeDate = touchQuote?.tradeDate ?? touchQuote?.updatedAt ?? null;
    // 关闭开关时传 null 现价 → level 恒为 null；日期字段仍保留真实状态供 tooltip 解释。
    const touch: OhlcTouchEval = evaluateOhlcTouch(
      hlTouchAlert ? (touchQuote?.price ?? null) : null,
      item.high,
      item.low,
      OHLC_TOUCH_TOLERANCE_PCT,
      item.targetDate,
      quoteTradeDate,
    );
    const livePrice = touchQuote?.price ?? null;
    const touchTip = (
      <div className="max-w-[240px] space-y-0.5">
        <div className="font-bold">
          {!hlTouchAlert
            ? '触价提醒已关闭'
            : !touch.dateAligned
              ? `日期未对齐，不提醒（预测 ${touch.forecastDate ?? '--'} / 行情 ${touch.quoteDate ?? '--'}）`
              : touch.level === 'high'
                ? `触预测高点 H ${item.high?.toFixed(2) ?? '--'}（实时 ${livePrice?.toFixed(2) ?? '--'}）`
                : touch.level === 'low'
                  ? `触预测低点 L ${item.low?.toFixed(2) ?? '--'}（实时 ${livePrice?.toFixed(2) ?? '--'}）`
                  : '实时价未触及预测高/低位'}
        </div>
        <div>{`预测日 ${touch.forecastDate ?? '--'} · 行情日 ${touch.quoteDate ?? '--'}`}</div>
        <div>{`距高 ${touch.gapToHighPct != null ? `${touch.gapToHighPct > 0 ? '+' : ''}${touch.gapToHighPct.toFixed(2)}%` : '--'} · 距低 ${touch.gapToLowPct != null ? `${touch.gapToLowPct > 0 ? '+' : ''}${touch.gapToLowPct.toFixed(2)}%` : '--'} · 容差 ±${touch.tolerancePct}%`}</div>
        <div className="text-muted-text">
          {!hlTouchAlert
            ? '开启后，仅当行情日与预测目标日同一天、且价格达到 H/L 才闪烁'
            : touch.dateAligned
              ? '整行红闪=触及预测高（关注卖点）/ 绿闪=触及预测低（关注买点）'
              : '跨日不比对：不用上一交易日的价格提醒下一交易日的预测'}
        </div>
      </div>
    );
    return (
      <div
        key={`${tone}-${item.stockCode}`}
        className="group relative"
        data-testid={`four-price-touch-${item.stockCode}`}
        data-touch-level={touch.level ?? 'none'}
      >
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
            // HL 触价：整行闪烁（H 红 / L 绿），放在最后以覆盖 hover 的背景
            ohlcTouchClass(touch.level),
          )}
        >
          <span className="flex min-w-0 flex-1 items-center gap-1">
            <span className="truncate text-labelToken font-bold text-foreground">{item.stockName || item.stockCode}</span>
            <span className="shrink-0 font-mono text-caption text-muted-text">{item.stockCode}</span>
            {/* 档位来源徽标：信息型标签，去边框底色省空间；默认面板档（单一口径）hideInRow 不再逐行显示，
                仅非默认档（引擎/兜底/随机/未标档）保留，用于提示"来源不同、精度有差异" */}
            {!tierMeta.hideInRow ? (
              <Tooltip content={tierMeta.tip}>
                <span className={cn('shrink-0 whitespace-nowrap text-microToken font-bold leading-none', tierMeta.className)}>
                  {tierMeta.label}
                </span>
              </Tooltip>
            ) : null}
            {/* 持仓行的决策动作徽标：不点开就知道今天这只该加/减/持/走。
                Tooltip 把一句话结论、档位可信度、冻结原因一次说清。 */}
            {decision ? (
              <Tooltip content={
                <div className="max-w-[240px] space-y-0.5">
                  <div className="font-bold">{decision.headline}</div>
                  <div>{decision.reasons.join('；')}</div>
                  <div className="text-muted-text">
                    {`${decision.tierLabel} · ${decision.reliable ? '数据可信' : '数据仅参考'}${decision.pnlPct !== null ? ` · 浮盈亏 ${decision.pnlPct > 0 ? '+' : ''}${decision.pnlPct.toFixed(1)}%` : ''}`}
                  </div>
                </div>
              }>
                <span
                  data-testid={`four-price-decision-${item.stockCode}`}
                  className={cn(
                    'inline-flex shrink-0 items-center gap-x-0.5 whitespace-nowrap text-microToken font-bold leading-none',
                    DECISION_TONE_CLASS[HOLDING_ACTION_TONE[decision.action]],
                    decision.blocked && 'line-through opacity-70',
                  )}
                >
                  <span aria-hidden="true" className="leading-none">{DECISION_ACTION_EMOJI[decision.action] ?? '•'}</span>
                  {decision.actionLabel}
                </span>
              </Tooltip>
            ) : null}
            {/* 单口径榜内也标综合分：同一行既能看当前路径涨幅，也能按"跨口径百分位"与别的榜对照。
                综合榜本身已按综合分排序，右侧会展示完整分值，这里不再重复。 */}
            {gainMode !== 'composite' && item.compositeScore != null ? (
              <Tooltip content={compositeTip}>
                <span
                  data-testid={`four-price-composite-${item.stockCode}`}
                  className="hidden shrink-0 items-center whitespace-nowrap font-mono text-microToken font-bold tabular-nums text-violet-400 sm:inline-flex"
                >
                  {`综${Math.round(item.compositeScore)}`}
                </span>
              </Tooltip>
            ) : null}
            {/* 低价存疑：风险信号型改 ⚠️，原文案留在 aria-label / 悬停里供读屏与核对 */}
            {lowPriceSuspect ? (
              <Tooltip content={`锚定价 ${item.anchorClose?.toFixed(2)} 元偏低，可能是面值退市风险股或行情错价，请人工核对（${uiText('auto.components.653')}）`}>
                <span
                  role="img"
                  aria-label={uiText('auto.components.653')}
                  className="shrink-0 text-[11px] leading-none"
                >
                  ⚠️
                </span>
              </Tooltip>
            ) : null}
            {/* 最近 3 期精度：行内只放非零档位计数（极简、不增加行高、不挤压股票名），
                MAPE / ≤1% / 区间覆盖与零值档位全部收进悬停。 */}
            {item.recentAccuracy ? (
              <Tooltip content={recentAccuracyTip(item.recentAccuracy)}>
                <span
                  data-testid={`four-price-recent-${item.stockCode}`}
                  className="hidden shrink-0 items-center gap-x-0.5 whitespace-nowrap font-mono text-microToken tabular-nums sm:inline-flex"
                >
                  <span className="text-muted-text">{`${item.recentAccuracy.periods}期`}</span>
                  {item.recentAccuracy.verified > 0 ? (
                    <>
                      {(item.recentAccuracy.grades?.['精准'] ?? 0) > 0 ? (
                        <span className="text-sky-500">{`准${item.recentAccuracy.grades?.['精准']}`}</span>
                      ) : null}
                      {(item.recentAccuracy.grades?.['标准'] ?? 0) > 0 ? (
                        <span className="text-cyan-500">{`标${item.recentAccuracy.grades?.['标准']}`}</span>
                      ) : null}
                      {(item.recentAccuracy.grades?.['偏离'] ?? 0) > 0 ? (
                        <span className="text-amber-500">{`偏${item.recentAccuracy.grades?.['偏离']}`}</span>
                      ) : null}
                      {(item.recentAccuracy.grades?.['错误'] ?? 0) > 0 ? (
                        <span className="text-danger">{`错${item.recentAccuracy.grades?.['错误']}`}</span>
                      ) : null}
                    </>
                  ) : (
                    <span className="text-muted-text">{`待核${item.recentAccuracy.pending}`}</span>
                  )}
                </span>
              </Tooltip>
            ) : null}
            {holding ? (
              <HoldingBadge holding={holding} compact className="hidden shrink-0 sm:inline-flex" />
            ) : null}
          </span>
          {gainMode === 'composite' ? (
            <>
              {/* 综合榜行内并列「低→收」原始涨幅：综合分只是三口径百分位均值（0~100），
                  看不出买点路径的原始幅度；这里补一条与 T+0 预LC 直接对照的口径，
                  只随行展示、不参与综合排序（名次仍按 composite_score）。 */}
              <Tooltip
                content={uiText('auto.components.2647')}
                className="shrink-0"
              >
                <span
                  data-testid={`four-price-composite-low-${item.stockCode}`}
                  className="hidden shrink-0 flex-nowrap items-center gap-x-1 whitespace-nowrap font-mono text-microToken tabular-nums sm:inline-flex"
                >
                  <span className="text-muted-text">{uiText('auto.components.2077')}</span>
                  <span
                    className={cn(
                      'font-bold',
                      lowToClosePct == null || lowToClosePct === 0
                        ? 'text-muted-text'
                        : lowToClosePct > 0
                          ? 'text-danger'
                          : 'text-success',
                    )}
                  >
                    {formatPct(lowToClosePct)}
                  </span>
                </span>
              </Tooltip>
              {/* 综合榜：右侧展示 0~100 的综合分与全量综合名次；三口径分位收进悬停。 */}
              <Tooltip content={compositeTip} className="shrink-0">
                <span
                  data-testid={`four-price-composite-score-${item.stockCode}`}
                  className="flex shrink-0 flex-nowrap items-center gap-x-1 whitespace-nowrap font-mono text-microToken tabular-nums"
                >
                  <span className="text-muted-text">{uiText('auto.components.363')}</span>
                  <span className={cn('font-bold', tone === 'up' ? 'text-danger' : 'text-success')}>
                    {item.compositeScore != null ? item.compositeScore.toFixed(1) : '--'}
                  </span>
                  {item.compositeRank != null ? (
                    <span className="hidden text-muted-text sm:inline">{`#${item.compositeRank}`}</span>
                  ) : null}
                </span>
              </Tooltip>
            </>
          ) : gainMode !== 'prev-close' ? (
            // 开→收 / 低→收 各自独立成榜：只展示当前排序依据那一条路径，避免把另一口径的读数误当名次。
            <Tooltip
              content={
                gainMode === 'day-ohlc'
                  ? uiText('auto.components.2648')
                  : uiText('auto.components.2649')
              }
              className="shrink-0"
            >
              <span
                data-testid={`four-price-day-gains-${item.stockCode}`}
                className="flex shrink-0 flex-nowrap items-center gap-x-1 whitespace-nowrap font-mono text-microToken tabular-nums"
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
              </span>
            </Tooltip>
          ) : (
            <>
              <span className="shrink-0 whitespace-nowrap font-mono text-caption tabular-nums text-muted-text">
                {item.anchorClose != null ? item.anchorClose.toFixed(2) : '--'}
                <span className="mx-0.5">→</span>
                <span className="text-foreground">{item.expectedClose != null ? item.expectedClose.toFixed(2) : '--'}</span>
              </span>
              <span
                className={cn(
                  'shrink-0 whitespace-nowrap font-mono text-labelToken font-bold tabular-nums',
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
                  'hidden shrink-0 whitespace-nowrap font-mono text-caption tabular-nums sm:inline',
                  item.devClosePct > 0 ? 'text-danger' : 'text-success',
                )}
              >
                {`${item.devClosePct > 0 ? '+' : ''}${item.devClosePct.toFixed(2)}%`}
              </span>
            </Tooltip>
          ) : null}
          <Tooltip content={item.probUp != null ? `模型给出的收涨概率 ${item.probUp.toFixed(1)}%` : uiText('auto.components.2507')}>
            <span
              className="shrink-0 whitespace-nowrap text-right font-mono text-caption tabular-nums text-muted-text"
            >
              {item.probUp != null ? `${Math.round(item.probUp)}%` : '--'}
            </span>
          </Tooltip>
          {/*
           * HL 触价角标：只留一枚紧凑 EMOJI（🔺 触高 / 🔻 触低），不铺边框/底色、不带字号样式，
           * 因此不占横向宽度、不撑行高，也不会跟等宽数字抢视觉；方向三角直接表达 H 高 / L 低，
           * 红闪/绿闪继续由整行承担颜色语义。现价、预测 H/L、距高距低、容差全在 touchTip 悬停里，
           * aria-label 保留完整文案供读屏与测试使用（2026-12-14 用户要求「触高/触低改 EMOJI」）。
           */}
          {touch.level ? (
            <Tooltip content={touchTip}>
              <span
                data-testid={`four-price-touch-badge-${item.stockCode}`}
                data-touch-emoji={touch.level === 'high' ? '🔺' : '🔻'}
                role="img"
                aria-label={`${touch.level === 'high' ? '触高H' : '触低L'} ${livePrice?.toFixed(2) ?? '--'}`}
                className="shrink-0 text-[11px] leading-none"
              >
                {touch.level === 'high' ? '🔺' : '🔻'}
              </span>
            </Tooltip>
          ) : null}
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

  // 榜单 / 持仓两块互斥排序：DOM 顺序同步调换，保证键盘 Tab 顺序与视觉顺序一致
  const holdingsBlock = (
    <>
      {/* 持仓汇总：与其它三个面板同一数据源（useHoldingsOverview），展开即是持仓管理表 */}
      {/* 持仓明细直接常驻展开，不设展开 / 收起开关 */}
      <HoldingsSummaryBar
        overview={holdingsOverview}
        className="mt-2"
        defaultOpen
        onSelectStock={onSelectStock}
        decisions={holdingDecisions}
        ohlcByCode={holdingOhlc.byCode}
      />

      {/* 数据层：多维强弱评分与动态标的池（阶段一） */}
      <CandidateScorePanel />

      {/* 每日强度前5临时持仓：待用户确认金额/数量，未确认次日失效重生成；个股入口与真实持仓一致走中控台浏览 */}
      <TempHoldingsPanel onSelectStock={onSelectStock} />

    </>
  );

  const rankBlock = (
    <>
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 font-mono text-caption text-muted-text">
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
        <DataFreshnessBadge date={data?.asOf} testId="four-price-stale-badge" />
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
              className="rounded border border-primary/30 bg-primary/10 px-1.5 py-0.5 font-mono text-caption font-bold text-primary"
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
            'mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border px-2 py-1 text-caption leading-snug',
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

      {/* 动态摘要一行（2026-12-14 减少页面占位）：只保留随数据变化的关键读数，
          三段完整口径原文逐字收进标题栏「?」帮助弹窗，内容不丢但不再常驻占两整块。 */}
      {data?.cohortSize ? (
        <div
          data-testid="four-price-scope-note"
          className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-caption leading-snug text-muted-text"
        >
          <span>
            {data.universeSize
              ? `全市场 ${data.universeSize} 只 · 本榜覆盖 ${data.cohortSize} 只（${data.coveragePct != null ? data.coveragePct.toFixed(2) : '—'}%）· 台账行优先`
              : `本榜覆盖 ${data.cohortSize} 只（全量预测未就绪，名次仅在本批内可比）`}
          </span>
          {data.targetDateFallback && data.latestLedgerTargetDate ? (
            <span className="text-amber-500/90">
              {`目标日 ${data.targetDate ?? '—'} 回退自 ${data.latestLedgerTargetDate}（${data.latestLedgerCohortSize ?? '—'}/${data.latestLedgerThreshold ?? '—'} · ${data.latestLedgerProgressPct ?? '—'}%）`}
            </span>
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
                {`${statsBasisLabel}全市场分布（n=${stats.n}）：均值 ${formatStat(stats.meanPct)} · 中位 ${formatStat(stats.medianPct)} · p90 ${formatStat(stats.p90Pct)} · p10 ${formatStat(stats.p10Pct)}`}
              </div>
              <div>
                {`预测振幅中位 ${formatPct(stats.amplitudeMedianPct)}`}
              </div>
              <div>
                {`档位构成：引擎 ${stats.tierCounts?.engine ?? 0} / 面板 ${stats.tierCounts?.kronos ?? 0} / 随机 ${stats.tierCounts?.random ?? 0} / 兜底 ${stats.tierCounts?.fallback ?? 0}`}
              </div>
              {showBreadthHint ? (
                <div className="text-muted-text/85">
                  {`涨/跌/平 固定按「${statsBreadthLabel}」的次日预测方向统计（平 = 预测收盘价等于昨收），与上方 ${statsBasisLabel} 排序口径无关`}
                </div>
              ) : null}
              <div>
                {`榜单聚合（TOP${stats.topN}）：涨榜中位 ${formatPct(stats.gainersMedianPct)}（均值 ${formatPct(stats.gainersMeanPct)}）· 跌榜中位 ${formatPct(stats.losersMedianPct)}（均值 ${formatPct(stats.losersMeanPct)}）`}
              </div>
              <div>
                {`涨榜相对全市场中位 ${stats.gainersExcessPct != null ? `${stats.gainersExcessPct > 0 ? '+' : ''}${stats.gainersExcessPct.toFixed(2)}${statsIsComposite ? uiText('auto.components.35') : 'pp'}` : '--'}${
                  stats.gainersMultiple != null ? `（${stats.gainersMultiple}×）` : ''
                }`}
              </div>
              <div className="pt-0.5 text-muted-text">
                {uiText('auto.components.2650')}
                {statsIsComposite ? ' ' + uiText('auto.components.2651') : ''}
              </div>
            </div>
          }
        >
          <div
            data-testid="four-price-aggregate"
            className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-md border border-border/40 bg-background/30 px-2 py-1 font-mono text-caption leading-snug text-muted-text"
          >
            <span className="text-foreground/80">
              {`全市场 ${stats.n} 只：`}
              <span className="text-danger">{`涨 ${stats.up}`}</span>
              {' / '}
              <span className="text-success">{`跌 ${stats.down}`}</span>
              {' / '}
              <span>{`平 ${stats.flat}`}</span>
              {showBreadthHint ? (
                <span className="text-muted-text/70">{`（${statsBreadthLabel}）`}</span>
              ) : null}
            </span>
            <span>{`${statsBasisLabel}中位 ${formatStat(stats.medianPct)}`}</span>
            <span className="hidden sm:inline">
              {`p90 ${formatStat(stats.p90Pct)} / p10 ${formatStat(stats.p10Pct)}`}
            </span>
          </div>
        </Tooltip>
      ) : null}

      {error || data?.error ? (
        <div className="mt-2 rounded-md border border-danger/30 bg-danger/5 px-2 py-1.5 text-caption text-danger">
          {ledgerErrorMessage}
        </div>
      ) : isLoading && !hasRows ? (
        <div className="mt-2 px-2 py-3 text-center text-caption text-muted-text">{uiText('auto.components.666')}</div>
      ) : accuracyFilter === 'high' && !hasRows && (data?.cohortSize ?? 0) > 0 ? (
        <div className="mt-2 px-2 py-3 text-center text-caption text-muted-text">
          {uiText('auto.components.2652')}{gainModeLabel}{uiText('auto.components.2653')}
          <span className="mt-0.5 block text-microToken text-muted-text/80">
            {uiText('auto.components.2654')}{accuracyRule}{uiText('auto.components.2655')}
          </span>
        </div>
      ) : !hasRows ? (
        <div className="mt-2 px-2 py-3 text-center text-caption text-muted-text">
          {uiText('auto.components.667')}
        </div>
      ) : holdingOnly && gainers.length === 0 && losers.length === 0 ? (
        <div className="mt-2 px-2 py-3 text-center text-caption text-muted-text">
          {uiText('auto.components.2652')}{gainModeLabel}」TOP{visibleCount} {uiText('auto.components.2656')}
        </div>
      ) : (
        <div
          data-testid="four-price-rank-list"
          className="mt-2 flex flex-col gap-2 lg:flex-row lg:items-start lg:gap-3"
        >
          <div className="min-w-0 flex-1">
            <div className="mb-1 flex items-center gap-1.5 text-caption font-bold text-danger">
              <TrendingUp className="h-3 w-3" />
              {gainMode === 'composite'
                ? `${accuracyFilter === 'high' ? uiText('auto.components.2657') + ' ' : ''}综合强度前 ${visibleCount}（全量百分位均值）`
                : `${accuracyFilter === 'high' ? uiText('auto.components.2657') + ' ' : ''}${gainModeLabel}预期涨幅前 ${visibleCount}`}
            </div>
            <div className="space-y-1" data-testid="four-price-rank-gainers">
              {gainers.length > 0 ? gainers.map((item) => renderRow(item, 'up')) : (
                <div className="px-2 py-2 text-center text-caption text-muted-text">
                  {holdingOnly
                    ? `TOP${visibleCount} 内无持仓`
                    : accuracyFilter === 'high' ? uiText('auto.components.2658') : uiText('auto.components.668')}
                </div>
              )}
            </div>
          </div>
          <div className="min-w-0 flex-1">
            <div className="mb-1 flex items-center gap-1.5 text-caption font-bold text-success">
              <TrendingDown className="h-3 w-3" />
              {gainMode === 'composite'
                ? `${accuracyFilter === 'high' ? uiText('auto.components.2657') + ' ' : ''}综合强度后 ${visibleCount}（全量百分位均值）`
                : `${accuracyFilter === 'high' ? uiText('auto.components.2657') + ' ' : ''}${gainModeLabel}预期跌幅前 ${visibleCount}`}
            </div>
            <div className="space-y-1" data-testid="four-price-rank-losers">
              {losers.length > 0 ? losers.map((item) => renderRow(item, 'down')) : (
                <div className="px-2 py-2 text-center text-caption text-muted-text">
                  {holdingOnly
                    ? `TOP${visibleCount} 内无持仓`
                    : accuracyFilter === 'high' ? uiText('auto.components.2658') : uiText('auto.components.668')}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {data?.caliber ? (
        <div className="mt-2 text-microToken leading-snug text-muted-text">{uiText('auto.components.669')}{data.caliber}</div>
      ) : null}
    </>
  );

  return (
    <div className={cn('dashboard-card p-2.5 md:p-3', className)} data-testid="four-price-rank-panel">
      {/* 头两行：第一行标题 + 目标日 + 右侧图标；样本/覆盖/时间放第二行。
          窄屏下如果全塞一行，时间串会把下载/刷新图标挤到下一行左侧，看起来像浮着一颗圆点。 */}
      {/* 窄屏：标题 + 目标日占一行，右侧控件整组换行，避免按钮把标题挤成 0 宽或溢出卡片 */}
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="min-w-0 truncate text-sm font-bold text-foreground">{uiText('auto.components.655')}</span>
        <span className="shrink-0 rounded border border-border/50 bg-surface/40 px-1.5 py-0.5 font-mono text-caption text-muted-text">
          {uiText('auto.components.289')} {data?.targetDate ?? '--'}
        </span>
        <div className="ml-auto flex shrink-0 items-center gap-1">
          <button
            type="button"
            data-testid="four-price-view-order-toggle"
            aria-label={rankFirst ? '当前先看榜单，点击切换为先看持仓' : '当前先看持仓，点击切换为先看榜单'}
            data-tooltip={rankFirst ? '当前先看榜单，点击切换为先看持仓' : '当前先看持仓，点击切换为先看榜单'}
            onClick={toggleViewOrder}
            className="rounded-md border border-border/50 bg-background/60 px-1.5 py-1 text-caption font-semibold text-muted-text transition-colors hover:text-foreground"
          >
            {rankFirst ? '先看榜单' : '先看持仓'}
          </button>
          <FourPriceRankHelpButton
            caliberText={helpCaliberText}
            scopeText={helpScopeText}
            fallbackText={helpFallbackText}
          />
          <Tooltip content={uiText('auto.components.661')}>
            <a
              href={fourPriceRankCsvUrl(data?.targetDate, 'all', rankBasis, accuracyFilter)}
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
      {rankFirst ? (
        <>
          {rankBlock}
          {holdingsBlock}
        </>
      ) : (
        <>
          {holdingsBlock}
          {rankBlock}
        </>
      )}
    </div>
  );
};

export default FourPriceRankPanel;
