/**
 * Utility functions for HTML5 Web Notifications and PWA
 */

export const isNotificationSupported = () => {
  return 'Notification' in window;
};

export const isIOS = () => {
  return /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
};

export const isStandalone = () => {
  const media = window.matchMedia('(display-mode: standalone)');
  return media.matches || (window.navigator as { standalone?: boolean }).standalone === true;
};

export const requestNotificationPermission = async (): Promise<boolean> => {
  if (!isNotificationSupported()) {
    alert("您的浏览器不支持消息推送");
    return false;
  }

  // iOS constraints: Needs to be added to homescreen first in iOS 16.4+
  if (isIOS() && !isStandalone()) {
    alert("苹果手机用户请先点击底部中间的【分享】按钮，选择【添加到主屏幕】。\n然后在主屏幕打开应用即可开启极速推送！");
    return false;
  }

  try {
    const permission = await Notification.requestPermission();
    if (permission === 'granted') {
      return true;
    } else {
      alert("推送权限未开启，请在浏览器设置中允许通知");
      return false;
    }
  } catch (error) {
    console.error("Error requesting notification permission:", error);
    return false;
  }
};

export const sendNotification = (title: string, body: string, icon: string = '/vite.svg') => {
  if (!isNotificationSupported() || Notification.permission !== 'granted') {
    return;
  }

  try {
    // If service worker is ready, use it to show notification (works better on mobile)
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.ready.then((registration) => {
        registration.showNotification(title, {
          body,
          icon,
          badge: icon,
          requireInteraction: false
        });
      }).catch(() => {
        // Fallback to normal Notification
        new Notification(title, { body, icon });
      });
    } else {
      new Notification(title, { body, icon });
    }
  } catch (e) {
    console.error("Failed to send notification", e);
  }
};

