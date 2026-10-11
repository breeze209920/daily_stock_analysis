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

  it('收起态浮标避让机器人：窄屏排在浮标栈最上方（16.75rem），lg 起回落至 13.5rem', () => {
    const { container } = render(
      <MemoryRouter>
        <TodayRecommendWidget />
      </MemoryRouter>,
    );

    const root = container.firstElementChild as HTMLElement;
    // 窄屏/移动端底部多出 DOCK 菜单栏，浮标需抬高到 16.75rem 避让；lg 起恢复 13.5rem
    expect(root.className).toContain('bottom-[calc(16.75rem+env(safe-area-inset-bottom))]');
    expect(root.className).toContain('lg:bottom-[calc(13.5rem+env(safe-area-inset-bottom))]');
    // 旧值 7.5rem 与机器人 7.75rem 只差 4px，两个 36px 圆钮会直接叠住，锁死不要再改回去
    expect(root.className).not.toContain('bottom-[calc(7.5rem+env(safe-area-inset-bottom))]');
  });
});
