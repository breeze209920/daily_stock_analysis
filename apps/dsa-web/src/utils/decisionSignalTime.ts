const TIMEZONE_OFFSET_PATTERN = /(?:Z|[+-]\d{2}:?\d{2})$/i;
const DATE_TIME_WITHOUT_TIMEZONE_PATTERN = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?$/;

export function parseDecisionSignalDate(value: string | null | undefined): Date | null {
  if (!value) return null;
  const trimmedValue = value.trim();
  if (!trimmedValue) return null;
  // 后端 DecisionSignal 的 created_at 为 UTC-naive ISO（isoformat() 无时区后缀），
  // 无时区后缀时按 UTC 解析，避免被当作本地时间产生 8 小时偏移。
  const normalizedValue = DATE_TIME_WITHOUT_TIMEZONE_PATTERN.test(trimmedValue) && !TIMEZONE_OFFSET_PATTERN.test(trimmedValue)
    ? `${trimmedValue}Z`
    : trimmedValue;
  const date = new Date(normalizedValue);
  return Number.isNaN(date.getTime()) ? null : date;
}
