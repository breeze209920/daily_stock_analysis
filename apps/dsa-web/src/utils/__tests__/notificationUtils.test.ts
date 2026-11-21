import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  isIOS,
  isNotificationSupported,
  isStandalone,
  requestNotificationPermission,
  sendNotification,
} from '../notificationUtils';

describe('notificationUtils', () => {
  const originalUserAgent = navigator.userAgent;
  const originalPlatform = navigator.platform;
  const originalNotification = (globalThis as any).Notification;

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    Object.defineProperty(navigator, 'userAgent', { value: originalUserAgent, configurable: true });
    Object.defineProperty(navigator, 'platform', { value: originalPlatform, configurable: true });
    Object.defineProperty(window.navigator, 'standalone', { value: undefined, configurable: true });
    if (originalNotification === undefined) {
      delete (globalThis as any).Notification;
    } else {
      (globalThis as any).Notification = originalNotification;
    }
  });

  it('detects notification support', () => {
    expect(isNotificationSupported()).toBe(false);
    (globalThis as any).Notification = class {};
    expect(isNotificationSupported()).toBe(true);
  });

  it('detects iOS via user agent', () => {
    Object.defineProperty(navigator, 'userAgent', { value: 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X)', configurable: true });
    Object.defineProperty(navigator, 'platform', { value: 'iPhone', configurable: true });
    expect(isIOS()).toBe(true);
  });

  it('detects standalone display mode', () => {
    window.matchMedia = vi.fn().mockReturnValue({ matches: true }) as any;
    expect(isStandalone()).toBe(true);

    window.matchMedia = vi.fn().mockReturnValue({ matches: false }) as any;
    Object.defineProperty(window.navigator, 'standalone', { value: true, configurable: true });
    expect(isStandalone()).toBe(true);
  });

  it('rejects permission request when notifications unsupported', async () => {
    const alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {});
    const ok = await requestNotificationPermission();
    expect(ok).toBe(false);
    expect(alertSpy).toHaveBeenCalled();
  });

  it('rejects iOS users not in standalone mode', async () => {
    Object.defineProperty(navigator, 'userAgent', { value: 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X)', configurable: true });
    Object.defineProperty(navigator, 'platform', { value: 'iPhone', configurable: true });
    window.matchMedia = vi.fn().mockReturnValue({ matches: false }) as any;
    (globalThis as any).Notification = class {
      static permission = 'default';
      static requestPermission = vi.fn();
    };
    const alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {});
    const ok = await requestNotificationPermission();
    expect(ok).toBe(false);
    expect(alertSpy).toHaveBeenCalledWith(expect.stringContaining('添加到主屏幕'));
  });

  it('requests permission and resolves granted', async () => {
    (globalThis as any).Notification = class {
      static permission = 'default';
      static requestPermission = vi.fn().mockResolvedValue('granted');
    };
    const ok = await requestNotificationPermission();
    expect(ok).toBe(true);
  });

  it('requests permission and resolves denied', async () => {
    (globalThis as any).Notification = class {
      static permission = 'default';
      static requestPermission = vi.fn().mockResolvedValue('denied');
    };
    const alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {});
    const ok = await requestNotificationPermission();
    expect(ok).toBe(false);
    expect(alertSpy).toHaveBeenCalled();
  });

  it('handles permission request errors', async () => {
    (globalThis as any).Notification = class {
      static permission = 'default';
      static requestPermission = vi.fn().mockRejectedValue(new Error('boom'));
    };
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const ok = await requestNotificationPermission();
    expect(ok).toBe(false);
    expect(consoleSpy).toHaveBeenCalled();
  });

  it('always requests permission and resolves true when granted', async () => {
    const requestPermission = vi.fn().mockResolvedValue('granted');
    (globalThis as any).Notification = class {
      static permission = 'granted';
      static requestPermission = requestPermission;
    };
    const ok = await requestNotificationPermission();
    expect(ok).toBe(true);
    expect(requestPermission).toHaveBeenCalledTimes(1);
  });

  it('skips sendNotification when unsupported or permission missing', () => {
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    sendNotification('标题', '内容');
    expect(consoleSpy).not.toHaveBeenCalled();
  });

  it('sends notification via service worker when ready', async () => {
    const showNotification = vi.fn();
    (globalThis as any).Notification = class {
      static permission = 'granted';
    };
    Object.defineProperty(window.navigator, 'serviceWorker', {
      value: {
        ready: Promise.resolve({ showNotification }),
      },
      configurable: true,
    });

    sendNotification('标题', '内容', '/icon.png');
    await Promise.resolve();

    expect(showNotification).toHaveBeenCalledWith('标题', expect.objectContaining({ body: '内容', icon: '/icon.png' }));
  });

  it('falls back to Notification when service worker rejects', async () => {
    let fallbackCtor: any = null;
    (globalThis as any).Notification = class {
      static permission = 'granted';
      constructor(title: string, opts: unknown) {
        fallbackCtor = { title, opts };
      }
    };
    Object.defineProperty(window.navigator, 'serviceWorker', {
      value: {
        ready: Promise.reject(new Error('no sw')),
      },
      configurable: true,
    });

    sendNotification('标题', '内容');
    await Promise.resolve();
    await Promise.resolve();

    expect(fallbackCtor).not.toBeNull();
    expect(fallbackCtor.title).toBe('标题');
  });

  it('swallows notification errors', async () => {
    (globalThis as any).Notification = class {
      static permission = 'granted';
      constructor() {
        throw new Error('ctor fail');
      }
    };
    Object.defineProperty(window.navigator, 'serviceWorker', {
      value: undefined,
      configurable: true,
    });
    const consoleSpy = vi.spyOn(console, 'error').mockImplementation(() => {});

    sendNotification('标题', '内容');
    expect(consoleSpy).toHaveBeenCalled();
  });
});
