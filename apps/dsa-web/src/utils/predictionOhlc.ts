/**
 * 预测 / 实时 OHLC 的展示前校验与归一化。
 *
 * 为什么需要这一层：后端虽然已在出库前做过 tick 吸附、涨跌停裁剪与高低包络，
 * 但历史快照、盘中降级档、第三方行情仍可能把 `null` / `NaN` / `Infinity` /
 * 非正价格带到前端；直接 `toFixed()` 会渲染出 `NaN`、`--%` 甚至 `Infinity`。
 * 这里只做**可解释的最小修复**：
 *   · 非法值 → 置为 `null`，界面显示 `--`（不臆造价格）；
 *   · 高低价与开盘/收盘实体矛盾 → 收紧到能包住实体的最小极值（并标记异常）；
 *   · 相对昨收偏离超过阈值 → 只标记异常，不改写数值（避免把真实极端行情当脏数据删掉）。
 */

export type OhlcIssue =
  | 'invalid_value'
  | 'partial'
  | 'high_below_body'
  | 'low_above_body'
  | 'high_below_low'
  | 'out_of_band';

export interface OhlcInput {
  open?: unknown;
  high?: unknown;
  low?: unknown;
  close?: unknown;
}

export interface NormalizedOhlc {
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  issues: OhlcIssue[];
  /** 四价齐全（修复后），可用于「同口径」的百分比计算 */
  complete: boolean;
  /** 有任意价格，但存在非法值 / 顺序矛盾 / 偏离过大，界面应给出异常提示 */
  anomalous: boolean;
  /** 至少有一个有效价格（用于决定是否渲染该行） */
  hasAny: boolean;
}

/** 价格上限：超过即视为脏数据（任何正常标的都不可能到这个量级） */
export const MAX_PRICE = 1e9;

/** 预测价相对昨收的默认偏离阈值（%）：超过只标记、不裁剪 */
export const DEFAULT_MAX_DEVIATION_PCT = 60;

/** 把任意输入转成有限数字；空串 / null / NaN / Infinity 一律返回 null。 */
export function toFiniteNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null;
  const parsed = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/** 转成可展示的有效价格：有限、>0、且不超过 MAX_PRICE。 */
export function toFinitePrice(value: unknown): number | null {
  const parsed = toFiniteNumber(value);
  if (parsed === null || parsed <= 0 || parsed > MAX_PRICE) return null;
  return parsed;
}

/**
 * 归一化一组 OHLC。
 *
 * @param input 原始四价（可为 null/undefined/脏值）
 * @param prevClose 锚定昨收（用于偏离检测；无效时不检测）
 * @param options.maxDeviationPct 偏离阈值；<=0 表示关闭偏离检测（实时行情可关闭）
 */
export function normalizeOhlc(
  input: OhlcInput | null | undefined,
  prevClose?: unknown,
  options: { maxDeviationPct?: number } = {},
): NormalizedOhlc {
  const issues = new Set<OhlcIssue>();
  const read = (key: keyof OhlcInput): number | null => {
    const raw = input?.[key];
    const parsed = toFinitePrice(raw);
    if (parsed === null && raw !== null && raw !== undefined && raw !== '') {
      issues.add('invalid_value');
    }
    return parsed;
  };

  const open = read('open');
  let high = read('high');
  let low = read('low');
  const close = read('close');

  const present = [open, high, low, close].filter((value): value is number => value !== null);
  if (present.length > 0 && present.length < 4) issues.add('partial');

  // 高低价必须包住开盘/收盘实体；只做最小收紧，不改变其余价格。
  const bodyHigh = open !== null && close !== null ? Math.max(open, close) : (open ?? close);
  const bodyLow = open !== null && close !== null ? Math.min(open, close) : (open ?? close);
  if (high !== null && bodyHigh !== null && high < bodyHigh) {
    high = bodyHigh;
    issues.add('high_below_body');
  }
  if (low !== null && bodyLow !== null && low > bodyLow) {
    low = bodyLow;
    issues.add('low_above_body');
  }
  if (high !== null && low !== null && high < low) {
    const swapped = high;
    high = low;
    low = swapped;
    issues.add('high_below_low');
  }

  const maxDeviationPct = options.maxDeviationPct ?? DEFAULT_MAX_DEVIATION_PCT;
  const anchor = toFinitePrice(prevClose);
  if (anchor !== null && maxDeviationPct > 0) {
    for (const value of [open, high, low, close]) {
      if (value !== null && Math.abs(value / anchor - 1) * 100 > maxDeviationPct) {
        issues.add('out_of_band');
        break;
      }
    }
  }

  const complete = open !== null && high !== null && low !== null && close !== null;
  return {
    open,
    high,
    low,
    close,
    issues: Array.from(issues),
    complete,
    anomalous: issues.has('invalid_value')
      || issues.has('high_below_body')
      || issues.has('low_above_body')
      || issues.has('high_below_low')
      || issues.has('out_of_band'),
    hasAny: present.length > 0,
  };
}

/** LC（低→收）百分比：两端有效且满足 收 >= 低 时计算，否则返回 null。 */
export function lowToClosePct(low: unknown, close: unknown): number | null {
  const lowPrice = toFinitePrice(low);
  const closePrice = toFinitePrice(close);
  if (lowPrice === null || closePrice === null || closePrice < lowPrice) return null;
  const pct = (closePrice / lowPrice - 1) * 100;
  return Number.isFinite(pct) ? pct : null;
}

/** 相对昨收的涨跌幅（%）：两端有效时计算，否则返回 null。 */
export function changePctOf(price: unknown, prevClose: unknown): number | null {
  const priceValue = toFinitePrice(price);
  const base = toFinitePrice(prevClose);
  if (priceValue === null || base === null) return null;
  const pct = (priceValue / base - 1) * 100;
  return Number.isFinite(pct) ? pct : null;
}

/** 带符号百分比文案；缺失显示 --。 */
export function formatSignedPct(pct: number | null, digits = 2): string {
  if (pct === null || !Number.isFinite(pct)) return '--';
  return `${pct > 0 ? '+' : ''}${pct.toFixed(digits)}%`;
}

/** OHLC 异常的界面说明（Tooltip / 悬停文案）。 */
export const OHLC_ISSUE_LABELS: Record<OhlcIssue, string> = {
  invalid_value: '含无效价格（空值 / 非数 / 非正），该值已隐藏',
  partial: '四价字段不完整，缺失值显示 --',
  high_below_body: '最高价低于开盘/收盘实体，已收紧到实体上沿',
  low_above_body: '最低价高于开盘/收盘实体，已收紧到实体下沿',
  high_below_low: '最高价低于最低价，已交换为有效区间',
  out_of_band: '价格相对昨收偏离过大，疑似异常数据，请谨慎参考',
};

/** 把异常代码拼成一句可读说明（无异常返回空串）。 */
export function describeOhlcIssues(issues: OhlcIssue[]): string {
  const meaningful = issues.filter((issue) => issue !== 'partial');
  if (meaningful.length === 0) return '';
  return meaningful.map((issue) => OHLC_ISSUE_LABELS[issue]).join('；');
}
