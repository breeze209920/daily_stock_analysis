import { useCallback, useEffect, useState } from 'react';

/** 模块显隐模式：auto=随页面滚动浏览 / pinned-open=锁定显示 / pinned-closed=收起（滚动到页面顶部自动展开） */
export type VisibilityMode = 'auto' | 'pinned-open' | 'pinned-closed';

/** 主滚动区距顶部多少像素内视为“子页面顶部”，收起模块自动展开 */
export const TOP_SHOW_THRESHOLD = 48;

/**
 * 模块显隐 Hook（大盘天气 / 开盘前研判 / 最新选股成果 / T+0 矩阵共用）
 *
 * 新语义（1.3：连续页面体验）：
 * - auto / pinned-open：模块常驻页面顶部滚动流，随页面自然浏览，不再“滑动即收缩”；
 * - pinned-closed：模块收起（不占布局空间），子页面内容默认从顶部开始；
 *   当用户滚动到子页面顶部（主滚动区 scrollTop <= TOP_SHOW_THRESHOLD）时自动展开，
 *   无需点击“恢复”；展开后保持，再次点击显隐按钮可重新收起。
 *
 * 模式选择持久化到 localStorage；旧的 auto 默认值会一次性迁移为默认模式。
 */
export function useSmartVisibility(storageKey: string, defaultMode: VisibilityMode = 'pinned-closed') {
  const [mode, setMode] = useState<VisibilityMode>(() => {
    // 未设置过时使用调用方默认（天气 / T+0 默认收起；选股成果 / 开盘前研判默认常驻）。
    // 历史存储的 'auto' 视为未设置，一并迁移为默认模式。
    if (typeof window === 'undefined') return defaultMode;
    try {
      const saved = window.localStorage.getItem(storageKey);
      return saved === 'pinned-open' || saved === 'pinned-closed' ? saved : defaultMode;
    } catch {
      return defaultMode;
    }
  });
  /** 收起模块是否已自动展开（滚动到页面顶部后置 true，切换显隐模式时重置） */
  const [autoVisible, setAutoVisible] = useState(false);

  useEffect(() => {
    try {
      window.localStorage.setItem(storageKey, mode);
    } catch {
      /* localStorage 不可用时忽略 */
    }
  }, [mode, storageKey]);

  /** auto / pinned-open 常驻页面流；pinned-closed 收起，滚动到顶部时自动展开 */
  const visible = mode === 'pinned-closed' ? autoVisible : true;

  /** 由主滚动容器 onScroll 驱动：滚动到子页面顶部时自动展开收起模块 */
  const handleScroll = useCallback(
    (scrollTop: number) => {
      if (mode !== 'pinned-closed' || autoVisible) return;
      if (scrollTop <= TOP_SHOW_THRESHOLD) {
        setAutoVisible(true);
      }
    },
    [mode, autoVisible],
  );

  /** 三态循环：智能 → 收起 → 锁定显示 → 智能（进入“收起”时重置自动展开标记） */
  const togglePin = useCallback(() => {
    setMode((m) => (m === 'auto' ? 'pinned-closed' : m === 'pinned-closed' ? 'pinned-open' : 'auto'));
    setAutoVisible(false);
  }, []);

  /** 回到智能跟随模式，并立即展开模块 */
  const backToAuto = useCallback(() => {
    setAutoVisible(true);
    setMode('auto');
  }, []);

  return { visible, mode, handleScroll, togglePin, backToAuto };
}
