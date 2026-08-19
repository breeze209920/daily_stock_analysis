/**
 * useStockBarTechnicalData
 *
 * 批量获取个股栏所有股票的日线 K 线数据，并在前端计算：
 *  - MA5StrategyResult（五大规则技术形态判定，解决"无技术数据"）
 *  - ChipDistributionInfo（筹码分布，解决"筹码数据暂缺"）
 *
 * 设计原则：
 * - 使用 SWR 管理缓存，5 分钟内不重复拉取
 * - 每批最多 5 个并发，避免同时爆炸性请求后端
 * - 单只失败不影响其他（Promise.allSettled）
 * - 仅拉取 day 周期，不拉注释（with_annotations=false）以最快返回
 */

import { useMemo } from 'react';
import useSWR from 'swr';
import { klineApi, type ChipDistributionInfo } from '../api/kline';
import { calcMA5Strategy, type MA5StrategyResult } from '../utils/ma5Strategy';

/** 最新一根日 K 线的技术指标快照（MACD/RSI/KDJ 数值与状态判定所需原始值） */
export interface TechIndicatorSnapshot {
  /** 最新 K 线日期 */
  date?: string;
  /** MACD DIF */
  macdDIF?: number;
  /** MACD DEA */
  macdDEA?: number;
  /** MACD 柱 */
  macdHist?: number;
  /** RSI(14) */
  rsi?: number;
  /** KDJ K */
  kdjK?: number;
  /** KDJ D */
  kdjD?: number;
  /** KDJ J */
  kdjJ?: number;
}

/** 缓存有效期：5 分钟（与后端日线缓存 TTL 一致） */
const REFRESH_INTERVAL_MS = 5 * 60 * 1000;

/** 单批并发数：避免短时大量请求，与后端线程池容量匹配 */
const CONCURRENCY = 5;

type TechnicalEntry = {
  strategy: MA5StrategyResult | null;
  chip: ChipDistributionInfo | undefined;
  indicators: TechIndicatorSnapshot | null;
};

type TechnicalDataMap = Record<string, TechnicalEntry>;

async function fetchTechnicalDataBatch(codes: string[]): Promise<TechnicalDataMap> {
  const results: TechnicalDataMap = {};

  // 分批并发拉取，每批 CONCURRENCY 只
  for (let i = 0; i < codes.length; i += CONCURRENCY) {
    const chunk = codes.slice(i, i + CONCURRENCY);
    await Promise.allSettled(
      chunk.map(async (code) => {
        let retryCount = 0;
        const maxRetries = 1;
        while (retryCount <= maxRetries) {
          try {
            const data = await klineApi.getMultiPeriodKLine(code, {
              periods: ['day'],
              withAnnotations: false,
            });
            const dayPeriod = data.periods.find((p) => p.period === 'day');
            const bars = dayPeriod?.bars ?? [];
            const strategy = bars.length > 0 ? calcMA5Strategy(bars) : null;
            const last = bars[bars.length - 1];
            const indicators: TechIndicatorSnapshot | null = last
              ? {
                  date: last.date,
                  macdDIF: last.macd,
                  macdDEA: last.macdSignal,
                  macdHist: last.macdHist,
                  rsi: last.rsi,
                  kdjK: last.kdjK,
                  kdjD: last.kdjD,
                  kdjJ: last.kdjJ,
                }
              : null;
            results[code] = { strategy, chip: data.chip, indicators };
            break; // 成功则跳出重试循环
          } catch (_e) {
            if (retryCount < maxRetries) {
              retryCount++;
              // 等待 1s 后重试
              await new Promise(resolve => setTimeout(resolve, 1000));
            } else {
              // 重试耗尽，单只失败静默处理，保持 null/undefined 降级
              results[code] = { strategy: null, chip: undefined, indicators: null };
              break;
            }
          }
        }
      }),
    );
  }

  return results;
}

export interface StockBarTechnicalData {
  /** code → MA5StrategyResult（null 表示数据不足/加载中） */
  strategyByCode: Map<string, MA5StrategyResult | null>;
  /** code → ChipDistributionInfo（undefined 表示筹码暂无/不支持） */
  chipByCode: Map<string, ChipDistributionInfo | undefined>;
  /** code → 最新日线技术指标快照（null 表示无数据） */
  indicatorsByCode: Map<string, TechIndicatorSnapshot | null>;
  /** 是否正在初始加载（首次，无缓存数据） */
  isLoading: boolean;
}

/**
 * 批量拉取个股栏技术数据 Hook
 *
 * @param stockCodes 股票代码列表（MARKET/空值自动过滤）
 */
export function useStockBarTechnicalData(stockCodes: string[]): StockBarTechnicalData {
  // 过滤无效代码（大盘复盘、空字符串）
  // 用 join 稳定化依赖，避免数组引用变化导致无限重拉
  const codesKey = useMemo(
    () => stockCodes.filter((c) => c && c !== 'MARKET').sort().join(','),
    [stockCodes],
  );
  const validCodes = useMemo(
    () =>
      codesKey
        ? [...new Set(codesKey.split(',').filter((c) => c.trim().length > 0))].sort()
        : [],
    [codesKey],
  );

  // SWR key：codes 有序拼接，确保同一组股票命中同一缓存
  const cacheKey = validCodes.length > 0 ? ['stockbar-technical-v1', validCodes.join(',')] : null;

  const { data, isValidating } = useSWR<TechnicalDataMap>(
    cacheKey,
    () => fetchTechnicalDataBatch(validCodes),
    {
      refreshInterval: REFRESH_INTERVAL_MS,
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      dedupingInterval: 60_000,          // 1 分钟内重复调用共享同一个 in-flight 请求
      shouldRetryOnError: false,         // 网络抖动不自动重试，等下轮 TTL 刷新
      keepPreviousData: true,            // 刷新时保留旧数据，避免 UI 闪烁
    },
  );

  const strategyByCode = useMemo<Map<string, MA5StrategyResult | null>>(() => {
    const map = new Map<string, MA5StrategyResult | null>();
    if (data) {
      Object.entries(data).forEach(([code, entry]) => map.set(code, entry.strategy));
    }
    return map;
  }, [data]);

  const chipByCode = useMemo<Map<string, ChipDistributionInfo | undefined>>(() => {
    const map = new Map<string, ChipDistributionInfo | undefined>();
    if (data) {
      Object.entries(data).forEach(([code, entry]) => map.set(code, entry.chip));
    }
    return map;
  }, [data]);

  const indicatorsByCode = useMemo<Map<string, TechIndicatorSnapshot | null>>(() => {
    const map = new Map<string, TechIndicatorSnapshot | null>();
    if (data) {
      Object.entries(data).forEach(([code, entry]) => map.set(code, entry.indicators));
    }
    return map;
  }, [data]);

  return {
    strategyByCode,
    chipByCode,
    indicatorsByCode,
    isLoading: isValidating && !data,
  };
}
