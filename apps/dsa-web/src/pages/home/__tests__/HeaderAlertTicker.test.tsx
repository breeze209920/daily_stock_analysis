import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useAlertLogStore, type AlertLogItem } from '../../../stores/alertLogStore';
import { HeaderAlertTicker } from '../HeaderAlertTicker';

const log = (extra: Partial<AlertLogItem> = {}): AlertLogItem => ({
  id: 'log-1',
  code: '600506',
  name: '统一股份',
  type: 'lh_near',
  message: '现价 14.82 接近预测最低',
  time: '21:09:34',
  ...extra,
});

describe('页眉今日风控预警滚动条', () => {
  beforeEach(() => {
    useAlertLogStore.setState({ logs: [] });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('无预警日志时不占位', () => {
    const { container } = render(<HeaderAlertTicker />);
    expect(screen.queryByTestId('header-alert-ticker')).not.toBeInTheDocument();
    expect(container).toBeEmptyDOMElement();
  });

  it('有日志时显示滚动条、精简标签、条目与清空按钮', () => {
    useAlertLogStore.setState({
      logs: [
        log(),
        log({ id: 'log-2', code: '003029', name: '吉大正元', type: 'crash', message: '日内大涨跌幅已达 -6.3%' }),
      ],
    });

    render(<HeaderAlertTicker />);

    const ticker = screen.getByTestId('header-alert-ticker');
    expect(within(ticker).getByText('预警')).toBeInTheDocument();
    expect(within(ticker).getByText('预警').closest('[data-tooltip]')).toHaveAttribute('data-tooltip', '预警 2 条');
    expect(within(ticker).getByText('清空')).toBeInTheDocument();
    // 主副本 + 无缝衔接副本，条目各两份
    expect(screen.getAllByText('统一股份 (600506)').length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText('现价 14.82 接近预测最低').length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText('LH接近').length).toBeGreaterThanOrEqual(2);

    const track = ticker.querySelector('.alert-log-ticker__track');
    expect(track).not.toBeNull();
    expect(track?.getAttribute('style')).toContain('animation-duration');
  });

  it('点击条目打开该股控制台详情', () => {
    const onSelectLog = vi.fn();
    useAlertLogStore.setState({ logs: [log()] });

    render(<HeaderAlertTicker onSelectLog={onSelectLog} />);

    // 仅主副本可点击（副本 aria-hidden 且不可交互）：从两个克隆里取真正带 data-tooltip 的按钮
    const entry = screen.getAllByText(/统一股份/).map((node) => node.closest('button'))
      .find((btn): btn is HTMLButtonElement => btn?.hasAttribute('data-tooltip') === true)!;
    expect(entry).toBeTruthy();
    expect(entry).toHaveAttribute('data-tooltip', '点击打开该股控制台详情');
    fireEvent.click(entry);
    expect(onSelectLog).toHaveBeenCalledWith(expect.objectContaining({ code: '600506', name: '统一股份' }));
  });

  it('清空按钮清空全局日志', () => {
    useAlertLogStore.setState({ logs: [log()] });

    render(<HeaderAlertTicker />);
    fireEvent.click(screen.getByText('清空'));

    expect(useAlertLogStore.getState().logs).toEqual([]);
    expect(screen.queryByTestId('header-alert-ticker')).not.toBeInTheDocument();
  });

  it('未提供回调时条目不渲染为可点击按钮', () => {
    useAlertLogStore.setState({ logs: [log()] });

    render(<HeaderAlertTicker />);
    expect(screen.queryByRole('button', { name: /统一股份/ })).not.toBeInTheDocument();
  });
});
