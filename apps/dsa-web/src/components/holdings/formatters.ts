/** 持仓相关数值格式化：四处面板共用，避免各写一套正负号/颜色口径。 */

export function fmtPct(value: number | null | undefined, digits = 2): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '--';
  return `${value > 0 ? '+' : ''}${value.toFixed(digits)}%`;
}

export function fmtPrice(value: number | null | undefined, digits = 2): string {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) return '--';
  return value.toFixed(digits);
}

export function fmtQty(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '--';
  return value.toLocaleString('zh-CN');
}

export function fmtCompactMoney(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '--';
  const abs = Math.abs(value);
  if (abs >= 100_000_000) return `${(value / 100_000_000).toFixed(2)}亿`;
  if (abs >= 10_000) return `${(value / 10_000).toFixed(2)}万`;
  return value.toFixed(2);
}

/** A 股习惯：涨用红（danger），跌用绿（success），平盘用中性 */
export function pctToneClass(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return 'text-muted-text';
  if (value > 0) return 'text-danger';
  if (value < 0) return 'text-success';
  return 'text-secondary-text';
}

export function alertToneClass(state: 'normal' | 'near' | 'breach'): string {
  if (state === 'breach') return 'text-danger';
  if (state === 'near') return 'text-warning';
  return 'text-muted-text';
}

export function alertRowClass(state: 'normal' | 'near' | 'breach'): string {
  if (state === 'breach') return 'bg-danger/10';
  if (state === 'near') return 'bg-warning/10';
  return '';
}
