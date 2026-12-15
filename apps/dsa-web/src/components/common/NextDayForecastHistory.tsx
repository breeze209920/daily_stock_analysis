import React from 'react';
import { Activity, AlertTriangle, ChevronDown, ChevronUp, Download, History } from 'lucide-react';

import { Tooltip } from './Tooltip';
import { ForecastAccuracySummary } from './predict/ForecastAccuracySummary';
import {
  analysisApi,
  type NextDayHistoryItem,
  type NextDayHistoryPayload,
  type NextDayLiveItem,
  type NextDayLivePayload,
} from '../../api/analysis';
import { uiText } from '../../i18n/translate';

/**
 * 「下一交易日预测」历史留存台账：近一月「预测 vs 实际」偏离对照。
 *
 * 数据来自 `/api/v1/kronos/next-day-history`；台账**不可修改**、滚动保留一月，
 * 目标交易日收盘后由后台自动回填真实 OHLC 与逐字段偏离，并给出定级：
 * 精准（|偏离|≤1%）/ 标准（≤2.5%）/ 偏离（≤5%）/ 错误（>5% 或方向反转）。
 */
const GRADE_ORDER = ['精准', '标准', '偏离', '错误'] as const;
/** 定级徽标的 emoji 前缀：与色块一起用，扫一眼就能分「准 / 偏 / 错」。 */
const GRADE_EMOJI: Record<string, string> = { 精准: '🎯', 标准: '👍', 偏离: '⚠️', 错误: '❌' };

const GRADE_CHIP: Record<string, string> = {
  精准: 'border-sky-500/30 bg-sky-500/10 text-sky-500',
  标准: 'border-cyan-500/30 bg-cyan-500/10 text-cyan-500',
  偏离: 'border-amber-500/30 bg-amber-500/10 text-amber-500',
  错误: 'border-danger/30 bg-danger/10 text-danger',
};

/** 两组四价的色块：预测 = 主色淡染，实际 = 中性前景淡染，一眼分得开又都压得住。 */

/**
 * 基准口径徽标：这一行的「预测 OHLC / 偏离 / 定级 / 统计」按哪套四价算。
 *
 * 后端 `base_source`：有评分快照的 Kronos 面板档就优先用面板四价（panel）；没有面板档
 * 的标的退回本行留存口径——kronos（主链路实时推理）/ engine（本地确定性引擎，每夜
 * 全盘留存）/ fallback（Tier3 兜底）；snapshot 是未标注来源的旧融合档。
 */
const BASE_SOURCE_META: Record<string, { label: string; chip: string; tip: string }> = {
  panel: {
    label: '面板',
    chip: 'border-violet-500/30 bg-violet-500/10 text-violet-500',
    tip: '基准口径：Kronos 面板（评分快照批量生成的四价）。本行的偏离 / 定级 / 统计都按这套值算。',
  },
  snapshot: {
    label: '面板',
    chip: 'border-violet-500/30 bg-violet-500/10 text-violet-500',
    tip: '基准口径：评分快照四价（该条融合记录未标注模型来源）。',
  },
  kronos: {
    label: 'Kronos',
    chip: 'border-sky-500/30 bg-sky-500/10 text-sky-500',
    tip: '基准口径：Kronos 主链路实时推理（该标的没有评分快照面板档）。',
  },
  engine: {
    label: '引擎',
    chip: 'border-border/50 bg-background/60 text-muted-text',
    tip: '基准口径：本地确定性引擎（Tier2，每夜全盘留存口径）。',
  },
  fallback: {
    label: '兜底',
    chip: 'border-border/50 bg-background/60 text-muted-text',
    tip: '基准口径：最简兜底模型（Tier3）。',
  },
};

/** 表头「口径」列的说明：基准优先面板，没有面板档才退回本行留存口径。 */
const BASE_SOURCE_HEADER_TIP = [
  '本行「预测 OHLC / 偏离 / 定级 / 统计」所用的基准口径。',
  '同一 (标的, 目标日) 上有 Kronos 面板档（评分快照）时优先用面板四价；',
  '没有面板档的标的退回本行留存口径：Kronos 实时推理 / 本地引擎 / 兜底。',
].join('');

/** 四价分字段顺序；keys 与后端 fields 的 camelCase 键一致。 */
const FIELD_ORDER = [
  { key: 'open', label: '开盘' },
  { key: 'high', label: '最高' },
  { key: 'low', label: '最低' },
  { key: 'close', label: '收盘' },
] as const;

/** 实时风控轮询节奏：盘中 8s（后端行情缓存 10s，再快只是空转）；盘前/非交易 60s。 */
const LIVE_TRADING_REFRESH_MS = 8000;
const LIVE_IDLE_REFRESH_MS = 60000;

/**
 * 实时风险级别 → 徽标文案与配色（与后端 `risk_level` 一一对应）。
 *
 * danger = 实际最低跌破预测最低（区间下限失效，下行风险）；
 * warn = 实际最高突破预测最高（上限失效，勿按原区间追高）；
 * normal = 仍在预测区间内；pending = 盘前/行情缺失；closed = 已收盘终值。
 */
const RISK_META: Record<string, { label: string; chip: string }> = {
  danger: { label: '跌破下沿', chip: 'border-danger/45 bg-danger/15 text-danger' },
  warn: { label: '突破上沿', chip: 'border-amber-500/45 bg-amber-500/15 text-amber-500' },
  normal: { label: '区间内', chip: 'border-sky-500/30 bg-sky-500/10 text-sky-500' },
  pending: { label: '待行情', chip: 'border-border/50 bg-background/60 text-muted-text' },
  closed: { label: '已收盘', chip: 'border-border/50 bg-background/60 text-muted-text' },
};

/** 行情时间只取时分秒（后端给的是 `2026-10-29 15:00:02` 形式）。 */
const fmtClock = (v?: string | null): string => {
  if (!v) return '--';
  const matched = String(v).match(/(\d{2}:\d{2}:\d{2})/);
  return matched ? matched[1] : String(v).slice(0, 19);
};

const fmt = (v?: number | null, digits = 2): string =>
  typeof v === 'number' && Number.isFinite(v) ? v.toFixed(digits) : '--';

const fmtPct = (v?: number | null): string => {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '--';
  return `${v > 0 ? '+' : ''}${v.toFixed(2)}%`;
};

const toneOf = (v?: number | null): string => {
  if (typeof v !== 'number' || !Number.isFinite(v)) return 'text-muted-text';
  if (v > 0) return 'text-danger';
  if (v < 0) return 'text-success';
  return 'text-muted-text';
};

interface Props {
  className?: string;
  /** 回看天数，默认 30（台账最多保留一月）。 */
  days?: number;
  /**
   * 只展示该标的的台账（留空 = 全市场）。
   *
   * 浏览个股时传入当前代码：台账仍然全市场留存（不可修改、保留一月），
   * 只是「看谁的数据」跟着当前个股走，避免个股越看越多、面板被全市场记录越撑越高。
   */
  code?: string;
  /**
   * K 线图插槽：放在标题行之后、定级徽标之前。
   *
   * 为什么合进来：中控台原先「台账卡片 + 独立 K 线卡片」两块并排，K 线在下方、
   * 定级在上方，看图与看准确率要来回滚。合并成一张卡后，先看走势、再对账，
   * 整卡共用同一个滚动容器（外层页面不再被撑长）。
   */
  chartSlot?: React.ReactNode;
}

export const NextDayForecastHistory: React.FC<Props> = ({ className = '', days = 30, code = '', chartSlot }) => {
  const [payload, setPayload] = React.useState<NextDayHistoryPayload | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [error, setError] = React.useState<string | null>(null);
  // 默认展开「明细」：这张卡的价值就在逐条对照，默认收起会让用户以为没有数据。
  const [open, setOpen] = React.useState(true);
  /** 入库后实时风控：固定预测 × 当前交易日运行高/低/最新（独立于台账，按目标日聚合）。 */
  const [live, setLive] = React.useState<NextDayLivePayload | null>(null);
  const [liveError, setLiveError] = React.useState<string | null>(null);

  // 台账按 6 位代码存储（如 000002）；调用方可能带交易所后缀（000002.SZ），这里统一归一。
  const stockCode = code.trim().toUpperCase().split('.')[0];

  React.useEffect(() => {
    let alive = true;
    setLoading(true);
    analysisApi
      .nextDayHistory(days, stockCode)
      .then((data) => {
        if (!alive) return;
        setPayload(data);
        setError(null);
      })
      .catch((err: unknown) => {
        if (!alive) return;
        setError(err instanceof Error ? err.message : '台账加载失败');
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [days, stockCode]);

  /**
   * 实时风控轮询：盘中有行情就 8s 刷一次，盘前/非交易 60s；**全部已收盘即停止**
   * （当日最终值不再刷新），历史偏差仍留在下方台账里。页面不可见时降频，避免后台空转。
   */
  React.useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const stop = () => {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
    };

    function schedule(delay: number) {
      stop();
      if (alive) timer = setTimeout(run, delay);
    }

    function run() {
      if (!alive) return;
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
        schedule(LIVE_IDLE_REFRESH_MS);
        return;
      }
      analysisApi
        .nextDayLive(stockCode)
        .then((data) => {
          if (!alive) return;
          setLive(data);
          setLiveError(null);
          const items = data.items ?? [];
          // 无留存（今天还没有预测入库）或全部已收盘 → 没有可刷新项，停止轮询
          if (items.length === 0 || items.every((it) => it.final)) return;
          schedule(data.isTrading ? LIVE_TRADING_REFRESH_MS : LIVE_IDLE_REFRESH_MS);
        })
        .catch((err: unknown) => {
          if (!alive) return;
          setLiveError(err instanceof Error ? err.message : '实时风控加载失败');
          schedule(LIVE_IDLE_REFRESH_MS);
        });
    }

    run();
    return () => {
      alive = false;
      stop();
    };
  }, [stockCode]);

  const items: NextDayHistoryItem[] = payload?.items ?? [];
  const stats = payload?.stats;
  const grades = stats?.grades ?? {};
  const pending = items.filter((it) => it.actualClose == null && !it.unavailableReason).length;
  // 停牌/退市标的：当日根本没有行情，永远不会有实际四价，单独计数（不计入待核对）
  const unavailable = items.filter((it) => it.unavailableReason).length;
  const stockName = items[0]?.stockName || '';

  const liveItems = live?.items ?? [];
  const liveSummary = live?.summary;
  // 有风险的行排在最前：跌破下沿（danger）> 突破上沿（warn）> 其余，避免被无关行淹没
  const liveOrder = (it: NextDayLiveItem): number => {
    if (it.riskLevel === 'danger') return 0;
    if (it.riskLevel === 'warn') return 1;
    if (it.riskLevel === 'pending') return 3;
    return 2;
  };
  const liveRows = [...liveItems].sort((a, b) => liveOrder(a) - liveOrder(b));

  const renderLiveItem = (it: NextDayLiveItem) => {
    const risk = RISK_META[it.riskLevel] ?? RISK_META.pending;
    const danger = it.riskLevel === 'danger';
    const warn = it.riskLevel === 'warn';
    const track = it.track ?? {};
    const breach = it.breach ?? {};
    const pred = it.prediction ?? {};
    const hotAlerts = (it.alerts ?? []).filter((a) => a.level === 'danger' || a.level === 'warn');
    const infoAlerts = (it.alerts ?? []).filter((a) => a.level === 'info');
    const dev = it.finalDeviation;
    return (
      <div
        key={`${it.stockCode}-${it.targetDate ?? ''}`}
        data-testid="next-day-live-row"
        className={`rounded-md border px-2 py-1 ${
          danger
            ? 'border-danger/50 bg-danger/10'
            : warn
              ? 'border-amber-500/45 bg-amber-500/10'
              : 'border-border/40 bg-background/40'
        }`}
      >
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="font-mono text-labelToken font-bold text-foreground/90">{it.stockCode}</span>
          {it.stockName ? <span className="text-caption text-muted-text">{it.stockName}</span> : null}
          <span className={`inline-flex whitespace-nowrap rounded border px-1 py-0.5 text-microToken font-bold ${risk.chip}`}>
            {risk.label}
          </span>
          {it.final ? (
            <span
              data-testid="next-day-live-closed"
              className="rounded border border-border/50 bg-background/70 px-1 py-0.5 text-microToken font-semibold text-muted-text"
            >
               {uiText('auto.components.298')}</span>
          ) : null}
          <span data-testid="next-day-live-track" className="ml-auto font-mono text-caption text-foreground/85">
            {uiText('auto.components.268')} <span className="font-semibold">{fmt(track.high)}</span>
            {' · '}{uiText('auto.components.269')} <span className="font-semibold">{fmt(track.low)}</span>
            {' · '}{uiText('auto.components.299')} <span className="font-semibold">{fmt(track.last)}</span>
            {typeof track.changePct === 'number' ? (
              <span className={`ml-0.5 font-semibold ${toneOf(track.changePct)}`}>{fmtPct(track.changePct)}</span>
            ) : null}
          </span>
        </div>

        <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-caption text-muted-text">
          <span>
            {uiText('auto.components.300')}{' '}
            <span className="font-mono text-foreground/90">{fmt(pred.low)}</span> ~{' '}
            <span className="font-mono text-foreground/90">{fmt(pred.high)}</span>
          </span>
          <span>
            {uiText('auto.components.301')} <span className="font-mono text-foreground/90">{fmt(pred.close)}</span>
          </span>
          {typeof breach.rangePositionPct === 'number' ? (
            <span>
               {uiText('auto.components.302')} <span className="font-mono text-foreground/90">{breach.rangePositionPct.toFixed(0)}%</span>
            </span>
          ) : null}
          {track.tradeDate ? <span>{uiText('auto.components.303')} {track.tradeDate}</span> : null}
          {it.phase !== 'closed' && track.updatedAt ? <span>{uiText('auto.components.304')} {fmtClock(track.updatedAt)}</span> : null}
          {typeof track.staleSeconds === 'number' && track.staleSeconds > 0 ? (
            <span>{uiText('auto.components.305')} {Math.round(track.staleSeconds)}s</span>
          ) : null}
        </div>

        {hotAlerts.length > 0 && (
          <div
            data-testid="next-day-live-alert"
            className={`mt-1 flex items-start gap-1 rounded border px-1.5 py-1 text-caption font-semibold ${
              danger
                ? 'animate-pulse border-danger/50 bg-danger/15 text-danger'
                : 'border-amber-500/50 bg-amber-500/15 text-amber-500'
            }`}
          >
            <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
            <span>{hotAlerts.map((a) => a.text).join('；')}</span>
          </div>
        )}
        {infoAlerts.length > 0 && it.phase !== 'closed' && (
          <div className="mt-1 text-microToken leading-snug text-muted-text">
            {infoAlerts.map((a) => a.text).join('；')}
          </div>
        )}

        {it.final && dev ? (
          <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-caption text-muted-text">
            <span>
               {uiText('auto.components.306')}{' '}
              <span className={`font-mono font-semibold ${toneOf(dev.openPct)}`}>{fmtPct(dev.openPct)}</span>
              {' · '}{uiText('auto.components.268')}{' '}
              <span className={`font-mono font-semibold ${toneOf(dev.highPct)}`}>{fmtPct(dev.highPct)}</span>
              {' · '}{uiText('auto.components.269')}{' '}
              <span className={`font-mono font-semibold ${toneOf(dev.lowPct)}`}>{fmtPct(dev.lowPct)}</span>
              {' · '}{uiText('auto.components.284')}{' '}
              <span className={`font-mono font-semibold ${toneOf(dev.closePct)}`}>{fmtPct(dev.closePct)}</span>
            </span>
            <span>{uiText('auto.components.307')}{dev.source === 'actual' ? uiText('auto.components.308') : uiText('auto.components.309')}</span>
          </div>
        ) : null}
      </div>
    );
  };

  return (
    <div
      data-testid="next-day-history"
      className={`overflow-hidden rounded-xl border border-border/45 bg-background/35 shadow-sm ${className}`}
    >
      {/* 整卡不再设高度上限：卡片随内容自然增高，交给页面滚动； */}
      {/* 只有下方「明细」表格自带滚动框，长台账不会再把整卡撑成滚动容器。 */}
      <div className="overscroll-contain">
      <div className="flex flex-wrap items-center justify-between gap-1.5 border-b border-border/40 bg-background/95 px-3 py-2.5">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <History className="h-4 w-4 shrink-0 text-primary" />
          <span className="text-sm font-extrabold tracking-wide text-foreground">{uiText('auto.components.310')}</span>
          {stockCode ? (
            <Tooltip content={stockName ? `${stockCode} ${stockName}` : stockCode}>
              <span
                data-testid="next-day-history-scope"
                className="max-w-[12rem] truncate rounded-md border border-primary/30 bg-primary/10 px-1.5 py-0.5 text-caption font-semibold text-primary"
              >
                 {uiText('auto.components.311')} {stockCode}{stockName ? ` ${stockName}` : ''}
              </span>
            </Tooltip>
          ) : null}
          <Tooltip content={uiText('auto.components.2486')}>
            <span className="rounded-md border border-border/50 bg-background/60 px-1.5 py-0.5 text-caption font-semibold text-muted-text">
              {uiText('auto.components.312')}{days} {uiText('auto.components.313')}</span>
          </Tooltip>
        </div>
        <div className="flex items-center gap-1.5">
          <a
            href={analysisApi.nextDayHistoryCsvUrl(days, stockCode)}
            download
            data-testid="next-day-history-csv"
            className="inline-flex items-center gap-1 rounded-md border border-border/50 bg-background/60 px-2 py-0.5 text-caption font-bold text-muted-text transition-colors hover:border-border hover:text-foreground"
          >
            <Download className="h-3 w-3" />
            {uiText('auto.components.314')}</a>
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            disabled={items.length === 0}
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-caption font-bold transition-colors disabled:opacity-40 ${
              open
                ? 'border-primary/30 bg-primary/15 text-primary'
                : 'border-border/50 bg-background/60 text-muted-text hover:border-border hover:text-foreground'
            }`}
          >
            {open ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
            {uiText('auto.components.315')}</button>
        </div>
      </div>

      {/* K 线图插槽：先看走势，再看下方定级与逐条对账 */}
      {chartSlot ? (
        <div className="border-b border-border/40 bg-background/20 px-2 py-2">{chartSlot}</div>
      ) : null}

      <div className="px-3 py-3">
      {/* 入库后实时风控：固定预测区间 × 当前交易日运行高/低/最新。
          盘中随行情刷新，跌破下沿红色脉冲提醒；收盘后自动转为「当日最终值（不再刷新）」，
          历史偏差仍保留在下方台账表里。 */}
      <div
        data-testid="next-day-live-risk"
        className="mb-2 rounded-lg border border-border/45 bg-background/40"
      >
        <div className="flex flex-wrap items-center justify-between gap-1.5 border-b border-border/40 px-2 py-1.5">
          <div className="flex min-w-0 flex-wrap items-center gap-1.5">
            <Activity className={`h-3.5 w-3.5 ${live?.isTrading ? 'text-danger' : 'text-muted-text'}`} />
            <span className="text-labelToken font-extrabold tracking-wide text-foreground">{uiText('auto.components.316')}</span>
            <span className="text-microToken text-muted-text">{uiText('auto.components.317')}</span>
            {live ? (
              <span
                className={`rounded border px-1 py-0.5 text-microToken font-bold ${
                  live.isTrading
                    ? 'border-danger/40 bg-danger/10 text-danger'
                    : 'border-border/50 bg-background/60 text-muted-text'
                }`}
              >
                {live.isTrading ? uiText('auto.components.318') : uiText('auto.components.319')}
              </span>
            ) : null}
            {live?.targetDate ? (
              <span className="text-microToken text-muted-text">{uiText('auto.components.289')} {live.targetDate}</span>
            ) : null}
          </div>
          <div className="flex items-center gap-2 text-microToken text-muted-text">
            {live?.updatedAt ? <span>{uiText('auto.components.304')} {fmtClock(live.updatedAt)}</span> : null}
            {typeof live?.latencyMs === 'number' ? (
              <Tooltip content={uiText('auto.components.2487')}>
                <span data-testid="next-day-live-latency">{uiText('auto.components.305')} {Math.round(live.latencyMs)}ms</span>
              </Tooltip>
            ) : null}
          </div>
        </div>

        {liveSummary ? (
          <div className="flex flex-wrap items-center gap-1.5 px-2 py-1 text-microToken text-muted-text">
            <span>{uiText('auto.components.320')} <span className="font-mono font-semibold text-foreground/90">{liveSummary.monitored}</span></span>
            <span>{uiText('auto.components.318')} <span className="font-mono font-semibold text-foreground/90">{liveSummary.trading}</span></span>
            <span>{uiText('auto.components.319')} <span className="font-mono font-semibold text-foreground/90">{liveSummary.closed}</span></span>
            {liveSummary.breachedLow > 0 ? (
              <span className="rounded border border-danger/40 bg-danger/10 px-1 font-semibold text-danger">
                 {uiText('auto.components.321')} {liveSummary.breachedLow}
              </span>
            ) : null}
            {liveSummary.breachedHigh > 0 ? (
              <span className="rounded border border-amber-500/40 bg-amber-500/10 px-1 font-semibold text-amber-500">
                 {uiText('auto.components.322')} {liveSummary.breachedHigh}
              </span>
            ) : null}
            {liveSummary.pending > 0 ? <span>{uiText('auto.components.323')} {liveSummary.pending}</span> : null}
          </div>
        ) : null}

        {liveError ? <div className="px-2 pb-1.5 text-microToken text-danger">{uiText('auto.components.324')}{liveError}</div> : null}

        {live && liveRows.length > 0 ? (
          <div className="max-h-[18rem] space-y-1 overflow-auto overscroll-contain px-2 pb-2">
            {liveRows.map(renderLiveItem)}
          </div>
        ) : live && !liveError ? (
          <div className="px-2 pb-1.5 text-microToken text-muted-text">
             {uiText('auto.components.289')} {live.targetDate}  {uiText('auto.components.325')}</div>
        ) : null}
      </div>

      {/* 定级分布 */}
      <div className="flex flex-wrap items-center gap-1.5">
        {GRADE_ORDER.map((g) => (
          <span
            key={g}
            className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-caption font-bold ${GRADE_CHIP[g]}`}
          >
            {g}
            <span className="tabular-nums">{grades[g] ?? 0}</span>
          </span>
        ))}
        {pending > 0 && (
          <span className="inline-flex items-center rounded-md border border-border/50 bg-background/60 px-1.5 py-0.5 text-caption font-semibold text-muted-text">
             {uiText('auto.components.326')} {pending}
          </span>
        )}
        {unavailable > 0 && (
          <Tooltip content={uiText('auto.components.2488')}>
            <span
              data-testid="unavailable-chip"
              className="inline-flex items-center rounded-md border border-border/50 bg-background/60 px-1.5 py-0.5 text-caption font-semibold text-muted-text"
            >
               {uiText('auto.components.327')} {unavailable}
            </span>
          </Tooltip>
        )}
        {stats?.mapeMeanPct != null && (
          <ForecastAccuracySummary
            testId="next-day-history-accuracy"
            layout="inline"
            className="ml-1"
            items={[
              { key: 'mape', label: uiText('auto.components.328'), value: `${fmt(stats.mapeMeanPct)}%` },
              { key: 'hit', label: '≤1%', value: `${fmt(stats.hitRatePct, 1)}%` },
              ...(stats.rangeCoveragePct != null
                ? [{ key: 'range', label: uiText('auto.components.329'), value: `${fmt(stats.rangeCoveragePct, 1)}%` }]
                : []),
            ]}
          />
        )}
      </div>

      {/* 四价精准率：开/高/低/收分字段；高/低另给「包住率」，并汇总预测带宽/实际带宽。 */}
      {stats?.fields && Object.keys(stats.fields).length > 0 && (
        <div className="mt-2 grid grid-cols-2 gap-1.5 sm:grid-cols-4" data-testid="next-day-history-fields">
          {FIELD_ORDER.map(({ key, label }) => {
            const f = stats.fields?.[key];
            if (!f || !f.n) {
              return (
                <div key={key} className="rounded-md border border-border/40 bg-background/40 px-2 py-1">
                  <div className="flex items-center justify-between text-caption">
                    <span className="font-bold text-foreground/90">{label}</span>
                    <span className="text-muted-text">n=0</span>
                  </div>
                  <div className="mt-0.5 text-caption text-muted-text">{uiText('auto.components.326')}</div>
                </div>
              );
            }
            const hit1Tone = f.hit1Pct == null
              ? 'text-muted-text'
              : f.hit1Pct >= 60
                ? 'text-sky-500'
                : f.hit1Pct >= 40
                  ? 'text-amber-500'
                  : 'text-danger';
            return (
              <div key={key} className="rounded-md border border-border/40 bg-background/40 px-2 py-1">
                <div className="flex items-center justify-between text-caption">
                  <span className="font-bold text-foreground/90">{label}</span>
                  <span className="text-muted-text">n={f.n}</span>
                </div>
                <div className="mt-0.5 flex items-center justify-between text-caption">
                  <span className="text-muted-text">MAPE</span>
                  <span className="font-mono font-semibold text-foreground/90">{fmt(f.mapeMeanPct)}%</span>
                </div>
                <div className="flex items-center justify-between text-caption">
                  <span className="text-muted-text">≤1%</span>
                  <span className={`font-mono font-semibold ${hit1Tone}`}>{fmt(f.hit1Pct, 1)}%</span>
                </div>
                {f.containmentPct != null ? (
                  <div className="flex items-center justify-between text-caption">
                    <span className="text-muted-text">{uiText('auto.components.330')}</span>
                    <span className="font-mono font-semibold text-foreground/90">{fmt(f.containmentPct, 1)}%</span>
                  </div>
                ) : (
                  <div className="flex items-center justify-between text-caption">
                    <span className="text-muted-text">≤2.5%</span>
                    <span className="font-mono font-semibold text-foreground/90">{fmt(f.hit25Pct, 1)}%</span>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
      {stats?.fields?.band?.n ? (
        <div className="mt-1 text-caption text-muted-text">
           {uiText('auto.components.331')}{' '}
          <span className="font-mono font-semibold text-foreground/90">{fmt(stats.fields.band.widthRatio, 2)}x</span>
          {' · '}{uiText('auto.components.332')}{' '}
          <span className="font-mono font-semibold text-foreground/90">{fmt(stats.fields.band.bothContainedPct, 1)}%</span>
        </div>
      ) : null}

      {loading && <div className="mt-2 text-caption text-muted-text">{uiText('auto.components.333')}</div>}
      {!loading && error && <div className="mt-2 text-caption text-danger">{uiText('auto.components.334')}{error}</div>}
      {!loading && !error && items.length === 0 && (
        <div className="mt-2 text-caption text-muted-text">
          {stockCode
            ? `近 ${days} 天暂无 ${stockCode}${stockName ? ` ${stockName}` : ''} 的预测留存记录；生成一次预测后开始记录。`
            : uiText('auto.components.335')}
        </div>
      )}

      {open && items.length > 0 && (
        // 明细表是整卡唯一的滚动框：台账再多也只在这里滚，卡片本身随页面增高。
        <div className="mt-2 max-h-[20rem] overflow-auto overscroll-contain rounded-md border border-border/30">
          <table className="w-full min-w-[600px] border-collapse text-caption">
            <thead>
              {/* 与上方「下一交易日 预测 OHLC」卡对齐：预测与实际都完整给到 开/高/低/收 */}
              <tr className="text-muted-text">
                <th className="px-1 py-0.5 text-left align-bottom font-semibold">{uiText('auto.components.336')}</th>
                <th className="px-1 py-0.5 text-left align-bottom font-semibold">
                  <Tooltip content={BASE_SOURCE_HEADER_TIP}>
                    <span>{uiText('auto.components.220')}</span>
                  </Tooltip>
                </th>
                <th className="px-1 py-0.5 text-left align-bottom font-semibold">{uiText('auto.components.289')}</th>
                <th
                  colSpan={8}
                  className="px-1 py-0.5 text-center font-semibold"
                  data-tooltip={uiText('auto.components.2489')}
                >
                  <div className="grid grid-cols-4 gap-0 text-center">
                    <span>{uiText('auto.components.111')}</span><span>{uiText('auto.components.112')}</span><span>{uiText('auto.components.269')}</span><span>{uiText('auto.components.114')}</span>
                  </div>
                  <div className="mt-0.5 flex flex-wrap items-center justify-center gap-x-1.5 text-caption font-normal text-muted-text">
                    {stockCode ? (
                      <span data-testid="ohlc-header-stock" className="font-semibold text-foreground/90">
                        <span className="font-mono">{stockCode}</span>
                        {stockName ? <span className="ml-1">{stockName}</span> : null}
                      </span>
                    ) : null}
                    <span>{uiText('auto.components.337')}</span>
                  </div>
                </th>
                {/* 右侧三列由数据行渲染（收盘偏离 / 偏离最大字段 / 定级），原表头缺失这三格导致
                    表头与数据行列数错位；补上后与工具提示「右侧偏离/偏离最大/定级为后台口径」一致。 */}
                <th className="px-1 py-0.5 text-right align-bottom font-semibold">收盘偏离</th>
                <th className="px-1 py-0.5 text-left align-bottom font-semibold">偏离最大</th>
                <th className="px-1 py-0.5 text-left align-bottom font-semibold">定级</th>
              </tr>
            </thead>
            <tbody>
              {items.map((it) => {
                const baseMeta = it.baseSource ? BASE_SOURCE_META[it.baseSource] : undefined;
                return (
                <tr key={`${it.stockCode}-${it.targetDate}`} className="border-t border-border/30">
                  <td className="px-1 py-0.5 text-left">
                    <span className="font-mono font-semibold text-foreground/90">{it.stockCode}</span>
                    {it.stockName ? <span className="ml-1 text-muted-text">{it.stockName}</span> : null}
                  </td>
                  <td className="px-1 py-0.5 text-left">
                    {baseMeta ? (
                      <Tooltip content={baseMeta.tip}>
                        <span
                          data-testid="base-source-chip"
                          className={`inline-flex whitespace-nowrap rounded border px-1 py-0.5 text-microToken font-bold ${baseMeta.chip}`}
                        >
                          {baseMeta.label}
                        </span>
                      </Tooltip>
                    ) : (
                      <span className="text-muted-text">--</span>
                    )}
                  </td>
                  <td className="px-1 py-0.5 text-left font-mono text-muted-text">{it.targetDate}</td>
                  <td colSpan={8} className="px-1 py-0.5">
                    <div className="grid grid-cols-4 gap-0">
                      {[
                        { label: "开", p: it.displayOpen ?? it.predOpen, a: it.actualOpen },
                        { label: "高", p: it.displayHigh ?? it.predHigh, a: it.actualHigh },
                        { label: "低", p: it.displayLow ?? it.predLow, a: it.actualLow },
                        { label: "收", p: it.displayClose ?? it.predClose, a: it.actualClose },
                      ].map((cell) => {
                        const dev = typeof cell.p === "number" && typeof cell.a === "number" && cell.p ? ((cell.a - cell.p) / cell.p) * 100 : null;
                        const ad = dev === null ? 999 : Math.abs(dev);
                        const tone = ad <= 1 ? "border-sky-500/30 bg-sky-500/10" : ad <= 2.5 ? "border-amber-500/25 bg-amber-500/10" : ad <= 5 ? "border-amber-500/35 bg-amber-500/15" : "border-danger/30 bg-danger/10";
                        return (
                          <div key={cell.label} data-testid="ohlc-cell" className={`rounded-md border px-0.5 py-0.5 text-center font-mono ${tone}`}>
                            <div className="text-foreground">{fmt(cell.p)}</div>
                            <div className="text-foreground/70">{fmt(cell.a)}</div>
                          </div>
                        );
                      })}
                    </div>
                  </td>
                  <td className={`px-1 py-0.5 text-right font-mono font-semibold ${toneOf(it.devClosePct)} ${Math.abs(it.devClosePct ?? 0) <= 1 ? 'bg-sky-500/10' : Math.abs(it.devClosePct ?? 0) <= 2.5 ? 'bg-amber-500/10' : Math.abs(it.devClosePct ?? 0) <= 5 ? 'bg-amber-500/15' : 'bg-danger/10'}`}>
                    {it.grade ? <span aria-hidden="true">{GRADE_EMOJI[it.grade]} </span> : null}
                    {fmtPct(it.devClosePct)}
                  </td>
                  <td className="px-1 py-0.5 text-left text-muted-text">
                    {it.grade ? <span aria-hidden="true">{GRADE_EMOJI[it.grade]} </span> : null}
                    {it.maxDevField || '--'}
                  </td>
                  <td className="px-1 py-0.5 text-left">
                    {it.grade ? (
                      <span className={`inline-flex rounded border px-1 py-0.5 font-bold ${GRADE_CHIP[it.grade] ?? ''}`}>
                        <span aria-hidden="true">{GRADE_EMOJI[it.grade] ?? ''} </span>
                        {it.grade}
                      </span>
                    ) : it.unavailableReason ? (
                      // 停牌/无数据：不是「还没核对」，而是这条永远核不了，别混在待核对里
                      <Tooltip content={uiText('auto.components.2490')}>
                        <span className="text-muted-text">
                          {it.unavailableReason}
                        </span>
                      </Tooltip>
                    ) : (
                      <span className="text-muted-text">{uiText('auto.components.326')}</span>
                    )}
                  </td>
                </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      </div>
      </div>
    </div>
  );
};

export default NextDayForecastHistory;
