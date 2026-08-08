import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider, useAuth } from '../AuthContext';

const { getStatusMock, loginMock, changePasswordMock, logoutMock, resetDashboardMock } = vi.hoisted(() => ({
  getStatusMock: vi.fn(),
  loginMock: vi.fn(),
  changePasswordMock: vi.fn(),
  logoutMock: vi.fn(),
  resetDashboardMock: vi.fn(),
}));

vi.mock('../../api/auth', () => ({
  authApi: {
    getStatus: getStatusMock,
    login: loginMock,
    changePassword: changePasswordMock,
    logout: logoutMock,
  },
}));

vi.mock('../../stores', () => ({
  useStockPoolStore: { getState: () => ({ resetDashboardState: resetDashboardMock }) },
}));

function renderProvider() {
  return renderHook(() => useAuth(), {
    wrapper: ({ children }: any) => <AuthProvider>{children}</AuthProvider>,
  });
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe('AuthContext', () => {
  it('loads auth status and exposes login state', async () => {
    getStatusMock.mockResolvedValue({
      authEnabled: true,
      loggedIn: true,
      passwordSet: true,
      passwordChangeable: true,
      setupState: 'password_retained',
    });
    const { result } = renderProvider();
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.authEnabled).toBe(true);
    expect(result.current.loggedIn).toBe(true);
    expect(result.current.setupState).toBe('password_retained');
    expect(resetDashboardMock).not.toHaveBeenCalled();
  });

  it('resets the dashboard when auth is enabled but not logged in', async () => {
    getStatusMock.mockResolvedValue({
      authEnabled: true,
      loggedIn: false,
      passwordSet: true,
      passwordChangeable: false,
      setupState: 'enabled',
    });
    const { result } = renderProvider();
    await waitFor(() => expect(resetDashboardMock).toHaveBeenCalled());
    expect(result.current.authEnabled).toBe(true);
    expect(result.current.loggedIn).toBe(false);
  });

  it('surfaces load errors and resets to no-password state', async () => {
    getStatusMock.mockRejectedValue(new Error('backend down'));
    const { result } = renderProvider();
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.loadError).not.toBeNull();
    expect(result.current.authEnabled).toBe(false);
    expect(result.current.setupState).toBe('no_password');
    expect(resetDashboardMock).toHaveBeenCalled();
  });

  it('login succeeds and refreshes status', async () => {
    getStatusMock.mockResolvedValue({
      authEnabled: true,
      loggedIn: false,
      passwordSet: true,
      passwordChangeable: true,
      setupState: 'enabled',
    });
    loginMock.mockResolvedValue({});
    const { result } = renderProvider();
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    getStatusMock.mockResolvedValue({
      authEnabled: true,
      loggedIn: true,
      passwordSet: true,
      passwordChangeable: true,
      setupState: 'enabled',
    });
    let outcome: any;
    await act(async () => {
      outcome = await result.current.login('pass');
    });
    expect(loginMock).toHaveBeenCalledWith('pass', undefined);
    expect(outcome).toEqual({ success: true });
    expect(result.current.loggedIn).toBe(true);
  });

  it('login failure maps 429 to rate-limit error', async () => {
    getStatusMock.mockResolvedValue({
      authEnabled: true,
      loggedIn: false,
      passwordSet: true,
      passwordChangeable: true,
      setupState: 'enabled',
    });
    loginMock.mockRejectedValue({
      parsedError: { status: 429, title: 'too many', message: 'too many', rawMessage: 'x', category: 'rate_limit' },
    });
    const { result } = renderProvider();
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    let outcome: any;
    await act(async () => {
      outcome = await result.current.login('pass');
    });
    expect(outcome.success).toBe(false);
    expect(outcome.error.title).toBe('登录尝试过于频繁');
  });

  it('changePassword succeeds and non-429 login errors pass through', async () => {
    getStatusMock.mockResolvedValue({
      authEnabled: true,
      loggedIn: false,
      passwordSet: true,
      passwordChangeable: true,
      setupState: 'enabled',
    });
    changePasswordMock.mockResolvedValue({});
    loginMock.mockRejectedValue(new Error('wrong password'));
    const { result } = renderProvider();
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    let changeOutcome: any;
    await act(async () => {
      changeOutcome = await result.current.changePassword('old', 'new', 'new');
    });
    expect(changePasswordMock).toHaveBeenCalledWith('old', 'new', 'new');
    expect(changeOutcome).toEqual({ success: true });

    let loginOutcome: any;
    await act(async () => {
      loginOutcome = await result.current.login('bad');
    });
    expect(loginOutcome.success).toBe(false);
    expect(loginOutcome.error.title).toBe('请求失败');
  });

  it('logout refreshes status and rethrows non-401 failures', async () => {
    getStatusMock.mockResolvedValue({
      authEnabled: true,
      loggedIn: false,
      passwordSet: true,
      passwordChangeable: true,
      setupState: 'enabled',
    });
    logoutMock.mockRejectedValue(new Error('network'));
    const { result } = renderProvider();
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    let threw = false;
    await act(async () => {
      try {
        await result.current.logout();
      } catch {
        threw = true;
      }
    });
    expect(threw).toBe(true);
    // 401 不抛错
    logoutMock.mockRejectedValue({ parsedError: { status: 401, title: 'x', message: 'x', rawMessage: 'x', category: 'auth' } });
    await act(async () => {
      await result.current.logout();
    });
    expect(getStatusMock).toHaveBeenCalledTimes(3);
  });

  it('useAuth throws outside of provider', () => {
    expect(() => renderHook(() => useAuth())).toThrow('useAuth must be used within AuthProvider');
  });
});
