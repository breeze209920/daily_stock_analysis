import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { TodayRecommendWidget } from '../TodayRecommendWidget';
import { SidebarQuickActions } from '../../layout/SidebarQuickActions';
import { useRobotStore } from '../../../stores/robotStore';
import { setFloatingWidgetExpanded } from '../../../utils/floatingWidgetBus';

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
    (['today', 'weight', 'robot'] as const).forEach((slot) => setFloatingWidgetExpanded(slot, false));
    getMock.mockReset();
    useRobotStore.setState({ isWidgetVisible: true });
    getMock.mockResolvedValue({
      data: {
        market_overview: '',
        source: 'cache',
        stocks: [],
        risk_warning: '',
      },
    });
  });

  it('loads recommendations only after the user opens the widget from the left sidebar', async () => {
    render(
      <MemoryRouter>
        <SidebarQuickActions />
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

  it('收起态不渲染任何悬浮球，展开面板锚定左侧导航栏（widget-panel-left）', async () => {
    const { container } = render(
      <MemoryRouter>
        <SidebarQuickActions />
        <TodayRecommendWidget />
      </MemoryRouter>,
    );

    // 收起态：今日优选不输出 fixed 浮球
    expect(container.querySelector('.fixed')).toBeNull();

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '打开今日最佳买入推荐' }));
    });

    const panel = container.querySelector('.widget-panel-left') as HTMLElement;
    expect(panel).toBeInTheDocument();
    expect(panel.className).not.toContain('lg:right-6');
    expect(screen.getByRole('button', { name: '打开今日最佳买入推荐' })).toHaveAttribute('aria-expanded', 'true');
  });
});
