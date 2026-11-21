import { describe, expect, it } from 'vitest';
import {
  formatAmountScale,
  formatDateTimeIntl,
  formatLocalDateTime,
  formatNumber,
  formatNumberGrouped,
  formatRatioPercent,
  formatSizeBytes,
  getShanghaiHour,
} from '../format';

const HOUR_MIN = /\d{2}:\d{2}/;

describe('utils/format 公共格式化实现（语义快照）', () => {
  it('formatNumberGrouped：千分位 + 最多 digits 位小数 + 自定义空值', () => {
    expect(formatNumberGrouped(1234.5)).toBe('1,234.5');
    expect(formatNumberGrouped(1234.567, { digits: 2 })).toBe('1,234.57');
    expect(formatNumberGrouped(10, { digits: 2 })).toBe('10');
    expect(formatNumberGrouped(null)).toBe('--');
    expect(formatNumberGrouped(null, { empty: '-' })).toBe('-');
    expect(formatNumberGrouped(1234.5, { locale: 'en-US' })).toBe('1,234.5');
  });

  it('formatSizeBytes：B / KB / MB / GB 与空值占位', () => {
    expect(formatSizeBytes(512)).toBe('512 B');
    expect(formatSizeBytes(1536)).toBe('1.5 KB');
    expect(formatSizeBytes(1536 * 1024)).toBe('1.5 MB');
    expect(formatSizeBytes(1536 * 1024 * 1024)).toBe('1.50 GB');
    expect(formatSizeBytes(null)).toBe('—');
    expect(formatSizeBytes(null, '-')).toBe('-');
  });

  it('formatAmountScale：亿 / 万 / 原值，可控制空格与各量级小数位', () => {
    expect(formatAmountScale(123_456_789)).toBe('1.23亿');
    expect(formatAmountScale(123_456_789, { space: true })).toBe('1.23 亿');
    expect(formatAmountScale(12345)).toBe('1.23万');
    expect(formatAmountScale(12345, { smallDigits: 1 })).toBe('1.2万');
    expect(formatAmountScale(1234)).toBe('1234.00');
    expect(formatAmountScale(1234, { unitDigits: 0 })).toBe('1234');
    expect(formatAmountScale(null)).toBe('-');
    expect(formatAmountScale(null, { empty: '--' })).toBe('--');
  });

  it('formatRatioPercent：|值|≤1 视为比例（×100）', () => {
    expect(formatRatioPercent(0.5)).toBe('50%');
    expect(formatRatioPercent(-0.5)).toBe('-50%');
    expect(formatRatioPercent(12.3)).toBe('12%');
    expect(formatRatioPercent(null)).toBe('-');
  });

  it('formatNumber：原有默认行为不变，并支持自定义空值与后缀', () => {
    expect(formatNumber(10.556)).toBe('10.56');
    expect(formatNumber(10, 0)).toBe('10');
    expect(formatNumber(null)).toBe('-');
    expect(formatNumber(null, 2, { empty: '--' })).toBe('--');
    expect(formatNumber(12.3, 1, { suffix: '%' })).toBe('12.3%');
  });

  it('formatLocalDateTime / formatDateTimeIntl：空值、非法值透传，合法值含时分', () => {
    expect(formatLocalDateTime('2026-09-25T12:34:56+08:00', { locale: 'zh-CN', hour12: false })).toMatch(HOUR_MIN);
    expect(formatLocalDateTime(null)).toBe('--');
    expect(formatLocalDateTime('not-a-date')).toBe('not-a-date');
    expect(
      formatDateTimeIntl('2026-09-25T12:34:56+08:00', {
        locale: 'zh-CN',
        fields: { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' },
      }),
    ).toMatch(HOUR_MIN);
    expect(formatDateTimeIntl('', { empty: '—' })).toBe('—');
  });

  it('formatNumberGrouped 支持最少小数位（minDigits）', () => {
    expect(formatNumberGrouped(12, { minDigits: 1, digits: 2 })).toBe('12.0');
    expect(formatNumberGrouped(12.345, { minDigits: 1, digits: 2 })).toBe('12.35');
    expect(formatNumberGrouped(null, { minDigits: 1 })).toBe('--');
    // minDigits 大于 digits 时夹取到 digits，避免 Intl 抛错
    expect(formatNumberGrouped(12, { minDigits: 5, digits: 2 })).toBe('12.00');
  });

  it('getShanghaiHour 返回北京时间小时（0-23）', () => {
    // 2026-01-01T00:00:00Z = 北京时间 08:00
    expect(getShanghaiHour(new Date('2026-01-01T00:00:00Z'))).toBe(8);
    // 2026-01-01T16:30:00Z = 北京时间次日 00:30
    expect(getShanghaiHour(new Date('2026-01-01T16:30:00Z'))).toBe(0);
  });
});
