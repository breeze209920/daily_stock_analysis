export interface OhlcRangeSource {
  open?: unknown;
  high?: unknown;
  low?: unknown;
  close?: unknown;
}

export interface OhlcRangeLine {
  key: 'high' | 'low';
  label: 'H' | 'L';
  price: number;
}

/**
 * Compact cards only need the predicted range envelope. Keeping this
 * selection pure prevents open/close or live-price lines from creeping back
 * into the chart and keeps each label tied to its source value.
 */
export function buildOhlcRangeLines(
  source: OhlcRangeSource | null | undefined,
): OhlcRangeLine[] {
  if (!source) return [];

  const lines: OhlcRangeLine[] = [];
  for (const [key, label] of [['high', 'H'], ['low', 'L']] as const) {
    const price = Number(source[key]);
    if (Number.isFinite(price) && price > 0) {
      lines.push({ key, label, price });
    }
  }
  return lines;
}

export interface ChartPriceRange {
  minValue: number;
  maxValue: number;
}

/**
 * 把预测 H/L 并入价格轴自动缩放区间。
 *
 * lightweight-charts 的 autoscale 只统计 series 数据，price line 不参与，
 * 所以预测 H/L 一旦超出 K 线自身的高低点，虚线连同轴标签会被推到可视区外。
 * 这里把 H/L 强制并入区间：越界时由图表自行压缩 K 线/分时的垂直跨度（收紧显示），
 * 保证 H/L 始终落在卡片 K 线图内，而不是被裁掉。
 */
export function mergeOhlcRangeIntoPriceRange(
  range: ChartPriceRange | null,
  source: OhlcRangeSource | null | undefined,
): ChartPriceRange | null {
  const prices = buildOhlcRangeLines(source).map((line) => line.price);
  if (prices.length === 0) return range;
  return {
    minValue: Math.min(range?.minValue ?? Number.POSITIVE_INFINITY, ...prices),
    maxValue: Math.max(range?.maxValue ?? Number.NEGATIVE_INFINITY, ...prices),
  };
}
