import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppMessage } from '../../../components/common/Message';
import { useAlertLogStore, type AlertLogItem } from '../../../stores/alertLogStore';
import { ALERT_POPUP_ENABLED_KEY, ALERT_POPUPS_CLEARED_EVENT, HEADER_LOG_VISIBLE_KEY } from '../../../utils/persistedFlag';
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
    window.localStorage.removeItem(ALERT_POPUP_ENABLED_KEY);
    window.localStorage.removeItem(HEADER_LOG_VISIBLE_KEY);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('无预警日志时仅保留常驻的浮窗开关，不渲染滚动字幕', () => {
    render(<HeaderAlertTicker />);
    const ticker = screen.getByTestId('header-alert-ticker');
    expect(within(ticker).getByText('预警弹窗')).toBeInTheDocument();
    expect(screen.getByTestId('alert-popup-toggle')).toBeInTheDocument();
    expect(ticker.querySelector('.alert-log-ticker__track')).toBeNull();
  });

  it('有日志时默认折叠为按严重度统计的摘要，不渲染滚动字幕', () => {
    useAlertLogStore.setState({
      logs: [
        log({ id: 'log-1', type: 'crash', message: '盘中快速下挫' }),
        log({ id: 'log-2', code: '003029', name: '吉大正元', type: 'lh_near' }),
      ],
    });

    render(<HeaderAlertTicker />);
    const ticker = screen.getByTestId('header-alert-ticker');
    expect(within(ticker).getByText('预警')).toBeInTheDocument();
    expect(within(ticker).getByText('预警').closest('[data-tooltip]')).toHaveAttribute('data-tooltip', '预警 2 条');
    expect(ticker.querySelector('.alert-log-ticker__track')).toBeNull();
    expect(screen.getByTestId('alert-ticker-collapsed-summary')).toHaveTextContent(
      '已折叠 2 条：严重 1 · 关注 0 · 提示 1',
    );
    const toggle = screen.getByTestId('log-visibility-toggle');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveTextContent('展开日志');
  });

  it('展开后显示滚动条、同类提醒合并计数并按严重度排序', () => {
    useAlertLogStore.setState({
      logs: [
        // 最新在前：三条预警 = 严重(闪崩)×2 + 提示(LH接近)×1
        log({ id: 'log-1', type: 'crash', message: '最新一次闪崩' }),
        log({ id: 'log-2', type: 'crash', message: '较早一次闪崩', time: '21:08:10' }),
        log({ id: 'log-3', code: '003029', name: '吉大正元', type: 'lh_near', message: '接近预测最低' }),
      ],
    });
    window.localStorage.setItem(HEADER_LOG_VISIBLE_KEY, 'true');

    render(<HeaderAlertTicker />);
    const ticker = screen.getByTestId('header-alert-ticker');
    expect(within(ticker).getByText('收起日志')).toBeInTheDocument();
    expect(within(ticker).getByText('清空')).toBeInTheDocument();

    const track = ticker.querySelector('.alert-log-ticker__track');
    expect(track).not.toBeNull();
    expect(track?.getAttribute('style')).toContain('animation-duration');

    // 同类（同股 + 同类型）合并为一条并显示 ×2，文案保留最新一条
    expect(screen.getAllByTestId('alert-merged-count-600506:crash').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByTestId('alert-merged-count-600506:crash')[0]).toHaveTextContent('×2');
    expect(screen.getAllByText('最新一次闪崩').length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByText('较早一次闪崩')).toBeNull();

    // 严重度排序：严重（crash）排在提示（lh_near）之前
    const primaryGroup = ticker.querySelector('.alert-log-ticker__track > div');
    const entries = Array.from(primaryGroup?.children ?? []);
    expect(entries[0]).toHaveAttribute('data-severity', 'critical');
    expect(entries[0]).toHaveAttribute('data-merged-count', '2');
    expect(entries[1]).toHaveAttribute('data-severity', 'info');
    expect(entries[1]).not.toHaveAttribute('data-merged-count');

    // 主副本 + 无缝衔接副本，条目各两份
    expect(screen.getAllByText('统一股份 (600506)').length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText('吉大正元 (003029)').length).toBeGreaterThanOrEqual(2);
  });

  it('点击条目打开该股控制台详情', () => {
    const onSelectLog = vi.fn();
    window.localStorage.setItem(HEADER_LOG_VISIBLE_KEY, 'true');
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
    expect(screen.getByTestId('alert-popup-toggle')).toBeInTheDocument();
  });

  it('预警弹窗开关默认弹出，可切换为不显示并写入 localStorage 记忆', () => {
    const destroyAlerts = vi.spyOn(AppMessage, 'destroyAlerts');
    const cleared = vi.fn();
    window.addEventListener(ALERT_POPUPS_CLEARED_EVENT, cleared);
    render(<HeaderAlertTicker />);
    const toggle = screen.getByTestId('alert-popup-toggle');

    expect(toggle).toHaveAttribute('aria-pressed', 'true');
    expect(toggle).toHaveTextContent('弹窗');
    expect(toggle).toHaveAttribute('aria-label', '预警弹窗：弹出中，点击关闭');
    expect(window.localStorage.getItem(ALERT_POPUP_ENABLED_KEY)).toBeNull();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    expect(toggle).toHaveTextContent('不弹窗');
    expect(toggle).toHaveAttribute('aria-label', '预警弹窗：已关闭，点击开启');
    expect(window.localStorage.getItem(ALERT_POPUP_ENABLED_KEY)).toBe('false');
    // 关闭时立即清除现存预警浮窗（不再只清 lh 分组），并通知自绘浮窗同步收起
    expect(destroyAlerts).toHaveBeenCalledTimes(1);
    expect(cleared).toHaveBeenCalledTimes(1);

    fireEvent.click(toggle);
    expect(toggle).toHaveTextContent('弹窗');
    expect(window.localStorage.getItem(ALERT_POPUP_ENABLED_KEY)).toBe('true');
    expect(destroyAlerts).toHaveBeenCalledTimes(1);
    expect(cleared).toHaveBeenCalledTimes(1);
    window.removeEventListener(ALERT_POPUPS_CLEARED_EVENT, cleared);
  });

  it('预警浮窗开关从 localStorage 恢复关闭状态', () => {
    window.localStorage.setItem(ALERT_POPUP_ENABLED_KEY, 'false');
    render(<HeaderAlertTicker />);
    const toggle = screen.getByTestId('alert-popup-toggle');
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    expect(toggle).toHaveTextContent('不弹窗');
  });

  it('日志默认折叠，点击展开滚动条并持久化，再点恢复折叠且不清空日志', () => {
    useAlertLogStore.setState({ logs: [log()] });
    const { container } = render(<HeaderAlertTicker />);
    const toggle = screen.getByTestId('log-visibility-toggle');

    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveTextContent('展开日志');
    expect(container.querySelector('.alert-log-ticker__track')).toBeNull();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(toggle).toHaveTextContent('收起日志');
    expect(container.querySelector('.alert-log-ticker__track')).not.toBeNull();
    expect(window.localStorage.getItem(HEADER_LOG_VISIBLE_KEY)).toBe('true');
    // 只控制日志展开/折叠，不清空预警数据，也不改动 LH 弹窗开关
    expect(useAlertLogStore.getState().logs).toHaveLength(1);
    expect(screen.getByTestId('alert-popup-toggle')).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(toggle);
    expect(toggle).toHaveTextContent('展开日志');
    expect(container.querySelector('.alert-log-ticker__track')).toBeNull();
    expect(window.localStorage.getItem(HEADER_LOG_VISIBLE_KEY)).toBe('false');
  });

  it('折叠偏好从 localStorage 恢复（true 时展开），期间新增日志不自动展开', () => {
    window.localStorage.setItem(HEADER_LOG_VISIBLE_KEY, 'false');
    useAlertLogStore.setState({ logs: [log()] });
    const { container } = render(<HeaderAlertTicker />);

    expect(container.querySelector('.alert-log-ticker__track')).toBeNull();
    expect(screen.getByTestId('log-visibility-toggle')).toHaveTextContent('展开日志');

    act(() => {
      useAlertLogStore.setState({
        logs: [log(), log({ id: 'log-2', name: '新预警股' })],
      });
    });
    expect(container.querySelector('.alert-log-ticker__track')).toBeNull();
    expect(screen.getByTestId('alert-ticker-collapsed-summary')).toHaveTextContent('已折叠 2 条');
  });

  it('未提供回调时条目不渲染为可点击按钮', () => {
    window.localStorage.setItem(HEADER_LOG_VISIBLE_KEY, 'true');
    useAlertLogStore.setState({ logs: [log()] });

    render(<HeaderAlertTicker />);
    expect(screen.queryByRole('button', { name: /统一股份/ })).not.toBeInTheDocument();
  });
});
