/**
 * useStockIndex Hook
 *
 * Manage stock index loading and state
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { StockIndexItem } from '../types/stockIndex';
import { loadStockIndex, loadUsStockIndex } from '../utils/stockIndexLoader';
import type { IndexLoadResult } from '../utils/stockIndexLoader';

export interface UseStockIndexResult {
  /** Stock index data */
  index: StockIndexItem[];
  /** Is loading */
  loading: boolean;
  /** Load error */
  error: Error | null;
  /** Whether fallback mode is used */
  fallback: boolean;
  /** Is loaded */
  loaded: boolean;
  /** 懒加载核心索引（A/HK/BSE/JP/KR）；幂等，重复调用只拉一次 */
  ensureCoreLoaded: () => void;
  /** 懒加载美股分片并合并进索引；幂等，重复调用只拉一次 */
  ensureUsLoaded: () => void;
  /** 美股分片是否已加载完成 */
  usLoaded: boolean;
}

/**
 * Stock index loading Hook
 *
 * @returns Index state and data
 */
export function useStockIndex(): UseStockIndexResult {
  const [index, setIndex] = useState<StockIndexItem[]>([]);
  const [usIndex, setUsIndex] = useState<StockIndexItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const [fallback, setFallback] = useState(false);
  const [usLoaded, setUsLoaded] = useState(false);
  const coreTaskRef = useRef<Promise<void> | null>(null);
  const usRequestedRef = useRef(false);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // 核心索引约 200KB（回退整包 585KB gzip），本机到服务器的下行只有几十 KB/s，
  // 首屏拉整包会直接拖垮首屏与鉴权请求。改为首次聚焦搜索框时才拉，幂等。
  const ensureCoreLoaded = useCallback(() => {
    if (coreTaskRef.current) return coreTaskRef.current;
    setLoading(true);
    setError(null);
    const task = loadStockIndex().then((result: IndexLoadResult) => {
      if (!mountedRef.current) return;
      setIndex(result.data);
      setFallback(result.fallback);
      if (result.error) {
        setError(result.error);
      }
      setLoading(false);
    });
    coreTaskRef.current = task;
    return task;
  }, []);

  // 美股分片占索引大头（约 376KB gzip），不随首屏加载；由搜索框聚焦时触发。
  const ensureUsLoaded = useCallback(() => {
    if (usRequestedRef.current) return;
    usRequestedRef.current = true;
    loadUsStockIndex().then((items) => {
      if (!mountedRef.current) return;
      setUsIndex(items);
      setUsLoaded(true);
    });
  }, []);

  const mergedIndex = useMemo(
    () => (usIndex.length ? [...index, ...usIndex] : index),
    [index, usIndex],
  );

  return {
    index: mergedIndex,
    loading,
    error,
    fallback,  // Whether fallback
    loaded: !loading,
    ensureCoreLoaded,
    ensureUsLoaded,
    usLoaded,
  };
}

/**
 * Get default exported Hook
 */
export default useStockIndex;
