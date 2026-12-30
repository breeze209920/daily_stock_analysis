import { render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  DATA_STALE_THRESHOLD_DAYS,
  DataFreshnessBadge,
  evaluateDataFreshness,
} from '../DataFreshnessBadge';

describe('DataFreshnessBadge · 统一数据时效与过期标识', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('数据日期距今超过阈值时判定为过期，阈值内不过期', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-29T12:00:00+08:00'));

    expect(evaluateDataFreshness('2026-12-29')).toEqual({ days: 0, stale: false });
    expect(evaluateDataFreshness('2026-12-26')).toEqual({
      days: DATA_STALE_THRESHOLD_DAYS,
      stale: false,
    });
    expect(evaluateDataFreshness('2026-12-25')).toEqual({
      days: DATA_STALE_THRESHOLD_DAYS + 1,
      stale: true,
    });
    expect(evaluateDataFreshness(null)).toEqual({ days: null, stale: false });
    expect(evaluateDataFreshness('not-a-date')).toEqual({ days: null, stale: false });
  });

  it('过期时渲染统一文案、tooltip 与可读状态，并透传 testId', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-29T12:00:00+08:00'));

    render(
      <DataFreshnessBadge date="2026-11-18" testId="demo-stale-badge" className="custom-stale" />,
    );

    const badge = screen.getByTestId('demo-stale-badge');
    expect(badge).toHaveTextContent('距今 41 天 · 过期');
    expect(badge).toHaveAttribute('role', 'status');
    expect(badge).toHaveAttribute('aria-label', '数据距今 41 天，已过期');
    expect(badge).toHaveAttribute(
      'data-tooltip',
      `数据日期 2026-11-18 距今 41 天，已过期（阈值 ${DATA_STALE_THRESHOLD_DAYS} 天）`,
    );
    expect(badge).toHaveClass('custom-stale');
  });

  it('日期带时间部分时按日期段判定；未过期或缺失时不渲染', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-12-29T12:00:00+08:00'));

    const { rerender } = render(<DataFreshnessBadge date="2026-12-29T09:31:00" />);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();

    rerender(<DataFreshnessBadge date={null} />);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();

    rerender(<DataFreshnessBadge date="2026-11-18T15:00:00" />);
    expect(screen.getByRole('status')).toHaveTextContent('距今 41 天 · 过期');
  });
});
