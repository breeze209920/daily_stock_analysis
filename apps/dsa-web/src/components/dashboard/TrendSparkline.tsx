import React from 'react';
import useSWR from 'swr';
import { klineApi } from '../../api/kline';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

interface TrendSparklineProps {
  stockCode: string;
}

export const TrendSparkline: React.FC<TrendSparklineProps> = ({ stockCode }) => {
  const { data, error, isLoading } = useSWR(
    `kline-sparkline-${stockCode}`,
    // 只画最近 30 根收盘价：走 fast 模式（跳过实时行情/筹码/注释），单只 27KB → 13KB。
    // 首页一屏十几条 sparkline，在慢链路上这一半就是几百 KB（2026-10-17）。
    () => klineApi.getMultiPeriodKLine(stockCode, { periods: ['day'], withAnnotations: false, fast: true, fullHistory: true }),
    {
      // 点开个股时控制台切 tab，榜单会重新挂载；默认 2s 去重一过就整屏重取（十几只 × 13KB）。
      // 迷你走势只用来"看个形状"，10 分钟内复用同一份即可。
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      revalidateIfStale: false,
      dedupingInterval: 10 * 60 * 1000,
    },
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
  const color = isUp ? palette('red-09') : palette('green-05'); // Red for up, green for down in Chinese market

  // 内联 SVG：迷你走势只要一根折线，没必要为它拉 99KB 的 recharts。
  const width = 96;
  const height = 32;
  const values = chartData.map((d) => Number(d.val) || 0);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const points = values
    .map((value, index) => {
      const x = values.length > 1 ? (index / (values.length - 1)) * width : width / 2;
      const y = height - ((value - min) / span) * (height - 4) - 2;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');

  return (
    <div className="h-8 w-24">
      <svg
        width={width}
        height={height}
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={uiText('auto.components.1383')}
      >
        <polyline
          points={points}
          fill="none"
          stroke={color}
          strokeWidth={1.5}
          strokeLinejoin="round"
          strokeLinecap="round"
        />
      </svg>
    </div>
  );
};
