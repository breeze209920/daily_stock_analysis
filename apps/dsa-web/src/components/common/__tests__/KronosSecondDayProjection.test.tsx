import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { KronosSecondDayProjection } from '../KronosSecondDayProjection';

describe('KronosSecondDayProjection', () => {
  it('labels the second future bar as a rolling extrapolation rather than a target-day forecast', () => {
    render(
      <KronosSecondDayProjection
        open={32.26}
        high={36.21}
        low={31.8}
        close={35.16}
        previousClose={33.26}
        targetDate="2026-10-23"
        anchorDate="2026-10-21"
        generatedAt="2026-10-22T00:56:00+08:00"
        marketPhase="premarket"
      />,
    );

    const panel = screen.getByTestId('kronos-second-day-projection');
    expect(panel).toHaveTextContent('下下交易日预测 OHLC');
    expect(panel).toHaveTextContent('2026-10-23');
    expect(panel).toHaveTextContent('10/22 00:56');
    expect(panel).toHaveTextContent('盘前');
    expect(panel).toHaveTextContent('锚定 2026-10-21 收盘');
    expect(panel).toHaveTextContent('非目标日当天预测');
    expect(panel).toHaveTextContent('不是在 2026-10-23 当天生成的当时预测');
    expect(panel).toHaveTextContent('基准=本日预测开盘(0%)');
    expect(panel).toHaveTextContent('0.00%');
    expect(panel).toHaveTextContent('-1.43%');
    expect(panel).toHaveTextContent('+8.99%');
    expect(panel).not.toHaveTextContent('上一预测交易日收盘');
  });
});
