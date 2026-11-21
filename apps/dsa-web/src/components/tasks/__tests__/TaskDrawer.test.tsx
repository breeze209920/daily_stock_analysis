import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { TaskDrawer } from '../TaskDrawer';
import type { TaskInfo } from '../../../types/analysis';

vi.mock('../../../contexts/AuthContext', () => ({
  useOptionalAuth: () => ({
    platformEnabled: false,
    accessInfo: null,
  }),
}));

const baseTask: TaskInfo = {
  taskId: 'task-1',
  stockCode: '600519',
  stockName: '贵州茅台',
  status: 'processing',
  progress: 40,
  message: '正在抓取最新行情',
  reportType: 'detailed',
  createdAt: '2026-03-21T08:00:00Z',
};

describe('TaskDrawer', () => {
  it('renders nothing when isOpen is false', () => {
    render(
      <TaskDrawer isOpen={false} onClose={vi.fn()} tasks={[baseTask]} />
    );
    expect(screen.queryByText('任务控制面板')).not.toBeInTheDocument();
  });


  it('renders drawer header and active tasks when isOpen is true', () => {
    render(
      <TaskDrawer isOpen={true} onClose={vi.fn()} tasks={[baseTask]} />
    );
    expect(screen.getByText('任务控制面板')).toBeInTheDocument();
    expect(screen.getByText('1 个任务运行处理中')).toBeInTheDocument();
    expect(screen.getByText('贵州茅台')).toBeInTheDocument();
  });

  it('renders idle state message when there are no active tasks', () => {
    render(
      <TaskDrawer isOpen={true} onClose={vi.fn()} tasks={[]} />
    );
    expect(screen.getByText('队列处于空闲就绪状态')).toBeInTheDocument();
  });

  it('calls onClose when close button is clicked', () => {
    const onClose = vi.fn();
    render(
      <TaskDrawer isOpen={true} onClose={onClose} tasks={[baseTask]} />
    );
    const closeButtons = screen.getAllByRole('button', { name: /关闭/i });
    fireEvent.click(closeButtons[0]);
    expect(onClose).toHaveBeenCalled();
  });
});
