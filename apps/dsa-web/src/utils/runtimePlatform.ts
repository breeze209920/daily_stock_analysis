import { Capacitor } from '@capacitor/core';

type DesktopRuntimeWindow = Window & {
  dsaDesktop?: unknown;
};

export function isDesktopAppRuntime(): boolean {
  if (typeof window === 'undefined') {
    return false;
  }
  return Boolean((window as DesktopRuntimeWindow).dsaDesktop);
}

export function isNativeMobileAppRuntime(): boolean {
  try {
    return Capacitor.isNativePlatform();
  } catch {
    return false;
  }
}

export function isBrowserWebRuntime(): boolean {
  return !isDesktopAppRuntime() && !isNativeMobileAppRuntime();
}
