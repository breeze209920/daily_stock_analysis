import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { notification } from 'antd';
import { GlobalTaskWatcher } from '../GlobalTaskWatcher';

const {
  getTrackedMock,
  addTrackedMock,
  mutateMock,
  sendNotificationMock,
  navigateMock,
} = vi.hoisted(() => ({
  getTrackedMock: vi.fn(),
  addTrackedMock: vi.fn(),
  mutateMock: vi.fn(),
  sendNotificationMock: vi.fn(),
  navigateMock: vi.fn(),
}));

const swrData: { value: any } = { value: null };
let swrCalls = 0;

vi.mock('swr', () => ({
  default: (key: unknown, fetcher: () => unknown) => {
    void key;
    void fetcher;
    swrCalls += 1;
    return { data: swrData.value, mutate: mutateMock };
  },
  mutate: mutateMock,
}));

vi.mock('react-router-dom', () => ({
  useNavigate: () => navigateMock,
}));

vi.mock('../../../api/trackedPredictions', () => ({
  trackedPredictionsApi: {
    getTrackedPredictions: getTrackedMock,
    addTrackedPrediction: addTrackedMock,
  },
}));

vi.mock('../../../api/screening', () => ({
  screeningApi: {
    getLatestTask: vi.fn(),
  },
  screeningDirectionLabel: (d: string | null | undefined) => (d ? `方向:${d}` : '未指定方向'),
}));

vi.mock('../../../utils/notificationUtils', () => ({
  sendNotification: sendNotificationMock,
}));

function makeTask(over: Record<string, unknown> = {}) {
  return {
    _id: 'task-1',
    status: 'processing',
    direction: '妖股',
    final_stocks: [
      { code: '600519', name: '贵州茅台', score: 92, price: 1800, short_term: '看多' },
      { code: '000001', name: '平安银行', score: 80 },
      { code: '300750', name: '宁德时代' },
    ],
    ...over,
  };
}

describe('GlobalTaskWatcher', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    swrData.value = null;
    swrCalls = 0;
    vi.spyOn(notification, 'success').mockImplementation((() => {}) as never);
    vi.spyOn(notification, 'error').mockImplementation((() => {}) as never);
    vi.spyOn(notification, 'warning').mockImplementation((() => {}) as never);
    vi.spyOn(notification, 'destroy').mockImplementation((() => {}) as never);
  });

  it('renders nothing and never notifies while processing', async () => {
    swrData.value = makeTask();
    render(<GlobalTaskWatcher />);
    expect(screen.queryByText('🎉 筛选任务已完成')).not.toBeInTheDocument();
    expect(notification.success).not.toHaveBeenCalled();
  });

  it('shows a success notification when a processing task completes', async () => {
    const first = makeTask();
    const second = makeTask({ status: 'completed' });
    swrData.value = first;
    const { rerender } = render(<GlobalTaskWatcher />);
    swrData.value = second;
    rerender(<GlobalTaskWatcher />);

    await waitFor(() => {
      expect(notification.success).toHaveBeenCalled();
    });
    const config = vi.mocked(notification.success).mock.calls[0][0] as any;
    expect(config.message).toBe('🎉 筛选任务已完成');
    expect(config.description).toContain('贵州茅台（92.0分）');
    expect(config.description).toContain('平安银行');
    expect(sendNotificationMock).toHaveBeenCalled();
  });

  it('shows an error notification when the task fails', async () => {
    const first = makeTask();
    const second = makeTask({ status: 'failed', error: '量化引擎崩溃' });
    swrData.value = first;
    const { rerender } = render(<GlobalTaskWatcher />);
    swrData.value = second;
    rerender(<GlobalTaskWatcher />);

    await waitFor(() => {
      expect(notification.error).toHaveBeenCalled();
    });
    const config = vi.mocked(notification.error).mock.calls[0][0] as any;
    expect(config.message).toBe('❌ 筛选任务失败');
    expect(config.description).toContain('量化引擎崩溃');
  });

  it('shows a warning notification when the task stops', async () => {
    const first = makeTask();
    const second = makeTask({ status: 'stopped' });
    swrData.value = first;
    const { rerender } = render(<GlobalTaskWatcher />);
    swrData.value = second;
    rerender(<GlobalTaskWatcher />);

    await waitFor(() => {
      expect(notification.warning).toHaveBeenCalled();
    });
    expect(vi.mocked(notification.warning).mock.calls[0][0]).toMatchObject({
      message: '⏹️ 筛选已停止',
      key: 'screening-task-task-1',
    });
  });

  it('describes an empty completed task without stock names', async () => {
    const first = makeTask();
    const second = makeTask({ status: 'completed', final_stocks: [] });
    swrData.value = first;
    const { rerender } = render(<GlobalTaskWatcher />);
    swrData.value = second;
    rerender(<GlobalTaskWatcher />);

    await waitFor(() => {
      expect(notification.success).toHaveBeenCalled();
    });
    const config = vi.mocked(notification.success).mock.calls[0][0] as any;
    expect(config.description).toContain('共为您挖掘出 0 只');
  });

  it('navigates on notification click and on 查看结果 button', async () => {
    const first = makeTask();
    const second = makeTask({ status: 'completed' });
    swrData.value = first;
    const { rerender } = render(<GlobalTaskWatcher />);
    swrData.value = second;
    rerender(<GlobalTaskWatcher />);

    await waitFor(() => {
      expect(notification.success).toHaveBeenCalled();
    });
    const config = vi.mocked(notification.success).mock.calls[0][0] as any;
    act(() => {
      config.onClick();
    });
    expect(navigateMock).toHaveBeenCalledWith('/');

    // 一键留存按钮：点击后补录未跟踪标的
    getTrackedMock.mockResolvedValueOnce([{ code: '600519' }] as never);
    addTrackedMock.mockResolvedValue({} as never);
    act(() => {
      render(config.btn as React.ReactElement);
    });
    fireEvent.click(screen.getByText('一键留存'));
    await waitFor(() => {
      expect(addTrackedMock).toHaveBeenCalledTimes(2);
    });
    expect(addTrackedMock).toHaveBeenCalledWith(expect.objectContaining({ code: '000001', screeningTag: '方向:妖股' }));
    expect(screen.getByText('已留存 2 只')).toBeInTheDocument();
  });
});
