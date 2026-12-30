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
export const formatNumber = (
  value: unknown,
  digits = 2,
  options: { empty?: string; suffix?: string } = {},
): string => {
  const { empty = '-', suffix = '' } = options;
  if (value == null || value === '' || Number.isNaN(Number(value))) {
    return empty;
  }
  return `${Number(value).toFixed(digits)}${suffix}`;
};

/** 百分比格式化：复用 formatNumberTrim，非空值时附加 '%'。 */
export const formatPercent = (value: number | null | undefined): string => {
  const number = formatNumberTrim(value);
  return number === '-' ? number : `${number}%`;
};

/**
 * 千分位数字：空值/非法值返回 empty；有效值按最多 digits 位小数（不补零）展示，可按 locale 本地化。
 * 语义快照：formatNumberGrouped(1234.5) → '1,234.5'；formatNumberGrouped(null) → '--'。
 */
export const formatNumberGrouped = (
  value: number | null | undefined,
  options: { digits?: number; minDigits?: number; locale?: string; empty?: string } = {},
): string => {
  const { digits = 2, minDigits = 0, locale = 'zh-CN', empty = '--' } = options;
  if (value === null || value === undefined || !Number.isFinite(value)) return empty;
  // Intl 要求 min <= max，这里做一次夹取，避免调用方写成 minDigits > digits 时抛错
  const min = Math.min(Math.max(0, minDigits), digits);
  return new Intl.NumberFormat(locale, { minimumFractionDigits: min, maximumFractionDigits: digits }).format(value);
};

/** 字节大小：B / KB(1 位) / MB(1 位) / GB(2 位)；空值返回 empty。 */
export const formatSizeBytes = (size: number | null, empty = '—'): string => {
  if (size == null) return empty;
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  if (size < 1024 * 1024 * 1024) return `${(size / 1024 / 1024).toFixed(1)} MB`;
  return `${(size / 1024 / 1024 / 1024).toFixed(2)} GB`;
};

/**
 * 金额缩放：≥1亿 → 亿，≥1万 → 万，否则原值。
 * space 控制单位前是否留空格；bigDigits/smallDigits/unitDigits 控制各量级小数位。
 */
export const formatAmountScale = (
  value: unknown,
  options: { empty?: string; space?: boolean; bigDigits?: number; smallDigits?: number; unitDigits?: number } = {},
): string => {
  const { empty = '-', space = false, bigDigits = 2, smallDigits = 2, unitDigits = 2 } = options;
  if (value == null || value === '' || Number.isNaN(Number(value))) return empty;
  const amount = Number(value);
  const gap = space ? ' ' : '';
  if (Math.abs(amount) >= 100_000_000) return `${(amount / 100_000_000).toFixed(bigDigits)}${gap}亿`;
  if (Math.abs(amount) >= 10_000) return `${(amount / 10_000).toFixed(smallDigits)}${gap}万`;
  return amount.toFixed(unitDigits);
};

/** 比例百分比：|值|≤1 视为小数并 ×100；空值返回 empty。 */
export const formatRatioPercent = (
  value: unknown,
  options: { empty?: string; digits?: number } = {},
): string => {
  const { empty = '-', digits = 0 } = options;
  if (value == null || value === '' || Number.isNaN(Number(value))) return empty;
  const num = Number(value);
  if (num > 1 || num < -1) return `${num.toFixed(digits)}%`;
  return `${(num * 100).toFixed(digits)}%`;
};

/** 本地时区时间：toLocaleString 口径；不传 locale 时沿用运行时的默认本地化（与直接调用一致）。 */
export const formatLocalDateTime = (
  value?: string | null,
  options: { locale?: string; hour12?: boolean; empty?: string } = {},
): string => {
  const { locale, hour12, empty = '--' } = options;
  if (!value) return empty;
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  if (locale === undefined) return parsed.toLocaleString();
  return parsed.toLocaleString(locale, { hour12: hour12 ?? false });
};

/** 按指定字段与 locale 格式化时间：各页展示口径不同，这里统一实现、把差异参数化。 */
export const formatDateTimeIntl = (
  value?: string | null,
  options: { locale?: string; fields?: Intl.DateTimeFormatOptions; empty?: string } = {},
): string => {
  const { locale = 'zh-CN', fields, empty = '-' } = options;
  if (!value) return empty;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat(locale, fields).format(date);
};

/**
 * 取指定时刻在 Asia/Shanghai 的小时数（0-23）。
 * 统一"怎么算北京时间小时"这件事：先用 en-GB 拿到 2 位小时文本再取数值，
 * 避免各处自己拼 Intl 选项导致口径不一致。
 */
export const getShanghaiHour = (date: Date = new Date()): number => {
  const hourText = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Shanghai',
    hour: '2-digit',
    hour12: false,
  }).format(date);
  return Number(hourText.slice(0, 2));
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

/**
 * 计算 YYYY-MM-DD（或带时间的 ISO 字符串）相对今日（Asia/Shanghai）的自然日差。
 * 口径统一：只按日期部分相减，忽略时刻与浏览器本地时区；空值/非法日期返回 null。
 * 未来日期返回负数，调用方自行决定是否展示。
 */
export const daysSinceShanghaiDate = (value?: string | null): number | null => {
  if (!value) return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value).trim());
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (!Number.isFinite(year) || !Number.isFinite(month) || !Number.isFinite(day)) return null;
  const target = Date.UTC(year, month - 1, day);
  const [todayYear, todayMonth, todayDay] = getTodayInShanghai().split('-').map(Number);
  const today = Date.UTC(todayYear, todayMonth - 1, todayDay);
  return Math.round((today - target) / 86_400_000);
};

export const formatReportType = (value?: string): string => {
  if (!value) return '—';
  if (value === 'simple') return '普通';
  if (value === 'detailed') return '标准';
  if (value === 'full') return '完整';
  if (value === 'brief') return '简版';
  if (value === 'market_review') return '大盘';
  return value;
};

/** 浏览器本地时区的 YYYY-MM-DD：收敛 holdings 三个弹窗/汇总栏重复的 todayStr 实现。 */
export const formatLocalToday = (date: Date = new Date()): string => {
  const year = date.getFullYear();
  const month = `${date.getMonth() + 1}`.padStart(2, '0');
  const day = `${date.getDate()}`.padStart(2, '0');
  return `${year}-${month}-${day}`;
};

/** 上海时区 HH:mm:ss（24 小时制），空值/非法值返回 '--'：收敛两处 timeOf 实现。 */
export const formatShanghaiTimeOfDay = (value?: string | null): string => {
  if (!value) return '--';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return '--';
  return parsed.toLocaleTimeString('zh-CN', {
    timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  });
};

/** 固定两位价格：收敛 DashboardOhlcForecastPanel / DashboardWeeklyReportPanel 的 price 实现。 */
export const formatFixedPrice = (value?: number | null): string => (
  value == null || !Number.isFinite(value) ? '--' : value.toFixed(2)
);

/** 带正号的两位百分比：收敛两处 pct 实现。 */
export const formatSignedPercentFixed = (value?: number | null): string => (
  value == null || !Number.isFinite(value) ? '--' : `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
);
