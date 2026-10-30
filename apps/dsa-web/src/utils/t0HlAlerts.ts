/**
 * T+0 盯盘「预测 H/L 触及」提醒的判定与本地日志。
 *
 * 阈值口径固定为「下一交易日固定预测四价」的 H/L（生成后不变），
 * 实时价只作为对照值；触及即触发，不做容差带（容差带属于多股盯盘的视觉提示口径）。
 */

export type T0HlTone = 'high' | 'low';

export interface T0HlHit {
  code: string;
  name: string;
  tone: T0HlTone;
  /** 预测 H/L 阈值 */
  threshold: number;
  /** 触发时的实时价 */
  price: number;
  /** 触发时间（epoch ms） */
  time: number;
  /** 该预测对应的目标交易日 */
  targetDate: string | null;
}

export interface T0HlAlert extends T0HlHit {
  id: string;
}

interface T0HlPredictionLike {
  high?: number | null;
  low?: number | null;
  targetDate?: string | null;
}

function finite(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

/**
 * 实时价是否触及预测 H/L。
 * - H 优先（同一价位不可能同时触发 L）；
 * - 缺价、预测缺失或 high < low 时返回 null，避免脏数据误报。
 */
export function evaluateT0HlHit(
  price: number | null | undefined,
  prediction: T0HlPredictionLike | null | undefined,
): { tone: T0HlTone; threshold: number } | null {
  const current = finite(price);
  const high = finite(prediction?.high);
  const low = finite(prediction?.low);
  if (current == null || current <= 0) return null;
  if (high == null || low == null || high <= 0 || low <= 0 || high < low) return null;
  if (current >= high) return { tone: 'high', threshold: high };
  if (current <= low) return { tone: 'low', threshold: low };
  return null;
}

/** 统一以「剥离交易所前后缀」的裸码为 key，与 T0 盯盘池一致。 */
export function normalizeT0HlCode(code: string): string {
  return code.toUpperCase().replace(/^(SH|SZ|HK|BJ)(?=\d)/, '').replace(/\.(SH|SZ|HK|BJ)$/, '');
}

const T0_HL_LOG_KEY = 'dsa.t0.hlAlertLog';
const T0_HL_LOG_LIMIT = 300;

/** 读取盯盘日志（新→旧）；损坏或不可用时返回空数组，不影响提醒主流程。 */
export function loadT0HlAlertLog(): T0HlHit[] {
  try {
    const raw = window.localStorage.getItem(T0_HL_LOG_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((entry): entry is T0HlHit => (
      entry != null
      && typeof entry.code === 'string'
      && (entry.tone === 'high' || entry.tone === 'low')
      && typeof entry.threshold === 'number'
      && typeof entry.price === 'number'
      && typeof entry.time === 'number'
    ));
  } catch {
    return [];
  }
}

/** 追加触发记录并持久化，返回合并后的日志（新→旧，容量上限 300 条）。 */
export function appendT0HlAlertLog(entries: T0HlHit[]): T0HlHit[] {
  if (entries.length === 0) return loadT0HlAlertLog();
  const merged = [...entries, ...loadT0HlAlertLog()].slice(0, T0_HL_LOG_LIMIT);
  try {
    window.localStorage.setItem(T0_HL_LOG_KEY, JSON.stringify(merged));
  } catch {
    /* 隐私模式 / 配额不足：仅丢失持久化，不影响本次提醒 */
  }
  return merged;
}
