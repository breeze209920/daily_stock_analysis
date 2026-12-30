import type React from 'react';
import { ArrowRight } from 'lucide-react';
import { cn } from '../../utils/cn';
import { Tooltip } from '../common';
import { uiText } from '../../i18n/translate';

export interface HomeOverviewMarket {
  /** 大盘天气分（0-100）；缺失时不显示主指标，展示占位 */
  score?: number | null;
  /** 趋势档位文案，例如「偏多」 */
  trend?: string | null;
  /** 近 N 日分值序列，用于卡内迷你走势 */
  history?: number[];
}

export interface HomeOverviewWatchlist {
  /** 自选 / 个股栏股票数 */
  total: number;
  /** 今日已有分析的只数 */
  analyzedToday: number;
}

export interface HomeOverviewSignals {
  /** 今日信号条数；null 表示尚未接入数据源，展示占位而不是 0 */
  total: number | null;
  /** 最佳标的 */
  topPick?: { code: string; name?: string } | null;
}

export interface HomeOverviewTasks {
  running: number;
  failed: number;
}

export interface HomeOverviewCardsProps {
  market: HomeOverviewMarket;
  watchlist: HomeOverviewWatchlist;
  signals: HomeOverviewSignals;
  tasks: HomeOverviewTasks;
  /**
   * 点卡片跳到对应中控台 TAB / 抽屉，减少一次「先找 TAB 再找模块」的操作。
   * 传入各自的目标 id，由首页决定落到哪个 TAB。
   */
  onOpenModule: (moduleId: string) => void;
  /**
   * 「今日信号」尚无数据时的按需取数动作。
   * 由首页提供（卡片自身不发请求）：该接口冷缓存时会触发数分钟的全市场重算，
   * 因此只允许用户点击触发，不在页面加载时自动请求；首页内部走「后台扫描 + 轮询」实现。
   */
  onLoadSignals?: () => void;
  /**
   * 点击「今日信号」卡直接打开当日最佳标的：已在个股栏则进中控台，否则提交深度分析。
   * 不传时退回「跳到开盘前研判模块」的旧行为。
   */
  onOpenTopPick?: (pick: { code: string; name?: string | null }) => void;
  /** 按需取数进行中 */
  signalsLoading?: boolean;
  /**
   * 「任务预警」卡片点击动作：打开任务管理抽屉。
   * 未提供时回退为旧行为（打开 tasks 模块），兼容未接线的调用方。
   */
  onOpenTaskDrawer?: () => void;
  className?: string;
}

/** 卡内迷你走势：纯 SVG，不引入图表库，缺失或全平的数据直接不渲染 */
const MiniSparkline: React.FC<{ values: number[]; className?: string }> = ({ values, className = '' }) => {
  const points = values.filter((value) => Number.isFinite(value));
  if (points.length < 2) return null;
  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = max - min || 1;
  const step = 100 / (points.length - 1);
  const path = points
    .map((value, index) => `${index === 0 ? 'M' : 'L'}${(index * step).toFixed(2)} ${(30 - ((value - min) / span) * 28).toFixed(2)}`)
    .join(' ');
  return (
    <svg
      viewBox="0 0 100 30"
      preserveAspectRatio="none"
      aria-hidden="true"
      data-testid="overview-sparkline"
      className={cn('h-6 w-full', className)}
    >
      <path d={path} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
};

interface OverviewCardProps {
  moduleId: string;
  title: string;
  primary: React.ReactNode;
  secondary?: React.ReactNode;
  extra?: React.ReactNode;
  onOpen: (moduleId: string) => void;
  /** 有值时卡片改为「执行该动作」而不是打开模块 */
  actionLabel?: string;
  onAction?: () => void;
  /** 动作进行中：禁用卡片并显示进行中文案 */
  busy?: boolean;
  /** 悬停说明，用于提前告知动作代价 */
  hint?: string;
}

const OverviewCard: React.FC<OverviewCardProps> = ({
  moduleId,
  title,
  primary,
  secondary,
  extra,
  onOpen,
  actionLabel,
  onAction,
  busy = false,
  hint,
}) => {
  // 整张卡就是一个 <button>：有动作时点击即执行动作，否则打开对应模块。
  // 不在卡片内部再放 <button>，避免嵌套交互元素导致的无效 HTML 与可达性问题。
  const handleClick = () => {
    if (onAction) {
      onAction();
      return;
    }
    onOpen(moduleId);
  };

  return (
    // Tooltip 的触发 span 会取代 <button> 成为网格项，因此把宽度相关类名留在按钮上（w-full），
    // 并把 min-w-0 提到触发元素，保证 truncate 仍能在网格单元格内正常收缩。
    <Tooltip content={hint} className="min-w-0">
      <button
        type="button"
        data-testid={`home-overview-card-${moduleId}`}
        aria-label={onAction ? `${title}，${actionLabel ?? hint ?? uiText('auto.components.2514')}` : `${title}，点击查看对应模块`}
        disabled={busy}
        onClick={handleClick}
        className={cn(
          'group flex w-full min-w-0 flex-col gap-0.5 bg-card px-2.5 py-2 text-left transition-colors',
          busy ? 'cursor-progress opacity-70' : 'hover:bg-hover',
          'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
        )}
      >
        {/* 标题、取值、按需取数动作压在同一行：这四个指标各只有一个数字，
            原先「标题行 + 大字数值 + 副行」三行卡片（桌面 131px / 移动端两行 262px）纯属浪费纵向空间。 */}
        <span className="flex min-w-0 items-center gap-1 text-caption leading-none text-muted-text">
          <span className="truncate">{title}</span>
          <ArrowRight className="h-3 w-3 shrink-0 text-muted-text transition-transform group-hover:translate-x-0.5 group-hover:text-primary" />
          {actionLabel && onAction ? (
            <span className="ml-auto shrink-0 rounded border border-primary/30 bg-primary/10 px-1 py-px text-microToken font-semibold leading-none text-primary">
              {busy ? uiText('auto.components.776') : actionLabel}
            </span>
          ) : null}
        </span>
        <span className="flex min-w-0 items-baseline gap-1.5">
          <span className="shrink-0 text-sm font-semibold tabular-nums text-foreground">{primary}</span>
          {secondary ? <span className="min-w-0 truncate text-caption text-muted-text">{secondary}</span> : null}
          {extra}
        </span>
      </button>
    </Tooltip>
  );
};

/**
 * 首页默认展示的四张核心概览卡。
 *
 * - 仅负责展示，数据由首页灌入，卡片本身不发请求；
 * - 点整卡跳到对应中控台 TAB，省掉「先找 TAB 再找模块」；
 * - 数据缺失时显示占位而不是 0，避免把「没拿到」误读成「没有」。
 */
export const HomeOverviewCards: React.FC<HomeOverviewCardsProps> = ({
  market,
  watchlist,
  signals,
  tasks,
  onOpenModule,
  onLoadSignals,
  onOpenTopPick,
  signalsLoading = false,
  onOpenTaskDrawer,
  className = '',
}) => {
  const score = typeof market.score === 'number' && Number.isFinite(market.score) ? market.score : null;
  const history = market.history ?? [];
  // 拿到数字才算有数据；null 表示还没取过（此时才提示「点一下取数」）
  const signalsMissing = signals.total === null || !Number.isFinite(signals.total);
  const topPick = signals.topPick ?? null;
  // 有一条明确的最佳标的时，点卡片直接打开它（分析 / 进中控台），而不是只跳到模块
  const openTopPick = !signalsMissing && topPick && onOpenTopPick
    ? () => onOpenTopPick(topPick)
    : undefined;

  return (
    <div
      data-testid="home-overview-cards"
      className={cn(
        'grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-border/60 bg-border/50 lg:grid-cols-4',
        className,
      )}
    >
      <OverviewCard
        moduleId="review"
        title={uiText('auto.components.777')}
        primary={score === null ? '—' : score.toFixed(1)}
        secondary={market.trend ? `大盘天气 · ${market.trend}` : '大盘天气'}
        extra={
          <span className="ml-auto shrink-0 text-primary">
            <MiniSparkline values={history} className="h-3 w-12" />
          </span>
        }
        onOpen={onOpenModule}
      />

      <OverviewCard
        moduleId="t0"
        title={uiText('auto.components.778')}
        primary={`${watchlist.total} 只`}
        secondary={`今日已分析 ${watchlist.analyzedToday} 只`}
        onOpen={onOpenModule}
      />

      <OverviewCard
        moduleId="pre-market"
        title={uiText('auto.components.779')}
        primary={signalsMissing ? '—' : `${signals.total} 条`}
        secondary={
          signalsMissing
            ? '尚未取数'
            : topPick
              // 带上代码：同名股票不混淆，点开即分析也便于核对
              ? `最佳 ${topPick.name ? `${topPick.name} ${topPick.code}` : topPick.code}`
              : '暂无推荐'
        }
        onOpen={onOpenModule}
        actionLabel={signalsMissing && onLoadSignals ? '点一下取数' : undefined}
        onAction={signalsMissing ? onLoadSignals : openTopPick}
        busy={signalsLoading}
        hint={
          signalsMissing && onLoadSignals
            ? uiText('auto.components.2515')
            : openTopPick
              ? `打开 ${topPick?.name ? `${topPick.name} ` : ''}${topPick?.code} 的分析与控制台`
              : undefined
        }
      />

      <OverviewCard
        moduleId="tasks"
        title={uiText('auto.components.780')}
        primary={`${tasks.running} 运行中`}
        secondary={
          tasks.failed > 0 ? (
            <span className="text-danger">失败 {tasks.failed}</span>
          ) : (
            <span className="text-success">无失败</span>
          )
        }
        onOpen={onOpenModule}
        onAction={onOpenTaskDrawer}
        hint={onOpenTaskDrawer ? '打开任务管理抽屉' : undefined}
      />
    </div>
  );
};

export default HomeOverviewCards;
