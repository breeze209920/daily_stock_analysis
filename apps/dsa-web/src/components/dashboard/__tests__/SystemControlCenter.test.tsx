import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { SystemControlCenter } from '../SystemControlCenter';

describe('SystemControlCenter', () => {
  it('renders system control center header with ready status when no active tasks', () => {
    render(<SystemControlCenter activeTaskCount={0} />);
    expect(screen.getByText('系统控制中心')).toBeInTheDocument();
    expect(screen.getByText('就绪')).toBeInTheDocument();
    expect(screen.getByText('运行配置')).toBeInTheDocument();
    expect(screen.getByText('任务面板')).toBeInTheDocument();
  });

  it('renders active task pill with task count when activeTaskCount > 0', () => {
    const onOpenTaskDrawer = vi.fn();
    render(
      <SystemControlCenter
        activeTaskCount={3}
        onOpenTaskDrawer={onOpenTaskDrawer}
      />
    );
    const taskPill = screen.getByText('3 任务运行');
    expect(taskPill).toBeInTheDocument();
    fireEvent.click(taskPill);
    expect(onOpenTaskDrawer).toHaveBeenCalled();
  });

  it('calls onRefreshAll when refresh button is clicked', () => {
    const onRefreshAll = vi.fn();
    render(<SystemControlCenter onRefreshAll={onRefreshAll} />);
    const refreshBtn = screen.getByLabelText('刷新大盘天气与任务状态');
    fireEvent.click(refreshBtn);
    expect(onRefreshAll).toHaveBeenCalled();
  });

  it('calls onNavigateWorkflows when 运行配置 is clicked', () => {
    const onNavigateWorkflows = vi.fn();
    render(<SystemControlCenter onNavigateWorkflows={onNavigateWorkflows} />);
    const configBtn = screen.getByText('运行配置');
    fireEvent.click(configBtn);
    expect(onNavigateWorkflows).toHaveBeenCalled();
  });
});
