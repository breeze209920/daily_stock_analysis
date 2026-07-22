import React, { useState, useEffect } from 'react';
import { Drawer, Loading } from '../common';
import { MultiPeriodKLineChart } from './MultiPeriodKLineChart';
import { klineApi, type KLinePeriodData } from '../../api/kline';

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

  useEffect(() => {
    if (!isOpen || !stockCode) {
      return;
    }

    let isMounted = true;
    const fetchData = async () => {
      setLoading(true);
      setError(null);
      try {
        const res = await klineApi.getMultiPeriodKLine(stockCode, {
          periods: ['day', 'week'],
          withAnnotations: true,
        });
        if (isMounted) {
          setPeriods(res.periods || []);
        }
      } catch (err) {
        if (isMounted) {
          setError(err instanceof Error ? err.message : '获取 K 线数据失败');
        }
      } finally {
        if (isMounted) {
          setLoading(false);
        }
      }
    };

    fetchData();

    return () => {
      isMounted = false;
    };
  }, [isOpen, stockCode]);

  return (
    <Drawer
      isOpen={isOpen}
      onClose={onClose}
      title={stockName ? `${stockName} (${stockCode}) 走势分析` : '走势分析'}
      width="max-w-4xl"
    >
      <div className="p-4 h-[600px] flex flex-col">
        {loading ? (
          <div className="flex-1 flex flex-col items-center justify-center gap-3">
            <Loading />
            <span className="text-sm text-secondary-text">正在加载多周期 K 线数据...</span>
          </div>
        ) : error ? (
          <div className="flex-1 flex items-center justify-center text-red-500">
            {error}
          </div>
        ) : periods.length > 0 ? (
          <div className="flex-1 min-h-0 border border-border/50 rounded-xl overflow-hidden bg-background">
            <MultiPeriodKLineChart
              stockCode={stockCode!}
              stockName={stockName || undefined}
              periods={periods}
              height={560}
            />
          </div>
        ) : (
          <div className="flex-1 flex items-center justify-center text-muted-text">
            暂无 K 线数据
          </div>
        )}
      </div>
    </Drawer>
  );
};
