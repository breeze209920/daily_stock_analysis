import { useEffect, useRef, useState, type RefObject } from 'react';

interface UseInViewportOptions {
  /** 预展开距离，提前挂载即将滚入视口的图表，默认 160px */
  rootMargin?: string;
  /**
   * 命中后是否保持挂载，默认 true。
   *
   * 盯盘卡片销毁图表会把用户的缩放/平移状态一起丢掉，反复滚动体验很差；
   * 因此命中一次即常驻，仅用延迟挂载换取首屏渲染量。
   */
  once?: boolean;
}

/**
 * 元素是否进入视口（IntersectionObserver 封装）。
 *
 * 环境不支持 IntersectionObserver 时（含 jsdom 兜底）直接视为可见，
 * 保证测试与降级环境下图表照常挂载。
 */
export function useInViewport<T extends Element = HTMLDivElement>(
  options: UseInViewportOptions = {},
): [RefObject<T | null>, boolean] {
  const { rootMargin = '160px', once = true } = options;
  const ref = useRef<T | null>(null);
  const [inView, setInView] = useState(() => (
    typeof IntersectionObserver === 'undefined'
  ));

  useEffect(() => {
    if (inView && once) return undefined;
    const element = ref.current;
    if (!element) return undefined;
    // 不支持 IntersectionObserver 的环境已在初始 state 里判定为可见，这里无需再改状态
    if (typeof IntersectionObserver === 'undefined') return undefined;

    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries.some((entry) => entry.isIntersecting);
        if (visible) {
          setInView(true);
          if (once) observer.disconnect();
        } else if (!once) {
          setInView(false);
        }
      },
      { rootMargin },
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, [inView, once, rootMargin]);

  return [ref, inView];
}
