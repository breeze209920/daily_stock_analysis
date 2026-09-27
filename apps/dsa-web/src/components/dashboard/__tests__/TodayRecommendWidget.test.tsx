import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { TodayRecommendWidget } from '../TodayRecommendWidget';

const { getMock } = vi.hoisted(() => ({
  getMock: vi.fn(),
}));

vi.mock('../../../api/index', () => ({
  default: {
    get: getMock,
  },
}));

describe('TodayRecommendWidget', () => {
  beforeEach(() => {
    getMock.mockReset();
    getMock.mockResolvedValue({
      data: {
        market_overview: '',
        source: 'cache',
        stocks: [],
        risk_warning: '',
      },
    });
  });

  it('loads recommendations only after the user opens the widget', async () => {
    render(
      <MemoryRouter>
        <TodayRecommendWidget />
      </MemoryRouter>,
    );

    expect(getMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: '打开今日最佳买入推荐' }));

    await waitFor(() => {
      expect(getMock).toHaveBeenCalledWith('/api/v1/recommendation/daily', {
        params: { use_cache: true },
      });
    });
  });
});
