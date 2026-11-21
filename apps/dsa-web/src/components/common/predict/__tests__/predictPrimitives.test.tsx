import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { ForecastAccuracySummary } from '../ForecastAccuracySummary';
import { ForecastPanelShell } from '../ForecastPanelShell';

describe('ForecastAccuracySummary', () => {
  it('renders items and positive grade chips in grid layout', () => {
    render(
      <ForecastAccuracySummary
        testId="accuracy"
        title="历史偏差"
        items={[
          { key: 'verified', label: '已验证', value: 12 },
          { key: 'mape', label: 'MAPE', value: '+2.10%' },
        ]}
        grades={[
          { key: '精准', label: '精准', count: 3 },
          { key: '错误', label: '错误', count: 0 },
        ]}
      />,
    );

    const root = screen.getByTestId('accuracy');
    expect(root).toHaveTextContent('历史偏差');
    expect(root).toHaveTextContent('已验证');
    expect(root).toHaveTextContent('12');
    expect(root).toHaveTextContent('MAPE');
    expect(root).toHaveTextContent('+2.10%');
    // 计数为 0 的档位不占位，避免把统计区堆满
    expect(root).toHaveTextContent('精准');
    expect(root).not.toHaveTextContent('错误');
  });

  it('falls back to empty text when nothing to show', () => {
    render(<ForecastAccuracySummary testId="accuracy" items={[]} emptyText="暂无偏差样本" />);

    expect(screen.getByTestId('accuracy')).toHaveTextContent('暂无偏差样本');
  });

  it('renders inline layout without the grid container title', () => {
    render(
      <ForecastAccuracySummary
        testId="accuracy-inline"
        layout="inline"
        title="不应显示"
        items={[{ key: 'hit', label: '≤1%', value: '62.5%' }]}
      />,
    );

    const root = screen.getByTestId('accuracy-inline');
    expect(root).toHaveTextContent('≤1%');
    expect(root).toHaveTextContent('62.5%');
    expect(root).not.toHaveTextContent('不应显示');
  });
});

describe('ForecastPanelShell', () => {
  it('renders state text instead of content when not ready', () => {
    const { rerender } = render(
      <ForecastPanelShell
        testId="shell"
        title="预测"
        state="loading"
        stateText={{ loading: '正在取数' }}
      >
        <p>内容</p>
      </ForecastPanelShell>,
    );
    expect(screen.getByTestId('shell')).toHaveTextContent('正在取数');
    expect(screen.queryByText('内容')).not.toBeInTheDocument();

    rerender(
      <ForecastPanelShell testId="shell" title="预测" state="disabled" stateText={{ disabled: '已停用' }}>
        <p>内容</p>
      </ForecastPanelShell>,
    );
    expect(screen.getByTestId('shell')).toHaveTextContent('已停用');
  });

  it('renders children and footer when ready, and forwards refresh clicks', () => {
    const onRefresh = vi.fn();
    render(
      <ForecastPanelShell
        testId="shell"
        title="预测"
        code="600519"
        state="ready"
        onRefresh={onRefresh}
        refreshLabel="刷新"
        refreshTestId="shell-refresh"
        footer={<span>质量统计</span>}
      >
        <p>内容</p>
      </ForecastPanelShell>,
    );

    const root = screen.getByTestId('shell');
    expect(root).toHaveTextContent('600519');
    expect(screen.getByText('内容')).toBeInTheDocument();
    expect(screen.getByText('质量统计')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('shell-refresh'));
    expect(onRefresh).toHaveBeenCalledTimes(1);
  });
});
