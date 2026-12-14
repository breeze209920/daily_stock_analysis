import type { UiLanguage } from '../i18n/uiText';
import { formatDateTimeIntl } from './format';

const DECISION_SIGNAL_LOCALE: Record<UiLanguage, string> = {
  zh: 'zh-CN',
  en: 'en-US',
};

/** 决策信号时间展示：收敛 Display / Timeline 两处重复的解析 + 本地化实现。 */
export function formatDecisionSignalDateTime(
  value: string | null | undefined,
  language: UiLanguage,
): string {
  const date = parseDecisionSignalDate(value);
  if (!date) return '-';
  return formatDateTimeIntl(date.toISOString(), {
    locale: DECISION_SIGNAL_LOCALE[language],
    fields: { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' },
    empty: '-',
  });
}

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
