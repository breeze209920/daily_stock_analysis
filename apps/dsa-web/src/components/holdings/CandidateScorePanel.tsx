/**
 * 数据层 · 多维强弱评分概览（阶段一）
 *
 * 展示「动态标的池」的五维强弱评分与噪音剔除结果：
 *   · 折叠态：一行汇总（保留/剔除数 + 交易日），零视觉负担；
 *   · 展开态：每只保留标的显示总分 + 五维微条 + 入选理由；
 *     被剔除的标的折叠为一行小字（原因可见，可审计）。
 *
 * 数据来自 /api/v1/candidate-pool（独立低频 SWR），失败静默降级不影响持仓主流程。
 */
import { useState } from 'react';
import useSWR from 'swr';
import { ChevronDown, Filter, RefreshCw } from 'lucide-react';
import { cn } from '../../utils/cn';
import {
  candidatePoolApi,
  DIMENSION_LABELS,
  type CandidatePoolResult,
  type PoolCandidate,
  type ScoreDimensions,
} from '../../api/candidatePool';

const POOL_KEY = 'candidate-pool:today';

const DIM_KEYS = Object.keys(DIMENSION_LABELS) as (keyof ScoreDimensions)[];

function fmtScore(value: number | null | undefined): string {
  return value != null && Number.isFinite(value) ? value.toFixed(1) : '--';
}

function ScoreBars({ dims }: { dims: ScoreDimensions }) {
  return (
    <div className="grid grid-cols-5 gap-x-2 gap-y-0.5">
      {DIM_KEYS.map((key) => {
        const value = dims?.[key] ?? 0;
        return (
          <div key={key} className="flex flex-col gap-0.5">
            <span className="text-microToken text-muted-text" data-tooltip={DIMENSION_LABELS[key]}>
              {DIMENSION_LABELS[key]}
            </span>
            <div className="h-1 overflow-hidden rounded-full bg-muted/30">
              <div
                className={cn(
                  'h-full rounded-full',
                  value >= 70 ? 'bg-primary' : value >= 40 ? 'bg-amber-400/80' : 'bg-muted-foreground/40',
                )}
                style={{ width: `${Math.max(0, Math.min(100, value))}%` }}
              />
            </div>
            <span className="font-mono text-microToken text-foreground/80">{fmtScore(value)}</span>
          </div>
        );
      })}
    </div>
  );
}

function PoolRow({ item }: { item: PoolCandidate }) {
  return (
    <div className="rounded border border-border/40 bg-background/30 px-2 py-1.5">
      <div className="flex items-center gap-x-2">
        <span className="rounded bg-primary/15 px-1 font-mono text-microToken font-bold text-primary">#{item.rank}</span>
        <span className="font-semibold text-foreground">{item.name}</span>
        <span className="font-mono text-microToken text-muted-text">{item.code}</span>
        <span className="ml-auto font-mono text-caption font-bold text-primary">
          {fmtScore(item.strengthScore)}
        </span>
      </div>
      <div className="mt-1"><ScoreBars dims={item.dimensions} /></div>
      {item.reasons?.length ? (
        <div className="mt-1 text-microToken text-muted-text">
          入选理由：{item.reasons.join(' · ')}
        </div>
      ) : null}
    </div>
  );
}

export function CandidateScorePanel() {
  const [open, setOpen] = useState(false);
  const { data, error, isLoading, isValidating, mutate } = useSWR<CandidatePoolResult>(
    POOL_KEY,
    () => candidatePoolApi.pool(),
    { revalidateOnFocus: false },
  );

  const onRefresh = async (e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      await candidatePoolApi.refresh();
      await mutate();
    } catch {
      // 静默降级
    }
  };

  const kept = data?.items?.filter((i) => i.kept) ?? [];
  const excluded = data?.items?.filter((i) => !i.kept) ?? [];

  return (
    <section className="mt-2 rounded-xl border border-border/50 bg-card/30">
      <div
        role="button"
        tabIndex={0}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            setOpen((v) => !v);
          }
        }}
        className="flex w-full cursor-pointer flex-wrap items-center gap-x-2 gap-y-1 px-3 py-2 text-left transition-colors hover:bg-card/50"
      >
        <Filter className="h-3.5 w-3.5 shrink-0 text-primary" />
        <span className="shrink-0 whitespace-nowrap text-caption font-semibold text-foreground">多维强弱评分 · 动态标的池</span>
        {data ? (
          <span className="shrink-0 whitespace-nowrap font-mono text-microToken text-muted-text">
            保留 {data.kept} / 剔除 {data.excluded} · {data.tradeDate}
          </span>
        ) : null}
        {error ? <span className="shrink-0 whitespace-nowrap text-microToken text-danger">加载失败</span> : null}
        <button
          type="button"
          disabled={isValidating}
          onClick={onRefresh}
          className="ml-auto flex shrink-0 items-center gap-1 whitespace-nowrap rounded border border-border/50 px-1.5 py-0.5 text-microToken text-muted-text transition-colors hover:text-foreground disabled:opacity-50"
          data-tooltip="重建当日标的池"
        >
          <RefreshCw className={cn('h-3 w-3', isValidating && 'animate-spin')} /> 刷新
        </button>
        <ChevronDown className={cn('h-3.5 w-3.5 shrink-0 text-muted-text transition-transform', open && 'rotate-180')} />
      </div>

      {open ? (
        <div className="border-t border-border/40 px-3 py-2">
          {isLoading ? (
            <div className="py-3 text-center text-caption text-muted-text">评分计算中…</div>
          ) : error ? (
            <div className="py-3 text-center text-caption text-danger">加载失败，请刷新重试</div>
          ) : data?.errorCode ? (
            <div className="py-3 text-center text-caption text-amber-400">{data.error || '数据源不可用'}</div>
          ) : kept.length === 0 ? (
            <div className="py-3 text-center text-caption text-muted-text">当日无可用候选</div>
          ) : (
            <>
              <div className="flex flex-col gap-1.5">
                {kept.map((item) => <PoolRow key={item.code} item={item} />)}
              </div>
              {excluded.length ? (
                <div className="mt-2 border-t border-border/30 pt-1.5">
                  <div className="text-microToken text-muted-text">已剔除 {excluded.length} 只（噪音过滤）：</div>
                  <div className="mt-0.5 flex flex-wrap gap-x-3 gap-y-0.5 text-microToken text-muted-foreground">
                    {excluded.map((item) => (
                      <span key={item.code} data-tooltip={item.excludedReason}>
                        {item.name} <span className="font-mono">({item.code})</span> · {item.excludedReason}
                      </span>
                    ))}
                  </div>
                </div>
              ) : null}
              <div className="mt-2 text-microToken text-muted-foreground">
                五维 = 预测强度30% · 趋势动量20% · 预测一致性15% · 可成交15% · 质量可信20%；综合分为百分位评分，非收益率。
              </div>
            </>
          )}
        </div>
      ) : null}
    </section>
  );
}

export default CandidateScorePanel;
