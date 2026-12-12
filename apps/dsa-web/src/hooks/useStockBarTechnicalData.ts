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

import { useCallback, useEffect, useMemo, useState } from 'react';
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

/**
 * 按**单只股票**缓存的技术数据（模块级，跨组件实例存活）。
 *
 * 为什么不能只靠 SWR 的整批 key：点开一只票会把它插到个股栏最前，代码集合因此变化，
 * 整批 key 一变就要把 30 只日线**全部**重拉（每只 13~27KB，慢链路上就是 400KB 起）。
 * 按只缓存后，新增一只只补一只（2026-10-17 实测：点开池个股时 13 个 kline 请求 → 1 个）。
 */
const technicalCache = new Map<string, { entry: TechnicalEntry; at: number }>();

function hasFreshTechnical(code: string, now: number): boolean {
  const hit = technicalCache.get(code);
  if (!hit) return false;
  // 每只票的刷新点加 0~2 分钟抖动：否则整栏 30 只会在同一秒集体过期、又一次整批重拉
  let hash = 0;
  for (let i = 0; i < code.length; i += 1) hash = (hash * 31 + code.charCodeAt(i)) % 997;
  const ttl = REFRESH_INTERVAL_MS + (hash % 120) * 1000;
  return now - hit.at <= ttl;
}

/** 仅供测试：清空按只缓存（模块级缓存会跨用例存活） */
export function __resetStockBarTechnicalCache(): void {
  technicalCache.clear();
}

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
            // 个股栏批量技术数据属后台请求：low 优先级，避免几十上百只的批量拉取
            // 把用户正在打开的 K 线图/抽屉请求堵在队列后面。
            const data = await klineApi.getMultiPeriodKLine(code, {
              periods: ['day'],
              withAnnotations: false,
              fast: true,
              fullHistory: true,
            }, { priority: 'low' });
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

  // TTL 由"每分钟对一次表"驱动（不靠整批 key 定时失效），这样新增一只只补一只
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 60_000);
    return () => window.clearInterval(timer);
  }, []);

  /** 只缺"没有缓存 / 已过 5 分钟"的那几只 */
  const pendingCodes = useMemo(
    () => validCodes.filter((code) => !hasFreshTechnical(code, now)),
    [validCodes, now],
  );

  const cacheKey = pendingCodes.length > 0
    ? ['stockbar-technical-v2', pendingCodes.join(',')]
    : null;

  // 缓存写入后递增，触发下方 map 重建（缓存是模块级的，不写 state 不会重渲染）
  const [cacheVersion, setCacheVersion] = useState(0);

  const { data, isValidating } = useSWR<TechnicalDataMap>(
    cacheKey,
    () => fetchTechnicalDataBatch(pendingCodes),
    {
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      dedupingInterval: 60_000,          // 1 分钟内重复调用共享同一个 in-flight 请求
      shouldRetryOnError: false,         // 网络抖动不自动重试，等下一轮 TTL
      keepPreviousData: true,            // 刷新时保留旧数据，避免 UI 闪烁
    },
  );

  useEffect(() => {
    if (!data) return;
    const at = Date.now();
    Object.entries(data).forEach(([code, entry]) => {
      technicalCache.set(code, { entry, at });
    });
    setCacheVersion((version) => version + 1);
  }, [data]);

  const readCached = useCallback(
    <T,>(picker: (entry: TechnicalEntry) => T): Map<string, T> => {
      const map = new Map<string, T>();
      validCodes.forEach((code) => {
        const hit = technicalCache.get(code);
        if (hit) map.set(code, picker(hit.entry));
      });
      return map;
    },
    [validCodes],
  );

  const strategyByCode = useMemo<Map<string, MA5StrategyResult | null>>(() => {
    return readCached((entry) => entry.strategy);
  }, [readCached, cacheVersion]);

  const chipByCode = useMemo<Map<string, ChipDistributionInfo | undefined>>(() => {
    return readCached((entry) => entry.chip);
  }, [readCached, cacheVersion]);

  const indicatorsByCode = useMemo<Map<string, TechIndicatorSnapshot | null>>(() => {
    return readCached((entry) => entry.indicators);
  }, [readCached, cacheVersion]);

  return {
    strategyByCode,
    chipByCode,
    indicatorsByCode,
    isLoading: isValidating && !data,
  };
}
