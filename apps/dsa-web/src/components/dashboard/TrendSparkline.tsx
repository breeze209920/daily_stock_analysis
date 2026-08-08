import React from 'react';
import useSWR from 'swr';
import { klineApi } from '../../api/kline';
import { LineChart, Line, YAxis } from 'recharts';

interface TrendSparklineProps {
  stockCode: string;
}

export const TrendSparkline: React.FC<TrendSparklineProps> = ({ stockCode }) => {
  const { data, error, isLoading } = useSWR(
    `kline-sparkline-${stockCode}`,
    () => klineApi.getMultiPeriodKLine(stockCode, { periods: ['day'], withAnnotations: false })
  );

  if (isLoading) {
    return <div className="h-8 w-24 bg-surface/50 animate-pulse rounded-md"></div>;
  }
  if (error || !data || !data.periods || data.periods.length === 0) {
    return <div className="text-xs text-muted-text">-</div>;
  }

  const dayPeriod = data.periods.find(p => p.period === 'day');
  if (!dayPeriod || !dayPeriod.bars || dayPeriod.bars.length === 0) {
    return <div className="text-xs text-muted-text">-</div>;
  }

  // Use the last 30 days of data for the sparkline
  const chartData = dayPeriod.bars.slice(-30).map(b => ({ val: b.close }));
  const firstVal = chartData[0]?.val || 0;
  const lastVal = chartData[chartData.length - 1]?.val || 0;
  
  const isUp = lastVal >= firstVal;
  const color = isUp ? '#ef4444' : '#10b981'; // Red for up, green for down in Chinese market

  // Find min and max for YAxis domain to make the curve visible
  const min = Math.min(...chartData.map(d => d.val as number));
  const max = Math.max(...chartData.map(d => d.val as number));
  const padding = (max - min) * 0.1;

  return (
    <div className="h-8 w-24">
      <LineChart width={96} height={32} data={chartData}>
        <YAxis domain={[min - padding, max + padding]} hide />
        <Line 
          type="monotone" 
          dataKey="val" 
          stroke={color} 
          strokeWidth={1.5} 
          dot={false} 
          isAnimationActive={false} 
        />
      </LineChart>
    </div>
  );
};
