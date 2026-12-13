/**
 * 「多股 Kronos 盯盘」批量主力吸筹数据。
 *
 * 与个股中控台 `PredictionPanel` 走同一条后端链路（GET /capital-accumulation/{code}/zones），
 * 共用服务端进程内缓存与识别引擎，避免盯盘另造一份吸筹口径。
 *
 * 设计对齐 useHoldingsOhlcForecast：
 * - 单个 SWR key（排序后的代码列表）批量取，不在循环里调 hook；
 * - Promise.allSettled 让单只失败/端点停用静默降级，其余盯盘功能照常；
 * - 空盯盘池或开关关闭时零请求；后端已有缓存，前端 60s 轮询即可。
 */

import useSWR from 'swr';
import {
  getCapitalAccumulation,
  type CapitalAccumulationAnalysis,
} from '../api/capitalAccumulation';

const REFRESH_INTERVAL = 60_000;
const KEY_PREFIX = 'monitor-accumulation:';

export interface MonitorAccumulationResult {
  /** 按盯盘代码索引的吸筹分析；失败/不可用的票不出现在 map 里。 */
  byCode: Map<string, CapitalAccumulationAnalysis>;
  isLoading: boolean;
  hasAny: boolean;
}

/**
 * @param codes 盯盘代码数组（允许重复，内部去重 + 排序保证 SWR key 稳定）
 * @param enabled 总开关：面板「吸筹」开关或静态数据模式可关闭（默认 true）
 */
export function useMonitorAccumulation(
  codes: string[],
  enabled = true,
): MonitorAccumulationResult {
  const normalized = Array.from(
    new Set(codes.map((code) => String(code ?? '').trim().toUpperCase()).filter(Boolean)),
  ).sort();
  const key = normalized.length > 0 ? `${KEY_PREFIX}${normalized.join(',')}` : null;

  const fetcher = async (k: string): Promise<Map<string, CapitalAccumulationAnalysis>> => {
    const list = k.slice(KEY_PREFIX.length).split(',');
    const settled = await Promise.allSettled(
      list.map((code) => getCapitalAccumulation(code, { limit: 320, includeRealtime: true })),
    );
    const map = new Map<string, CapitalAccumulationAnalysis>();
    settled.forEach((result, index) => {
      if (
        result.status === 'fulfilled'
        && result.value
        && Array.isArray(result.value.zones)
      ) {
        map.set(list[index], result.value);
      }
    });
    return map;
  };

  const { data, isLoading } = useSWR<Map<string, CapitalAccumulationAnalysis>>(
    enabled ? key : null,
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

  const byCode = data ?? new Map<string, CapitalAccumulationAnalysis>();
  return {
    byCode,
    isLoading: Boolean(enabled && key && isLoading),
    hasAny: byCode.size > 0,
  };
}

export default useMonitorAccumulation;
