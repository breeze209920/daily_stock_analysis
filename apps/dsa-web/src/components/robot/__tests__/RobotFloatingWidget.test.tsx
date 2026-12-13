import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { RobotFloatingWidget } from '../RobotFloatingWidget';
import { useRobotStore } from '../../../stores/robotStore';

vi.mock('../../../utils/wsClient', () => ({
  wsClient: {
    send: vi.fn(),
    subscribe: vi.fn(() => () => undefined),
  },
}));

describe('RobotFloatingWidget', () => {
  beforeEach(() => {
    useRobotStore.setState({ isWidgetVisible: true, widgetOpacity: 1 });
    window.localStorage.clear();
  });

  it('defaults to an opaque core panel', () => {
    render(<MemoryRouter><RobotFloatingWidget /></MemoryRouter>);

    expect(useRobotStore.getState().widgetOpacity).toBe(1);
    expect(screen.getByTestId('robot-core-widget').className).not.toContain('bg-white/95');
  });

  it('收起态移动端站位贴最右', () => {
    render(<MemoryRouter><RobotFloatingWidget /></MemoryRouter>);
    // 助手是横排最右一格
    expect(screen.getByTestId('robot-core-widget').className).toContain('right-6');
  });

  it('点击浮标可展开助手面板', () => {
    render(<MemoryRouter><RobotFloatingWidget /></MemoryRouter>);

    fireEvent.click(screen.getByRole('button', { name: '打开甲乙智能助手浮窗' }));
    expect(screen.queryByTestId('robot-core-debug-panel')).not.toBeInTheDocument();
  });
});
