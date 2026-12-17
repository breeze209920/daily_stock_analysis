import { fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useAlertLogStore, type AlertLogItem } from '../../../stores/alertLogStore';
import { LH_ALERT_POPUP_KEY } from '../../../utils/persistedFlag';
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
    window.localStorage.removeItem(LH_ALERT_POPUP_KEY);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('无预警日志时仅保留常驻的浮窗开关，不渲染滚动字幕', () => {
    render(<HeaderAlertTicker />);
    const ticker = screen.getByTestId('header-alert-ticker');
    expect(within(ticker).getByText('预警浮窗')).toBeInTheDocument();
    expect(screen.getByTestId('lh-popup-toggle')).toBeInTheDocument();
    expect(ticker.querySelector('.alert-log-ticker__track')).toBeNull();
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

  it('清空按钮清空全局日志，开关仍常驻', () => {
    useAlertLogStore.setState({ logs: [log()] });

    render(<HeaderAlertTicker />);
    fireEvent.click(screen.getByText('清空'));

    expect(useAlertLogStore.getState().logs).toEqual([]);
    expect(screen.queryByText('清空')).not.toBeInTheDocument();
    expect(screen.getByTestId('lh-popup-toggle')).toBeInTheDocument();
  });

  it('预警浮窗开关默认弹出，可切换为不显示并写入 localStorage 记忆', () => {
    render(<HeaderAlertTicker />);
    const toggle = screen.getByTestId('lh-popup-toggle');

    expect(toggle).toHaveAttribute('aria-pressed', 'true');
    expect(toggle).toHaveTextContent('弹窗');
    expect(window.localStorage.getItem(LH_ALERT_POPUP_KEY)).toBeNull();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    expect(toggle).toHaveTextContent('不显示');
    expect(window.localStorage.getItem(LH_ALERT_POPUP_KEY)).toBe('false');
  });

  it('预警浮窗开关从 localStorage 恢复关闭状态', () => {
    window.localStorage.setItem(LH_ALERT_POPUP_KEY, 'false');
    render(<HeaderAlertTicker />);
    const toggle = screen.getByTestId('lh-popup-toggle');
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    expect(toggle).toHaveTextContent('不显示');
  });

  it('未提供回调时条目不渲染为可点击按钮', () => {
    useAlertLogStore.setState({ logs: [log()] });

    render(<HeaderAlertTicker />);
    expect(screen.queryByRole('button', { name: /统一股份/ })).not.toBeInTheDocument();
  });
});
