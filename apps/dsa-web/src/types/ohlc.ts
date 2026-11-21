/**
 * OHLC 标准数据契约（前端唯一真源）。
 *
 * 产品口径：所有涉及行情的业务输出（K 线接口、爬虫产物、推理中枢推送）在进入
 * UI 前都必须收敛成同一份「日期 + 开高低收 + 量」结构，避免各模块各自解释字段。
 */
export interface OhlcBar {
  /** 交易日 YYYY-MM-DD；实时/无日期时可为空字符串 */
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface OhlcSummary {
  open: number;
  high: number;
  low: number;
  close: number;
  /** 相对前一交易日收盘的涨跌幅（%），没有前值时返回 0 */
  changePct: number;
}

function toNumber(value: unknown): number | null {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null;
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

/**
 * 宽松归一：接受 date/trade_date/timestamp、open/Open 等常见命名，
 * 缺任一四价字段直接丢弃该根（不伪造价格）。
 */
export function normalizeOhlcBars(raw: unknown): OhlcBar[] {
  if (!Array.isArray(raw)) return [];
  const bars: OhlcBar[] = [];
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue;
    const record = item as Record<string, unknown>;
    const open = toNumber(record.open);
    const high = toNumber(record.high);
    const low = toNumber(record.low);
    const close = toNumber(record.close);
    if (open === null || high === null || low === null || close === null) continue;
    const date = String(
      record.date ?? record.trade_date ?? record.tradeDate ?? record.timestamp ?? '',
    ).slice(0, 10);
    bars.push({
      date,
      open,
      high,
      low,
      close,
      volume: toNumber(record.volume) ?? 0,
    });
  }
  return bars;
}

/** 取最后一根作为当前 OHLC，并给出相对前一根的涨跌幅。 */
export function summarizeOhlc(bars: OhlcBar[]): OhlcSummary | null {
  if (bars.length === 0) return null;
  const last = bars[bars.length - 1];
  const previous = bars.length > 1 ? bars[bars.length - 2].close : 0;
  return {
    open: last.open,
    high: last.high,
    low: last.low,
    close: last.close,
    changePct: previous ? ((last.close - previous) / previous) * 100 : 0,
  };
}

export function formatOhlc(summary: OhlcSummary | null): string {
  if (!summary) return 'O --  H --  L --  C --';
  return `O ${summary.open.toFixed(2)}  H ${summary.high.toFixed(2)}  L ${summary.low.toFixed(2)}  C ${summary.close.toFixed(2)}`;
}
