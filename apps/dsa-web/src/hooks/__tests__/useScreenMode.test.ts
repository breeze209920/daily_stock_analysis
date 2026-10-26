import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { useScreenMode } from '../useScreenMode';

describe('useScreenMode Hook', () => {
  const originalInnerWidth = window.innerWidth;
  const originalInnerHeight = window.innerHeight;

  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    Object.defineProperty(window, 'innerWidth', { writable: true, configurable: true, value: originalInnerWidth });
    Object.defineProperty(window, 'innerHeight', { writable: true, configurable: true, value: originalInnerHeight });
  });

  it('应该在普通窗口大小时返回 isFullscreenOrMaximized 为 false', () => {
    Object.defineProperty(window, 'innerWidth', { writable: true, configurable: true, value: 1200 });
    Object.defineProperty(window, 'innerHeight', { writable: true, configurable: true, value: 800 });
    Object.defineProperty(window.screen, 'availWidth', { writable: true, configurable: true, value: 1920 });
    Object.defineProperty(window.screen, 'availHeight', { writable: true, configurable: true, value: 1080 });

    const { result } = renderHook(() => useScreenMode());
    expect(result.current.isFullscreenOrMaximized).toBe(false);
  });

  it('应该在全屏或最大化时返回 isFullscreenOrMaximized 为 true', () => {
    Object.defineProperty(window, 'innerWidth', { writable: true, configurable: true, value: 1920 });
    Object.defineProperty(window, 'innerHeight', { writable: true, configurable: true, value: 1050 });
    Object.defineProperty(window.screen, 'availWidth', { writable: true, configurable: true, value: 1920 });
    Object.defineProperty(window.screen, 'availHeight', { writable: true, configurable: true, value: 1080 });

    const { result } = renderHook(() => useScreenMode());
    expect(result.current.isFullscreenOrMaximized).toBe(true);
  });

  it('应该能响应 resize 事件并动态更新状态', async () => {
    Object.defineProperty(window, 'innerWidth', { writable: true, configurable: true, value: 1000 });
    Object.defineProperty(window, 'innerHeight', { writable: true, configurable: true, value: 700 });
    Object.defineProperty(window.screen, 'availWidth', { writable: true, configurable: true, value: 1920 });
    Object.defineProperty(window.screen, 'availHeight', { writable: true, configurable: true, value: 1080 });

    const { result } = renderHook(() => useScreenMode());
    expect(result.current.isFullscreenOrMaximized).toBe(false);

    act(() => {
      Object.defineProperty(window, 'innerWidth', { writable: true, configurable: true, value: 1920 });
      Object.defineProperty(window, 'innerHeight', { writable: true, configurable: true, value: 1050 });
      window.dispatchEvent(new Event('resize'));
    });

    await waitFor(() => {
      expect(result.current.isFullscreenOrMaximized).toBe(true);
    });
  });
});
