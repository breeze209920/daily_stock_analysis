import { describe, expect, it } from 'vitest';
import { useGlobalAlertStore } from '../globalAlertStore';

describe('globalAlertStore 全局告警', () => {
  it('starts with no alert', () => {
    expect(useGlobalAlertStore.getState().alertType).toBeNull();
  });

  it('shows and hides alerts with retry callback', () => {
    const retry = () => undefined;
    useGlobalAlertStore.getState().showAlert('token_expired', retry);
    expect(useGlobalAlertStore.getState().alertType).toBe('token_expired');
    expect(useGlobalAlertStore.getState().retryCallback).toBe(retry);

    useGlobalAlertStore.getState().hideAlert();
    expect(useGlobalAlertStore.getState().alertType).toBeNull();
    expect(useGlobalAlertStore.getState().retryCallback).toBeUndefined();
  });
});
