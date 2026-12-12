/**
 * 持仓实时 OHLC 四价预测（2026-12-12 迭代）
 *
 * 按持仓股票代码逐个取 `dashboardApi.getOhlcForecast(code)`，把「推理研判 → 四价」
 * 的预测（开/高/低/收 + 波动带 + 置信度 + 自洽校验）打通到「我的持仓」每一行。
 *
 * 设计要点：
 * - 用**单个** SWR key（排序后的代码列表）批量取，避免 hooks 在循环里调用；
 * - `Promise.allSettled` 让部分票失败不影响其它票，失败的那只静默缺失（静态数据 /
 *   端点停用时整批降级，持仓面板其余功能照常）；
 * - 30s 服务端缓存 + 前端 60s 轮询，盘中保持「实时」但不压后端；
 * - 只在有持仓代码时发请求，空仓零请求。
 */

import useSWR from 'swr';
import { dashboardApi, type OhlcForecast } from '../api/dashboard';

/** 前端轮询周期（ms）：端点本身 30s 缓存，60s 轮询足够贴合盘中而不浪费。 */
const REFRESH_INTERVAL = 60_000;

export interface HoldingsOhlcResult {
  /** 按股票代码索引的四价预测；取数失败 / 不可用的票不出现在 map 里。 */
  byCode: Map<string, OhlcForecast>;
  isLoading: boolean;
  /** 是否有至少一只票取到了可用预测（用于展示开关 / 数据陈旧提示）。 */
  hasAny: boolean;
}

/**
 * @param codes 持仓股票代码数组（允许重复，内部去重 + 排序保证 SWR key 稳定）
 * @param enabled 总开关：静态数据模式 / 不想取数时传 false（默认 true）
 */
export function useHoldingsOhlcForecast(codes: string[], enabled = true): HoldingsOhlcResult {
  const normalized = Array.from(new Set(codes.map((c) => String(c ?? '').trim()).filter(Boolean))).sort();
  // 代码列表拼成稳定 key；空列表用空字符串，配合 enabled 门禁做到空仓零请求
  const key = normalized.length > 0 ? `holdings-ohlc:${normalized.join(',')}` : null;

  const fetcher = async (k: string): Promise<Map<string, OhlcForecast>> => {
    const list = k.slice('holdings-ohlc:'.length).split(',');
    const settled = await Promise.allSettled(list.map((code) => dashboardApi.getOhlcForecast(code)));
    const map = new Map<string, OhlcForecast>();
    settled.forEach((result, index) => {
      if (result.status === 'fulfilled' && result.value?.available) {
        map.set(list[index], result.value);
      }
    });
    return map;
  };

  const { data, isLoading } = useSWR<Map<string, OhlcForecast>>(
    enabled ? key : null,
    fetcher,
    {
      refreshInterval: REFRESH_INTERVAL,
      revalidateOnFocus: false,
      keepPreviousData: true,
      shouldRetryOnError: false,
      dedupingInterval: 10_000,
    },
  );

  const byCode = data ?? new Map<string, OhlcForecast>();
  return { byCode, isLoading: Boolean(enabled && key && isLoading), hasAny: byCode.size > 0 };
}

export default useHoldingsOhlcForecast;
