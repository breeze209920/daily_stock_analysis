import { render } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

const { createChartMock, addSeriesMock, removeMock } = vi.hoisted(() => ({
  createChartMock: vi.fn(),
  addSeriesMock: vi.fn(),
  removeMock: vi.fn(),
}));

vi.mock('lightweight-charts', () => ({
  createChart: createChartMock,
  ColorType: { Solid: 'solid' },
  AreaSeries: 'area-series',
}));

vi.mock('next-themes', () => ({
  useTheme: () => ({ resolvedTheme: 'dark' }),
}));

import { EquityCurveChart } from '../EquityCurveChart';

describe('EquityCurveChart', () => {
  it('creates chart with area series and data', () => {
    const chart = {
      addSeries: addSeriesMock,
      remove: removeMock,
      timeScale: () => ({ fitContent: vi.fn() }),
      applyOptions: vi.fn(),
    };
    createChartMock.mockReturnValue(chart);
    addSeriesMock.mockReturnValue({ setData: vi.fn(), applyOptions: vi.fn() });

    const data = [
      { date: '2026-08-01', value: 100 },
      { date: '2026-08-02', value: 105 },
    ];
    render(<EquityCurveChart data={data} height={200} />);

    expect(createChartMock).toHaveBeenCalledWith(
      expect.any(HTMLElement),
      expect.objectContaining({
        autoSize: true,
        layout: expect.objectContaining({ attributionLogo: false }),
      }),
    );
    expect(addSeriesMock).toHaveBeenCalledWith('area-series', expect.objectContaining({ lineColor: '#3b82f6' }));
    const container = document.querySelector('.relative.rounded-lg');
    expect(container).not.toBeNull();
    expect(container?.getAttribute('style')).toContain('height: 200px');
  });

  it('cleans up previous chart on re-render and unmount', () => {
    const chart = {
      addSeries: addSeriesMock,
      remove: removeMock,
      timeScale: () => ({ fitContent: vi.fn() }),
      applyOptions: vi.fn(),
    };
    createChartMock.mockReturnValue(chart);
    addSeriesMock.mockReturnValue({ setData: vi.fn(), applyOptions: vi.fn() });

    const { unmount, rerender } = render(<EquityCurveChart data={[{ date: 'd', value: 1 }]} />);
    rerender(<EquityCurveChart data={[{ date: 'd2', value: 2 }]} />);
    expect(removeMock).toHaveBeenCalledTimes(2);

    unmount();
    expect(removeMock).toHaveBeenCalledTimes(3);
  });
});
