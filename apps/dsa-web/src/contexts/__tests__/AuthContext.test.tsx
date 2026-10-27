import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthProvider, useAuth } from '../AuthContext';
import { resetDeviceMachineCodeForTests } from '../../utils/deviceIdentity';

const { getStatusMock, loginMock, changePasswordMock, logoutMock, resetDashboardMock } = vi.hoisted(() => ({
  getStatusMock: vi.fn(),
  loginMock: vi.fn(),
  changePasswordMock: vi.fn(),
  logoutMock: vi.fn(),
  resetDashboardMock: vi.fn(),
}));

const { platformAuthStatusMock, platformLoginMock, platformLogoutMock, platformHeartbeatMock } = vi.hoisted(() => ({
  platformAuthStatusMock: vi.fn(),
  platformLoginMock: vi.fn(),
  platformLogoutMock: vi.fn(),
  platformHeartbeatMock: vi.fn(),
}));

vi.mock('../../api/auth', () => ({
  authApi: {
    getStatus: getStatusMock,
    login: loginMock,
    changePassword: changePasswordMock,
    logout: logoutMock,
  },
}));

vi.mock('../../api/platform', () => ({
  platformApi: {
    authStatus: platformAuthStatusMock,
    login: platformLoginMock,
    logout: platformLogoutMock,
    heartbeat: platformHeartbeatMock,
    changePassword: vi.fn(),
    bootstrap: vi.fn(),
  },
}));

vi.mock('../../stores', () => ({
  useStockPoolStore: { getState: () => ({ resetDashboardState: resetDashboardMock }) },
}));

vi.mock('../../utils/wsClient', () => ({
  wsClient: { resetAuthRejected: vi.fn() },
}));

vi.mock('../../hooks/useTaskStream', () => ({
  resetTaskStreamAuth: vi.fn(),
}));

function renderProvider() {
  return renderHook(() => useAuth(), {
    wrapper: ({ children }: any) => <AuthProvider>{children}</AuthProvider>,
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  resetDeviceMachineCodeForTests();
  platformAuthStatusMock.mockResolvedValue({
    enabled: false,
    bootstrap_required: false,
    authenticated: false,
    machine_code: 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF',
    account_machine_code: '',
    user: null,
  });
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

  it('finishes platform auth without waiting for the legacy status endpoint', async () => {
    getStatusMock.mockReturnValue(new Promise(() => undefined));
    platformAuthStatusMock.mockResolvedValue({
      enabled: true,
      bootstrap_required: false,
      authenticated: false,
      machine_code: 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF',
      account_machine_code: '',
      user: null,
      access: null,
    });

    const { result } = renderProvider();

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.authEnabled).toBe(true);
    expect(result.current.loggedIn).toBe(false);
    expect(getStatusMock).toHaveBeenCalledTimes(1);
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

  it('keeps the browser device code separate from the account license code', async () => {
    const accountMachine = 'STOCK-111111-222222-333333-444444-555555-666666';
    const deviceMachine = 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF';
    getStatusMock.mockResolvedValue({
      authEnabled: false,
      loggedIn: false,
      setupState: 'no_password',
    });
    platformAuthStatusMock.mockResolvedValue({
      enabled: true,
      bootstrap_required: false,
      authenticated: true,
      machine_code: deviceMachine,
      account_machine_code: accountMachine,
      user: { id: 1, username: 'breeze', role: 'viewer', status: 'active' },
      access: { access_type: 'licensed', label: '注册版', is_permanent: false, plan: 'Professional' },
    });

    const { result } = renderProvider();
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect(result.current.machineCode).toBe(deviceMachine);
    expect(window.localStorage.getItem('dsa:device-machine-code')).not.toBe(accountMachine);
  });

  it('rotates a legacy server-wide device code after authentication', async () => {
    const sharedCode = 'STOCK-3DC06B-6D11C2-E7FFB7-CFC717-51CEB4-DC814B';
    window.localStorage.setItem('dsa:device-machine-code', sharedCode);
    getStatusMock.mockResolvedValue({
      authEnabled: false,
      loggedIn: false,
      setupState: 'no_password',
    });
    platformAuthStatusMock.mockResolvedValue({
      enabled: true,
      bootstrap_required: false,
      authenticated: true,
      machine_code: sharedCode,
      account_machine_code: 'STOCK-111111-222222-333333-444444-555555-666666',
      device_code_requires_rotation: true,
      user: { id: 7, username: 'w827700796', role: 'viewer', status: 'active' },
      access: null,
    });

    const { result } = renderProvider();
    await waitFor(() => expect(result.current.isLoading).toBe(false));

    expect(result.current.machineCode).not.toBe(sharedCode);
    expect(window.localStorage.getItem('dsa:device-machine-code')).not.toBe(sharedCode);
  });

  it('surfaces load errors and resets to no-password state', async () => {
    getStatusMock.mockRejectedValue(new Error('backend down'));
    platformAuthStatusMock.mockRejectedValue(new Error('backend down'));
    const { result } = renderProvider();
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.loadError).not.toBeNull();
    expect(result.current.authEnabled).toBe(false);
    expect(result.current.setupState).toBe('no_password');
    expect(resetDashboardMock).toHaveBeenCalled();
  });

  it('retries the bootstrap status request before surfacing a load error', async () => {
    platformHeartbeatMock.mockResolvedValue(undefined);
    platformAuthStatusMock.mockReset();
    platformAuthStatusMock
      .mockRejectedValueOnce(new Error('timeout of 8000ms exceeded'))
      .mockResolvedValue({
        enabled: true,
        bootstrap_required: false,
        authenticated: true,
        machine_code: 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF',
        account_machine_code: '',
        user: null,
      });
    const { result } = renderProvider();
    await waitFor(() => expect(result.current.isLoading).toBe(false), { timeout: 5000 });
    expect(platformAuthStatusMock).toHaveBeenCalledTimes(2);
    expect(result.current.loadError).toBeNull();
    expect(result.current.loggedIn).toBe(true);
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
      outcome = await result.current.login('admin', 'pass');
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
      outcome = await result.current.login('admin', 'pass');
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
      loginOutcome = await result.current.login('admin', 'bad');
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
