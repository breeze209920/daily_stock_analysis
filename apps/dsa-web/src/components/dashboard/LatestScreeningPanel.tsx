import React, { useMemo, useState } from 'react';
import useSWR from 'swr';
import { useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  BarChart3,
  BookmarkPlus,
  Check,
  ChevronDown,
  ChevronUp,
  Clock,
  Pin,
  PinOff,
  Sparkles,
  Star,
} from 'lucide-react';
import { screeningApi, screeningDirectionLabel, type ScreeningTaskStatus } from '../../api/screening';
import { trackedPredictionsApi } from '../../api/trackedPredictions';
import { analysisApi } from '../../api/analysis';
import { stocksApi, type EngineSignalItem } from '../../api/stocks';
import type { VisibilityMode } from '../../hooks/useSmartVisibility';
import { Tooltip } from '../common';
import { normalizeStockCode } from '../../utils/stockCode';
import { uiText } from '../../i18n/translate';

interface LatestScreeningPanelProps {
  /** 点击某只股票：已在个股栏则打开报告，否则触发分析 */
  onSelectStock?: (code: string) => void;
  /** 父级智能显隐：隐藏时不预取引擎评分 */
  visible?: boolean;
  /** 显隐模式（auto/pinned-open/pinned-closed），与首页智能显隐拼接区联动 */
  visibilityMode?: VisibilityMode;
  /** 点击显隐模式按钮：智能→锁定隐藏→锁定显示→智能 循环 */
  onToggleVisibility?: () => void;
}

const WEATHER_EMOJI: Record<string, string> = {
  sunny: '☀️',
  cloudy: '⛅',
  rain: '🌧️',
  storm: '⛈️',
};

const WEATHER_LABEL: Record<string, string> = {
  sunny: '晴天',
  cloudy: '多云',
  rain: '雨天',
  storm: '暴风雨',
};

const getWeatherEmoji = (status?: string) =>
  (status && WEATHER_EMOJI[status]) || (status ? '🌤️' : '');

const formatTaskTime = (value?: string) => {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value).slice(0, 16).replace('T', ' ');
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getMonth() + 1}月${date.getDate()}日 ${pad(date.getHours())}:${pad(date.getMinutes())}`;
};

const formatPrice = (value?: number | null) =>
  typeof value === 'number' ? value.toFixed(2) : '--';

/**
 * 首页「最新选股成果」卡片：把选股结果带到首页可见/可用。
 * 仅在有已完成且产出精选池的任务时渲染，零数据时零占用空间。
 */
export const LatestScreeningPanel: React.FC<LatestScreeningPanelProps> = ({
  onSelectStock,
  visible = true,
  visibilityMode = 'auto',
  onToggleVisibility,
}) => {
  const navigate = useNavigate();
  const [expanded, setExpanded] = useState(false);
  const [isTrackingAll, setIsTrackingAll] = useState(false);
  const [isBatchAnalyzing, setIsBatchAnalyzing] = useState(false);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  // 引擎评分优先排序（默认按选股引擎原始排序）
  const [sortByEngine, setSortByEngine] = useState(false);

  const { data: task } = useSWR<ScreeningTaskStatus>(
    '/api/v1/screening/tasks/latest',
    screeningApi.getLatestTask,
    {
      refreshInterval: 10000,
      revalidateOnFocus: false,
      shouldRetryOnError: false,
      dedupingInterval: 5000,
    },
  );

  const { data: rawTracked = [], mutate: mutateTracked } = useSWR(
    '/api/v1/predictions/track',
    () => trackedPredictionsApi.getTrackedPredictions(),
    { revalidateOnFocus: false, dedupingInterval: 30000 },
  );

  const trackedCodes = useMemo(() => {
    const set = new Set<string>();
    if (Array.isArray(rawTracked)) {
      rawTracked.forEach((item: any) => {
        if (item?.code) set.add(normalizeStockCode(item.code));
      });
    }
    return set;
  }, [rawTracked]);

  const finalStocks = useMemo(() => {
    if (!task || task.status !== 'completed') return [];
    return Array.isArray(task.final_stocks) ? task.final_stocks : [];
  }, [task]);

  // ── K线引擎评分列（本系统日线多周期信号，10 分钟随后端缓存刷新） ──
  const engineCodes = useMemo(
    () => (
      visible
        ? finalStocks.slice(0, expanded ? 50 : 5).map((s) => s.code).filter(Boolean)
        : []
    ),
    [expanded, finalStocks, visible],
  );
  const { data: engineSignalsData } = useSWR(
    engineCodes.length > 0 ? ['screening-engine-signals', engineCodes.join(',')] : null,
    () => stocksApi.getEngineSignals(engineCodes),
    {
      refreshInterval: 10 * 60 * 1000,
      keepPreviousData: true,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      dedupingInterval: 60_000,
    },
  );
  const engineSignalsByCode = useMemo(() => {
    const map = new Map<string, EngineSignalItem>();
    if (engineSignalsData?.items) {
      engineSignalsData.items.forEach((item) => map.set(item.stock_code, item));
    }
    return map;
  }, [engineSignalsData]);

  // 引擎评分优先排序（规则 hooks 必须在早退之前）
  const sortedFinalStocks = useMemo(() => {
    if (!sortByEngine) return finalStocks;
    return [...finalStocks].sort((a, b) => {
      const aScore = engineSignalsByCode.get(a.code)?.available ? engineSignalsByCode.get(a.code)?.score ?? -1 : -1;
      const bScore = engineSignalsByCode.get(b.code)?.available ? engineSignalsByCode.get(b.code)?.score ?? -1 : -1;
      return bScore - aScore;
    });
  }, [finalStocks, sortByEngine, engineSignalsByCode]);

  /**
   * 没有可用精选池时的显式空态。
   *
   * 以前这里直接 `return null`：面板所在的中控台 TAB（「选股成果」）就只剩一片空白，
   * 用户既不知道为什么空、也找不到入口（2026-10-16 反馈）。现在改成把原因写出来
   * ——最新任务的状态/报错/时间，或"压根没有任务记录"。
   * `visible` 是中控台 TAB 门控：不在这张 TAB 上时不占任何空间（保持原设计）。
   */
  if (!finalStocks.length) {
    if (!visible) return null;

    const statusLabel =
      task?.status === 'completed'
        ? '无精选标的'
        : task?.status === 'processing'
          ? '执行中'
          : task?.status === 'pending'
            ? '排队中'
            : task?.status === 'failed'
              ? '执行失败'
              : task?.status === 'paused'
                ? '已暂停'
                : task?.status === 'stopped'
                  ? '已停止'
                  : '暂无记录';

    const reasonText = (() => {
      if (!task) {
        return '还没有任何选股任务记录：在选股页发起一次筛选，结果会自动出现在这里。';
      }
      if (task.status === 'failed') {
        return `最近一次筛选失败：${task.error || task.message || '原因未知'}可在选股页重新发起。`;
      }
      if (task.status === 'processing' || task.status === 'pending') {
        return '最新一次筛选还在执行中，完成后这里会自动出现精选池。';
      }
      return task.message || '该任务没有产出精选标的，可在选股页重新发起一次筛选。';
    })();

    const taskTime = formatTaskTime(task?.created_at || task?.updated_at || undefined);

    return (
      <div
        data-testid="latest-screening-empty"
        className="rounded-2xl border border-amber-500/25 bg-surface/60 p-3.5 shadow-sm backdrop-blur-xl md:p-4"
      >
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="flex h-6 w-6 items-center justify-center rounded-lg bg-amber-500/15 text-sm ring-1 ring-amber-500/30">
            🎯
          </span>
          <h2 className="text-sm font-bold tracking-wider text-primary">{uiText('auto.components.855')}</h2>
          <span className="rounded-md bg-amber-500/15 px-2 py-0.5 text-[11px] font-semibold text-amber-400 ring-1 ring-amber-500/30">
            {statusLabel}
          </span>
          {taskTime ? <span className="text-[11px] text-muted-text">{taskTime}</span> : null}
        </div>
        <p className="mt-2 text-xs leading-5 text-muted-text">{reasonText}</p>
        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-border/40 pt-3">
          <button
            type="button"
            onClick={() => navigate('/screening')}
            className="flex items-center gap-1.5 rounded-lg bg-primary/12 px-2.5 py-1.5 text-xs font-medium text-primary ring-1 ring-primary/30 transition-colors hover:bg-primary/20"
          >
            {uiText('auto.components.856')}
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
          {task?._id ? (
            <span className="font-mono text-[10px] text-muted-text/70">{uiText('auto.components.857')} {task._id.slice(0, 24)}</span>
          ) : null}
        </div>
      </div>
    );
  }

  const visibleStocks = expanded ? sortedFinalStocks : sortedFinalStocks.slice(0, 5);
  const trackedCount = finalStocks.filter((s) => trackedCodes.has(normalizeStockCode(s.code))).length;
  const untrackedCount = finalStocks.length - trackedCount;
  const weatherEmoji = getWeatherEmoji(task?.weather?.status);
  const weatherText =
    task?.weather?.description ||
    (task?.weather?.status ? WEATHER_LABEL[task.weather.status] : '');

  const handleTrackAll = async () => {
    const untracked = finalStocks.filter((s) => !trackedCodes.has(normalizeStockCode(s.code)));
    if (!untracked.length) {
      setActionMessage('精选池已全部在个股栏中');
      return;
    }
    try {
      setIsTrackingAll(true);
      await Promise.all(
        untracked.map(async (stock) => {
          await trackedPredictionsApi.addTrackedPrediction({
            code: stock.code,
            name: stock.name || stock.code,
            predictionPrice: stock.price || 0,
            predictionScore: stock.score || 0,
            shortTermPrediction: stock.short_term || '',
            midTermPrediction: stock.mid_term || '',
            reason: stock.reason || stock.advice || '',
            screeningTag: screeningDirectionLabel(task?.direction),
          });
        }),
      );
      await mutateTracked();
      setActionMessage(`已留存 ${untracked.length} 只标的到个股栏`);
    } catch (err) {
      console.error('Track screening stocks failed', err);
      setActionMessage('留存失败，请稍后重试');
    } finally {
      setIsTrackingAll(false);
    }
  };

  const handleBatchAnalyze = async () => {
    const targets = finalStocks.slice(0, 10).map((s) => s.code);
    try {
      setIsBatchAnalyzing(true);
      await analysisApi.analyzeAsync({
        stockCodes: targets,
        analysisPhase: 'auto',
        notify: true,
      });
      setActionMessage(`已提交 ${targets.length} 只标的深度分析，完成后可在个股栏 / 报告页查看`);
    } catch (err) {
      console.error('Batch analyze screening stocks failed', err);
      setActionMessage('深度分析提交失败，请稍后重试');
    } finally {
      setIsBatchAnalyzing(false);
    }
  };

  const priceRangeText =
    typeof task?.price_min === 'number' && typeof task?.price_max === 'number'
      ? `${task.price_min.toFixed(2)} - ${task.price_max.toFixed(2)} 元`
      : typeof task?.price_min === 'number'
        ? `≥ ${task.price_min.toFixed(2)} 元`
        : typeof task?.price_max === 'number'
          ? `≤ ${task.price_max.toFixed(2)} 元`
          : '';

  return (
    <div
      data-testid="latest-screening-panel"
      className="relative overflow-hidden rounded-2xl border border-primary/20 bg-gradient-to-br from-surface/80 via-elevated/90 to-surface/80 p-3.5 md:p-4 shadow-2xl shadow-primary/5 backdrop-blur-xl select-none"
    >
      <div className="pointer-events-none absolute -top-24 -right-24 h-64 w-64 rounded-full bg-primary/10 blur-[70px]" />
      <div className="pointer-events-none absolute -bottom-24 -left-24 h-56 w-56 rounded-full bg-sky-500/10 blur-[70px]" />

      {/* 头部 */}
      <div className="relative z-10 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span className="flex h-6 w-6 items-center justify-center rounded-lg bg-amber-500/15 text-sm ring-1 ring-amber-500/30">
            🎯
          </span>
          <h2 className="text-sm font-bold tracking-wider text-primary">{uiText('auto.components.855')}</h2>
          <span className="rounded-md bg-primary/15 px-2 py-0.5 text-xs font-bold text-primary ring-1 ring-primary/30">
            {finalStocks.length} {uiText('auto.components.292')}
          </span>
          {actionMessage ? (
            <span className="text-[11px] text-emerald-400">{actionMessage}</span>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-text">
          {engineSignalsByCode.size > 0 && (
            <button
              type="button"
              onClick={() => setSortByEngine((v) => !v)}
              aria-pressed={sortByEngine}
              title={sortByEngine ? uiText('auto.components.2516') : uiText('auto.components.2517')}
              className={`flex items-center gap-1 rounded-lg px-1.5 py-1 text-[10px] font-medium transition-all ${
                sortByEngine
                  ? 'bg-violet-500/15 text-violet-400 ring-1 ring-violet-500/25'
                  : 'bg-surface/50 text-muted-text hover:bg-surface hover:text-foreground ring-1 ring-border/40'
              }`}
            >
              <BarChart3 className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">{uiText('auto.components.858')}</span>
            </button>
          )}
          {onToggleVisibility ? (
            <button
              type="button"
              onClick={onToggleVisibility}
              aria-label={
                visibilityMode === 'auto'
                  ? uiText('auto.components.2518')
                  : visibilityMode === 'pinned-closed'
                    ? uiText('auto.components.2519')
                    : uiText('auto.components.2520')
              }
              className={`flex items-center gap-1 rounded-lg px-1.5 py-1 text-[10px] font-medium transition-all ${
                visibilityMode === 'auto'
                  ? 'bg-primary/10 text-primary hover:bg-primary/20'
                  : visibilityMode === 'pinned-open'
                    ? 'bg-emerald-500/10 text-emerald-400 hover:bg-emerald-500/20'
                    : 'bg-amber-500/10 text-amber-400 hover:bg-amber-500/20'
              }`}
            >
              {visibilityMode === 'auto' ? (
                <Sparkles className="h-3.5 w-3.5" />
              ) : visibilityMode === 'pinned-open' ? (
                <Pin className="h-3.5 w-3.5" />
              ) : (
                <PinOff className="h-3.5 w-3.5" />
              )}
              <span className="hidden sm:inline">
                {visibilityMode === 'auto'
                  ? uiText('auto.components.859')
                  : visibilityMode === 'pinned-open'
                    ? uiText('auto.components.860')
                    : uiText('auto.components.861')}
              </span>
            </button>
          ) : null}
          {task?.created_at ? (
            <span className="flex items-center gap-1">
              <Clock className="h-3 w-3" />
              {formatTaskTime(task.created_at)}
            </span>
          ) : null}
          {weatherEmoji ? (
            <span className="flex items-center gap-1 rounded-md bg-sky-500/10 px-1.5 py-0.5 ring-1 ring-sky-500/20">
              {weatherEmoji} {weatherText || uiText('auto.components.862')}
            </span>
          ) : null}
          {priceRangeText ? (
            <span className="rounded-md bg-surface/80 px-1.5 py-0.5 ring-1 ring-border/50">
              💰 {priceRangeText}
            </span>
          ) : null}
        </div>
      </div>

      {/* 股票列表 */}
      <div
        data-smart-scroll-region
        className={`relative z-10 mt-3 flex flex-col gap-1.5 ${expanded ? 'md:max-h-[45vh] md:overflow-y-auto pr-0.5' : ''}`}
      >
        {visibleStocks.map((stock, index) => {
          const isUp = (stock.change_pct ?? 0) >= 0;
          const tracked = trackedCodes.has(normalizeStockCode(stock.code));
          const engineSignal = engineSignalsByCode.get(stock.code);
          const engineScore = engineSignal?.available ? engineSignal.score : undefined;
          const engineClass = engineScore != null
            ? engineScore >= 62
              ? 'bg-danger/10 text-danger ring-danger/25'
              : engineScore <= 38
                ? 'bg-success/10 text-success ring-success/25'
                : 'bg-amber-500/10 text-amber-400 ring-amber-500/25'
            : '';
          return (
            <button
              key={stock.code}
              type="button"
              onClick={() => onSelectStock?.(stock.code)}
              className="group flex w-full items-center gap-2.5 rounded-xl border border-border/40 bg-black/15 px-2.5 py-2 text-left transition-colors hover:border-primary/40 hover:bg-primary/8"
              aria-label={`查看 ${stock.name || stock.code} ${stock.code} 详情`}
            >
              <span className="w-4 shrink-0 text-center font-mono text-xs text-muted-text">
                {index + 1}
              </span>
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="flex items-center gap-1.5 truncate text-sm font-semibold text-foreground">
                  {stock.name || stock.code}
                  <span className="font-mono text-[10px] font-normal text-muted-text">
                    {stock.code}
                  </span>
                  {screeningDirectionLabel(task?.direction) ? (
                    <span className="flex items-center gap-0.5 rounded bg-amber-500/10 px-1 py-0.5 text-[9px] font-semibold text-amber-400 ring-1 ring-amber-500/25">
                      <Sparkles className="h-2.5 w-2.5" />
                      {screeningDirectionLabel(task?.direction)}
                    </span>
                  ) : null}
                  {tracked ? (
                    <span className="flex items-center gap-0.5 rounded bg-emerald-500/10 px-1 py-0.5 text-[9px] text-emerald-400 ring-1 ring-emerald-500/20">
                      <Check className="h-2.5 w-2.5" /> {uiText('auto.components.863')}
                    </span>
                  ) : null}
                </span>
                <span className="truncate text-[11px] text-muted-text">
                  {stock.reason || stock.advice || uiText('auto.components.135')}
                </span>
              </span>
              <span className="shrink-0 text-right font-mono text-xs">
                <span className="block text-foreground">{formatPrice(stock.price)}</span>
                <span className={isUp ? 'text-danger' : 'text-success'}>
                  {isUp ? '+' : ''}
                  {stock.change_pct?.toFixed(2) ?? '0.00'}%
                </span>
              </span>
              <span className="flex shrink-0 items-center gap-0.5 rounded-md bg-amber-500/10 px-1.5 py-1 ring-1 ring-amber-500/20">
                <Star className="h-3 w-3 fill-amber-400 text-amber-400" />
                <span className="font-mono text-xs font-bold text-amber-400">
                  {stock.score?.toFixed?.(1) ?? stock.score ?? '--'}
                </span>
              </span>
              {engineScore != null ? (
                <Tooltip content={uiText('auto.components.864')}>
                  <span className={`flex shrink-0 items-center gap-0.5 rounded-md px-1.5 py-1 ring-1 ${engineClass}`}>
                    <span className="font-mono text-xs font-bold">{engineScore.toFixed(0)}</span>
                    <span className="text-[9px] font-medium leading-none">⚙</span>
                  </span>
                </Tooltip>
              ) : null}
              <ArrowRight className="h-3.5 w-3.5 shrink-0 text-muted-text transition-transform group-hover:translate-x-0.5 group-hover:text-primary" />
            </button>
          );
        })}
        {finalStocks.length > 5 ? (
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="mx-auto flex items-center gap-1 px-2 py-1 text-[11px] text-muted-text transition-colors hover:text-primary"
          >
            {expanded ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
            {expanded ? uiText('auto.components.102') : `展开其余 ${finalStocks.length - 5} 只`}
          </button>
        ) : null}
      </div>

      {/* 操作区 */}
      <div className="relative z-10 mt-3 flex flex-wrap items-center gap-2 border-t border-border/40 pt-3">
        <button
          type="button"
          onClick={() => void handleTrackAll()}
          disabled={isTrackingAll || untrackedCount === 0}
          className="flex items-center gap-1.5 rounded-lg bg-primary/12 px-2.5 py-1.5 text-xs font-medium text-primary ring-1 ring-primary/30 transition-colors hover:bg-primary/20 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <BookmarkPlus className="h-3.5 w-3.5" />
          {isTrackingAll
            ? uiText('auto.components.209')
            : untrackedCount > 0
              ? `一键留存 ${untrackedCount} 只`
              : uiText('auto.components.865')}
        </button>
        <button
          type="button"
          onClick={() => void handleBatchAnalyze()}
          disabled={isBatchAnalyzing}
          className="flex items-center gap-1.5 rounded-lg bg-sky-500/10 px-2.5 py-1.5 text-xs font-medium text-sky-400 ring-1 ring-sky-500/25 transition-colors hover:bg-sky-500/20 disabled:cursor-not-allowed disabled:opacity-40"
        >
          <BarChart3 className="h-3.5 w-3.5" />
          {isBatchAnalyzing ? uiText('auto.components.758') : uiText('auto.components.866')}
        </button>
        <button
          type="button"
          onClick={() => navigate('/screening')}
          className="ml-auto flex items-center gap-1 rounded-lg bg-surface/80 px-2.5 py-1.5 text-xs font-medium text-muted-text ring-1 ring-border/50 transition-colors hover:border-primary/40 hover:text-primary"
        >
          {uiText('auto.components.856')}
          <ArrowRight className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
};
