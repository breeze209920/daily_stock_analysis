import { Capacitor } from '@capacitor/core';

export function isNativeMobileAppRuntime(): boolean {
  try {
    return Capacitor.isNativePlatform();
  } catch {
    return false;
  }
}

export function isBrowserWebRuntime(): boolean {
  return !isNativeMobileAppRuntime();
}
