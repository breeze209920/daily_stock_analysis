/**
 * 实时价触及预测高/低位（H/L）的判定逻辑。
 *
 * 背景：榜单每行带次日预测四价（open/high/low/close），其中 H=预测最高、L=预测最低。
 * 用户希望「实时价达到 HL 位时闪烁该行」——H 红闪（可能见顶/减仓）、L 绿闪（可能见底/关注）。
 *
 * 设计要点：
 * 1. 【日期对齐是硬前置】预测是「下一交易日」的，实时行情可能是「上一交易日」收盘价。
 *    只有 forecastDate === quoteDate（同一交易日）才允许闪烁，否则一律不闪——
 *    绝不拿上个交易日的实时价去比对下一交易日的预测（2026-12-12 用户反馈 BUG）。
 * 2. 价格几乎不会精确等于预测 H/L，故用**相对容差带**判定「触及」：
 *    gap ≤ tolerance 即视为达到（含突破）。容差按价格自身比例，天然适配高价/低价股。
 * 3. gap 定义：`距H = (H - 现价) / H`，`距L = (现价 - L) / L`，
 *    为正表示还差多少、≤0 表示已突破，读起来直观。
 * 4. 同时落在 H/L 容差带（H≈L 的窄幅票）时取更近的一侧，避免两边都闪。
 * 5. 无现价 / 无预测 H/L / 非法数字 / 日期缺失或不一致 → level=null（静默降级，不伪造提醒）。
 */

import { touchGapPct } from './monitorCaliber';

export type OhlcTouchLevel = 'high' | 'low' | null;

/** 默认容差：0.3%。A 股常见波动下既不会被日常抖动误触发，也能在真正接近时提醒。 */
export const OHLC_TOUCH_TOLERANCE_PCT = 0.3;

export interface OhlcTouchEval {
  /** 触及方向：high=H 红闪，low=L 绿闪，null=未触及 */
  level: OhlcTouchLevel;
  /** 现价距预测高点的百分比：正=还差这么多、<=0=已突破 */
  gapToHighPct: number | null;
  /** 现价距预测低点的百分比：正=还差这么多、<=0=已跌破 */
  gapToLowPct: number | null;
  /** 本次判定生效的容差百分比 */
  tolerancePct: number;
  /** 预测与行情是否同一交易日——只有为 true 时才可能闪烁 */
  dateAligned: boolean;
  /** 归一化后的预测目标日（YYYY-MM-DD），缺失为 null */
  forecastDate: string | null;
  /** 归一化后的行情交易日（YYYY-MM-DD），缺失为 null */
  quoteDate: string | null;
}

function validPositive(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0;
}

/**
 * 把日期归一化为 YYYY-MM-DD，兼容 ISO 时间戳（如 2026-10-19T09:30:00+08:00）。
 * 无法解析 / 非法日期返回 null——宁可不闪，也不拿不确定的日期去对齐。
 */
export function normalizeTradeDate(value: string | null | undefined): string | null {
  if (typeof value !== 'string') return null;
  const day = value.trim().slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return null;
  // 排除 2026-13-40 这类格式合法但日期非法的脏数据
  const [y, m, d] = day.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== m - 1 || dt.getUTCDate() !== d) return null;
  return day;
}

/**
 * 判定实时价是否触及预测高/低位（仅在预测日与行情日对齐时）。
 *
 * @param price        实时现价（无有效行情时传 null）
 * @param high         预测最高 H
 * @param low          预测最低 L
 * @param tolerancePct 容差百分比，默认 0.3
 * @param forecastDate 预测目标交易日（FourPriceRankItem.targetDate）
 * @param quoteDate    实时行情所属交易日（优先 RealtimeQuote.tradeDate，兜底 updatedAt）
 */
export function evaluateOhlcTouch(
  price: number | null | undefined,
  high: number | null | undefined,
  low: number | null | undefined,
  tolerancePct: number = OHLC_TOUCH_TOLERANCE_PCT,
  forecastDate?: string | null,
  quoteDate?: string | null,
): OhlcTouchEval {
  const tol = validPositive(tolerancePct) ? tolerancePct : OHLC_TOUCH_TOLERANCE_PCT;
  const fDate = normalizeTradeDate(forecastDate);
  const qDate = normalizeTradeDate(quoteDate);
  const dateAligned = fDate != null && qDate != null && fDate === qDate;

  // 统一走 monitorCaliber 的唯一 gap 实现，口径与「口径对齐」说明保持一致。
  const gapToHighPct = validPositive(price) && validPositive(high) ? touchGapPct(price, high, 'high') : null;
  const gapToLowPct = validPositive(price) && validPositive(low) ? touchGapPct(price, low, 'low') : null;

  let level: OhlcTouchLevel = null;
  if (dateAligned) {
    const touchHigh = gapToHighPct != null && gapToHighPct <= tol;
    const touchLow = gapToLowPct != null && gapToLowPct <= tol;
    if (touchHigh && touchLow) {
      // 窄幅票同时落在两条带内：取更近的一侧（gap 更小，含负值更深者）
      level = (gapToHighPct as number) <= (gapToLowPct as number) ? 'high' : 'low';
    } else if (touchHigh) {
      level = 'high';
    } else if (touchLow) {
      level = 'low';
    }
  }

  return { level, gapToHighPct, gapToLowPct, tolerancePct: tol, dateAligned, forecastDate: fDate, quoteDate: qDate };
}

/** 触高红闪 / 触低绿闪的样式类（供榜单行复用，保证判定与样式一一对应） */
export function ohlcTouchClass(level: OhlcTouchLevel): string {
  return level === 'high' ? 'ohlc-touch-high' : level === 'low' ? 'ohlc-touch-low' : '';
}
