/**
 * 全局滚动容器工具（唯一入口）。
 *
 * 布局约定（见 components/layout/Shell.tsx）：
 * - `<main data-scroll-root>` 是普通页面的唯一滚动容器；
 * - 首页（HomePage 的 dashboard section）与聊天页（ChatPage 的消息 ScrollArea）
 *   在 main 内部自建滚动区，同样标记 `data-scroll-root`；
 * - 因此「回到顶部」「弹层滚动锁」等全局能力只依赖 `data-scroll-root`，
 *   不再假设 `main` 一定在滚动，也不需要在两套滚动模型之间判断。
 */

export const SCROLL_ROOT_ATTR = 'data-scroll-root';
const SCROLL_ROOT_SELECTOR = `[${SCROLL_ROOT_ATTR}]`;

/** 当前页面全部滚动容器（按 DOM 顺序）。 */
export function getScrollRoots(): HTMLElement[] {
  if (typeof document === 'undefined') return [];
  const roots = Array.from(document.querySelectorAll<HTMLElement>(SCROLL_ROOT_SELECTOR));
  if (roots.length > 0) return roots;
  // 兜底：未标记 data-scroll-root 的旧页面/独立预览页
  const main = document.querySelector<HTMLElement>('main');
  return main ? [main] : [];
}

/** 回到页面顶部：滚动所有已登记的滚动容器。 */
export function scrollToTop(behavior: ScrollBehavior = 'smooth'): void {
  for (const root of getScrollRoots()) {
    root.scrollTo?.({ top: 0, behavior });
  }
  // 兜底：body/window 仍可滚动的独立页面（如无 Shell 的预览页）
  if (typeof window !== 'undefined' && window.scrollY > 0) {
    window.scrollTo({ top: 0, behavior });
  }
}

let lockCount = 0;
let lockedTargets: Array<{ el: HTMLElement; overflow: string; overflowX: string }> = [];

/**
 * 锁定页面滚动（弹窗 / 抽屉 / 移动侧栏）。
 * 返回释放函数，支持重复调用；多层弹层同时打开时只在最后一层关闭后恢复。
 */
export function lockAppScroll(): () => void {
  if (typeof document === 'undefined') return () => {};

  lockCount += 1;
  if (lockCount === 1) {
    const targets = new Set<HTMLElement>([
      document.documentElement,
      document.body,
      ...getScrollRoots(),
    ]);
    lockedTargets = Array.from(targets).map((el) => {
      const snapshot = { el, overflow: el.style.overflow, overflowX: el.style.overflowX };
      el.style.overflow = 'hidden';
      return snapshot;
    });
  }

  let released = false;
  return () => {
    if (released) return;
    released = true;
    lockCount = Math.max(0, lockCount - 1);
    if (lockCount === 0) {
      for (const { el, overflow, overflowX } of lockedTargets) {
        el.style.overflow = overflow;
        el.style.overflowX = overflowX;
      }
      lockedTargets = [];
    }
  };
}
