import { formatLocalToday } from '../../utils/format';
import { lazy, Suspense, useState, type ReactNode } from 'react';
import { ChevronDown, ChevronRight, LineChart, RefreshCw } from 'lucide-react';
import type { HoldingsOverview, HoldingsSummary, HoldingView } from '../../hooks/useHoldingsOverview';
import { cn } from '../../utils/cn';
import { Button } from '../common/Button';
import { PositionQuickActions } from './PositionQuickActions';
import { HoldingAlertBanner } from './HoldingAlertBanner';
import { alertRowClass, fmtCompactMoney, fmtPct, fmtPrice, fmtQty, pctToneClass } from './formatters';
import { uiText } from '../../i18n/translate';
import { portfolioApi } from '../../api/portfolio';
import { lockedStocksApi } from '../../api/lockedStocks';
import { toApiErrorMessage } from '../../api/error';
import { RealHoldingTradeDialog, type RealTradeMode } from './RealHoldingTradeDialog';
import { LockedHoldingTradeDialog, type LockedTradeMode } from './LockedHoldingTradeDialog';
import { RealHoldingCashDialog } from './RealHoldingCashDialog';
import { HoldingOhlcStrip } from './HoldingOhlcStrip';
import { HoldingForecastHelpButton } from './HoldingForecastHelp';
import type { OhlcForecast } from '../../api/dashboard';
import {
  HOLDING_ACTION_TONE,
  type HoldingAction,
  type HoldingDecision,
} from '../../utils/holdingDecision';

/** 分时图懒加载：只有展开的卡片才加载图表库与 K 线数据 */
const HoldingIntradayChart = lazy(() =>
  import('./HoldingIntradayChart').then((module) => ({
    default: module.HoldingIntradayChart,
  })),
);

/** 与四价榜同一套涨红跌绿语义，但用个股卡的柔和色阶（加仓红、减/清绿、持有灰、回避琥珀） */
const DECISION_TONE_CLASS: Record<'danger' | 'success' | 'warning' | 'muted', string> = {
  danger: 'border-holding-up/40 bg-holding-up/10 text-holding-up',
  success: 'border-holding-down/40 bg-holding-down/10 text-holding-down',
  warning: 'border-warning/40 bg-warning/10 text-warning',
  muted: 'border-border/60 bg-muted/10 text-muted-text',
};

/** 卡片左沿状态色条：无需读文字就知道这张卡要不要动手 */
const ACTION_BAR_CLASS: Record<'danger' | 'success' | 'warning' | 'muted', string> = {
  danger: 'bg-holding-up',
  success: 'bg-holding-down',
  warning: 'bg-warning',
  muted: 'bg-border',
};

/** 个股卡专用涨跌配色：沿用 A 股涨红跌绿，但比全局语义色更浅、更低饱和 */
function holdingPctTone(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return 'text-muted-text';
  if (value > 0) return 'text-holding-up';
  if (value < 0) return 'text-holding-down';
  return 'text-secondary-text';
}

const DECISION_LABEL: Record<HoldingAction, string> = {
  add: '回踩加仓',
  hold: '持有不动',
  reduce: '减仓避险',
  sell: '卖出离场',
  watch: '观察',
  avoid: '回避',
};


export interface HoldingsSummaryBarProps {
  overview: HoldingsOverview;
  /** 是否显示加仓/减仓/止盈止损/卖出快捷操作 */
  showActions?: boolean;
  defaultOpen?: boolean;
  title?: string;
  /** 右侧附加内容，例如未读告警角标 */
  extra?: ReactNode;
  className?: string;
  /** 点击持仓行股票名/代码 → 中控台切到该股浏览态（2026-11-23 用户反馈） */
  onSelectStock?: (code: string, name?: string) => void;
  /**
   * 可选：把四价榜算好的持仓决策嵌进每一行（2026-12-12 合并重叠板块）。
   * 不传时行为与原来完全一致（T0 面板等共用方不受影响）。
   */
  decisions?: HoldingDecision[];
  /**
   * 可选：按股票代码索引的实时 OHLC 四价预测（useHoldingsOhlcForecast 的产出）。
   * 传入时在每行嵌一条预测条；不传的共用面板行为完全不变。
   */
  ohlcByCode?: Map<string, OhlcForecast> | null;
}

/**
 * 止损/止盈阈值胶囊：视觉维持「一字标签 + 价格 + 状态」的紧凑宽度，
 * 把语义补全与「现价距阈值多远」放进 tooltip —— 盘中扫一眼看状态，需要时悬停看口径。
 * 状态色只编码风险（红=已触发、琥珀=接近、灰=正常），不做涨跌色误读。
 */
function ThresholdChip({
  label,
  value,
  state,
  currentPrice,
}: {
  label: string;
  value: number | null;
  state: HoldingView['stopState'];
  currentPrice?: number;
  }) {
  const tone =
    state === 'breach' ? 'border-holding-up/50 bg-holding-up/5 text-holding-up' : state === 'near' ? 'border-warning/50 bg-warning/5 text-warning' : 'border-border/60 text-muted-text';
  const dotTone = state === 'breach' ? 'bg-holding-up' : state === 'near' ? 'bg-warning' : 'bg-muted-text/40';
  const stateText = state === 'breach' ? uiText('auto.components.2706') : state === 'near' ? uiText('auto.components.2707') : '正常';
  const distance =
    value != null && Number.isFinite(currentPrice) && Number.isFinite(value) && value > 0 && (currentPrice ?? 0) > 0
      ? (((currentPrice ?? 0) - value) / (currentPrice ?? 0)) * 100
      : null;
  const tooltip = [
    `${label === uiText('auto.components.2715') ? '止损' : '止盈'}价 ${value != null ? fmtPrice(value) : '--'}`,
    stateText,
    distance != null ? `现价距该价位 ${distance >= 0 ? '+' : ''}${distance.toFixed(2)}%` : null,
  ].filter(Boolean).join(' · ');
  return (
    <span
      className={cn('inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded border px-1 py-0.5 text-caption tabular-nums', tone)}
      data-tooltip={tooltip}
    >
      <i className={cn('inline-block h-1.5 w-1.5 shrink-0 rounded-full', dotTone)} aria-hidden="true" />
      {label} {value != null ? fmtPrice(value) : '--'}
      {state === 'breach' ? ' ' + uiText('auto.components.2706') : state === 'near' ? ' ' + uiText('auto.components.2707') : ''}
    </span>
  );
}

/**
 * 指标磁贴：紧凑两行制（标签行 + 数值行），构成每张卡第二层的统一节奏。
 * 旧版是「标签 / 大数字 / 副值」三行、副行还用 \u00a0 占位，几只票连起来偏高；
 * 现在压成两行：成本与现价在数值行一左一右、数量 N 跟在标签后，整体更矮更清晰。
 * 数值行用 flex，单个值靠左、成对值由调用方用 ml-auto 推到右侧。
 */
function MetricTile({
  label,
  value,
  tone,
  emphasize,
}: {
  label: ReactNode;
  value: ReactNode;
  tone?: string;
  emphasize?: boolean;
}) {
  return (
    <div
      className={cn(
        'min-w-0 rounded-md border px-2 py-0.5',
        emphasize ? 'border-border/50 bg-holding-tile' : 'border-border/30 bg-holding-inset/70',
      )}
    >
      <div className="truncate text-microToken leading-tight text-muted-text">{label}</div>
      <div className={cn('mt-0.5 flex flex-wrap items-baseline justify-between gap-x-1 font-mono tabular-nums text-lgToken font-bold leading-tight', tone ?? 'text-foreground')}>
        {value}
      </div>
    </div>
  );
}

/** 单组汇总指标：模拟与真实两段各自按市值加权，不做合并 */
function GroupMetrics({ summary, showAlert = true }: { summary: HoldingsSummary; showAlert?: boolean }) {
  return (
    <>
      <span className="whitespace-nowrap text-caption text-muted-text">
        {uiText('auto.components.1859')} <span className={cn('font-mono tabular-nums text-smToken font-semibold', pctToneClass(summary.dayChangePct))}>{fmtPct(summary.dayChangePct)}</span>
      </span>
      <span className="whitespace-nowrap text-caption text-muted-text">
        {uiText('auto.components.2708')} <span className={cn('font-mono tabular-nums text-smToken font-semibold', pctToneClass(summary.pnlPct))}>{fmtPct(summary.pnlPct)}</span>
      </span>
      <span className="whitespace-nowrap text-caption text-muted-text">
        {uiText('auto.components.707')} <span className="font-mono tabular-nums text-smToken font-semibold text-foreground">{fmtCompactMoney(summary.marketValue)}</span>
      </span>
      {showAlert && summary.alertCount > 0 ? (
        <span className="inline-flex items-center gap-1 whitespace-nowrap text-caption font-medium text-danger">
          <i className="inline-block h-1.5 w-1.5 shrink-0 rounded-full bg-danger" aria-hidden="true" />
          {summary.alertCount} {uiText('auto.components.2709')}
        </span>
      ) : null}
    </>
  );
}

/**
 * 真实持仓行的快捷动作：无论 portfolio 背书还是盯盘标记买入，一律具备 平仓/做T/增仓，
 * 只是落账本不同——避免「只增不减、卡片消不掉」。
 * - portfolio 背书 → RealHoldingTradeDialog（portfolio 账本）
 * - pendingImport（盯盘标记买入）→ LockedHoldingTradeDialog（lockedStocks 账本，平仓后退出 active 消卡）
 */
function RealHoldingRowActions({
  holding,
  onTrade,
  onLockedTrade,
}: {
  holding: HoldingView;
  onTrade: (mode: RealTradeMode, holding: HoldingView) => void;
  onLockedTrade: (mode: LockedTradeMode, holding: HoldingView) => void;
}) {
  if (!holding.portfolioBacked && !holding.lockedStockId) return null;
  const trade = (mode: 'close' | 't0' | 'add') => {
    if (holding.pendingImport || !holding.portfolioBacked) onLockedTrade(mode, holding);
    else onTrade(mode, holding);
  };
  return (
    <>
      <Button variant="outline" size="xsm" onClick={() => trade('close')} title={holding.pendingImport ? '清仓并退出盯盘，卡片随之消除' : 'portfolio 平仓'}>平仓</Button>
      <Button variant="outline" size="xsm" onClick={() => trade('t0')} title="先卖后买同数量，锁定差价">做T</Button>
      <Button variant="outline" size="xsm" onClick={() => trade('add')} title="加仓">增仓</Button>
    </>
  );
}

/** 未入榜时逐票重复的样板长句：档位徽标已写「未入榜」，这里整条剔除，不再重复第二遍 */
const UNRANKED_BOILERPLATE = '该持仓未进入四价榜 TOP10，无四价方向信号，仅按真实持仓风控判断';

/**
 * 行内持仓判断：与预测条带左右并排，同属一张卡（2026-12-13 紧凑化）。
 *
 * 刻意不重复渲染 `actionLabel` / `headline`：主行已有「持有不动」徽标与股票名，
 * 旧版在这里又各写一次，同一行出现三遍「持有不动」。这里改用语义色点传达动作，
 * 首行直接给「理由结论」（持仓者真正要读的一句）。
 * 明细（补充理由 / 执行位 / 止损 / 目标）**常驻显示**，不再做展开收起开关。
 *
 * 2026-12-14 可读性升级：把每只票重复的「未进入四价榜 TOP10…」长句压成短标签，
 * 执行/止损/目标改为等宽小 token，灰字面积减少约一半，结论与数值更跳。
 */
function HoldingDecisionDetail({ decision }: { decision: HoldingDecision }) {
  const dotTone: Record<'danger' | 'success' | 'warning' | 'muted', string> = {
    danger: 'bg-holding-up',
    success: 'bg-holding-down',
    warning: 'bg-warning',
    muted: 'bg-muted-text/60',
  };
  const [primaryReason, ...restReasons] = decision.reasons;
  // 剔除「未入榜」样板句：档位徽标已表达，明细里再写一遍只是占高度（2026-12-18 收紧）
  const detailText = restReasons.filter((reason) => Boolean(reason) && reason !== UNRANKED_BOILERPLATE).join('；');
  const compactDetail = detailText;
  return (
    <div data-testid={`four-price-decision-detail-${decision.code}`} className="min-w-0">
      <div className="flex w-full min-w-0 items-center gap-1">
        <span
          className={cn('h-2 w-2 shrink-0 rounded-full', dotTone[HOLDING_ACTION_TONE[decision.action]])}
          data-tooltip={decision.actionLabel}
        />
        <span className="min-w-0 truncate text-caption font-medium text-foreground" data-tooltip={primaryReason}>
          {primaryReason}
        </span>
        {/* 档位放在结论行，避免在执行行末尾被挤成孤零零一行；也说明「为什么没有四价方向信号」 */}
        <span
          className="shrink-0 rounded border border-border/40 px-1 py-px text-microToken text-muted-text"
          data-tooltip="决策数据档位"
        >
          {decision.tierLabel}
        </span>
        {decision.blocked ? (
          <span
            className="shrink-0 rounded border border-danger/40 bg-danger/10 px-1 py-px text-microToken text-danger"
            data-tooltip={decision.blockReason ?? undefined}
          >
            冻结
          </span>
        ) : null}
      </div>
      <div className="mt-0.5 space-y-0.5">
        {compactDetail ? (
          <div className="truncate text-microToken leading-4 text-muted-text/80" data-tooltip={detailText}>
            {compactDetail}
          </div>
        ) : null}
        {/* 空值用淡色：一排红红绿绿的「--」比没有信息更吵 */}
        <div className="flex flex-wrap gap-1 font-mono text-microToken">
          <span className="min-w-0 truncate rounded bg-holding-inset px-1 py-px text-secondary-text" data-tooltip={decision.entry}>{`执行：${decision.entry}`}</span>
          <span className={cn('rounded bg-holding-inset px-1 py-px', decision.stopLoss != null ? 'text-holding-down' : 'text-muted-text/50')}>
            {`止损：${decision.stopLoss?.toFixed(2) ?? '--'}`}
          </span>
          <span className={cn('rounded bg-holding-inset px-1 py-px', decision.targetPrice != null ? 'text-holding-up' : 'text-muted-text/50')}>
            {`目标：${decision.targetPrice?.toFixed(2) ?? '--'}`}
          </span>
        </div>
      </div>
    </div>
  );
}

/**
 * 持仓汇总条：四个盯盘模块共用。
 * 「我的持仓」按来源拆成两段——模拟账户仓位与持仓盯盘里标记的真实买入，
 * 两段各自汇总（不混算），收起时只看汇总，展开后是各自的持仓表。
 *
 * 2026-12-14 卡片化升级：每只个股 = 一张独立卡（边界 + 留白 + 左沿状态色条 + 序号），
 * 卡内固定三层：① 身份 / 决策结论 / 阈值与操作 ② 四个指标磁贴 ③ 预测与判断洞察卡。
 * 层级、字号、留白都拉开，不再靠一根 1px 分隔线串成一片灰色表格。
 * 2026-12-14 紧凑化：阈值与快捷动作并入第①层标题条，删掉原第④层整行以节省卡片高度。
 * 所有 data-testid 与交互（跳转、快捷交易、导入）保持原样。
 */
export function HoldingsSummaryBar({
  overview,
  showActions = true,
  defaultOpen = false,
  title = '我的持仓',
  extra,
  className,
  onSelectStock,
  decisions,
  ohlcByCode,
}: HoldingsSummaryBarProps) {
  const [open, setOpen] = useState(defaultOpen);
  const decisionByCode = new Map((decisions ?? []).map((d) => [d.code, d]));
  const actionableCount = (decisions ?? []).filter(
    (d) => (d.action === 'sell' || d.action === 'reduce') && !d.blocked,
  ).length;
  const {
    holdings,
    realHoldings,
    summary,
    realSummary,
    accountId,
    positions,
    account,
    refresh,
    loading,
    realAccount,
    realAccountId,
    realAccountReady,
  } = overview;

  const [tradeState, setTradeState] = useState<{ mode: RealTradeMode; holding: HoldingView | null } | null>(null);
  const [lockedTradeState, setLockedTradeState] = useState<{ mode: LockedTradeMode; holding: HoldingView } | null>(null);
  const [cashOpen, setCashOpen] = useState(false);
  /** 分时图展开的代码集合：每张卡独立开合，避免一次展开全部拉 K 线 */
  const [chartOpenCodes, setChartOpenCodes] = useState<Set<string>>(() => new Set());
  const toggleChart = (code: string) => {
    setChartOpenCodes((prev) => {
      const next = new Set(prev);
      if (next.has(code)) next.delete(code);
      else next.add(code);
      return next;
    });
  };
  const [createBusy, setCreateBusy] = useState(false);
  const [importBusy, setImportBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const groups = [
    {
      key: 'sim',
      label: '模拟持仓',
      badgeClass: 'bg-cyan/10 text-cyan',
      items: holdings,
      groupSummary: summary,
      allowActions: showActions,
    },
    {
      key: 'real',
      label: '真实持仓',
      badgeClass: 'bg-warning/10 text-warning',
      items: realHoldings,
      groupSummary: realSummary,
      // 真实持仓走 portfolio 手工记账，行内提供 平仓/做T/增仓/导入
      allowActions: true,
    },
  ].filter((group) => group.groupSummary.count > 0 || (group.key === 'real' && realAccount != null));

  const totalCount = summary.count + realSummary.count;
  // 无任何持仓、也无真实账户时不渲染；有真实账户（仅现金）时保留面板以便资金管理
  if (totalCount === 0 && !realAccount) return null;

  const totalAlertCount = summary.alertCount + realSummary.alertCount;
  const availableCash = account?.cashAvailable ?? 0;
  const realCash = realAccount?.totalCash ?? 0;
  const pendingImportCount = realHoldings.filter((item) => item.pendingImport).length;

  const openTrade = (mode: RealTradeMode, holding: HoldingView | null) => {
    setActionError(null);
    setTradeState({ mode, holding });
  };

  /** 盯盘（标记买入）账本交易：平仓/做T/增仓，成功后刷新使退出 active 的卡片消失 */
  const openLockedTrade = (mode: LockedTradeMode, holding: HoldingView) => {
    setActionError(null);
    setLockedTradeState({ mode, holding });
  };

  const createRealAccount = async () => {
    setCreateBusy(true);
    setActionError(null);
    try {
      await portfolioApi.createAccount({ name: '真实持仓账户', market: 'cn', baseCurrency: 'CNY' });
      await refresh();
    } catch (err) {
      setActionError(toApiErrorMessage(err, '创建真实账户失败'));
    } finally {
      setCreateBusy(false);
    }
  };

  const importHolding = async (holding: HoldingView) => {
    if (!realAccountId) {
      setActionError('请先创建真实账户，再导入标记买入');
      return;
    }
    setImportBusy(true);
    setActionError(null);
    try {
      const price = holding.avgCost > 0 ? holding.avgCost : holding.price;
      await portfolioApi.createTrade({
        accountId: realAccountId,
        symbol: holding.portfolioSymbol ?? holding.code,
        tradeDate: formatLocalToday(),
        side: 'buy',
        quantity: holding.quantity,
        price: price > 0 ? price : 0,
        market: (holding.portfolioMarket as 'cn') ?? 'cn',
        note: `导入标记买入 ${holding.name || holding.code}`,
      });
      await refresh();
    } catch (err) {
      setActionError(toApiErrorMessage(err, `导入 ${holding.name || holding.code} 失败`));
    } finally {
      setImportBusy(false);
    }
  };

  /** 真实账户操作组：上移到标题栏右侧，消除汇总区独占行（入口/回调完全不变） */
  const renderRealAccountActions = () => {
    if (realAccount == null) return null;
    return realAccountReady ? (
      <>
        <Button variant="outline" size="xsm" onClick={() => openTrade('new', null)}>
          新增持仓
        </Button>
        <Button variant="outline" size="xsm" onClick={() => setCashOpen(true)}>
          资金管理
        </Button>
        {pendingImportCount > 0 ? (
          <Button
            variant="outline"
            size="xsm"
            onClick={() => {
              const first = realHoldings.find((h) => h.pendingImport);
              if (first) void importHolding(first);
            }}
            isLoading={importBusy}
          >
            导入标记买入（{pendingImportCount}）
          </Button>
        ) : null}
      </>
    ) : (
      <Button variant="primary" size="xsm" onClick={() => void createRealAccount()} isLoading={createBusy}>
        创建账户
      </Button>
    );
  };

  return (
    <section className={cn('rounded-xl border border-border/70 bg-card/70', className)}>
      <HoldingAlertBanner overview={overview} />
      <header className="flex flex-wrap items-center gap-x-2 gap-y-1 px-3 py-1">
        <button
          type="button"
          onClick={() => setOpen((value) => !value)}
          className="flex shrink-0 items-center gap-1 text-xs font-semibold text-foreground"
          aria-expanded={open}
        >
          {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
          {title}
          <span className="rounded bg-cyan/10 px-1.5 py-0.5 font-mono text-caption text-cyan">
            {totalCount} {uiText('auto.components.292')}
          </span>
        </button>
        {decisions && actionableCount > 0 ? (
          <span data-testid="four-price-actionable-count" className="shrink-0 rounded border border-danger/40 bg-danger/10 px-1.5 py-0.5 text-caption font-bold text-danger">
            今日需动手 {actionableCount}
          </span>
        ) : null}
        {totalAlertCount > 0 ? (
          <span className="shrink-0 rounded border border-danger/40 bg-danger/10 px-1.5 py-0.5 text-caption font-medium text-danger">
            {uiText('auto.components.541')} {totalAlertCount} {uiText('auto.components.2709')}
          </span>
        ) : null}
        <div className="ml-auto flex flex-wrap items-center justify-end gap-1">
          {/* 真实账户操作组上移至此，利用标题栏右侧空白，消除汇总区独占行 */}
          {renderRealAccountActions()}
          {extra}
          {/* 「?」帮助：四价预测条 / 紫色标尺的口径说明，供新用户与回看时自查 */}
          <HoldingForecastHelpButton />
          <Button
            variant="ghost"
            size="xsm"
            onClick={() => void refresh()}
            disabled={loading}
          >
            <RefreshCw className={cn('h-3 w-3', loading && 'animate-spin')} />
          </Button>
        </div>
      </header>

      {/* 卡片自带字段标签，表头改为轻量图例：说明色条与涨红跌绿口径，不再与卡片错位 */}
      {open ? (
        <div className="hidden items-center justify-between gap-2 border-t border-border/60 px-3 py-1 text-caption text-muted-text sm:flex">
          <span className="font-medium text-secondary-text">持仓明细 · 每张卡 1 只</span>
          <span className="flex items-center gap-2.5 whitespace-nowrap">
            <span className="flex items-center gap-1"><i className="inline-block h-1.5 w-1.5 rounded-full bg-holding-up" />涨 / 需动手</span>
            <span className="flex items-center gap-1"><i className="inline-block h-1.5 w-1.5 rounded-full bg-holding-down" />跌</span>
            <span className="text-muted-text/70">左沿色条 = 风控状态</span>
          </span>
        </div>
      ) : null}

      {groups.map((group) => (
        <div key={group.key} className="border-t border-border/60">
          {/* 分组汇总：左侧身份+市值指标，右侧账户资金；两组各自成簇，换行时不会丢下单条指标 */}
          <div className="bg-background/20 px-3 py-1">
            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
              <span className="flex shrink-0 items-center gap-x-2">
                <span className={cn('rounded px-1.5 py-0.5 text-caption font-semibold', group.badgeClass)}>{group.label}</span>
                <span className="whitespace-nowrap font-mono text-caption text-muted-text">{group.groupSummary.count} {uiText('auto.components.292')}</span>
              </span>
              <span className="hidden h-3 w-px shrink-0 bg-border/60 sm:inline-block" />
              {/* 指标区：移动端固定两列网格对齐，桌面端退回一行流式 + 资金簇整体右对齐 */}
              <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1 max-sm:grid max-sm:w-full max-sm:grid-cols-2 max-sm:gap-x-2 max-sm:gap-y-0.5 sm:flex-1">
                <GroupMetrics summary={group.groupSummary} showAlert={groups.length > 1} />
                {group.key === 'real' && realAccount ? (
                  <span className="contents sm:ml-auto sm:flex sm:shrink-0 sm:flex-wrap sm:items-center sm:gap-x-2.5 sm:gap-y-1">
                    <span className="hidden h-3 w-px shrink-0 bg-border/60 sm:inline-block" />
                    <span className="whitespace-nowrap text-caption text-muted-text">总资金 <span className="font-mono tabular-nums text-smToken font-semibold text-foreground">{fmtCompactMoney(realAccount.totalEquity)}</span></span>
                    <span className="whitespace-nowrap text-caption text-muted-text">可用现金 <span className="font-mono tabular-nums text-smToken font-semibold text-foreground">{fmtCompactMoney(realCash)}</span></span>
                    <span className="whitespace-nowrap text-caption text-muted-text">
                      已实现{' '}
                      <span className={cn('font-mono tabular-nums text-smToken font-semibold', realAccount.realizedPnl >= 0 ? 'text-emerald-400' : 'text-danger')}>
                        {realAccount.realizedPnl >= 0 ? '+' : ''}
                        {fmtCompactMoney(realAccount.realizedPnl)}
                      </span>
                    </span>
                  </span>
                ) : null}
              </div>
            </div>
          </div>

          {open ? (
            <ul className="space-y-1 px-1.5 pb-1.5">
              {group.items.map((holding, index) => {
                const decision = decisionByCode.get(holding.code);
                const tone = decision ? HOLDING_ACTION_TONE[decision.action] : 'muted';
                const barClass = holding.alertState === 'breach'
                  ? 'bg-danger'
                  : holding.alertState === 'near' ? 'bg-warning' : ACTION_BAR_CLASS[tone];
                const hasOhlc = !!ohlcByCode?.has(holding.code);
                // 总盈亏金额 = (现价 − 成本) × 数量；现金口径的正负号与浮盈%保持一致（红赚绿亏）
                const pnlAmount = (holding.price - holding.avgCost) * holding.quantity;
                return (
                  <li
                    key={`${holding.source}-${holding.code}-${holding.lockedStockId ?? 'sim'}`}
                    className={cn(
                      'group relative min-w-0 overflow-hidden rounded-lg border border-border/50 bg-holding-surface py-1.5 pl-3 pr-2 transition-colors hover:border-cyan/40 hover:bg-holding-surface-hover',
                      alertRowClass(holding.alertState),
                    )}
                  >
                    {/* 左沿色条 = 风控/决策状态，扫视时先落到色条再落到名字 */}
                    <span className={cn('absolute inset-y-2 left-0 w-0.5 rounded-r-full', barClass)} aria-hidden="true" />

                    {/* ① 身份层：序号 + 名称/代码 + 操作条 + 决策徽标。
                        2026-12-14 紧凑化：原第④层「阈值 + 平仓/做T/增仓」整行上移到标题条空白处，
                        每张卡少一整行高度；窄屏自动折行，交互与 data-testid 保持不变。 */}
                    <div className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-1">
                      <span className="shrink-0 font-mono text-caption text-muted-text/60">
                        {String(index + 1).padStart(2, '0')}
                      </span>
                      <button
                        type="button"
                        data-testid={`holding-stock-${holding.code}`}
                        aria-label={`${holding.name} ${holding.code}`}
                        onClick={() => onSelectStock?.(holding.code, holding.name)}
                        className="flex min-w-0 shrink cursor-pointer items-center gap-1.5 text-left transition-colors hover:text-primary"
                      >
                        <span className="truncate text-lgToken font-semibold text-foreground">{holding.name}</span>
                        <span className="shrink-0 rounded bg-muted/30 px-1.5 py-px font-mono text-caption text-muted-text">{holding.code}</span>
                      </button>
                      {/* 决策徽标紧跟名称（身份 → 状态 → 操作），不再被右侧按钮推到卡片最末端 */}
                      {decision ? (
                        <span
                          data-testid={`holding-decision-badge-${holding.code}`}
                          className={cn(
                            'shrink-0 rounded-md border px-1.5 py-0.5 text-caption font-semibold',
                            DECISION_TONE_CLASS[tone],
                            decision.blocked && 'line-through opacity-60',
                          )}
                        >
                          {DECISION_LABEL[decision.action]}
                        </span>
                      ) : null}
                      {/* 阈值与快捷动作同属一行工具栏，扁平排列、窄屏整体右对齐换行 */}
                      <div
                        data-testid={`holding-row-actions-${holding.code}`}
                        className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-1"
                      >
                        <ThresholdChip label={uiText('auto.components.2715')} value={holding.stopLoss} state={holding.stopState} currentPrice={holding.price} />
                        <ThresholdChip label={uiText('auto.components.2716')} value={holding.takeProfit} state={holding.takeState} currentPrice={holding.price} />
                        {group.key === 'sim' && group.allowActions ? (
                          <PositionQuickActions
                            compact
                            className="flex flex-wrap items-center gap-1"
                            holding={holding}
                            accountId={accountId}
                            positions={positions}
                            availableCash={availableCash}
                            onChanged={() => void refresh()}
                          />
                        ) : group.key === 'real' ? (
                          <RealHoldingRowActions
                            holding={holding}
                            onTrade={openTrade}
                            onLockedTrade={openLockedTrade}
                          />
                        ) : null}
                      </div>
                    </div>

                    {/* ② 核心数据层：四个等高指标磁贴，大数字是唯一视觉焦点 */}
                    <div className="mt-1 grid grid-cols-2 gap-1 xl:grid-cols-4">
                      <MetricTile
                        label="成本 / 现价"
                        value={
                          <>
                            <span className="truncate">{fmtPrice(holding.avgCost)}</span>
                            <span className="ml-auto shrink-0 text-smToken font-semibold text-secondary-text">{fmtPrice(holding.price)}</span>
                          </>
                        }
                      />
                      <MetricTile
                        label={holding.availableQuantity === holding.quantity ? '数量 · 全部可用' : '数量 / 可用'}
                        value={
                          holding.availableQuantity === holding.quantity ? (
                            <span>{fmtQty(holding.quantity)}</span>
                          ) : (
                            <>
                              <span>{fmtQty(holding.quantity)}</span>
                              <span className="ml-auto shrink-0 text-smToken font-semibold text-secondary-text">可用 {fmtQty(holding.availableQuantity)}</span>
                            </>
                          )
                        }
                      />
                      <MetricTile label="今日" value={fmtPct(holding.dayChangePct)} tone={holdingPctTone(holding.dayChangePct)} emphasize />
                      <MetricTile
                        label={
                          <>
                            浮盈 <span className="text-muted-text/70">· 总盈亏(元)</span>
                          </>
                        }
                        value={
                          <>
                            <span>{fmtPct(holding.pnlPct)}</span>
                            <span className={cn('ml-auto shrink-0 text-smToken font-semibold', holdingPctTone(holding.pnlPct))}
                              data-testid={`holding-pnl-amount-${holding.code}`}
                              data-tooltip="按 (现价 − 成本) × 数量 计算，随实时价变动；未含手续费/税费">
                              {pnlAmount > 0 ? '+' : ''}{fmtCompactMoney(pnlAmount)}
                            </span>
                          </>
                        }
                        tone={holdingPctTone(holding.pnlPct)}
                        emphasize
                      />
                    </div>

                    {/* ③ 洞察层：预测条带（左）与持仓判断（右）合成一张卡，各自带分区标题 */}
                    {hasOhlc || decision ? (
                      <div
                        data-testid={`holding-insight-pair-${holding.code}`}
                        className="mt-1 grid min-w-0 grid-cols-1 overflow-hidden rounded-md border border-border/40 bg-holding-inset/60 sm:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]"
                      >
                        {hasOhlc ? (
                          <div
                            className="min-w-0 px-2 py-1"
                            data-testid={`holding-ohlc-slot-${holding.code}`}
                          >
                            <div className="mb-0.5 text-microToken font-semibold text-forecast">四价预测</div>
                            <HoldingOhlcStrip
                              forecast={ohlcByCode!.get(holding.code)!}
                              holding={holding}
                            />
                          </div>
                        ) : null}
                        {decision ? (
                          <div
                            className={cn(
                              'min-w-0 px-2 py-1',
                              hasOhlc && 'border-t border-border/40 sm:border-l sm:border-t-0',
                            )}
                          >
                            <div className="mb-0.5 text-microToken font-semibold text-secondary-text">持仓判断</div>
                            <HoldingDecisionDetail decision={decision} />
                          </div>
                        ) : null}
                      </div>
                    ) : null}

                    {/* ④ 分时图开关：卡片下方同宽内联 K 线分时图，免去与 K 线抽屉来回切换。
                        仅 A 股（6 位数字代码）提供；展开时才懒加载图表并拉数据。 */}
                    {/^\d{6}$/.test(holding.code) ? (
                      <div className="mt-1">
                        <button
                          type="button"
                          data-testid={`holding-intraday-toggle-${holding.code}`}
                          aria-expanded={chartOpenCodes.has(holding.code)}
                          onClick={() => toggleChart(holding.code)}
                          className="flex w-full items-center justify-between rounded-md px-1 py-0.5 text-caption font-medium text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
                        >
                          <span className="flex items-center gap-1">
                            <LineChart className="h-3.5 w-3.5" aria-hidden="true" />
                            分时图
                          </span>
                          {chartOpenCodes.has(holding.code) ? (
                            <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                          ) : (
                            <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                          )}
                        </button>
                        {chartOpenCodes.has(holding.code) ? (
                          <Suspense
                            fallback={(
                              <div className="mt-1.5 flex h-40 items-center justify-center rounded-lg border border-border/40 bg-holding-inset/40 text-xs text-secondary-text">
                                图表加载中...
                              </div>
                            )}
                          >
                            <HoldingIntradayChart
                              stockCode={holding.code}
                              stockName={holding.name}
                            />
                          </Suspense>
                        ) : null}
                      </div>
                    ) : null}

                  </li>
                );
              })}
            </ul>
          ) : null}
        </div>
      ))}

      {actionError ? (
        <div className="border-t border-danger/30 bg-danger/5 px-3 py-2 text-labelToken text-danger">{actionError}</div>
      ) : null}

      <RealHoldingTradeDialog
        open={tradeState != null}
        accountId={realAccountId}
        holding={tradeState?.holding ?? null}
        mode={tradeState?.mode ?? 'add'}
        onClose={() => setTradeState(null)}
        onDone={() => {
          // portfolio 平仓成功后，若该持仓同时有盯盘记录，联动清掉它，避免降级成 pendingImport 继续占位
          const closed = tradeState;
          if (closed?.mode === 'close' && closed.holding?.lockedStockId) {
            void lockedStocksApi.unlockStock(closed.holding.lockedStockId).catch(() => undefined);
          }
          void refresh();
        }}
      />
      <LockedHoldingTradeDialog
        open={lockedTradeState != null}
        holding={lockedTradeState?.holding ?? null}
        mode={lockedTradeState?.mode ?? 'close'}
        onClose={() => setLockedTradeState(null)}
        onDone={() => void refresh()}
      />
      <RealHoldingCashDialog
        open={cashOpen}
        accountId={realAccountId}
        currentCash={realCash}
        onClose={() => setCashOpen(false)}
        onDone={() => void refresh()}
      />
    </section>
  );
}
