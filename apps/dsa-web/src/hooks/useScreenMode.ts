import { useState, useEffect } from 'react';

/**
 * 屏幕/窗口全屏与最大化状态监听 Hook
 * 精准检测：
 * 1. 原生 HTML5 全屏状态 (document.fullscreenElement)
 * 2. 浏览器窗口最大化状态 (window.innerWidth/innerHeight 逼近屏幕可用物理分辨率)
 */
export function useScreenMode() {
  const [isFullscreenOrMaximized, setIsFullscreenOrMaximized] = useState<boolean>(() => {
    if (typeof window === 'undefined') return false;
    const isNativeFullscreen = Boolean(
      document.fullscreenElement ||
      (document as unknown as { webkitFullscreenElement?: Element }).webkitFullscreenElement
    );
    const isWindowMaximized =
      window.innerWidth >= (window.screen.availWidth - 24) &&
      window.innerHeight >= (window.screen.availHeight - 80);
    return isNativeFullscreen || isWindowMaximized;
  });

  useEffect(() => {
    let frame = 0;
    const checkScreenState = () => {
      const isNativeFullscreen = Boolean(
        document.fullscreenElement ||
        (document as unknown as { webkitFullscreenElement?: Element }).webkitFullscreenElement
      );
      const isWindowMaximized =
        window.innerWidth >= (window.screen.availWidth - 24) &&
        window.innerHeight >= (window.screen.availHeight - 80);
      setIsFullscreenOrMaximized(isNativeFullscreen || isWindowMaximized);
    };
    const scheduleCheck = () => {
      window.cancelAnimationFrame(frame);
      frame = window.requestAnimationFrame(checkScreenState);
    };

    window.addEventListener('resize', scheduleCheck);
    window.addEventListener('orientationchange', scheduleCheck);
    document.addEventListener('fullscreenchange', scheduleCheck);
    document.addEventListener('webkitfullscreenchange', scheduleCheck);

    return () => {
      window.cancelAnimationFrame(frame);
      window.removeEventListener('resize', scheduleCheck);
      window.removeEventListener('orientationchange', scheduleCheck);
      document.removeEventListener('fullscreenchange', scheduleCheck);
      document.removeEventListener('webkitfullscreenchange', scheduleCheck);
    };
  }, []);

  return {
    isFullscreenOrMaximized,
  };
}
