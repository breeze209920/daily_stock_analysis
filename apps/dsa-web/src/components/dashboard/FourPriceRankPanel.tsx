import React from 'react';
import useSWR from 'swr';
import { AlertTriangle, RefreshCw, ShieldCheck, TrendingDown, TrendingUp } from 'lucide-react';
import { Tooltip } from '../common';
import { cn } from '../../utils/cn';
import {
  getFourPriceRank,
  type FourPriceRank,
  type FourPriceRankItem,
  type FourPriceSelfCheckLevel,
} from '../../api/jiayiScore';
import { poolAnalysisApi } from '../../api/poolAnalysis';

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
 * 「四价强弱榜」：从生产台账里挑出四价**预期涨幅前 5** 与**预期跌幅前 5**。
 *
 * 口径（与后端 `ledger_four_price_rank` 一致，前端只展示不另算）：
 *   · 默认取台账**最新目标交易日**；每只票只取**最新一次写入**（盘中重算的旧批次不参与排名）；
 *   · 涨幅 = (预测收盘 − 锚定价) / 锚定价；已剔除 `unavailable_reason` 与零价行。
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
  const { data, error, isLoading, isValidating, mutate } = useSWR<FourPriceRank>(
    'four-price-rank:latest',
    () => getFourPriceRank({ limit: 5 }),
    { refreshInterval, revalidateOnFocus: false, keepPreviousData: true, shouldRetryOnError: false },
  );

  // 公共池覆盖率：点开榜单里的票能否"直接看到报告"，取决于池子铺到多少
  const { data: poolStats } = useSWR(
    'pool-analysis:stats',
    () => poolAnalysisApi.stats(),
    { refreshInterval: 60_000, revalidateOnFocus: false, shouldRetryOnError: false },
  );

  const gainers = data?.gainers ?? [];
  const losers = data?.losers ?? [];
  const hasRows = gainers.length > 0 || losers.length > 0;
  // 样本 / 台账自检：后端算好回传，这里只负责把结果写在脸上（有告警/未通过就把明细直接铺开）
  const selfCheck = data?.selfCheck ?? null;
  const selfCheckProblems = selfCheck ? selfCheck.checks.filter((c) => c.level !== 'ok') : [];
  const selfCheckPassed = selfCheck ? selfCheck.checks.filter((c) => c.level === 'ok').length : 0;

  const renderRow = (item: FourPriceRankItem, tone: 'up' | 'down') => {
    const pct = item.expectedPct ?? 0;
    const tier = (item.engineTier || '').toLowerCase();
    const tierLabel = tier === 'engine' ? '引擎' : tier === 'kronos' ? '面板' : '未标档';
    const tierClass =
      tier === 'engine'
        ? 'border-primary/30 bg-primary/10 text-primary'
        : 'border-amber-500/30 bg-amber-500/10 text-amber-500';
    // 低价待核：锚定价过低（<1 元）常见于面值退市风险股或行情错价，只标注不删除
    const lowPriceSuspect = item.anchorClose != null && item.anchorClose < 1;
    return (
      <button
        key={`${tone}-${item.stockCode}`}
        type="button"
        onClick={() => onSelectStock?.(item.stockCode, item.stockName ?? undefined)}
        className="flex w-full items-center gap-2 rounded-md border border-border/40 bg-background/40 px-2 py-1 text-left transition-colors hover:border-primary/40 hover:bg-primary/[0.06]"
      >
        <span className="flex min-w-0 flex-1 items-center gap-1.5">
          <span className="truncate text-[11px] font-bold text-foreground">{item.stockName || item.stockCode}</span>
          <span className="shrink-0 font-mono text-[10px] text-muted-text">{item.stockCode}</span>
          <Tooltip content={`${tierLabel}档｜预期涨幅按 (预测收盘−锚定价)/锚定价 计`}>
            <span className={cn('shrink-0 rounded border px-1 py-px text-[9px] font-bold', tierClass)}>{tierLabel}</span>
          </Tooltip>
        </span>
        <span className="shrink-0 font-mono text-[10px] tabular-nums text-muted-text">
          {item.anchorClose != null ? item.anchorClose.toFixed(2) : '--'}
          <span className="mx-0.5">→</span>
          <span className="text-foreground">{item.expectedClose != null ? item.expectedClose.toFixed(2) : '--'}</span>
        </span>
        <span
          className={cn(
            'shrink-0 font-mono text-[11px] font-bold tabular-nums',
            tone === 'up' ? 'text-danger' : 'text-success',
          )}
        >
          {pct > 0 ? '+' : ''}
          {pct.toFixed(2)}%
        </span>
        {/* 回看列：该目标日**收盘后**才知道的真实涨跌（后端 dev_close_pct），只有历史目标日才有 */}
        <Tooltip
          content={
            item.devClosePct != null
              ? `收盘后回看：当日实际涨跌 ${item.devClosePct > 0 ? '+' : ''}${item.devClosePct.toFixed(2)}%`
              : '该目标日尚未收盘，收盘后自动回看实际涨跌'
          }
        >
          <span
            data-testid={`four-price-rank-actual-${item.stockCode}`}
            className={cn(
              'w-14 shrink-0 text-right font-mono text-[10px] tabular-nums',
              item.devClosePct == null
                ? 'text-muted-text/60'
                : item.devClosePct > 0
                  ? 'text-danger'
                  : 'text-success',
            )}
          >
            {item.devClosePct == null
              ? '待回看'
              : `${item.devClosePct > 0 ? '+' : ''}${item.devClosePct.toFixed(2)}%`}
          </span>
        </Tooltip>
        {lowPriceSuspect ? (
          <Tooltip content={`锚定价 ${item.anchorClose?.toFixed(2)} 元偏低，可能是面值退市风险股或行情错价，请人工核对`}>
            <span className="shrink-0 rounded border border-amber-500/40 bg-amber-500/10 px-1 py-px text-[9px] font-bold text-amber-500">
              低价待核
            </span>
          </Tooltip>
        ) : null}
        <Tooltip content={item.probUp != null ? `模型给出的收涨概率 ${item.probUp.toFixed(1)}%` : '该档未给出概率'}>
          <span className="w-10 shrink-0 text-right font-mono text-[10px] tabular-nums text-muted-text">
            {item.probUp != null ? `${Math.round(item.probUp)}%` : '--'}
          </span>
        </Tooltip>
      </button>
    );
  };

  return (
    <div className={cn('dashboard-card p-3', className)} data-testid="four-price-rank-panel">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="text-sm font-bold text-foreground">四价强弱榜</span>
        <span className="rounded border border-border/50 bg-surface/40 px-1.5 py-0.5 font-mono text-[10px] text-muted-text">
          目标日 {data?.targetDate ?? '--'}
        </span>
        <span className="font-mono text-[10px] text-muted-text">
          样本 {data?.cohortSize ?? 0} 只 · 台账写入 {data?.asOf ? data.asOf.slice(5, 16).replace('T', ' ') : '--'}
        </span>
        <span className="rounded border border-border/50 bg-surface/40 px-1.5 py-0.5 text-[10px] font-bold text-foreground/80">
          下一交易日选股 · 收盘后回看
        </span>
        {poolStats?.universeSize ? (
          <Tooltip
            content={`公共池已铺 ${poolStats.total} 只 / 台账 ${poolStats.universeSize} 只；池里有的票点开直接看报告，不用等分析`}
          >
            <span
              data-testid="four-price-pool-coverage"
              className="rounded border border-primary/30 bg-primary/10 px-1.5 py-0.5 font-mono text-[10px] font-bold text-primary"
            >
              池内 {poolStats.total}/{poolStats.universeSize}
              {typeof poolStats.coveragePct === 'number' ? `（${poolStats.coveragePct}%）` : ''}
            </span>
          </Tooltip>
        ) : null}
        <button
          type="button"
          onClick={() => void mutate()}
          aria-label="刷新四价强弱榜"
          className="ml-auto rounded-md border border-border/50 bg-background/60 p-1 text-muted-text transition-colors hover:text-foreground"
        >
          <RefreshCw className={cn('h-3 w-3', isValidating && 'animate-spin')} />
        </button>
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
                  自检时间 {selfCheck.checkedAt.replace('T', ' ')} ｜ 去重前 {selfCheck.rawRows} 行 / 有效{' '}
                  {selfCheck.usableRows} 行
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
              台账自检 · {SELF_CHECK_LABEL[selfCheck.status]} {selfCheckPassed}/{selfCheck.checks.length}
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
        </div>
      ) : null}

      {/* 精度提示：两档都收，但面板档实测精度明显更差，必须写在脸上 */}
      <div className="mt-2 flex items-start gap-1.5 rounded-md border border-amber-500/25 bg-amber-500/[0.06] px-2 py-1 text-[10px] leading-snug text-muted-text">
        <AlertTriangle className="mt-px h-3 w-3 shrink-0 text-amber-500" />
        <span>
          面板档（kronos）台账实测：close MAPE 4.9%、高低包住率 38%（引擎档 2.16% / 63%）——
          徽标为「面板」的行仅作参考，判断请以「引擎」档与实盘行情为准。
        </span>
      </div>

      {error || data?.error ? (
        <div className="mt-2 rounded-md border border-danger/30 bg-danger/5 px-2 py-1.5 text-[10px] text-danger">
          台账读取失败，稍后自动重试（不影响其它模块）
        </div>
      ) : isLoading && !hasRows ? (
        <div className="mt-2 px-2 py-3 text-center text-[10px] text-muted-text">正在读取生产台账…</div>
      ) : !hasRows ? (
        <div className="mt-2 px-2 py-3 text-center text-[10px] text-muted-text">
          台账里还没有下一交易日的四价记录（全量四价每晚 20:30 生成，生成后这里自动刷新）
        </div>
      ) : (
        <div className="mt-2 grid gap-2 lg:grid-cols-2">
          <div className="min-w-0">
            <div className="mb-1 flex items-center gap-1.5 text-[10px] font-bold text-danger">
              <TrendingUp className="h-3 w-3" />
              预期涨幅前 5
            </div>
            <div className="space-y-1" data-testid="four-price-rank-gainers">
              {gainers.length > 0 ? gainers.map((item) => renderRow(item, 'up')) : (
                <div className="px-2 py-2 text-center text-[10px] text-muted-text">暂无</div>
              )}
            </div>
          </div>
          <div className="min-w-0">
            <div className="mb-1 flex items-center gap-1.5 text-[10px] font-bold text-success">
              <TrendingDown className="h-3 w-3" />
              预期跌幅前 5
            </div>
            <div className="space-y-1" data-testid="four-price-rank-losers">
              {losers.length > 0 ? losers.map((item) => renderRow(item, 'down')) : (
                <div className="px-2 py-2 text-center text-[10px] text-muted-text">暂无</div>
              )}
            </div>
          </div>
        </div>
      )}

      {data?.caliber ? (
        <div className="mt-2 text-[9px] leading-snug text-muted-text">口径：{data.caliber}</div>
      ) : null}
    </div>
  );
};

export default FourPriceRankPanel;
