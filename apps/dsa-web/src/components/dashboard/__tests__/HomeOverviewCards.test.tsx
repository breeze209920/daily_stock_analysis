import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import { HomeOverviewCards } from '../HomeOverviewCards';

const baseProps = {
  market: { score: 62.4, trend: '偏多', history: [40, 45, 52, 48, 58, 62] },
  watchlist: { total: 12, analyzedToday: 8 },
  signals: { total: 5, topPick: { code: '600519', name: '贵州茅台' } },
  tasks: { running: 2, failed: 0 },
};

describe('HomeOverviewCards', () => {
  it('渲染四张卡片', () => {
    render(<HomeOverviewCards {...baseProps} onOpenModule={() => {}} />);
    expect(screen.getAllByRole('button')).toHaveLength(4);
    for (const title of ['指数速览', '自选持仓', '今日信号', '任务预警']) {
      expect(screen.getByText(title)).not.toBeNull();
    }
  });

  it('点卡片带上对应模块 id 回调', () => {
    const onOpenModule = vi.fn();
    render(<HomeOverviewCards {...baseProps} onOpenModule={onOpenModule} />);
    fireEvent.click(screen.getByTestId('home-overview-card-pre-market'));
    expect(onOpenModule).toHaveBeenCalledWith('pre-market');
    fireEvent.click(screen.getByTestId('home-overview-card-tasks'));
    expect(onOpenModule).toHaveBeenLastCalledWith('tasks');
  });

  it('提供任务抽屉回调时，点任务预警卡打开抽屉而不是打开不存在的 tasks 模块', () => {
    const onOpenModule = vi.fn();
    const onOpenTaskDrawer = vi.fn();
    render(
      <HomeOverviewCards
        {...baseProps}
        onOpenModule={onOpenModule}
        onOpenTaskDrawer={onOpenTaskDrawer}
      />,
    );
    fireEvent.click(screen.getByTestId('home-overview-card-tasks'));
    expect(onOpenTaskDrawer).toHaveBeenCalledTimes(1);
    expect(onOpenModule).not.toHaveBeenCalled();
  });

  it('指数分数保留一位小数，趋势文案拼进副信息', () => {
    render(<HomeOverviewCards {...baseProps} onOpenModule={() => {}} />);
    expect(screen.getByText('62.4')).not.toBeNull();
    expect(screen.getByText('大盘天气 · 偏多')).not.toBeNull();
  });

  it('指数分缺失时显示占位而不是 0', () => {
    render(
      <HomeOverviewCards
        {...baseProps}
        market={{ score: null, trend: null, history: [] }}
        onOpenModule={() => {}}
      />,
    );
    expect(screen.getByText('—')).not.toBeNull();
    expect(screen.queryByText('0.0')).toBeNull();
  });

  it('无推荐标的时显示暂无推荐', () => {
    render(
      <HomeOverviewCards {...baseProps} signals={{ total: 0, topPick: null }} onOpenModule={() => {}} />,
    );
    expect(screen.getByText('暂无推荐')).not.toBeNull();
  });

  it('信号数据源未接入（total 为 null）时显示占位而不是 0 条', () => {
    render(
      <HomeOverviewCards {...baseProps} signals={{ total: null, topPick: null }} onOpenModule={() => {}} />,
    );
    expect(screen.queryByText('0 条')).toBeNull();
    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(1);
  });

  it('无失败任务时显示无失败，有失败时显示失败数并标红', () => {
    const { unmount } = render(<HomeOverviewCards {...baseProps} onOpenModule={() => {}} />);
    expect(screen.getByText('无失败')).not.toBeNull();
    unmount();

    render(<HomeOverviewCards {...baseProps} tasks={{ running: 1, failed: 3 }} onOpenModule={() => {}} />);
    const failed = screen.getByText('失败 3');
    expect(failed).not.toBeNull();
    expect(failed.className).toContain('text-danger');
  });

  it('走势序列足够时渲染 sparkline', () => {
    render(<HomeOverviewCards {...baseProps} onOpenModule={() => {}} />);
    expect(screen.getAllByTestId('overview-sparkline')).toHaveLength(1);
  });

  it('走势序列少于两个点时不下发 sparkline', () => {
    render(
      <HomeOverviewCards {...baseProps} market={{ score: 50, trend: '中性', history: [50] }} onOpenModule={() => {}} />,
    );
    expect(screen.queryAllByTestId('overview-sparkline')).toHaveLength(0);
  });

  it('未取数且提供按需取数动作时，点卡片触发取数而不是打开模块', () => {
    const onOpenModule = vi.fn();
    const onLoadSignals = vi.fn();
    render(
      <HomeOverviewCards
        {...baseProps}
        signals={{ total: null, topPick: null }}
        onOpenModule={onOpenModule}
        onLoadSignals={onLoadSignals}
      />,
    );
    expect(screen.getByText('点一下取数')).not.toBeNull();
    fireEvent.click(screen.getByTestId('home-overview-card-pre-market'));
    expect(onLoadSignals).toHaveBeenCalledTimes(1);
    expect(onOpenModule).not.toHaveBeenCalled();
  });

  it('取数中时卡片禁用并显示进行中文案', () => {
    render(
      <HomeOverviewCards
        {...baseProps}
        signals={{ total: null, topPick: null }}
        onOpenModule={() => {}}
        onLoadSignals={() => {}}
        signalsLoading
      />,
    );
    const card = screen.getByTestId('home-overview-card-pre-market');
    expect(card.hasAttribute('disabled')).toBe(true);
    expect(screen.getByText('取数中…')).not.toBeNull();
    expect(screen.queryByText('点一下取数')).toBeNull();
  });

  it('已有数据时点卡片回到打开模块，且不再提示取数', () => {
    const onOpenModule = vi.fn();
    const onLoadSignals = vi.fn();
    render(<HomeOverviewCards {...baseProps} onOpenModule={onOpenModule} onLoadSignals={onLoadSignals} />);
    expect(screen.queryByText('点一下取数')).toBeNull();
    fireEvent.click(screen.getByTestId('home-overview-card-pre-market'));
    expect(onOpenModule).toHaveBeenCalledWith('pre-market');
    expect(onLoadSignals).not.toHaveBeenCalled();
  });

  it('未提供按需取数动作时，未取数状态仍走打开模块', () => {
    const onOpenModule = vi.fn();
    render(
      <HomeOverviewCards
        {...baseProps}
        signals={{ total: null, topPick: null }}
        onOpenModule={onOpenModule}
      />,
    );
    expect(screen.queryByText('点一下取数')).toBeNull();
    fireEvent.click(screen.getByTestId('home-overview-card-pre-market'));
    expect(onOpenModule).toHaveBeenCalledWith('pre-market');
  });

  it('卡片内不嵌套 button（避免无效 HTML）', () => {
    render(
      <HomeOverviewCards
        {...baseProps}
        signals={{ total: null, topPick: null }}
        onOpenModule={() => {}}
        onLoadSignals={() => {}}
      />,
    );
    const card = screen.getByTestId('home-overview-card-pre-market');
    expect(card.tagName).toBe('BUTTON');
    expect(card.querySelectorAll('button')).toHaveLength(0);
  });

  it('有最佳标的时点卡片直接打开它（带代码），而不是只跳模块', () => {
    const onOpenModule = vi.fn();
    const onOpenTopPick = vi.fn();
    render(
      <HomeOverviewCards
        {...baseProps}
        signals={{ total: 1, topPick: { code: '603213', name: '镇洋发展' } }}
        onOpenModule={onOpenModule}
        onOpenTopPick={onOpenTopPick}
      />,
    );

    // 「最佳 名称 代码」——同名股票不混淆
    expect(screen.getByText('最佳 镇洋发展 603213')).not.toBeNull();

    const card = screen.getByTestId('home-overview-card-pre-market');
    expect(card.getAttribute('aria-label')).toContain('镇洋发展 603213');
    fireEvent.click(card);
    expect(onOpenTopPick).toHaveBeenCalledWith({ code: '603213', name: '镇洋发展' });
    expect(onOpenModule).not.toHaveBeenCalled();
  });

  it('未提供打开动作时仍退回跳模块（保持旧行为）', () => {
    const onOpenModule = vi.fn();
    render(
      <HomeOverviewCards
        {...baseProps}
        signals={{ total: 1, topPick: { code: '603213', name: '镇洋发展' } }}
        onOpenModule={onOpenModule}
      />,
    );
    fireEvent.click(screen.getByTestId('home-overview-card-pre-market'));
    expect(onOpenModule).toHaveBeenCalledWith('pre-market');
  });
});
