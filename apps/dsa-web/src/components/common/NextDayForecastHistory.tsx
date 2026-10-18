import React from 'react';
import { ChevronDown, ChevronUp, Download, History } from 'lucide-react';

import { Tooltip } from './Tooltip';
import {
  analysisApi,
  type NextDayHistoryItem,
  type NextDayHistoryPayload,
} from '../../api/analysis';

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

  const items: NextDayHistoryItem[] = payload?.items ?? [];
  const stats = payload?.stats;
  const grades = stats?.grades ?? {};
  const pending = items.filter((it) => it.actualClose == null && !it.unavailableReason).length;
  // 停牌/退市标的：当日根本没有行情，永远不会有实际四价，单独计数（不计入待核对）
  const unavailable = items.filter((it) => it.unavailableReason).length;
  const stockName = items[0]?.stockName || '';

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
          <span className="text-sm font-extrabold tracking-wide text-foreground">近一月预测 vs 实际</span>
          {stockCode ? (
            <Tooltip content={stockName ? `${stockCode} ${stockName}` : stockCode}>
              <span
                data-testid="next-day-history-scope"
                className="max-w-[12rem] truncate rounded-md border border-primary/30 bg-primary/10 px-1.5 py-0.5 text-[10px] font-semibold text-primary"
              >
                本股 {stockCode}{stockName ? ` ${stockName}` : ''}
              </span>
            </Tooltip>
          ) : null}
          <Tooltip content="台账在盘后首次留存、不再覆盖；四价已对齐卡片的展示口径（融合后、按涨跌停裁剪）。同一目标日重复重算会因采样（sample_count=5）产生细微差别，故仍可能与「最新一轮重算」略有出入。">
            <span className="rounded-md border border-border/50 bg-background/60 px-1.5 py-0.5 text-[10px] font-semibold text-muted-text">
              首次盘后留存 · 不可修改 · 保留 {days} 天
            </span>
          </Tooltip>
        </div>
        <div className="flex items-center gap-1.5">
          <a
            href={analysisApi.nextDayHistoryCsvUrl(days, stockCode)}
            download
            data-testid="next-day-history-csv"
            className="inline-flex items-center gap-1 rounded-md border border-border/50 bg-background/60 px-2 py-0.5 text-[10px] font-bold text-muted-text transition-colors hover:border-border hover:text-foreground"
          >
            <Download className="h-3 w-3" />
            导出 CSV
          </a>
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            disabled={items.length === 0}
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-bold transition-colors disabled:opacity-40 ${
              open
                ? 'border-primary/30 bg-primary/15 text-primary'
                : 'border-border/50 bg-background/60 text-muted-text hover:border-border hover:text-foreground'
            }`}
          >
            {open ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
            明细
          </button>
        </div>
      </div>

      {/* K 线图插槽：先看走势，再看下方定级与逐条对账 */}
      {chartSlot ? (
        <div className="border-b border-border/40 bg-background/20 px-2 py-2">{chartSlot}</div>
      ) : null}

      <div className="px-3 py-3">
      {/* 定级分布 */}
      <div className="flex flex-wrap items-center gap-1.5">
        {GRADE_ORDER.map((g) => (
          <span
            key={g}
            className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[10px] font-bold ${GRADE_CHIP[g]}`}
          >
            {g}
            <span className="tabular-nums">{grades[g] ?? 0}</span>
          </span>
        ))}
        {pending > 0 && (
          <span className="inline-flex items-center rounded-md border border-border/50 bg-background/60 px-1.5 py-0.5 text-[10px] font-semibold text-muted-text">
            待核对 {pending}
          </span>
        )}
        {unavailable > 0 && (
          <Tooltip content="标的当日停牌/无行情，不会有实际四价，不计入待核对">
            <span
              data-testid="unavailable-chip"
              className="inline-flex items-center rounded-md border border-border/50 bg-background/60 px-1.5 py-0.5 text-[10px] font-semibold text-muted-text"
            >
              停牌/无数据 {unavailable}
            </span>
          </Tooltip>
        )}
        {stats?.mapeMeanPct != null && (
          <span className="ml-1 text-[10px] text-muted-text">
            收盘 MAPE <span className="font-mono font-semibold text-foreground/90">{fmt(stats.mapeMeanPct)}%</span>
            {' · '}≤1%{' '}
            <span className="font-mono font-semibold text-foreground/90">{fmt(stats.hitRatePct, 1)}%</span>
            {stats.rangeCoveragePct != null && (
              <>
                {' · '}区间覆盖{' '}
                <span className="font-mono font-semibold text-foreground/90">{fmt(stats.rangeCoveragePct, 1)}%</span>
              </>
            )}
          </span>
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
                  <div className="flex items-center justify-between text-[10px]">
                    <span className="font-bold text-foreground/90">{label}</span>
                    <span className="text-muted-text">n=0</span>
                  </div>
                  <div className="mt-0.5 text-[10px] text-muted-text">待核对</div>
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
                <div className="flex items-center justify-between text-[10px]">
                  <span className="font-bold text-foreground/90">{label}</span>
                  <span className="text-muted-text">n={f.n}</span>
                </div>
                <div className="mt-0.5 flex items-center justify-between text-[10px]">
                  <span className="text-muted-text">MAPE</span>
                  <span className="font-mono font-semibold text-foreground/90">{fmt(f.mapeMeanPct)}%</span>
                </div>
                <div className="flex items-center justify-between text-[10px]">
                  <span className="text-muted-text">≤1%</span>
                  <span className={`font-mono font-semibold ${hit1Tone}`}>{fmt(f.hit1Pct, 1)}%</span>
                </div>
                {f.containmentPct != null ? (
                  <div className="flex items-center justify-between text-[10px]">
                    <span className="text-muted-text">包住</span>
                    <span className="font-mono font-semibold text-foreground/90">{fmt(f.containmentPct, 1)}%</span>
                  </div>
                ) : (
                  <div className="flex items-center justify-between text-[10px]">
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
        <div className="mt-1 text-[10px] text-muted-text">
          预测带宽/实际带宽{' '}
          <span className="font-mono font-semibold text-foreground/90">{fmt(stats.fields.band.widthRatio, 2)}x</span>
          {' · '}高低全包{' '}
          <span className="font-mono font-semibold text-foreground/90">{fmt(stats.fields.band.bothContainedPct, 1)}%</span>
        </div>
      ) : null}

      {loading && <div className="mt-2 text-[10px] text-muted-text">加载中…</div>}
      {!loading && error && <div className="mt-2 text-[10px] text-danger">台账加载失败：{error}</div>}
      {!loading && !error && items.length === 0 && (
        <div className="mt-2 text-[10px] text-muted-text">
          {stockCode
            ? `近 ${days} 天暂无 ${stockCode}${stockName ? ` ${stockName}` : ''} 的预测留存记录；生成一次预测后开始记录。`
            : '暂无留存记录；生成一次预测后开始记录，目标交易日收盘后自动回填实际值与偏离。'}
        </div>
      )}

      {open && items.length > 0 && (
        // 明细表是整卡唯一的滚动框：台账再多也只在这里滚，卡片本身随页面增高。
        <div className="mt-2 max-h-[20rem] overflow-auto overscroll-contain rounded-md border border-border/30">
          <table className="w-full min-w-[600px] border-collapse text-[10px]">
            <thead>
              {/* 与上方「下一交易日 预测 OHLC」卡对齐：预测与实际都完整给到 开/高/低/收 */}
              <tr className="text-muted-text">
                <th className="px-1 py-0.5 text-left align-bottom font-semibold">标的</th>
                <th className="px-1 py-0.5 text-left align-bottom font-semibold">目标日</th>
                <th className="px-1 py-0.5 text-left align-bottom font-semibold">
                  <Tooltip content={BASE_SOURCE_HEADER_TIP}>
                    <span>口径</span>
                  </Tooltip>
                </th>
                <th
                  colSpan={8}
                  className="px-1 py-0.5 text-center font-semibold"
                  title="框内底色：按「预测 vs 实际」自算的逐价位偏离（≤1% 绿 / ≤2.5% 浅琥珀 / ≤5% 琥珀 / >5% 红），仅作对照。右侧「偏离 / 偏离最大 / 定级」为后台口径（面板优先），两套口径不会互相改写。"
                >
                  <div className="grid grid-cols-4 gap-0 text-center">
                    <span>{"开"}</span><span>{"高"}</span><span>{"低"}</span><span>{"收"}</span>
                  </div>
                  <div className="mt-0.5 text-[10px] font-normal text-muted-text">上=预测 下=实际</div>
                </th>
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
                  <td className="px-1 py-0.5 text-left font-mono text-muted-text">{it.targetDate}</td>
                  <td className="px-1 py-0.5 text-left">
                    {baseMeta ? (
                      <Tooltip content={baseMeta.tip}>
                        <span
                          data-testid="base-source-chip"
                          className={`inline-flex whitespace-nowrap rounded border px-1 py-0.5 text-[9px] font-bold ${baseMeta.chip}`}
                        >
                          {baseMeta.label}
                        </span>
                      </Tooltip>
                    ) : (
                      <span className="text-muted-text">--</span>
                    )}
                  </td>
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
                      <Tooltip content="标的当日停牌/无行情">
                        <span className="text-muted-text">
                          {it.unavailableReason}
                        </span>
                      </Tooltip>
                    ) : (
                      <span className="text-muted-text">待核对</span>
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
