export const formatDateTime = (value?: string | null): string => {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;

  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: 'Asia/Shanghai',
  }).format(date);
};

export const formatDate = (value?: string): string => {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;

  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    timeZone: 'Asia/Shanghai',
  }).format(date);
};

/**
 * 格式化数字：空值/非法值返回 '-'；有效值保留 2 位小数并去除尾随零。
 * 语义快照：null/undefined/NaN/±Infinity → '-'; 10 → '10'; 10.5 → '10.5'; 10.55 → '10.55'。
 */
export const formatNumberTrim = (value: number | null | undefined): string => {
  if (value === null || value === undefined || !Number.isFinite(value)) return '-';
  return Number(value).toFixed(2).replace(/\.?0+$/, '');
};

/**
 * 通用数字格式化：空值/非数字返回 '-'；有效值按 digits 保留小数位（保留尾零）。
 * 语义快照：null/''/NaN → '-'; formatNumber(10.556) → '10.56'; formatNumber(10, 0) → '10'。
 */
export const formatNumber = (value: unknown, digits = 2): string => {
  if (value == null || value === '' || Number.isNaN(Number(value))) {
    return '-';
  }
  return Number(value).toFixed(digits);
};

/** 百分比格式化：复用 formatNumberTrim，非空值时附加 '%'。 */
export const formatPercent = (value: number | null | undefined): string => {
  const number = formatNumberTrim(value);
  return number === '-' ? number : `${number}%`;
};

/** 置信度格式化：|值|<=1 视为小数（自动 ×100），统一走 formatPercent。 */
export const formatConfidence = (value: number | null | undefined): string => {
  const number = formatNumberTrim(value);
  if (number === '-') return number;
  const normalized = Math.abs(value!) <= 1 ? value! * 100 : value!;
  return formatPercent(normalized);
};

export const toDateInputValue = (date: Date): string => {
  const year = date.getFullYear();
  const month = `${date.getMonth() + 1}`.padStart(2, '0');
  const day = `${date.getDate()}`.padStart(2, '0');
  return `${year}-${month}-${day}`;
};

/**
 * Returns the date N days ago as YYYY-MM-DD in Asia/Shanghai timezone.
 * Consistent with getTodayInShanghai() so both ends of the date range
 * are expressed in the same timezone as the backend.
 */
export const getRecentStartDate = (days: number): string => {
  const date = new Date();
  date.setDate(date.getDate() - days);
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' }).format(date);
};

/**
 * Returns today's date as YYYY-MM-DD in Asia/Shanghai timezone.
 * Use this instead of browser-local date to stay consistent with the backend,
 * which stores and filters timestamps in server local time (Asia/Shanghai).
 */
export const getTodayInShanghai = (): string =>
  new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' }).format(new Date());

export const formatReportType = (value?: string): string => {
  if (!value) return '—';
  if (value === 'simple') return '普通';
  if (value === 'detailed') return '标准';
  if (value === 'full') return '完整';
  if (value === 'brief') return '简版';
  if (value === 'market_review') return '大盘';
  return value;
};
