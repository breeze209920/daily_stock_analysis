import React, { useEffect, useMemo, useRef, useState } from 'react';
import type { PlatformKLineBar } from '../../api/platform';
import { formatNumberGrouped } from '../../utils/format';
import { uiText } from '../../i18n/translate';

export type TrendTone = 'up' | 'down' | 'flat';

export interface TrendSwingSummary {
  trendTone: TrendTone;
  trendLabel: string;
  trendDescription: string;
  latestClose: number;
  ma5: number | null;
  ma20: number | null;
  bandUpper: number | null;
  bandLower: number | null;
  swingPositionPct: number | null;
  support: number | null;
  resistance: number | null;
  riskReward: number | null;
  amplitudePct: number | null;
}

interface EnhancedBar extends PlatformKLineBar {
  ma5: number | null;
  ma20: number | null;
  bandUpper: number | null;
  bandLower: number | null;
}

interface PlatformTrendSwingChartProps {
  bars: PlatformKLineBar[];
  height?: number;
  market?: string;
  symbol?: string;
}

const UP_COLOR = '#ef4444';
const DOWN_COLOR = '#10b981';
const MA5_COLOR = '#f59e0b';
const MA20_COLOR = '#8b5cf6';
const BAND_COLOR = '#38bdf8';

const finite = (value: number | null | undefined): value is number =>
  value !== null && value !== undefined && Number.isFinite(value);

const clamp = (value: number, minimum: number, maximum: number) =>
  Math.min(maximum, Math.max(minimum, value));

const mean = (values: number[]): number =>
  values.reduce((total, value) => total + value, 0) / values.length;

const standardDeviation = (values: number[], average: number): number => {
  if (values.length < 2) return 0;
  const variance = values.reduce(
    (total, value) => total + (value - average) ** 2,
    0,
  ) / values.length;
  return Math.sqrt(variance);
};

const priceText = (value: number | null | undefined, digits = 2): string =>
  finite(value)
    ? formatNumberGrouped(value, { digits, locale: 'zh-CN', empty: '--' })
    : '--';

const buildSeries = (bars: PlatformKLineBar[]): EnhancedBar[] => {
  const closes: number[] = [];
  return bars.map((bar) => {
    closes.push(bar.close);
    const ma5 = closes.length >= 5 ? mean(closes.slice(-5)) : null;
    let ma20: number | null = null;
    let bandUpper: number | null = null;
    let bandLower: number | null = null;
    if (closes.length >= 20) {
      const recent = closes.slice(-20);
      ma20 = mean(recent);
      const deviation = standardDeviation(recent, ma20);
      bandUpper = ma20 + deviation * 2;
      bandLower = ma20 - deviation * 2;
    }
    return { ...bar, ma5, ma20, bandUpper, bandLower };
  });
};

export const deriveTrendSwingSummary = (bars: PlatformKLineBar[]): TrendSwingSummary | null => {
  if (bars.length === 0) return null;
  const enhanced = buildSeries(bars);
  const latest = enhanced[enhanced.length - 1];
  const recent = enhanced.slice(-20);
  const support = Math.min(...recent.map((bar) => bar.low));
  const resistance = Math.max(...recent.map((bar) => bar.high));
  const latestClose = latest.close;
  const range = finite(latest.bandUpper) && finite(latest.bandLower)
    ? latest.bandUpper - latest.bandLower
    : 0;
  const swingPositionPct = range > 0
    ? clamp(((latestClose - latest.bandLower!) / range) * 100, 0, 100)
    : null;
  const downside = Math.max(0, latestClose - support);
  const upside = Math.max(0, resistance - latestClose);
  const riskReward = downside > 0 ? upside / downside : null;
  const amplitudePct = latestClose > 0
    ? ((latest.high - latest.low) / latestClose) * 100
    : null;

  let trendTone: TrendTone = 'flat';
  let trendLabel = '区间震荡';
  let trendDescription = '价格围绕中期均线整理，等待量价确认后再顺势参与。';
  if (finite(latest.ma5) && finite(latest.ma20) && latestClose >= latest.ma20 && latest.ma5 >= latest.ma20) {
    trendTone = 'up';
    trendLabel = '多头趋势';
    trendDescription = '价格位于 MA20 上方且 MA5 领先，波段结构仍由多头掌控。';
  } else if (finite(latest.ma5) && finite(latest.ma20) && latestClose < latest.ma20 && latest.ma5 < latest.ma20) {
    trendTone = 'down';
    trendLabel = '空头趋势';
    trendDescription = '价格与 MA5 均位于 MA20 下方，优先控制仓位并等待止跌确认。';
  }

  return {
    trendTone,
    trendLabel,
    trendDescription,
    latestClose,
    ma5: latest.ma5,
    ma20: latest.ma20,
    bandUpper: latest.bandUpper,
    bandLower: latest.bandLower,
    swingPositionPct,
    support,
    resistance,
    riskReward,
    amplitudePct,
  };
};

const linePath = (
  points: Array<{ x: number; y: number } | null>,
): string => {
  let path = '';
  let drawing = false;
  points.forEach((point) => {
    if (!point) {
      drawing = false;
      return;
    }
    path += `${drawing ? 'L' : 'M'}${point.x.toFixed(2)} ${point.y.toFixed(2)}`;
    drawing = true;
  });
  return path;
};

const tickIndexes = (count: number, tickCount = 5): number[] => {
  if (count <= 0) return [];
  if (count === 1) return [0];
  return Array.from({ length: tickCount }, (_, index) =>
    Math.round((index / (tickCount - 1)) * (count - 1)),
  ).filter((value, index, values) => values.indexOf(value) === index);
};

export const PlatformTrendSwingChart: React.FC<PlatformTrendSwingChartProps> = ({
  bars,
  height = 340,
  market = '',
  symbol = '',
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(760);
  const [hoverIndex, setHoverIndex] = useState<number | null>(null);
  const series = useMemo(() => buildSeries(bars), [bars]);

  useEffect(() => {
    const element = containerRef.current;
    if (!element) return;
    const updateWidth = () => setWidth(Math.max(300, Math.round(element.clientWidth || 760)));
    updateWidth();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(updateWidth);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const geometry = useMemo(() => {
    const left = 52;
    const right = 12;
    const top = 12;
    const volumeHeight = 58;
    const gap = 14;
    const bottom = 25;
    const mainBottom = Math.max(top + 100, height - bottom - volumeHeight - gap);
    const plotWidth = Math.max(180, width - left - right);
    const bandWidth = plotWidth / Math.max(1, series.length);
    const prices = series.flatMap((bar) => [
      bar.low,
      bar.high,
      bar.bandUpper,
      bar.bandLower,
    ]).filter(finite);
    const rawMinimum = prices.length > 0 ? Math.min(...prices) : 0;
    const rawMaximum = prices.length > 0 ? Math.max(...prices) : 1;
    const rawRange = Math.max(rawMaximum - rawMinimum, rawMaximum * 0.01, 0.01);
    const minimum = rawMinimum - rawRange * 0.08;
    const maximum = rawMaximum + rawRange * 0.08;
    const priceSpan = Math.max(maximum - minimum, 0.01);
    const volumeMaximum = Math.max(1, ...series.map((bar) => bar.volume || 0));
    const xAt = (index: number) => left + bandWidth * (index + 0.5);
    const yAt = (price: number) =>
      top + ((maximum - price) / priceSpan) * (mainBottom - top);
    const volumeTop = mainBottom + gap;
    const volumeBottom = height - bottom;
    const volumeYAt = (volume: number) =>
      volumeBottom - (Math.max(0, volume) / volumeMaximum) * (volumeBottom - volumeTop);
    return {
      left,
      right,
      top,
      bottom,
      mainBottom,
      plotWidth,
      bandWidth,
      minimum,
      maximum,
      volumeTop,
      volumeBottom,
      xAt,
      yAt,
      volumeYAt,
    };
  }, [height, series, width]);

  if (bars.length === 0) {
    return (
      <div
        ref={containerRef}
        className="flex items-center justify-center rounded-lg border border-dashed border-border/60 bg-background/25 text-sm text-muted-text"
        style={{ height }}
      >
        {uiText('auto.components.1742')}
      </div>
    );
  }

  const yTicks = Array.from({ length: 5 }, (_, index) =>
    geometry.maximum - ((geometry.maximum - geometry.minimum) * index) / 4,
  );
  const xTicks = tickIndexes(series.length);
  const hovered = hoverIndex === null ? null : series[hoverIndex];
  const ma5Path = linePath(series.map((bar) =>
    finite(bar.ma5) ? { x: geometry.xAt(series.indexOf(bar)), y: geometry.yAt(bar.ma5) } : null,
  ));
  const ma20Path = linePath(series.map((bar) =>
    finite(bar.ma20) ? { x: geometry.xAt(series.indexOf(bar)), y: geometry.yAt(bar.ma20) } : null,
  ));
  const upperPoints = series.map((bar, index) =>
    finite(bar.bandUpper) ? { x: geometry.xAt(index), y: geometry.yAt(bar.bandUpper) } : null,
  );
  const lowerPoints = series.map((bar, index) =>
    finite(bar.bandLower) ? { x: geometry.xAt(index), y: geometry.yAt(bar.bandLower) } : null,
  );
  const bandPath = (() => {
    const upper = upperPoints.filter((point) => point !== null);
    const lower = lowerPoints.filter((point) => point !== null);
    if (upper.length < 2 || lower.length < 2) return '';
    const upperText = upper.map((point, index) =>
      `${index === 0 ? 'M' : 'L'}${point.x.toFixed(2)} ${point.y.toFixed(2)}`,
    ).join('');
    const lowerText = [...lower].reverse().map((point) =>
      `L${point.x.toFixed(2)} ${point.y.toFixed(2)}`,
    ).join('');
    return `${upperText}${lowerText}Z`;
  })();
  const decimals = geometry.maximum >= 1000 ? 2 : geometry.maximum >= 10 ? 2 : 4;

  const handleMove = (event: React.MouseEvent<SVGRectElement>) => {
    const element = event.currentTarget;
    const bounds = element.getBoundingClientRect();
    const scale = width / Math.max(1, bounds.width);
    const svgX = (event.clientX - bounds.left) * scale;
    const index = clamp(
      Math.round((svgX - geometry.left - geometry.bandWidth / 2) / geometry.bandWidth),
      0,
      series.length - 1,
    );
    setHoverIndex(index);
  };

  return (
    <div ref={containerRef} className="relative w-full min-w-0 max-w-full overflow-hidden" style={{ height }}>
      <svg
        width="100%"
        height="100%"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`${market.toUpperCase()} ${symbol} 走势与波段图`}
        className="block"
      >
        <rect width={width} height={height} fill="transparent" />
        {yTicks.map((tick, index) => {
          const y = geometry.yAt(tick);
          return (
            <g key={`price-${index}`}>
              <line
                x1={geometry.left}
                x2={width - geometry.right}
                y1={y}
                y2={y}
                stroke="hsl(var(--border))"
                strokeWidth="0.7"
                strokeDasharray="4 5"
                opacity="0.72"
              />
              <text
                x={geometry.left - 7}
                y={y + 3}
                textAnchor="end"
                className="fill-muted-text"
                fontSize="10"
              >
                {priceText(tick, decimals)}
              </text>
            </g>
          );
        })}

        {bandPath ? (
          <path d={bandPath} fill={BAND_COLOR} opacity="0.08" />
        ) : null}

        {series.map((bar, index) => {
          const x = geometry.xAt(index);
          const candleWidth = clamp(geometry.bandWidth * 0.58, 1, 11);
          const highY = geometry.yAt(bar.high);
          const lowY = geometry.yAt(bar.low);
          const openY = geometry.yAt(bar.open);
          const closeY = geometry.yAt(bar.close);
          const bodyTop = Math.min(openY, closeY);
          const bodyHeight = Math.max(1, Math.abs(closeY - openY));
          const color = bar.close >= bar.open ? UP_COLOR : DOWN_COLOR;
          const volumeY = geometry.volumeYAt(bar.volume);
          return (
            <g key={`${bar.timestamp_utc}-${index}`}>
              <line
                x1={x}
                x2={x}
                y1={highY}
                y2={lowY}
                stroke={color}
                strokeWidth={clamp(geometry.bandWidth * 0.12, 0.7, 1.4)}
                opacity="0.92"
              />
              <rect
                x={x - candleWidth / 2}
                y={bodyTop}
                width={candleWidth}
                height={bodyHeight}
                fill={color}
                opacity="0.92"
              />
              <rect
                x={x - candleWidth / 2}
                y={volumeY}
                width={candleWidth}
                height={Math.max(0, geometry.volumeBottom - volumeY)}
                fill={color}
                opacity="0.24"
              />
              <title>
                {`${bar.trade_date} 开 ${priceText(bar.open, decimals)} 高 ${priceText(bar.high, decimals)} 低 ${priceText(bar.low, decimals)} 收 ${priceText(bar.close, decimals)}`}
              </title>
            </g>
          );
        })}

        <path d={ma5Path} fill="none" stroke={MA5_COLOR} strokeWidth="1.6" />
        <path d={ma20Path} fill="none" stroke={MA20_COLOR} strokeWidth="1.6" />
        <path
          d={linePath(upperPoints)}
          fill="none"
          stroke={BAND_COLOR}
          strokeWidth="1.1"
          strokeDasharray="5 4"
          opacity="0.9"
        />
        <path
          d={linePath(lowerPoints)}
          fill="none"
          stroke={BAND_COLOR}
          strokeWidth="1.1"
          strokeDasharray="5 4"
          opacity="0.9"
        />

        <line
          x1={geometry.left}
          x2={width - geometry.right}
          y1={geometry.volumeTop}
          y2={geometry.volumeTop}
          stroke="hsl(var(--border))"
          strokeWidth="0.8"
          opacity="0.7"
        />

        {xTicks.map((index) => {
          const x = geometry.xAt(index);
          return (
            <text
              key={`date-${index}`}
              x={x}
              y={height - 7}
              textAnchor="middle"
              className="fill-muted-text"
              fontSize="10"
            >
              {series[index]?.trade_date?.slice(5) ?? ''}
            </text>
          );
        })}

        {hovered && hoverIndex !== null ? (
          <line
            x1={geometry.xAt(hoverIndex)}
            x2={geometry.xAt(hoverIndex)}
            y1={geometry.top}
            y2={geometry.volumeBottom}
            stroke="hsl(var(--muted-foreground))"
            strokeWidth="0.8"
            strokeDasharray="3 4"
            opacity="0.65"
          />
        ) : null}

        <rect
          x={geometry.left}
          y={geometry.top}
          width={geometry.plotWidth}
          height={geometry.volumeBottom - geometry.top}
          fill="transparent"
          onMouseMove={handleMove}
          onMouseLeave={() => setHoverIndex(null)}
        />
      </svg>

      {hovered && hoverIndex !== null ? (
        <div
          className="pointer-events-none absolute top-2 z-10 w-[178px] rounded-lg border border-border/70 bg-card/95 p-2.5 text-[11px] shadow-soft-card backdrop-blur"
          style={{
            left: `${clamp((geometry.xAt(hoverIndex) / width) * 100, 0, 100)}%`,
            transform: hoverIndex > series.length * 0.68
              ? 'translateX(-100%)'
              : hoverIndex < series.length * 0.32
                ? 'translateX(0)'
                : 'translateX(-50%)',
          }}
        >
          <div className="font-medium text-foreground">{hovered.trade_date}</div>
          <div className="mt-1 grid grid-cols-2 gap-x-3 gap-y-0.5 text-muted-text">
            <span>{uiText('auto.components.1459')} <b className="font-mono font-medium text-foreground">{priceText(hovered.open, decimals)}</b></span>
            <span>{uiText('auto.components.268')} <b className="font-mono font-medium text-foreground">{priceText(hovered.high, decimals)}</b></span>
            <span>{uiText('auto.components.269')} <b className="font-mono font-medium text-foreground">{priceText(hovered.low, decimals)}</b></span>
            <span>{uiText('auto.components.284')} <b className="font-mono font-medium text-foreground">{priceText(hovered.close, decimals)}</b></span>
          </div>
          <div className="mt-1 border-t border-border/50 pt-1 text-muted-text">
            MA5 <span className="font-mono text-amber-500">{priceText(hovered.ma5, decimals)}</span>
            <span className="mx-1.5">·</span>
            MA20 <span className="font-mono text-violet-500">{priceText(hovered.ma20, decimals)}</span>
          </div>
        </div>
      ) : null}

      <div className="pointer-events-none absolute bottom-0 left-[52px] flex items-center gap-3 text-[10px] text-muted-text">
        <span className="flex items-center gap-1">
          <i className="h-0.5 w-3 bg-amber-500" /> MA5
        </span>
        <span className="flex items-center gap-1">
          <i className="h-0.5 w-3 bg-violet-500" /> MA20
        </span>
        <span className="flex items-center gap-1">
          <i className="h-0.5 w-3 border-t border-dashed border-sky-400" /> {uiText('auto.components.1743')}
        </span>
      </div>
    </div>
  );
};

export default PlatformTrendSwingChart;
