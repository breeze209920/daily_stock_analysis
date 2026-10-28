import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { GlobalAlertModal } from '../GlobalAlertModal';
import { useGlobalAlertStore } from '../../../stores/globalAlertStore';

vi.mock('../../../stores/globalAlertStore', () => ({
  useGlobalAlertStore: vi.fn(),
}));

const mockStore = (over: Partial<ReturnType<typeof useGlobalAlertStore>> = {}) => {
  const state = {
    alertType: null as string | null,
    retryCallback: null as (() => void) | null,
    hideAlert: vi.fn(),
    showAlert: vi.fn(),
    ...over,
  };
  vi.mocked(useGlobalAlertStore).mockReturnValue(state as never);
  return state;
};

describe('GlobalAlertModal', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('renders nothing without alert type', () => {
    mockStore();
    const { container } = render(<GlobalAlertModal />);
    expect(container).toBeEmptyDOMElement();
  });

  it.each([
    ['token_expired', '登录信息已过期', '重新登录'],
    ['network_error', '网络连接异常', '重试连接'],
    ['payment_required', '服务需付费或额度不足', '我知道了'],
    ['gateway_error', '后端服务网关异常', '重试连接'],
  ] as const)('renders %s alert with action', (alertType, title, actionText) => {
    mockStore({ alertType });
    render(<GlobalAlertModal />);
    expect(screen.getByText(title)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: actionText })).toBeInTheDocument();
  });

  it('hides alert on close button and backdrop click', () => {
    const state = mockStore({ alertType: 'token_expired' });
    render(<GlobalAlertModal />);

    fireEvent.click(screen.getByLabelText('关闭'));
    expect(state.hideAlert).toHaveBeenCalledTimes(1);

    const backdrop = document.body.querySelector('.fixed.inset-0');
    fireEvent.click(backdrop as HTMLElement);
    expect(state.hideAlert).toHaveBeenCalledTimes(2);
  });

  it('renders network errors as a non-blocking toast without a backdrop', () => {
    mockStore({ alertType: 'network_error' });
    render(<GlobalAlertModal />);

    // 弱网抖动不应再用全屏遮罩打断浏览
    expect(document.body.querySelector('.fixed.inset-0')).toBeNull();
    expect(document.body.querySelector('.pointer-events-none.fixed.bottom-4')).not.toBeNull();
    expect(screen.getByText('网络连接异常')).toBeInTheDocument();
  });

  it('runs retry callback for network errors', () => {
    const retryCallback = vi.fn();
    const state = mockStore({ alertType: 'network_error', retryCallback });
    render(<GlobalAlertModal />);

    fireEvent.click(screen.getByRole('button', { name: '重试连接' }));
    expect(state.hideAlert).toHaveBeenCalledTimes(1);
    expect(retryCallback).toHaveBeenCalled();
  });

  it('shows offline copy and switches back online on reconnect', () => {
    mockStore({ alertType: 'network_error' });
    render(<GlobalAlertModal />);
    expect(screen.getByText('网络连接异常')).toBeInTheDocument();

    fireEvent(window, new Event('offline'));
    expect(screen.getByText('网络已断开')).toBeInTheDocument();
    expect(screen.getByText(/恢复网络后将自动重新连接/)).toBeInTheDocument();

    fireEvent(window, new Event('online'));
    expect(screen.getByText('网络连接异常')).toBeInTheDocument();
  });

  it('auto-retries network errors after the delay', () => {
    vi.useFakeTimers();
    const retryCallback = vi.fn();
    mockStore({ alertType: 'network_error', retryCallback });
    render(<GlobalAlertModal />);

    expect(retryCallback).not.toHaveBeenCalled();
    act(() => {
      vi.advanceTimersByTime(4000);
    });
    expect(retryCallback).toHaveBeenCalledTimes(1);
  });

  it('auto-retry closes the alert once the retry succeeds', async () => {
    vi.useFakeTimers();
    const retryCallback = vi.fn(() => Promise.resolve());
    const state = mockStore({ alertType: 'network_error', retryCallback });
    render(<GlobalAlertModal />);

    act(() => {
      vi.advanceTimersByTime(4000);
    });
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(retryCallback).toHaveBeenCalledTimes(1);
    expect(state.hideAlert).toHaveBeenCalled();
  });

  it('keeps the alert open when auto-retry fails', async () => {
    vi.useFakeTimers();
    const retryCallback = vi.fn(() => Promise.reject(new Error('still offline')));
    const state = mockStore({ alertType: 'network_error', retryCallback });
    render(<GlobalAlertModal />);

    act(() => {
      vi.advanceTimersByTime(4000);
    });
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(state.hideAlert).not.toHaveBeenCalled();
  });

  it('offers a dismiss action for network errors', () => {
    const state = mockStore({ alertType: 'network_error' });
    render(<GlobalAlertModal />);

    fireEvent.click(screen.getByRole('button', { name: '稍后再说' }));
    expect(state.hideAlert).toHaveBeenCalledTimes(1);
  });

  it('does not render the redundant missing-login modal', () => {
    mockStore({ alertType: 'no_token' });
    const { container } = render(<GlobalAlertModal />);

    expect(container).toBeEmptyDOMElement();
  });

  it('hides alert for token expired action', () => {
    const state = mockStore({ alertType: 'token_expired' });
    render(<GlobalAlertModal />);

    fireEvent.click(screen.getByRole('button', { name: '重新登录' }));
    expect(state.hideAlert).toHaveBeenCalled();
  });
});
