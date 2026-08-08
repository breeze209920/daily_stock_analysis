import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { TOP_SHOW_THRESHOLD, useSmartVisibility } from '../useSmartVisibility';

describe('useSmartVisibility', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('defaults to the given mode and persists changes', () => {
    const { result } = renderHook(() => useSmartVisibility('vz', 'pinned-open'));
    expect(result.current.mode).toBe('pinned-open');
    expect(result.current.visible).toBe(true);
    expect(localStorage.getItem('vz')).toBe('pinned-open');
  });

  it('reads persisted pinned modes and migrates stale auto values', () => {
    localStorage.setItem('vz2', 'pinned-closed');
    const { result } = renderHook(() => useSmartVisibility('vz2', 'pinned-open'));
    expect(result.current.mode).toBe('pinned-closed');
    expect(result.current.visible).toBe(false);

    localStorage.setItem('vz3', 'auto');
    const { result: r2 } = renderHook(() => useSmartVisibility('vz3', 'pinned-closed'));
    expect(r2.current.mode).toBe('pinned-closed');
    expect(localStorage.getItem('vz3')).toBe('pinned-closed');
  });

  it('auto / pinned-open modules stay in the page flow and ignore scroll', () => {
    const { result } = renderHook(() => useSmartVisibility('vz4', 'auto'));
    expect(result.current.visible).toBe(true);

    // 常驻页面流：滚动任意距离都不会收缩，避免阅读模块内容时误隐藏
    act(() => {
      result.current.handleScroll(600);
    });
    expect(result.current.visible).toBe(true);
  });

  it('pinned-closed modules auto-expand when scrolled to the sub-page top', () => {
    const { result } = renderHook(() => useSmartVisibility('vz5', 'pinned-closed'));
    expect(result.current.visible).toBe(false);

    // 停留在内容区（非顶部）：保持收起
    act(() => {
      result.current.handleScroll(800);
    });
    expect(result.current.visible).toBe(false);

    // 滚动回子页面顶部：自动展开，无需点击恢复
    act(() => {
      result.current.handleScroll(TOP_SHOW_THRESHOLD);
    });
    expect(result.current.visible).toBe(true);

    // 展开后再次下滑：保持展开（不再自动收缩）
    act(() => {
      result.current.handleScroll(1200);
    });
    expect(result.current.visible).toBe(true);
  });

  it('cycles through pin modes and re-collapses when entering pinned-closed', () => {
    const { result } = renderHook(() => useSmartVisibility('vz6', 'pinned-closed'));

    // 先展开
    act(() => {
      result.current.handleScroll(0);
    });
    expect(result.current.visible).toBe(true);

    // 循环：pinned-closed → pinned-open → auto → pinned-closed
    act(() => {
      result.current.togglePin();
    });
    expect(result.current.mode).toBe('pinned-open');
    expect(result.current.visible).toBe(true);

    act(() => {
      result.current.togglePin();
    });
    expect(result.current.mode).toBe('auto');
    expect(result.current.visible).toBe(true);

    act(() => {
      result.current.togglePin();
    });
    expect(result.current.mode).toBe('pinned-closed');
    expect(result.current.visible).toBe(false);
  });

  it('backToAuto re-enables auto mode and shows the module', () => {
    const { result } = renderHook(() => useSmartVisibility('vz7', 'pinned-closed'));
    act(() => {
      result.current.backToAuto();
    });
    expect(result.current.mode).toBe('auto');
    expect(result.current.visible).toBe(true);
  });
});
