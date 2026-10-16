import React, { useMemo, useState } from 'react';
import { Activity, TrendingUp, AlertTriangle, RefreshCw } from 'lucide-react';
import type { RealtimeQuote } from '../../api/kline';
import { useRealtimeQuotesBatch } from '../../hooks/useRealtimeQuote';
import { useT0Store } from '../../stores/t0Store';

// 换手率区间定义（与盯盘卡片口径一致）
const TURNOVER_CATEGORIES = [
  { id: 'ultra_high', label: '超高风险 (>25%)', desc: '极端放量，谨防高位出货', color: 'border-red-500/40 bg-red-500/10 text-red-500', bar: 'bg-red-500/30' },
  { id: 'high', label: '高活跃度 (8%-25%)', desc: '主力明显运作，配合量比看方向', color: 'border-orange-500/40 bg-orange-500/10 text-orange-400', bar: 'bg-orange-500/30' },
  { id: 'medium', label: '中度活跃 (3%-8%)', desc: '正常交投，做T窗口尚可', color: 'border-sky-500/40 bg-sky-500/10 text-sky-400', bar: 'bg-sky-500/30' },
  { id: 'low', label: '低活跃 (1%-3%)', desc: '交投清淡，降低做T期望', color: 'border-gray-500/40 bg-gray-500/10 text-muted-text', bar: 'bg-muted-text/30' },
  { id: 'dead', label: '死寂 (<1%)', desc: '无人问津，回避', color: 'border-border/40 bg-surface/40 text-muted-text/60', bar: 'bg-muted-text/15' },
] as const;

type CategoryId = (typeof TURNOVER_CATEGORIES)[number]['id'];

function classify(rate: number | undefined): CategoryId | null {
  if (rate == null || rate <= 0) return null;
  if (rate > 25) return 'ultra_high';
  if (rate > 8) return 'high';
  if (rate > 3) return 'medium';
  if (rate > 1) return 'low';
  return 'dead';
}

const fmt = (v: number | undefined | null, digits = 2) =>
  v == null ? '--' : v.toFixed(digits);

export const TurnoverMonitorTab: React.FC = () => {
  const { t0Watchlist } = useT0Store();
  const [muteAlerts, setMuteAlerts] = useState(false);

  // 与盯盘矩阵同一条链路：WS 推送 + 10s 兜底轮询（服务层行情缓存就是 10s TTL，
  // 原先这里按 3s 打 HTTP，只是把同一份快照取回三遍）。
  const enabled = t0Watchlist.length > 0;
  const {
    quotes,
    isLoading,
    error: quotesError,
    refresh,
  } = useRealtimeQuotesBatch(t0Watchlist, { enabled, keepQuotesWhenDisabled: true });

  const items = useMemo(() => Array.from(quotes.values()), [quotes]);

  const byCategory = useMemo(() => {
    const buckets: Record<CategoryId, RealtimeQuote[]> = {
      ultra_high: [], high: [], medium: [], low: [], dead: [],
    };
    items.forEach((q) => {
      const cat = classify(q.turnoverRate);
      if (cat) buckets[cat].push(q);
    });
    return buckets;
  }, [items]);

  const total = t0Watchlist.length;
  const covered = items.filter((q) => (q.turnoverRate ?? 0) > 0).length;
  const ultraHigh = byCategory.ultra_high.length;

  return (
    <div className="space-y-6 animate-in fade-in zoom-in-95 duration-500 [animation-fill-mode:forwards]">
      {/* 概览 */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-2 text-sm font-bold">
          <div className="p-1.5 rounded-lg bg-[hsl(var(--primary))]/10">
            <TrendingUp className="h-5 w-5 text-[hsl(var(--primary))]" />
          </div>
          换手率监控（盯盘池）
        </div>
        <span className="text-xs text-[hsl(var(--muted-foreground))]">
          监控 {total} 只 · 已覆盖 {covered} 只 · 超高风险 {ultraHigh} 只
        </span>
        {ultraHigh > 0 && (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-semibold bg-red-500/15 text-red-500">
            <AlertTriangle className="h-3.5 w-3.5" /> {ultraHigh} 只换手异常
          </span>
        )}
        {quotesError && (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-semibold bg-rose-500/15 text-rose-400">
            <AlertTriangle className="h-3.5 w-3.5" /> 行情中断，正在重试
          </span>
        )}
        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            onClick={() => setMuteAlerts(!muteAlerts)}
            className="px-2 py-1 rounded-md text-[11px] text-[hsl(var(--muted-foreground))] hover:text-[hsl(var(--foreground))] border border-[hsl(var(--border))]"
          >
            预警声音：{muteAlerts ? '关' : '开'}
          </button>
          <button
            type="button"
            onClick={() => refresh()}
            className="flex items-center gap-1 px-2.5 py-1 rounded-md text-xs border border-[hsl(var(--border))] hover:border-[hsl(var(--primary))]/50 transition-colors"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isLoading ? 'animate-spin' : ''}`} /> 刷新
          </button>
        </div>
      </div>

      {total === 0 && (
        <div className="rounded-xl border border-[hsl(var(--border))] bg-[hsl(var(--card))]/40 p-10 text-center text-sm text-[hsl(var(--muted-foreground))]">
          盯盘池为空：请先在首页「T+0 实时监控矩阵」添加盯盘股票，此处将按换手率区间统一展示。
        </div>
      )}

      {/* 泳道分类 */}
      <div className="grid grid-cols-1 md:grid-cols-5 gap-4">
        {TURNOVER_CATEGORIES.map((category) => {
          const list = byCategory[category.id];
          return (
            <div key={category.id} className="flex flex-col rounded-xl border border-[hsl(var(--border))] overflow-hidden">
              <div className={`p-3 border-b ${category.color}`}>
                <div className="text-xs font-bold">{category.label}</div>
                <div className="text-[10px] opacity-80 mt-0.5">{category.desc}</div>
              </div>
              <div className="flex-1 bg-[hsl(var(--card))]/30 p-2 min-h-[240px] space-y-1.5">
                {list.length === 0 ? (
                  <div className="text-center text-[11px] text-[hsl(var(--muted-foreground))] mt-6">暂无</div>
                ) : (
                  list.map((q) => (
                    <div
                      key={q.stockCode}
                      className="rounded-lg border border-[hsl(var(--border))]/60 bg-[hsl(var(--card))]/60 px-2.5 py-2"
                    >
                      <div className="flex items-center justify-between gap-1">
                        <span className="text-xs font-semibold truncate">{q.stockName || q.stockCode}</span>
                        <span className="text-[10px] text-[hsl(var(--muted-foreground))] font-mono shrink-0">{q.stockCode}</span>
                      </div>
                      <div className="flex items-center justify-between gap-1 mt-1">
                        <span className="text-[11px] font-mono">
                          {q.price != null ? q.price.toFixed(2) : '--'}
                          <span className={`ml-1.5 ${(q.changePct ?? 0) >= 0 ? 'text-red-500' : 'text-emerald-500'}`}>
                            {(q.changePct ?? 0) >= 0 ? '+' : ''}{fmt(q.changePct)}%
                          </span>
                        </span>
                        <span className="text-[11px] font-bold text-[hsl(var(--primary))] font-mono">
                          {fmt(q.turnoverRate)}%
                        </span>
                      </div>
                      <div className="mt-1 flex items-center gap-2 text-[10px] text-[hsl(var(--muted-foreground))]">
                        <span>量比 {fmt(q.volumeRatio, 1)}</span>
                        <span>振幅 {fmt(q.high && q.low && q.prevClose ? ((q.high - q.low) / q.prevClose) * 100 : null, 2)}%</span>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>
          );
        })}
      </div>

      {/* 使用说明 */}
      <div className="p-4 rounded-xl border border-[hsl(var(--border))] bg-[hsl(var(--card))]/40 text-xs text-[hsl(var(--muted-foreground))] leading-relaxed flex items-start gap-2">
        <Activity className="h-4 w-4 shrink-0 mt-0.5 text-[hsl(var(--primary))]" />
        <span>
          与「T+0 实时监控矩阵」同源同口径（实时行情批量接口 + 相同换手率区间），盯盘卡片可直接查看每只股票的换手率实时值、
          盘中趋势与异常波动预警；在矩阵卡片右上角「换手预警」可设置阈值，超过即闪烁提示。
        </span>
      </div>
    </div>
  );
};

export default TurnoverMonitorTab;
