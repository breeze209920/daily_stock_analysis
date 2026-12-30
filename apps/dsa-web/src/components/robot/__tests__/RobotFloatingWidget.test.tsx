import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { RobotFloatingWidget } from '../RobotFloatingWidget';
import { SidebarQuickActions } from '../../layout/SidebarQuickActions';
import { useRobotStore } from '../../../stores/robotStore';
import { setFloatingWidgetExpanded } from '../../../utils/floatingWidgetBus';

vi.mock('../../../utils/wsClient', () => ({
  wsClient: {
    send: vi.fn(),
    subscribe: vi.fn(() => () => undefined),
  },
}));

describe('RobotFloatingWidget', () => {
  beforeEach(() => {
    (['today', 'weight', 'robot'] as const).forEach((slot) => setFloatingWidgetExpanded(slot, false));
    useRobotStore.setState({ isWidgetVisible: true, widgetOpacity: 1 });
    window.localStorage.clear();
  });

  it('defaults to an opaque core panel once opened from the sidebar', () => {
    render(
      <MemoryRouter>
        <SidebarQuickActions />
        <RobotFloatingWidget />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: '打开甲乙智能助手浮窗' }));

    expect(useRobotStore.getState().widgetOpacity).toBe(1);
    expect(screen.getByTestId('robot-core-widget').className).not.toContain('bg-white/95');
    expect(screen.getByTestId('robot-core-widget')).toHaveClass('widget-panel-left');
  });

  it('收起态不渲染悬浮球，入口位于左侧导航栏', () => {
    render(
      <MemoryRouter>
        <SidebarQuickActions />
        <RobotFloatingWidget />
      </MemoryRouter>,
    );

    expect(screen.queryByTestId('robot-core-widget')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '打开甲乙智能助手浮窗' })).toBeInTheDocument();
  });

  it('点击侧栏按钮可展开助手面板，再次点击收起', () => {
    render(
      <MemoryRouter>
        <SidebarQuickActions />
        <RobotFloatingWidget />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: '打开甲乙智能助手浮窗' }));
    expect(screen.getByTestId('robot-core-widget')).toBeInTheDocument();
    expect(screen.queryByTestId('robot-core-debug-panel')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '打开甲乙智能助手浮窗' }));
    expect(screen.queryByTestId('robot-core-widget')).not.toBeInTheDocument();
  });
});
