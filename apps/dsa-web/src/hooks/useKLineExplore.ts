/**
 * K 线探索数据层共享 Hook（单一事实源）
 *
 * 统一 K 线抽屉（StockKLineDrawer）与历史趋势抽屉（StockHistoryTrendDrawer）的
 * K 线数据加载逻辑：持仓成本线、首屏分时+日K、按需补周期、筹码/最新动作回填。
 * 两壳只保留各自的视觉外壳，数据口径不再分叉。
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { klineApi, type ChipDistributionInfo, type KLinePeriod, type KLinePeriodData } from '../api/kline';
import { lockedStocksApi } from '../api/lockedStocks';
import { areStockCodesEquivalent } from '../utils/stockCode';

interface UseKLineExploreOptions {
  stockCode: string | null | undefined;
  /** 是否启用加载（关闭抽屉时传 false，会重置已加载周期集合） */
  enabled?: boolean;
  /** 是否跳过 MARKET 大盘代码（不拉成本线，用于市场页） */
  skipMarket?: boolean;
}

export interface UseKLineExploreResult {
  periods: KLinePeriodData[];
  chip: ChipDistributionInfo | undefined;
  latestAction: string | undefined;
  activePeriod: KLinePeriod;
  loading: boolean;
  error: string | null;
  costPrice: number | null;
  /** 接口回填的股票名称（调用方未传名称时用于标题展示） */
  stockName: string | undefined;
  loadPeriod: (p: KLinePeriod) => void;
}

const BACKGROUND_PERIODS: KLinePeriod[] = ['5min', '15min', '60min'];

function mergePeriodData(
  current: KLinePeriodData[],
  incoming: KLinePeriodData[],
): KLinePeriodData[] {
  const byPeriod = new Map(current.map((item) => [item.period, item]));
  incoming.forEach((item) => byPeriod.set(item.period, item));
  return Array.from(byPeriod.values());
}

export function useKLineExplore(options: UseKLineExploreOptions): UseKLineExploreResult {
  const { stockCode, enabled = true, skipMarket = false } = options;
  const [periods, setPeriods] = useState<KLinePeriodData[]>([]);
  const [chip, setChip] = useState<ChipDistributionInfo | undefined>(undefined);
  const [latestAction, setLatestAction] = useState<string | undefined>(undefined);
  const [activePeriod, setActivePeriod] = useState<KLinePeriod>('1min');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [costPrice, setCostPrice] = useState<number | null>(null);
  const [stockName, setStockName] = useState<string | undefined>(undefined);
  const loadedRef = useRef<Set<KLinePeriod>>(new Set());

  // 拉取当前股票持仓买入价（用于 K 线买入成本线）
  useEffect(() => {
    if (!stockCode || (skipMarket && stockCode === 'MARKET')) return;
    let mounted = true;
    lockedStocksApi
      .getLockedStocks('active')
      .then((res) => {
        if (!mounted || !res?.data) return;
        const item = res.data.find((s) => areStockCodesEquivalent(s.code, stockCode));
        setCostPrice(item && item.buy_price > 0 ? item.buy_price : null);
      })
      .catch(() => { /* 未持仓/接口异常时忽略，不显示成本线 */ });
    return () => {
      mounted = false;
    };
  }, [stockCode, skipMarket]);

  // 打开/切换股票时加载分时 + 日K
  useEffect(() => {
    if (!enabled || !stockCode) {
      loadedRef.current = new Set();
      return;
    }
    let mounted = true;
    // 日线取全量历史：让抽屉/历史页直接拿到 stock_daily 2021 至今，
    // 图表首屏默认只展示最近 60 根（预测模式同理），更早历史可用滚轮缩放查看。
    const fastParams = { periods: ['1min', 'day'] as KLinePeriod[], withAnnotations: false, fast: true, fullHistory: true };
    const fullParams = { periods: ['1min', 'day'] as KLinePeriod[], withAnnotations: true, fast: false, fullHistory: true };
    const cachedFull = klineApi.getCachedMultiPeriodKLine?.(stockCode, fullParams);
    const cachedFast = klineApi.getCachedMultiPeriodKLine?.(stockCode, fastParams);
    const initialCache = cachedFast ?? cachedFull;
    if (initialCache) {
      setPeriods(initialCache.periods || []);
      setChip(initialCache.chip ?? undefined);
      setLatestAction(initialCache.latestAction ?? undefined);
      setStockName(initialCache.stockName);
      loadedRef.current = new Set(['1min', 'day']);
      setLoading(false);
    } else {
      setLoading(true);
    }
    setError(null);

    const fetchData = async () => {
      let fastLoaded = Boolean(cachedFast);
      if (!cachedFast && !cachedFull) {
        try {
          const fastRes = await klineApi.getMultiPeriodKLine(stockCode, fastParams);
          if (!mounted) return;
          setPeriods(fastRes.periods || []);
          setChip(fastRes.chip ?? undefined);
          setLatestAction(fastRes.latestAction ?? undefined);
          setStockName(fastRes.stockName);
          loadedRef.current = new Set(['1min', 'day']);
          fastLoaded = true;
          setLoading(false);
        } catch {
          // fast 通道失败时继续等待完整链路，避免直接进入错误态。
        }
      }

      BACKGROUND_PERIODS.forEach((period) => {
        klineApi.prefetchMultiPeriodKLine?.(stockCode, {
          periods: [period],
          withAnnotations: true,
        });
      });

      try {
        // 完整链路只做后台增强，不阻塞首屏；补入历史注解、筹码与名称后原位合并。
        const res = await klineApi.getMultiPeriodKLine(stockCode, fullParams);
        if (!mounted) return;
        setPeriods((prev) => mergePeriodData(prev, res.periods || []));
        setChip(res.chip ?? undefined);
        setLatestAction(res.latestAction ?? undefined);
        setStockName(res.stockName);
        loadedRef.current = new Set(['1min', 'day']);
      } catch (err: unknown) {
        if (mounted && !fastLoaded && !cachedFull) {
          setError(err instanceof Error ? err.message : '获取 K 线数据失败');
        }
      } finally {
        if (mounted) setLoading(false);
      }
    };
    fetchData();
    return () => {
      mounted = false;
    };
  }, [enabled, stockCode]);

  // 盘中分时自动滚动：1min 视图每 60s 重拉一次分时数据，
  // 新分钟K线自动出现（配合组件内实时价合并，形成真正"时时动态"）。
  useEffect(() => {
    if (!enabled || !stockCode || activePeriod !== '1min') return;
    let cancelled = false;
    const timer = window.setInterval(async () => {
      try {
        const res = await klineApi.getMultiPeriodKLine(stockCode, { periods: ['1min'], withAnnotations: true });
        if (cancelled || !res?.periods) return;
        const fetched = res.periods.find((p) => p.period === '1min');
        if (!fetched) return;
        setPeriods((prev) => prev.map((p) => (p.period === '1min' ? fetched : p)));
        if (res.chip) setChip(res.chip);
        if (res.latestAction !== undefined) setLatestAction(res.latestAction);
      } catch {
        // 单次失败静默，下一轮自动重试（不打扰用户）
      }
    }, 60_000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [enabled, stockCode, activePeriod]);

  // 切换周期时按需加载
  const loadPeriod = useCallback(
    (p: KLinePeriod) => {
      setActivePeriod(p);
      if (!stockCode || loadedRef.current.has(p)) return;
      const cached = klineApi.getCachedMultiPeriodKLine?.(stockCode, {
        periods: [p],
        withAnnotations: true,
      });
      if (cached?.periods?.length) {
        setPeriods((prev) => mergePeriodData(prev, cached.periods));
        loadedRef.current.add(p);
        setLoading(false);
        return;
      }
      setLoading(true);
      klineApi
        .getMultiPeriodKLine(stockCode, { periods: [p], withAnnotations: true })
        .then((res) => {
          loadedRef.current.add(p);
          setPeriods((prev) => mergePeriodData(prev, res.periods || []));
        })
        .catch((err: unknown) => {
          setError(err instanceof Error ? err.message : 'K 线数据加载失败');
        })
        .finally(() => setLoading(false));
    },
    [stockCode],
  );

  return {
    periods,
    chip,
    latestAction,
    activePeriod,
    loading,
    error,
    costPrice,
    stockName,
    loadPeriod,
  };
}
