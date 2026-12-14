/**
 * 分时走势 × 固定预测区间：把「今日实时走势」与「预测高低点」画在同一张缩略图上。
 *
 * 设计要点（对应卡片的口径纪律）：
 *   · 曲线 = 当前交易日的 1min 收盘序列；区间带 = **固定预测**的高低点；
 *   · 两者可能属于不同交易日（收盘后预测的是下一交易日）——所以两条标签各自带日期，
 *     由调用方传入，避免读者误以为"实时走势正在预测区间内运行"；
 *   · 纯 SVG + 固定 viewBox（0..100 × 0..40）+ non-scaling-stroke：
 *     不依赖图表库、在任意宽度下几何稳定，也便于测试断言。
 */
import React from 'react';
import { uiText } from '../../i18n/translate';

export interface IntradayPoint {
  /** 分时时间标签（'YYYY-MM-DD HH:MM' 或 'HH:MM'） */
  date: string;
  close?: number | null;
}

interface IntradayBandChartProps {
  points: IntradayPoint[];
  predictedHigh?: number | null;
  predictedLow?: number | null;
  /** 曲线口径标签，如「今日实时 10-15」 */
  pathLabel?: string;
  /** 区间口径标签，如「下一交易日预测区间 10-16」 */
  bandLabel?: string;
  className?: string;
}

const VIEW_W = 100;
const VIEW_H = 40;
const PAD_RATIO = 0.02;

const finite = (value?: number | null): value is number => (
  Number.isFinite(Number(value)) && Number(value) > 0
);

export const IntradayBandChart: React.FC<IntradayBandChartProps> = ({
  points,
  predictedHigh,
  predictedLow,
  pathLabel = '今日实时走势',
  bandLabel = '预测区间',
  className = '',
}) => {
  const closes = points.map((p) => p.close).filter(finite);
  if (closes.length < 2) {
    return (
      <div
        data-testid="intraday-band-chart-empty"
        className={`flex h-[52px] items-center justify-center rounded-md border border-dashed border-border/50 text-caption text-muted-text ${className}`}
      >
        {uiText('auto.components.213')}
      </div>
    );
  }

  const hasBand = finite(predictedHigh) && finite(predictedLow);
  const values = hasBand ? [...closes, predictedHigh, predictedLow] : closes;
  const rawMin = Math.min(...values);
  const rawMax = Math.max(...values);
  const span = Math.max(rawMax - rawMin, rawMax * 0.002, 1e-6);
  const yMin = rawMin - span * PAD_RATIO;
  const yMax = rawMax + span * PAD_RATIO;

  const toY = (value: number): number => (
    ((yMax - value) / (yMax - yMin)) * VIEW_H
  );
  const n = points.length;
  const toX = (index: number): number => (n <= 1 ? 0 : (index / (n - 1)) * VIEW_W);

  const coords = points.map((point, index) => (
    finite(point.close) ? { x: toX(index), y: toY(point.close) } : null
  ));
  const pathPoints = coords
    .filter((c): c is { x: number; y: number } => c != null)
    .map((c) => `${c.x.toFixed(2)},${c.y.toFixed(2)}`)
    .join(' ');
  const last = [...coords].reverse().find((c): c is { x: number; y: number } => c != null);
  const bandTop = hasBand ? toY(predictedHigh) : null;
  const bandBottom = hasBand ? toY(predictedLow) : null;
  const rising = closes[closes.length - 1] >= closes[0];

  return (
    <div data-testid="intraday-band-chart" className={`mt-2 ${className}`}>
      <div className="flex items-center justify-between text-microToken text-muted-text">
        <span>
          {pathLabel} <span className="font-mono">{closes[closes.length - 1].toFixed(2)}</span>
        </span>
        {hasBand ? (
          <span>
            {bandLabel}{' '}
            <span className="font-mono text-success">{predictedLow.toFixed(2)}</span>
            <span className="mx-0.5">~</span>
            <span className="font-mono text-danger">{predictedHigh.toFixed(2)}</span>
          </span>
        ) : null}
      </div>
      <svg
        className="mt-1 h-[52px] w-full"
        viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
        preserveAspectRatio="none"
        role="img"
        aria-label={`${pathLabel} 与 ${bandLabel}`}
      >
        {hasBand && bandTop != null && bandBottom != null ? (
          <>
            <rect
              data-testid="intraday-band-area"
              x={0}
              y={Math.min(bandTop, bandBottom)}
              width={VIEW_W}
              height={Math.abs(bandBottom - bandTop)}
              className="fill-primary/10"
            />
            {/* 预测上沿（红）/ 下沿（绿）：与卡片「最高 / 最低」同色系 */}
            <line
              data-testid="intraday-band-high"
              x1={0} x2={VIEW_W} y1={bandTop} y2={bandTop}
              className="stroke-danger/70"
              strokeWidth={1}
              strokeDasharray="3 2"
              vectorEffect="non-scaling-stroke"
            />
            <line
              data-testid="intraday-band-low"
              x1={0} x2={VIEW_W} y1={bandBottom} y2={bandBottom}
              className="stroke-success/70"
              strokeWidth={1}
              strokeDasharray="3 2"
              vectorEffect="non-scaling-stroke"
            />
          </>
        ) : null}
        <polyline
          data-testid="intraday-path"
          points={pathPoints}
          fill="none"
          className={rising ? 'stroke-danger' : 'stroke-success'}
          strokeWidth={1.5}
          vectorEffect="non-scaling-stroke"
          strokeLinejoin="round"
        />
        {last ? (
          <circle
            data-testid="intraday-last"
            cx={last.x}
            cy={last.y}
            r={1.6}
            className={rising ? 'fill-danger' : 'fill-success'}
            vectorEffect="non-scaling-stroke"
          />
        ) : null}
      </svg>
    </div>
  );
};

export default IntradayBandChart;
