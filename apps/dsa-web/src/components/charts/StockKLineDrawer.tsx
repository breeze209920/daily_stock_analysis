import React, { useState, useEffect, useRef } from 'react';
import { Drawer, Loading } from '../common';
import { MultiPeriodKLineChart } from './MultiPeriodKLineChart';
import { klineApi, type KLinePeriodData, type KLinePeriod } from '../../api/kline';

const ALL_PERIODS: KLinePeriod[] = ['1min', 'day', 'week', 'month'];
const PERIOD_LABEL: Record<string, string> = {
  '1min': '分时', day: '日K', week: '周K', month: '月K',
};

interface StockKLineDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  stockCode: string | null;
  stockName: string | null;
}

export const StockKLineDrawer: React.FC<StockKLineDrawerProps> = ({
  isOpen,
  onClose,
  stockCode,
  stockName,
}) => {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [periods, setPeriods] = useState<KLinePeriodData[]>([]);
  const [activePeriod, setActivePeriod] = useState<KLinePeriod>('1min');
  const loadedPeriodsRef = useRef<Set<KLinePeriod>>(new Set());

  // 首次打开加载分时 + 日K
  useEffect(() => {
    if (!isOpen || !stockCode) {
      loadedPeriodsRef.current = new Set();
      return;
    }
    let isMounted = true;
    const fetchData = async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await klineApi.getMultiPeriodKLine(stockCode, {
          periods: ['1min', 'day'],
          withAnnotations: true,
        });
        if (isMounted) {
          setPeriods(res.periods || []);
          loadedPeriodsRef.current = new Set(['1min', 'day']);
        }
      } catch (err) {
        if (isMounted) setError(err instanceof Error ? err.message : '获取 K 线数据失败');
      } finally {
        if (isMounted) setLoading(false);
      }
    };
    fetchData();
    return () => { isMounted = false; };
  }, [isOpen, stockCode]);

  // 切换周期时按需加载
  const handlePeriodChange = async (p: KLinePeriod) => {
    setActivePeriod(p);
    if (!stockCode || loadedPeriodsRef.current.has(p)) return;
    setLoading(true);
    try {
      const loaded = Array.from(loadedPeriodsRef.current) as KLinePeriod[];
      const toFetch = [...loaded, p] as KLinePeriod[];
      const res = await klineApi.getMultiPeriodKLine(stockCode, { periods: toFetch, withAnnotations: true });
      loadedPeriodsRef.current.add(p);
      setPeriods(res.periods || []);
    } catch {/**/}
    finally { setLoading(false); }
  };

  return (
    <Drawer
      isOpen={isOpen}
      onClose={onClose}
      title={stockName ? `${stockName} (${stockCode}) 走势分析` : '走势分析'}
      width="max-w-4xl"
    >
      <div className="p-4 flex flex-col gap-3">
        {/* 周期切换标签 */}
        <div className="flex items-center gap-1">
          {ALL_PERIODS.map((p) => (
            <button
              key={p} type="button"
              onClick={() => handlePeriodChange(p)}
              className={`rounded-lg px-3 py-1 text-xs font-medium transition-all ${
                activePeriod === p
                  ? 'bg-primary/15 text-primary ring-1 ring-primary/40'
                  : 'text-secondary-text hover:bg-hover hover:text-foreground'
              }`}
            >
              {PERIOD_LABEL[p] ?? p}
            </button>
          ))}
          {loading && (
            <span className="ml-2 text-xs text-secondary-text animate-pulse">加载中...</span>
          )}
        </div>

        <div style={{ height: 600 }} className="relative">
          {loading && periods.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center gap-3">
              <Loading />
              <span className="text-sm text-secondary-text">正在加载 K 线数据...</span>
            </div>
          ) : error ? (
            <div className="flex h-full items-center justify-center text-red-500">{error}</div>
          ) : periods.length > 0 ? (
            <MultiPeriodKLineChart
              stockCode={stockCode!}
              stockName={stockName || undefined}
              periods={periods}
              activePeriod={activePeriod}
              height={560}
            />
          ) : (
            <div className="flex h-full items-center justify-center text-muted-text">暂无 K 线数据</div>
          )}
        </div>
      </div>
    </Drawer>
  );
};
