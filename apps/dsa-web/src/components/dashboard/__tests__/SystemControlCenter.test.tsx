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

  it('does not render the running-task pill here when activeTaskCount > 0', () => {
    // 2026-10-18：运行中任务胶囊上移到页眉快捷操作区之后，天气卡不再重复显示。
    render(<SystemControlCenter activeTaskCount={3} />);
    expect(screen.queryByText('3 任务运行')).not.toBeInTheDocument();
    expect(screen.queryByText('就绪')).not.toBeInTheDocument();
  });

  it('opens the task drawer from the 任务面板 button', () => {
    const onOpenTaskDrawer = vi.fn();
    render(<SystemControlCenter activeTaskCount={3} onOpenTaskDrawer={onOpenTaskDrawer} />);
    fireEvent.click(screen.getByText('任务面板'));
    expect(onOpenTaskDrawer).toHaveBeenCalled();
  });

  it('calls onRefreshAll when refresh button is clicked', () => {
    const onRefreshAll = vi.fn();
    render(<SystemControlCenter onRefreshAll={onRefreshAll} />);
    const refreshBtn = screen.getByLabelText('一键清理缓存');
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

  it('renders the market review entry in the same action group as 开盘前研判', () => {
    const onOpenMarketReview = vi.fn();
    render(
      <SystemControlCenter
        onOpenPreMarket={vi.fn()}
        preMarketActive={false}
        onOpenMarketReview={onOpenMarketReview}
        marketReviewActive
      />,
    );

    const entry = screen.getByTestId('system-control-market-review-entry');
    expect(entry).toHaveTextContent('大盘复盘');
    expect(entry).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(entry);
    expect(onOpenMarketReview).toHaveBeenCalled();
  });
});
