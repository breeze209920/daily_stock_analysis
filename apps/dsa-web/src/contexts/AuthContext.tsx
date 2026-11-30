import type React from 'react';
import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { createParsedApiError, getParsedApiError, type ParsedApiError } from '../api/error';
import { setPlatformSessionRefreshHandler } from '../api';
import { authApi } from '../api/auth';
import {
  platformApi,
  type PlatformAccessInfo,
  type PlatformAuthStatus,
  type PlatformUser,
} from '../api/platform';
import { useStockPoolStore } from '../stores';
import { resetTaskStreamAuth } from '../hooks/useTaskStream';
import {
  getDeviceMachineCode,
  rotateDeviceMachineCode,
} from '../utils/deviceIdentity';
import { wsClient } from '../utils/wsClient';

type AuthContextValue = {
  authEnabled: boolean;
  loggedIn: boolean;
  passwordSet: boolean;
  passwordChangeable: boolean;
  setupState: 'enabled' | 'password_retained' | 'no_password';
  platformEnabled: boolean;
  registrationRequired: boolean;
  machineCode: string;
  accessInfo: PlatformAccessInfo | null;
  platformUser: PlatformUser | null;
  isLoading: boolean;
  loadError: ParsedApiError | null;
  login: (username: string, password: string, passwordConfirm?: string) => Promise<{ success: boolean; error?: ParsedApiError }>;
  register: (
    username: string,
    password: string,
    displayName?: string,
    email?: string,
  ) => Promise<{ success: boolean; error?: ParsedApiError }>;
  activateWithRegistrationCode: (
    registrationCode: string,
    username?: string,
    password?: string,
  ) => Promise<{ success: boolean; error?: ParsedApiError }>;
  startTrial: () => Promise<{ success: boolean; error?: ParsedApiError }>;
  changePassword: (
    currentPassword: string,
    newPassword: string,
    newPasswordConfirm: string
  ) => Promise<{ success: boolean; error?: ParsedApiError }>;
  logout: () => Promise<void>;
  refreshStatus: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

const settle = async <T,>(
  request: Promise<T>,
): Promise<PromiseSettledResult<T>> => {
  try {
    return { status: 'fulfilled', value: await request };
  } catch (reason) {
    return { status: 'rejected', reason };
  }
};

/**
 * 首屏引导只请求一次时，链路抖动会直接把页面钉在「正在连接数据服务」骨架屏
 * （2026-10-27 线上首页超时即为此类）。非静默引导失败后按退避重试，仍失败才报错。
 * 2026-10-28 跨境链路口径：重试窗口从 ~1.4s 扩到 ~6s，覆盖一次 API 重启/链路抖动。
 */
const BOOTSTRAP_RETRY_DELAYS_MS = [500, 1500, 4000];

const sleep = (ms: number): Promise<void> => new Promise((resolve) => {
  window.setTimeout(resolve, ms);
});

function extractLoginError(err: unknown): ParsedApiError {
  const parsed = getParsedApiError(err);
  if (parsed.status === 429) {
    return createParsedApiError({
      title: '登录尝试过于频繁',
      message: '尝试次数过多，请稍后再试。',
      rawMessage: parsed.rawMessage,
      status: parsed.status,
      category: parsed.category,
    });
  }
  return parsed;
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [authEnabled, setAuthEnabled] = useState(false);
  const [loggedIn, setLoggedIn] = useState(false);
  const [passwordSet, setPasswordSet] = useState(false);
  const [passwordChangeable, setPasswordChangeable] = useState(false);
  const [setupState, setSetupState] = useState<'enabled' | 'password_retained' | 'no_password'>('no_password');
  const [platformEnabled, setPlatformEnabled] = useState(false);
  const [platformStatus, setPlatformStatus] = useState<PlatformAuthStatus | null>(null);
  const [machineCode, setMachineCode] = useState('');
  const [accessInfo, setAccessInfo] = useState<PlatformAccessInfo | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState<ParsedApiError | null>(null);
  const statusRequestRef = useRef<Promise<void> | null>(null);

  const fetchStatus = useCallback(async (options: { silent?: boolean } = {}) => {
    if (statusRequestRef.current) {
      return statusRequestRef.current;
    }
    const silent = options.silent === true;
    const request = (async () => {
      if (!silent) {
        setIsLoading(true);
        setLoadError(null);
      }
      const loadStatus = async () => {
        const legacyRequest = settle(authApi.getStatus());
        const platformResult = await settle(platformApi.authStatus());
        // Once the platform endpoint confirms that the multi-user layer is
        // enabled, the legacy admin status cannot change access. Do not keep
        // the shell blocked waiting for that redundant response.
        const legacyResult = (
          platformResult.status === 'fulfilled' && platformResult.value?.enabled
            ? { status: 'rejected' as const, reason: new Error('legacy status not required') }
            : await legacyRequest
        );
        const legacyStatus = legacyResult.status === 'fulfilled' ? legacyResult.value : null;
        const nextPlatformStatus = platformResult.status === 'fulfilled' ? platformResult.value : null;
        if (!legacyStatus && !nextPlatformStatus) {
          throw legacyResult.status === 'rejected'
            ? legacyResult.reason
            : (platformResult as PromiseRejectedResult).reason;
        }
        const nextPlatformEnabled = Boolean(nextPlatformStatus?.enabled);
        const nextRegistrationRequired = Boolean(nextPlatformStatus?.bootstrap_required);
        const nextAuthEnabled = nextPlatformEnabled || Boolean(legacyStatus?.authEnabled);
        const nextLoggedIn = Boolean(nextPlatformStatus?.authenticated) || Boolean(legacyStatus?.loggedIn);
        const nextSetupState = nextRegistrationRequired
          ? 'no_password'
          : nextPlatformStatus?.authenticated
            ? 'enabled'
            : legacyStatus?.setupState ?? 'no_password';

        setPlatformEnabled(nextPlatformEnabled);
        setPlatformStatus(nextPlatformStatus);
        // The account's primary license is shown separately in the
        // authorization panel. Never overwrite the browser's own persistent
        // device identity with it, otherwise every profile converges on one
        // machine code.
        const deviceMachineCode = String(nextPlatformStatus?.machine_code || '');
        setMachineCode(
          nextPlatformStatus?.device_code_requires_rotation
            ? rotateDeviceMachineCode()
            : deviceMachineCode || getDeviceMachineCode(),
        );
        setAccessInfo(nextPlatformStatus?.access ?? null);
        setAuthEnabled(nextAuthEnabled);
        setLoggedIn(nextLoggedIn);
        setPasswordSet(nextPlatformEnabled ? !nextRegistrationRequired : (legacyStatus?.passwordSet ?? false));
        setPasswordChangeable(nextPlatformEnabled ? nextLoggedIn : (legacyStatus?.passwordChangeable ?? false));
        setSetupState(nextSetupState);
        if (nextAuthEnabled && !nextLoggedIn) {
          useStockPoolStore.getState().resetDashboardState();
        }
      };
      try {
        const attempts = silent ? 1 : BOOTSTRAP_RETRY_DELAYS_MS.length + 1;
        let lastError: unknown = null;
        for (let attempt = 0; attempt < attempts; attempt += 1) {
          try {
            await loadStatus();
            lastError = null;
            break;
          } catch (err) {
            lastError = err;
            if (attempt < attempts - 1) {
              await sleep(BOOTSTRAP_RETRY_DELAYS_MS[attempt]);
            }
          }
        }
        if (lastError) {
          throw lastError;
        }
      } catch (err) {
        if (silent) {
          console.warn('Background auth status refresh failed; keeping current state.', err);
          return;
        }
        setLoadError(getParsedApiError(err));
        setAuthEnabled(false);
        setLoggedIn(false);
        setPasswordSet(false);
        setPasswordChangeable(false);
        setSetupState('no_password');
        setPlatformEnabled(false);
        setPlatformStatus(null);
        setMachineCode('');
        setAccessInfo(null);
        useStockPoolStore.getState().resetDashboardState();
      } finally {
        if (!silent) {
          setIsLoading(false);
        }
      }
    })();
    statusRequestRef.current = request;
    try {
      await request;
    } finally {
      if (statusRequestRef.current === request) {
        statusRequestRef.current = null;
      }
    }
  }, []);

  useEffect(() => {
    void fetchStatus();
  }, [fetchStatus]);

  useEffect(() => {
    setPlatformSessionRefreshHandler(async () => {
      try {
        const status = await platformApi.authStatus();
        if (status.authenticated) {
          return true;
        }
        await fetchStatus({ silent: true });
        return false;
      } catch {
        await fetchStatus({ silent: true });
        return false;
      }
    });
    return () => setPlatformSessionRefreshHandler(null);
  }, [fetchStatus]);

  useEffect(() => {
    // Unauthenticated visitors are handled by the route guard. Polling auth
    // status here only duplicated the bootstrap request and wasted slow-link
    // bandwidth on the login screen.
    if (!platformEnabled || !platformStatus?.authenticated) return undefined;
    let disposed = false;
    const report = async () => {
      try {
        await platformApi.heartbeat();
      } catch {
        if (!disposed) {
          await fetchStatus({ silent: true });
        }
      }
    };
    void report();
    const intervalMs = 30_000;
    const timer = window.setInterval(() => {
      void report();
    }, intervalMs);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, [fetchStatus, platformEnabled, platformStatus?.authenticated]);

  const login = useCallback(
    async (
      username: string,
      password: string,
      passwordConfirm?: string
    ): Promise<{ success: boolean; error?: ParsedApiError }> => {
      try {
        if (platformEnabled) {
          await platformApi.login(username, password);
        } else {
          await authApi.login(password, passwordConfirm);
        }
        await fetchStatus({ silent: true });
        // 登录成功后解除 WS/SSE 认证拒绝状态并恢复实时推送连接
        wsClient.resetAuthRejected();
        resetTaskStreamAuth();
        return { success: true };
      } catch (err: unknown) {
        return { success: false, error: extractLoginError(err) };
      }
    },
    [fetchStatus, platformEnabled]
  );

  const register = useCallback(
    async (
      username: string,
      password: string,
      displayName = '',
      email = '',
    ): Promise<{ success: boolean; error?: ParsedApiError }> => {
      try {
        if (!platformEnabled) {
          return {
            success: false,
            error: createParsedApiError({
              title: '注册不可用',
              message: '当前环境未启用多用户平台注册。',
              rawMessage: 'platform_disabled',
              status: 400,
              category: 'validation_error',
            }),
          };
        }
        await platformApi.register(username, password, displayName, email);
        await fetchStatus({ silent: true });
        wsClient.resetAuthRejected();
        resetTaskStreamAuth();
        return { success: true };
      } catch (err: unknown) {
        return { success: false, error: extractLoginError(err) };
      }
    },
    [fetchStatus, platformEnabled],
  );

  const activateWithRegistrationCode = useCallback(
    async (
      registrationCode: string,
      username?: string,
      password?: string,
    ): Promise<{ success: boolean; error?: ParsedApiError }> => {
      try {
        await platformApi.activate(machineCode, registrationCode, username, password);
        await fetchStatus({ silent: true });
        wsClient.resetAuthRejected();
        resetTaskStreamAuth();
        return { success: true };
      } catch (err: unknown) {
        return { success: false, error: extractLoginError(err) };
      }
    },
    [fetchStatus, machineCode]
  );

  const startTrial = useCallback(async () => {
    try {
      await platformApi.startTrial(machineCode);
      await fetchStatus({ silent: true });
      wsClient.resetAuthRejected();
      resetTaskStreamAuth();
      return { success: true };
    } catch (err: unknown) {
      return { success: false, error: extractLoginError(err) };
    }
  }, [fetchStatus, machineCode]);

  const changePassword = useCallback(
    async (
      currentPassword: string,
      newPassword: string,
      newPasswordConfirm: string
    ): Promise<{ success: boolean; error?: ParsedApiError }> => {
      try {
        if (platformEnabled) {
          if (newPassword !== newPasswordConfirm) {
            return {
              success: false,
              error: createParsedApiError({
                title: '密码不一致',
                message: '两次输入的新密码不一致。',
                rawMessage: 'password_mismatch',
                status: 400,
                category: 'validation_error',
              }),
            };
          }
          await platformApi.changePassword(currentPassword, newPassword);
        } else {
          await authApi.changePassword(currentPassword, newPassword, newPasswordConfirm);
        }
        return { success: true };
      } catch (err: unknown) {
        return { success: false, error: getParsedApiError(err) };
      }
    },
    [platformEnabled]
  );

  const logout = useCallback(async () => {
    let logoutError: unknown = null;
    try {
      const results = await Promise.allSettled([
        authApi.logout(),
        ...(platformEnabled ? [platformApi.logout()] : []),
      ]);
      const failed = results.find((result) => result.status === 'rejected');
      if (failed?.status === 'rejected') {
        logoutError = failed.reason;
      }
    } catch (err) {
      logoutError = err;
    } finally {
      await fetchStatus({ silent: true });
    }

    if (logoutError && getParsedApiError(logoutError).status !== 401) {
      throw logoutError;
    }
  }, [fetchStatus, platformEnabled]);

  return (
    <AuthContext.Provider
      value={{
        authEnabled,
        loggedIn,
        passwordSet,
        passwordChangeable,
        setupState,
        platformEnabled,
        registrationRequired: Boolean(platformStatus?.bootstrap_required),
        machineCode,
        accessInfo,
        platformUser: platformStatus?.user ?? null,
        isLoading,
        loadError,
        login,
        register,
        activateWithRegistrationCode,
        startTrial,
        changePassword,
        logout,
        refreshStatus: () => fetchStatus(),
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components -- useAuth is a hook, co-located for context access
export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return ctx;
}

export function useOptionalAuth(): AuthContextValue | null {
  return useContext(AuthContext);
}
