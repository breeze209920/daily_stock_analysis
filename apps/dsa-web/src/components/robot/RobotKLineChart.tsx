import React, { useEffect, useRef, useState } from 'react';
import { createChart, ColorType, CrosshairMode, CandlestickSeries } from 'lightweight-charts';
import type { IChartApi } from 'lightweight-charts';
import { useTheme } from 'next-themes';
import { klineApi } from '../../api/kline';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

/**
 * 真实日 K 线组件：数据来自 GET /api/v1/kline/{stock_code}。
 * 不生成模拟行情，也不在图上标注买卖信号。
 */

interface RobotKLineChartProps {
  stockCode: string;
}

type ChartBar = { time: string; open: number; high: number; low: number; close: number };

export const RobotKLineChart: React.FC<RobotKLineChartProps> = ({ stockCode }) => {
  const chartContainerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const { resolvedTheme } = useTheme();
  const [bars, setBars] = useState<ChartBar[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    setBars([]);

    klineApi
      .getMultiPeriodKLine(stockCode, { periods: ['day'], withAnnotations: false, fast: true, fullHistory: true })
      .then((res) => {
        if (cancelled) return;
        const day = (res.periods ?? []).find((p) => p.period === 'day');
        const nextBars = (day?.bars ?? [])
          .filter((b) => b.open != null && b.high != null && b.low != null && b.close != null)
          .map((b) => ({
            time: String(b.date).slice(0, 10),
            open: Number(b.open),
            high: Number(b.high),
            low: Number(b.low),
            close: Number(b.close),
          }));
        if (nextBars.length === 0) {
          setError(day?.error || '暂无真实 K 线数据');
        } else {
          setBars(nextBars);
        }
      })
      .catch(() => {
        if (!cancelled) setError('K 线数据加载失败');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [stockCode]);

  useEffect(() => {
    if (!bars.length || !chartContainerRef.current) return;

    const isDark = resolvedTheme === 'dark';
    const chart = createChart(chartContainerRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: 'transparent' },
        textColor: isDark ? palette('blue-39') : palette('blue-33'),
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
        timeVisible: false,
        fixRightEdge: true,
        rightOffset: 0,
      },
      handleScroll: false,
      handleScale: false,
    });

    const candlestickSeries = chart.addSeries(CandlestickSeries, {
      upColor: palette('red-09'),
      downColor: palette('green-10'),
      borderVisible: false,
      wickUpColor: palette('red-09'),
      wickDownColor: palette('green-10'),
    });

    candlestickSeries.setData(bars as never);
    chart.timeScale().fitContent();
    chartRef.current = chart;

    const handleResize = () => {
      chart.applyOptions({ width: chartContainerRef.current?.clientWidth });
    };
    window.addEventListener('resize', handleResize);

    return () => {
      window.removeEventListener('resize', handleResize);
      chart.remove();
      chartRef.current = null;
    };
  }, [bars, resolvedTheme]);

  if (loading) {
    return <div className="h-[250px] flex items-center justify-center text-xs text-slate-500">{uiText('auto.components.2734')}</div>;
  }

  if (error) {
    return (
      <div className="h-[250px] flex items-center justify-center px-4 text-center text-xs text-slate-500">
        {error}
      </div>
    );
  }

  return <div ref={chartContainerRef} className="w-full h-[250px]" />;
};
