import { beforeEach, describe, expect, it } from 'vitest';
import { useUIStore } from '../uiStore';

describe('uiStore 用户偏好', () => {
  beforeEach(() => {
    useUIStore.setState({ notificationsEnabled: false });
  });

  it('sets notifications enabled', () => {
    useUIStore.getState().setNotificationsEnabled(true);
    expect(useUIStore.getState().notificationsEnabled).toBe(true);
  });
});
