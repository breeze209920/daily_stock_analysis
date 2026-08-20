import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { notification } from '../../components/common';
import { useGlobalAlerts } from '../useGlobalAlerts';

const {
  getNotificationsMock,
  markAsReadMock,
  mutateMock,
} = vi.hoisted(() => ({
  getNotificationsMock: vi.fn(),
  markAsReadMock: vi.fn().mockResolvedValue({}),
  mutateMock: vi.fn(),
}));

vi.mock('swr', () => ({
  default: (key: unknown, fetcher: () => unknown) => {
    void key;
    void fetcher;
    return { data: swrData, mutate: mutateMock };
  },
}));

vi.mock('../../api/notifications', () => ({
  notificationsApi: {
    getNotifications: getNotificationsMock,
    markAsRead: markAsReadMock,
  },
}));

vi.mock('react-router-dom', () => ({
  useNavigate: () => navigateMock,
}));

const navigateMock = vi.fn();
const swrData = { items: [] as any[] };

describe('useGlobalAlerts', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    swrData.items = [];
    vi.spyOn(notification, 'error').mockImplementation((() => {}) as never);
    vi.spyOn(notification, 'warning').mockImplementation((() => {}) as never);
    vi.spyOn(notification, 'destroy').mockImplementation((() => {}) as never);
  });

  it('pops a level-1 error notification for unseen failed notifications', async () => {
    swrData.items = [
      { id: 1, success: false, diagnostics: JSON.stringify({ title: '严重错误', content: '内容', level: 1 }) },
    ];

    renderHook(() => useGlobalAlerts());

    await waitFor(() => {
      expect(notification.error).toHaveBeenCalledWith(expect.objectContaining({ key: '1' }));
    });
    const config = vi.mocked(notification.error).mock.calls[0][0] as any;
    expect(config.message).toBe('严重错误');
    expect(config.description).toBe('内容');
  });

  it('uses warning type for level 2', async () => {
    swrData.items = [
      { id: 2, success: false, diagnostics: JSON.stringify({ title: '警告', level: 2 }) },
    ];

    renderHook(() => useGlobalAlerts());

    await waitFor(() => {
      expect(notification.warning).toHaveBeenCalledWith(expect.objectContaining({ key: '2' }));
    });
  });

  it('does not pop for level 3 or already-seen ids', async () => {
    swrData.items = [
      { id: 3, success: false, diagnostics: JSON.stringify({ title: '信息', level: 3 }) },
      { id: 4, success: true, diagnostics: JSON.stringify({ title: '成功', level: 1 }) },
    ];

    const { rerender } = renderHook(() => useGlobalAlerts());

    await waitFor(() => {
      expect(notification.error).not.toHaveBeenCalled();
      expect(notification.warning).not.toHaveBeenCalled();
    });

    // 同一批数据重复渲染不会重复弹窗
    rerender();
    await act(async () => {});
    expect(notification.error).not.toHaveBeenCalled();
  });

  it('falls back to default title when diagnostics lack a title', async () => {
    swrData.items = [{ id: 5, success: false, diagnostics: JSON.stringify({ content: '只有内容', level: 2 }) }];

    renderHook(() => useGlobalAlerts());

    await waitFor(() => {
      expect(notification.warning).toHaveBeenCalled();
    });
    const config = vi.mocked(notification.warning).mock.calls[0][0] as any;
    expect(config.message).toBe('系统通知');
    expect(config.description).toBe('只有内容');
  });

  it('navigates to locked stocks and marks read when the action button is clicked', async () => {
    swrData.items = [
      { id: 6, success: false, diagnostics: JSON.stringify({ title: '提醒', level: 2 }) },
    ];

    renderHook(() => useGlobalAlerts());

    await waitFor(() => {
      expect(notification.warning).toHaveBeenCalled();
    });
    const config = vi.mocked(notification.warning).mock.calls[0][0] as any;
    await act(async () => {
      config.btn.props.onClick();
    });
    expect(markAsReadMock).toHaveBeenCalledWith(6);
    await waitFor(() => {
      expect(mutateMock).toHaveBeenCalled();
    });
    expect(navigateMock).toHaveBeenCalledWith('/locked-stocks');
  });

  it('ignores empty data', async () => {
    swrData.items = [];
    renderHook(() => useGlobalAlerts());
    await act(async () => {});
    expect(notification.error).not.toHaveBeenCalled();
    expect(notification.warning).not.toHaveBeenCalled();
  });
});
