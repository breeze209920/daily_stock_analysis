/**
 * 临时持仓候选的 T+2 决策辅助批量 hook（短线 mode=short）。
 *
 * 直接复用 jiayiScoreApi.getDecisionAssist（后端 /api/v1/jiayi-score/decision-assist），
 * 该接口预测「下下个交易日 T+2 四价」并给出可关注/中性/数据不足的诚实性结论。
 *
 * 设计（对齐 useMonitorAccumulation / useHoldingsOhlcForecast）：
 * - 单个 SWR key（排序后的代码列表），不在循环里调 hook；
 * - Promise.allSettled 让单只失败静默降级，其余候选照常展示；
 * - 低频 60s 轮询 + 服务端缓存，避免逐只 T+2 两段迭代打爆后端；
 * - 空列表零请求。
 */
import useSWR from 'swr';
import { jiayiScoreApi, type DecisionAssist } from '../api/jiayiScore';

const REFRESH_INTERVAL = 60_000;
const KEY_PREFIX = 'temp-holdings-t2:';

export interface TempT2Result {
  /** 按代码索引的 T+2 决策辅助；失败/不可用的票不出现在 map 里。 */
  byCode: Map<string, DecisionAssist>;
  isLoading: boolean;
}

export function useTempHoldingsT2(codes: string[]): TempT2Result {
  const normalized = Array.from(
    new Set(codes.map((c) => String(c ?? '').trim().toUpperCase()).filter(Boolean)),
  ).sort();
  const key = normalized.length > 0 ? `${KEY_PREFIX}${normalized.join(',')}` : null;

  const fetcher = async (k: string): Promise<Map<string, DecisionAssist>> => {
    const list = k.slice(KEY_PREFIX.length).split(',');
    const settled = await Promise.allSettled(
      list.map((code) => jiayiScoreApi.getDecisionAssist(code, 'short')),
    );
    const map = new Map<string, DecisionAssist>();
    settled.forEach((result, index) => {
      if (result.status === 'fulfilled' && result.value?.available) {
        map.set(list[index], result.value);
      }
    });
    return map;
  };

  const { data, isLoading } = useSWR<Map<string, DecisionAssist>>(
    key,
    fetcher,
    {
      refreshInterval: REFRESH_INTERVAL,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      keepPreviousData: true,
      shouldRetryOnError: false,
      dedupingInterval: 10_000,
    },
  );

  const byCode = data ?? new Map<string, DecisionAssist>();
  return { byCode, isLoading: Boolean(key && isLoading) };
}

export default useTempHoldingsT2;
