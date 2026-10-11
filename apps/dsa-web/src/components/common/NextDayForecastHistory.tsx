import React from 'react';
import { ChevronDown, ChevronUp, Download, History } from 'lucide-react';

import { Tooltip } from './Tooltip';
import {
  analysisApi,
  type NextDayHistoryItem,
  type NextDayHistoryPayload,
} from '../../api/analysis';

/**
 * 「下一交易日预测」历史留存台账：近一周「预测 vs 实际」偏离对照。
 *
 * 数据来自 `/api/v1/kronos/next-day-history`；台账**不可修改**、滚动保留一周，
 * 目标交易日收盘后由后台自动回填真实 OHLC 与逐字段偏离，并给出定级：
 * 精准（|偏离|≤1%）/ 标准（≤2.5%）/ 偏离（≤5%）/ 错误（>5% 或方向反转）。
 */
const GRADE_ORDER = ['精准', '标准', '偏离', '错误'] as const;

const GRADE_CHIP: Record<string, string> = {
  精准: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-500',
  标准: 'border-cyan-500/30 bg-cyan-500/10 text-cyan-500',
  偏离: 'border-amber-500/30 bg-amber-500/10 text-amber-500',
  错误: 'border-danger/30 bg-danger/10 text-danger',
};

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
  /** 回看天数，默认 7（台账最多保留一周）。 */
  days?: number;
  /**
   * 只展示该标的的台账（留空 = 全市场）。
   *
   * 浏览个股时传入当前代码：台账仍然全市场留存（不可修改、保留一周），
   * 只是「看谁的数据」跟着当前个股走，避免个股越看越多、面板被全市场记录越撑越高。
   */
  code?: string;
}

export const NextDayForecastHistory: React.FC<Props> = ({ className = '', days = 7, code = '' }) => {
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
  const pending = items.filter((it) => it.actualClose == null).length;
  const stockName = items[0]?.stockName || '';

  return (
    <div
      data-testid="next-day-history"
      className={`overflow-hidden rounded-xl border border-border/45 bg-background/35 shadow-sm ${className}`}
    >
      {/* 内容区自带滚动：标题行 sticky 固定在卡片顶部，滚动时也一直显示当前个股； */}
      {/* 这样无论外层抽屉是否有 overflow:hidden，标题行都不会被滚走。 */}
      <div className="max-h-[26rem] overflow-y-auto overscroll-contain">
      <div className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-1.5 border-b border-border/40 bg-background/95 px-3 py-2.5 backdrop-blur-sm">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <History className="h-4 w-4 shrink-0 text-primary" />
          <span className="text-sm font-extrabold tracking-wide text-foreground">近一周预测 vs 实际</span>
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
                ? 'text-emerald-500'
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
        <div className="mt-2 overflow-x-auto">
          <table className="w-full min-w-[860px] border-collapse text-[10px]">
            <thead>
              {/* 与上方「下一交易日 预测 OHLC」卡对齐：预测与实际都完整给到 开/高/低/收 */}
              <tr className="text-muted-text">
                <th rowSpan={2} className="px-1.5 py-1 text-left align-bottom font-semibold">标的</th>
                <th rowSpan={2} className="px-1.5 py-1 text-left align-bottom font-semibold">目标日</th>
                <th rowSpan={2} className="px-1.5 py-1 text-right align-bottom font-semibold">前收</th>
                <th colSpan={4} className="border-b border-border/30 px-1.5 py-1 text-center font-semibold text-primary/90">
                  <Tooltip content="与卡片一致：展示口径（融合后，已按该股板块涨跌停裁剪）。台账同时保留「收缩后」与「模型原始」两套值用于归因；同一目标日重复重算因采样本就会有细微差别。">
                    <span>预测 OHLC</span>
                  </Tooltip>
                </th>
                <th colSpan={4} className="border-b border-border/30 px-1.5 py-1 text-center font-semibold">实际 OHLC</th>
                <th rowSpan={2} className="px-1.5 py-1 text-right align-bottom font-semibold">偏离</th>
                <th rowSpan={2} className="px-1.5 py-1 text-left align-bottom font-semibold">偏离最大</th>
                <th rowSpan={2} className="px-1.5 py-1 text-left align-bottom font-semibold">定级</th>
              </tr>
              <tr className="text-muted-text/80">
                <th className="px-1.5 py-1 text-right font-medium">开</th>
                <th className="px-1.5 py-1 text-right font-medium">高</th>
                <th className="px-1.5 py-1 text-right font-medium">低</th>
                <th className="px-1.5 py-1 text-right font-medium">收</th>
                <th className="px-1.5 py-1 text-right font-medium">开</th>
                <th className="px-1.5 py-1 text-right font-medium">高</th>
                <th className="px-1.5 py-1 text-right font-medium">低</th>
                <th className="px-1.5 py-1 text-right font-medium">收</th>
              </tr>
            </thead>
            <tbody>
              {items.map((it) => (
                <tr key={`${it.stockCode}-${it.targetDate}`} className="border-t border-border/30">
                  <td className="px-1.5 py-1 text-left">
                    <span className="font-mono font-semibold text-foreground/90">{it.stockCode}</span>
                    {it.stockName ? <span className="ml-1 text-muted-text">{it.stockName}</span> : null}
                  </td>
                  <td className="px-1.5 py-1 text-left font-mono text-muted-text">{it.targetDate}</td>
                  <td className="px-1.5 py-1 text-right font-mono text-muted-text">{fmt(it.anchorClose)}</td>
                  <td className="px-1.5 py-1 text-right font-mono">{fmt(it.displayOpen ?? it.predOpen)}</td>
                  <td className="px-1.5 py-1 text-right font-mono">{fmt(it.displayHigh ?? it.predHigh)}</td>
                  <td className="px-1.5 py-1 text-right font-mono">{fmt(it.displayLow ?? it.predLow)}</td>
                  <td className="px-1.5 py-1 text-right font-mono font-semibold">{fmt(it.displayClose ?? it.predClose)}</td>
                  <td className="px-1.5 py-1 text-right font-mono">{fmt(it.actualOpen)}</td>
                  <td className="px-1.5 py-1 text-right font-mono">{fmt(it.actualHigh)}</td>
                  <td className="px-1.5 py-1 text-right font-mono">{fmt(it.actualLow)}</td>
                  <td className="px-1.5 py-1 text-right font-mono font-semibold">{fmt(it.actualClose)}</td>
                  <td className={`px-1.5 py-1 text-right font-mono font-semibold ${toneOf(it.devClosePct)}`}>
                    {fmtPct(it.devClosePct)}
                  </td>
                  <td className="px-1.5 py-1 text-left text-muted-text">{it.maxDevField || '--'}</td>
                  <td className="px-1.5 py-1 text-left">
                    {it.grade ? (
                      <span className={`inline-flex rounded border px-1 py-0.5 font-bold ${GRADE_CHIP[it.grade] ?? ''}`}>
                        {it.grade}
                      </span>
                    ) : (
                      <span className="text-muted-text">待核对</span>
                    )}
                  </td>
                </tr>
              ))}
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
