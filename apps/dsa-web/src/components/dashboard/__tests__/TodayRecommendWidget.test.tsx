import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { TodayRecommendWidget } from '../TodayRecommendWidget';
import { useCrawlerStore } from '../../../stores/crawlerStore';
import { useRobotStore } from '../../../stores/robotStore';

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
    useCrawlerStore.setState({ enabled: true });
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

  it('收起态浮标：移动端并入底部横排（right 11.25rem），lg 起回到右侧竖列 13.5rem', () => {
    const { container } = render(
      <MemoryRouter>
        <TodayRecommendWidget />
      </MemoryRouter>,
    );

    const root = container.firstElementChild as HTMLElement;
    // 移动端与其它浮标同排贴底，避免竖排抬高后压住首屏天气面板
    expect(root.className).toContain('right-[11.25rem]');
    expect(root.className).toContain('bottom-[calc(4.5rem+env(safe-area-inset-bottom))]');
    // lg 起恢复右侧竖列，位于权重浮标上方 13.5rem
    expect(root.className).toContain('lg:right-6');
    expect(root.className).toContain('lg:bottom-[calc(13.5rem+env(safe-area-inset-bottom))]');
    // 旧值 7.5rem 与机器人 7.75rem 只差 4px，两个 36px 圆钮会直接叠住，锁死不要再改回去
    expect(root.className).not.toContain('bottom-[calc(7.5rem+env(safe-area-inset-bottom))]');
  });

  it('蜘蛛或助手浮标关闭时右移补位，横排不再留空', () => {
    useCrawlerStore.setState({ enabled: false });
    const { container, unmount } = render(
      <MemoryRouter>
        <TodayRecommendWidget />
      </MemoryRouter>,
    );
    const root = container.firstElementChild as HTMLElement;
    // 蜘蛛关闭：右侧只剩权重一格可见 → 8rem
    expect(root.className).toContain('right-[8rem]');
    expect(root.className).not.toContain('right-[11.25rem]');
    unmount();

    useRobotStore.setState({ isWidgetVisible: false });
    const { container: second } = render(
      <MemoryRouter>
        <TodayRecommendWidget />
      </MemoryRouter>,
    );
    const root2 = second.firstElementChild as HTMLElement;
    // 蜘蛛与助手都关闭：右侧只剩权重 → 4.75rem
    expect(root2.className).toContain('right-[4.75rem]');
  });
});
