import { beforeEach, describe, expect, it, vi } from 'vitest';
import { authApi } from '../auth';

const { get, post } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post },
}));

describe('authApi', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
  });

  it('gets auth status', async () => {
    get.mockResolvedValueOnce({
      data: { authEnabled: true, loggedIn: false, setupState: 'no_password' },
    });

    const result = await authApi.getStatus();

    expect(get).toHaveBeenCalledWith('/api/v1/auth/status', { timeout: 8_000 });
    expect(result.authEnabled).toBe(true);
    expect(result.loggedIn).toBe(false);
    expect(result.setupState).toBe('no_password');
  });

  it('updates settings with all fields', async () => {
    post.mockResolvedValueOnce({ data: { authEnabled: true, loggedIn: true } });

    await authApi.updateSettings(true, 'pw', 'pw', 'old');

    expect(post).toHaveBeenCalledWith('/api/v1/auth/settings', {
      authEnabled: true,
      password: 'pw',
      passwordConfirm: 'pw',
      currentPassword: 'old',
    });
  });

  it('updates settings without optional passwords', async () => {
    post.mockResolvedValueOnce({ data: { authEnabled: false } });

    await authApi.updateSettings(false);

    expect(post).toHaveBeenCalledWith('/api/v1/auth/settings', { authEnabled: false });
  });

  it('logs in with and without password confirm', async () => {
    post.mockResolvedValueOnce({ data: {} }).mockResolvedValueOnce({ data: {} });

    await authApi.login('pw1');
    await authApi.login('pw1', 'pw1');

    expect(post).toHaveBeenNthCalledWith(1, '/api/v1/auth/login', { password: 'pw1' });
    expect(post).toHaveBeenNthCalledWith(2, '/api/v1/auth/login', { password: 'pw1', passwordConfirm: 'pw1' });
  });

  it('changes password and logs out', async () => {
    post.mockResolvedValueOnce({ data: {} }).mockResolvedValueOnce({ data: {} });

    await authApi.changePassword('old', 'new', 'new');
    await authApi.logout();

    expect(post).toHaveBeenNthCalledWith(1, '/api/v1/auth/change-password', {
      currentPassword: 'old',
      newPassword: 'new',
      newPasswordConfirm: 'new',
    });
    expect(post).toHaveBeenNthCalledWith(2, '/api/v1/auth/logout');
  });
});
