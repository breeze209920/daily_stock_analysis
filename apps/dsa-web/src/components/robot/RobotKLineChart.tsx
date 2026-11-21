import React, { useEffect, useRef } from 'react';
import { createChart, ColorType, CrosshairMode, CandlestickSeries, createSeriesMarkers } from 'lightweight-charts';
import type { IChartApi } from 'lightweight-charts';
import { useTheme } from 'next-themes';

/**
 * ⚠️ 演示组件：K 线数据由 Math.random() 模拟生成，非真实行情。
 * 仅用于 RobotDashboardPage 的策略形态演示，禁止接入真实交易/盯盘逻辑。
 */

interface RobotKLineChartProps {
  category: string;
}

// 模拟不同策略的 K线走势
const generateKLineData = (category: string) => {
  const data = [];
  let basePrice = 100;
  const days = 60;
  const now = new Date();
  
  for (let i = days; i >= 0; i--) {
    const time = new Date(now.getTime() - i * 24 * 60 * 60 * 1000).toISOString().split('T')[0];
    let volatility = 2;
    let trend = 0;
    
    // 根据类别模拟形态
    if (category === 'breakout') {
      if (i > 5) {
        trend = (Math.random() - 0.5) * 1; // 横盘震荡
      } else {
        trend = 3; // 强势突破
        volatility = 4;
      }
    } else if (category === 'oversold') {
      if (i > 10) {
        trend = -2; // 连续下跌
      } else if (i > 2) {
        trend = -4; // 加速赶底
        volatility = 5;
      } else {
        trend = 5; // 暴力反弹
      }
    } else { // defensive
      trend = 0.5; // 慢牛推升
      volatility = 1;
    }
    
    const open = basePrice + (Math.random() - 0.5) * volatility;
    const close = open + trend + (Math.random() - 0.5) * volatility;
    const high = Math.max(open, close) + Math.random() * volatility;
    const low = Math.min(open, close) - Math.random() * volatility;
    
    data.push({ time, open, high, low, close });
    basePrice = close;
  }
  return data;
};

export const RobotKLineChart: React.FC<RobotKLineChartProps> = ({ category }) => {
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const { resolvedTheme } = useTheme();
  
  useEffect(() => {
    if (!chartContainerRef.current) return;
    
    const isDark = resolvedTheme === 'dark';
    const chart = createChart(chartContainerRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: isDark ? '#94a3b8' : '#64748b',
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: isDark ? 'rgba(255,255,255,0.05)' : 'rgba(0,0,0,0.05)' },
        horzLines: { color: isDark ? 'rgba(255,255,255,0.05)' : 'rgba(0,0,0,0.05)' },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
      },
      rightPriceScale: {
        borderVisible: false,
      },
      timeScale: {
        borderVisible: false,
        timeVisible: true,
        fixRightEdge: true,
        rightOffset: 0,
      },
      handleScroll: false,
      handleScale: false,
    });
    
    const candlestickSeries = chart.addSeries(CandlestickSeries, {
      upColor: '#ef4444',
      downColor: '#22c55e',
      borderVisible: false,
      wickUpColor: '#ef4444',
      wickDownColor: '#22c55e',
    });
    
    const data = generateKLineData(category);
    candlestickSeries.setData(data as any);
    
    // 在最后一天打上机器人的推荐 Marker
    const lastData = data[data.length - 1];
    createSeriesMarkers(candlestickSeries, [
      {
        time: lastData.time as any,
        position: 'belowBar',
        color: '#3b82f6',
        shape: 'arrowUp',
        text: 'AI BUY',
      }
    ]);
    
    chart.timeScale().fitContent();
    chartRef.current = chart;
    
    const handleResize = () => {
      chart.applyOptions({ width: chartContainerRef.current?.clientWidth });
    };
    window.addEventListener('resize', handleResize);
    
    return () => {
      window.removeEventListener('resize', handleResize);
      chart.remove();
    };
  }, [category, resolvedTheme]);

  return <div ref={chartContainerRef} className="w-full h-[250px]" />;
};
