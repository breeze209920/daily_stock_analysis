import { renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useIpoStore } from '../../stores/ipoStore';
import { useNewStockAlerts } from '../useNewStockAlerts';

const {
  alertsTodayMock,
  warningMock,
  infoMock,
  playBeepMock,
} = vi.hoisted(() => ({
  alertsTodayMock: vi.fn(),
  warningMock: vi.fn(),
  infoMock: vi.fn(),
  playBeepMock: vi.fn(),
}));

const swrState: { value: any } = { value: null };

vi.mock('swr', () => ({
  default: () => ({ data: swrState.value, isLoading: false }),
}));

vi.mock('../../api/newStocks', () => ({
  newStocksApi: { alertsToday: alertsTodayMock },
}));

vi.mock('../../components/common', () => ({
  notification: { warning: warningMock, info: infoMock },
}));

vi.mock('../../utils/beep', () => ({
  playBeep: playBeepMock,
}));

function makeNotice(over: Record<string, unknown> = {}) {
  return {
    key: 'notice-1',
    code: '300750',
    name: '宁德时代',
    noticeType: 'window_t_minus_1',
    title: '新股窗口提醒',
    message: '创业板进入无涨跌幅期倒数第 1 天',
    severity: 'warning',
    ...over,
  };
}

function setAlerts(notices: Array<Record<string, unknown>>) {
  swrState.value = { tradingDate: '2026-09-25', notices };
}

beforeEach(() => {
  vi.clearAllMocks();
  swrState.value = null;
  useIpoStore.setState({
    soundEnabled: true,
    systemNotifyEnabled: false,
    toastEnabled: true,
    seenNoticeKeys: [],
  });
});

describe('useNewStockAlerts', () => {
  it('弹出新提醒 toast 并播放提示音', async () => {
    setAlerts([makeNotice()]);

    const { result } = renderHook(() => useNewStockAlerts());

    await waitFor(() => expect(warningMock).toHaveBeenCalledTimes(1));
    expect(warningMock).toHaveBeenCalledWith(expect.objectContaining({
      message: '新股窗口提醒',
      description: '创业板进入无涨跌幅期倒数第 1 天',
      duration: 12,
    }));
    expect(playBeepMock).toHaveBeenCalledTimes(1);
    expect(result.current.notices).toHaveLength(1);
    expect(result.current.tradingDate).toBe('2026-09-25');
  });

  it('同一 key 重复轮询不重复弹', async () => {
    setAlerts([makeNotice()]);

    const { rerender } = renderHook(() => useNewStockAlerts());
    await waitFor(() => expect(warningMock).toHaveBeenCalledTimes(1));

    // 轮询返回新的数据对象但 notice key 相同
    setAlerts([makeNotice()]);
    rerender();

    await waitFor(() => expect(warningMock).toHaveBeenCalledTimes(1));
    expect(playBeepMock).toHaveBeenCalledTimes(1);
  });

  it('soundEnabled=false 时只弹 toast 不播放提示音', async () => {
    useIpoStore.setState({ soundEnabled: false, seenNoticeKeys: [] });
    setAlerts([makeNotice()]);

    renderHook(() => useNewStockAlerts());

    await waitFor(() => expect(warningMock).toHaveBeenCalledTimes(1));
    expect(playBeepMock).not.toHaveBeenCalled();
  });

  it('promoted 类型不触发提示音', async () => {
    setAlerts([makeNotice({ key: 'notice-2', noticeType: 'promoted', severity: 'info' })]);

    renderHook(() => useNewStockAlerts());

    await waitFor(() => expect(infoMock).toHaveBeenCalledTimes(1));
    expect(playBeepMock).not.toHaveBeenCalled();
  });
});
