import { preload } from 'swr';
import { alertsApi } from '../../api/alerts';
import { jiayiScoreApi } from '../../api/jiayiScore';
import { useT0Store } from '../../stores/t0Store';
import { prefetchQuotes } from '../../utils/quotePrefetch';
import { prefetchT0WatchlistPanel } from './lazyHomePanels';

/** 预热行情的数量：与首屏挂载的卡片数（24）同量级，且覆盖第一批分片请求（50）之后的常见规模。 */
const PREFETCH_QUOTE_LIMIT = 120;

/**
 * 预热「T+0监控」：面板 chunk + 打开后立刻要用的两份数据 + 首屏行情。
 *
 * 面板挂载时会并发请求实时行情、次日四价预测、预警规则。
 *
 * 这里刻意**不再预热引擎评分**：引擎评分是 KLinePredictor 冷计算（线上实测
 * 20 只 4.1s、单只 3.4s），而它的 UI 只在卡片展开后才显示。旧实现在空闲/悬停时
 * 就 preload 全量评分，等于用户还没展开任何卡片，服务端就先跑满 8s 预算的冷计算，
 * 既拖慢面板首个请求的线程/CPU，又白白消耗算力。改为卡片展开时再按需请求。
 *
 * 实时行情原先完全没预热：面板挂载才开始冷取，是「点开要等」的直接来源。
 * 这里按 30s 节流 + in-flight 去重预热前 120 只，命中服务端 10s（盘中）/120s（休市）缓存。
 */
export function prefetchT0Console(): void {
  prefetchT0WatchlistPanel();

  const codes = useT0Store.getState().t0Watchlist;
  if (codes.length === 0) return;

  prefetchQuotes(codes.slice(0, PREFETCH_QUOTE_LIMIT));

  const codesKey = codes.join(',');
  void preload(['t0-nextday-prediction', codesKey], () => jiayiScoreApi.getStocks(codes))
    .catch(() => { /* 预热失败不影响面板自身加载 */ });
  void preload(
    ['t0-active-alert-rules', codesKey],
    () => alertsApi.listRules({ enabled: true, pageSize: 100 }),
  ).catch(() => { /* 同上 */ });
}
