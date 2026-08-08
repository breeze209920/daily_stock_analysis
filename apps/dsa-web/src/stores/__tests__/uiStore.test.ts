import { beforeEach, describe, expect, it } from 'vitest';
import { useUIStore } from '../uiStore';

describe('uiStore 用户偏好', () => {
  beforeEach(() => {
    useUIStore.setState({ isNoviceMode: false, notificationsEnabled: false });
  });

  it('toggles novice mode', () => {
    useUIStore.getState().toggleNoviceMode();
    expect(useUIStore.getState().isNoviceMode).toBe(true);
    useUIStore.getState().toggleNoviceMode();
    expect(useUIStore.getState().isNoviceMode).toBe(false);
  });

  it('sets novice mode explicitly', () => {
    useUIStore.getState().setNoviceMode(true);
    expect(useUIStore.getState().isNoviceMode).toBe(true);
  });

  it('sets notifications enabled', () => {
    useUIStore.getState().setNotificationsEnabled(true);
    expect(useUIStore.getState().notificationsEnabled).toBe(true);
  });

  it('defaults to normal mode (non-novice)', () => {
    expect(useUIStore.getState().isNoviceMode).toBe(false);
  });
});
