import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { RobotFloatingWidget } from '../RobotFloatingWidget';
import { useCrawlerStore } from '../../../stores/crawlerStore';
import { useRobotStore } from '../../../stores/robotStore';
import { useSpiderSettingsStore } from '../../../stores/spiderSettingsStore';

vi.mock('../../../utils/wsClient', () => ({
  wsClient: {
    send: vi.fn(),
    subscribe: vi.fn(() => () => undefined),
  },
}));

describe('RobotFloatingWidget Crawl4AI control', () => {
  beforeEach(() => {
    useRobotStore.setState({ isWidgetVisible: true, widgetOpacity: 1 });
    useCrawlerStore.setState({ enabled: true, pageProgressByCode: {} });
    useSpiderSettingsStore.getState().resetConfig();
    window.localStorage.clear();
  });

  it('defaults to an opaque core panel', () => {
    render(<MemoryRouter><RobotFloatingWidget /></MemoryRouter>);

    expect(useRobotStore.getState().widgetOpacity).toBe(1);
    expect(screen.getByTestId('robot-core-widget').className).not.toContain('bg-white/95');
  });

  it('收起态移动端站位随蜘蛛显隐补位', () => {
    const { unmount } = render(<MemoryRouter><RobotFloatingWidget /></MemoryRouter>);
    // 蜘蛛可见时助手排横排第 2 位
    expect(screen.getByTestId('robot-core-widget').className).toContain('right-[4.75rem]');
    unmount();

    useCrawlerStore.setState({ enabled: false });
    render(<MemoryRouter><RobotFloatingWidget /></MemoryRouter>);
    // 蜘蛛关闭后顶到最右，横排不再留空
    expect(screen.getByTestId('robot-core-widget').className).toContain('right-6');
    expect(screen.getByTestId('robot-core-widget').className).not.toContain('right-[4.75rem]');
  });

  it('shows server-owned autonomous crawler status without a stop control', () => {
    render(<MemoryRouter><RobotFloatingWidget /></MemoryRouter>);

    fireEvent.click(screen.getByRole('button', { name: '打开甲乙智能助手浮窗' }));
    expect(screen.getByTestId('crawler-autonomous-status')).toHaveTextContent('自动运行');
    expect(screen.getByText('服务端无人值守运行中 · 页面仅订阅')).toBeInTheDocument();
    expect(screen.queryByRole('switch', { name: 'Crawl4AI 蜘蛛抓取开关' })).not.toBeInTheDocument();
  });

  it('owns the spider speed, sensitivity and heartbeat controls in the core debug panel', () => {
    render(<MemoryRouter><RobotFloatingWidget /></MemoryRouter>);

    fireEvent.click(screen.getByRole('button', { name: '打开甲乙智能助手浮窗' }));
    fireEvent.click(screen.getByRole('button', { name: '机器人核心调试' }));

    const speed = screen.getByLabelText('蜘蛛爬动速度');
    expect(screen.getByTestId('robot-core-debug-panel')).toBeInTheDocument();
    expect(screen.getByLabelText('蜘蛛抓取灵敏度')).toBeInTheDocument();
    expect(screen.getByLabelText('蜘蛛心跳频率')).toBeInTheDocument();
    expect(screen.getByTestId('robot-core-auto-status')).toHaveTextContent('自动遍历 0%');

    fireEvent.change(speed, { target: { value: '96' } });
    expect(useSpiderSettingsStore.getState().config.crawlSpeed).toBe(96);
  });
});

