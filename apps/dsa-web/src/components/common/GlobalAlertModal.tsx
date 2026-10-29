import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { AlertCircle, WifiOff, X, CreditCard, ServerCrash } from 'lucide-react';
import { useGlobalAlertStore } from '../../stores/globalAlertStore';
import { uiText } from '../../i18n/translate';

/** 网络异常弹窗自动重试：展示后延迟自动重连，最多尝试 2 次，避免用户反复手动点击 */
const AUTO_RETRY_DELAY_MS = 4000;
const MAX_AUTO_RETRY = 2;

export const GlobalAlertModal: React.FC = () => {
  const { alertType, retryCallback, detail, hideAlert } = useGlobalAlertStore();
  const [isOnline, setIsOnline] = useState(
    () => typeof navigator === 'undefined' || navigator.onLine,
  );
  const autoRetryCountRef = useRef(0);
  const prevTypeRef = useRef(alertType);

  // 监听浏览器在线状态：离线提示「网络已断开」，恢复后自动重连
  useEffect(() => {
    const handleOnline = () => setIsOnline(true);
    const handleOffline = () => setIsOnline(false);
    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);
    return () => {
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
    };
  }, []);

  // 网络异常弹窗自动重试：仅对「新一次网络故障」重置次数；
  // 重试失败重新投递同一类型弹窗时不清零，避免无限自动重试。
  useEffect(() => {
    if (prevTypeRef.current !== alertType) {
      prevTypeRef.current = alertType;
      autoRetryCountRef.current = 0;
    }
  }, [alertType]);

  useEffect(() => {
    if (alertType !== 'network_error') return;
    if (!isOnline || !retryCallback || autoRetryCountRef.current >= MAX_AUTO_RETRY) return;
    autoRetryCountRef.current += 1;
    const timer = window.setTimeout(() => {
      Promise.resolve(retryCallback())
        .then(() => hideAlert()) // 重试成功：网络已恢复，自动关闭弹窗，避免一直挂屏
        .catch(() => {
          /* 重试仍失败：保留弹窗等待用户操作 */
        });
    }, AUTO_RETRY_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [alertType, isOnline, retryCallback, hideAlert]);

  if (!alertType || alertType === 'no_token') return null;

  let title = '';
  let message = '';
  let icon = null;
  let actionText = '';
  let onAction = () => {};

  const handleGoToLogin = () => {
    hideAlert();
    const path = window.location.pathname + window.location.search;
    if (!path.startsWith('/login')) {
      const redirect = encodeURIComponent(path);
      window.location.assign(`/login?redirect=${redirect}`);
    }
  };

  switch (alertType) {
    case 'token_expired':
      title = '登录信息已过期';
      message = '出于安全考虑，您的登录状态已失效，请重新登录。';
      icon = <AlertCircle className="h-6 w-6 text-amber-500" />;
      actionText = '重新登录';
      onAction = handleGoToLogin;
      break;
    case 'network_error':
      title = isOnline ? '网络连接异常' : '网络已断开';
      message = isOnline
        ? (detail ?? '无法连接服务器，系统已自动重试。请检查网络设置后重试，或稍后再试。')
        : '当前网络已断开，恢复网络后将自动重新连接。';
      icon = <WifiOff className="h-6 w-6 text-red-500" />;
      actionText = '重试连接';
      onAction = () => {
        hideAlert();
        if (retryCallback) void retryCallback();
      };
      break;
    case 'payment_required':
      title = '服务需付费或额度不足';
      message = '您的请求由于计费限制未能完成，请检查相关服务的额度或账户余额。';
      icon = <CreditCard className="h-6 w-6 text-purple-500" />;
      actionText = '我知道了';
      onAction = hideAlert;
      break;
    case 'gateway_error':
      title = '后端服务网关异常';
      message = '可能后端进程崩溃重启中或网络代理受限，请稍后重试。';
      icon = <ServerCrash className="h-6 w-6 text-orange-500" />;
      actionText = '重试连接';
      onAction = () => {
        hideAlert();
        if (retryCallback) retryCallback();
      };
      break;
  }

  const card = (
    <div
      className="relative w-full max-w-sm rounded-xl border border-border/70 bg-elevated p-6 shadow-2xl animate-in fade-in zoom-in duration-200"
      onClick={(e) => e.stopPropagation()}
    >
      <button
        onClick={hideAlert}
        className="absolute right-4 top-4 rounded-md p-1 text-secondary-text hover:bg-hover hover:text-foreground transition-colors"
        aria-label={uiText('auto.components.207')}
      >
        <X className="h-4 w-4" />
      </button>

      <div className="flex flex-col items-center text-center">
        <div className="mb-4 rounded-full bg-hover p-3">
          {icon}
        </div>
        <h3 className="mb-2 text-lg font-medium text-foreground">{title}</h3>
        <p className="text-sm text-secondary-text mb-6 leading-relaxed">
          {message}
        </p>

        <button
          type="button"
          onClick={onAction}
          className={`w-full rounded-lg px-4 py-2.5 text-sm font-medium text-foreground transition-colors shadow-lg ${
            alertType === 'network_error' ? 'bg-red-500/80 hover:bg-red-500 shadow-red-500/20' :
            alertType === 'gateway_error' ? 'bg-orange-500/80 hover:bg-orange-500 shadow-orange-500/20' :
            alertType === 'payment_required' ? 'bg-purple-500/80 hover:bg-purple-500 shadow-purple-500/20' :
            'bg-cyan/80 hover:bg-cyan shadow-cyan/20'
          }`}
        >
          {actionText}
        </button>

        {(alertType === 'network_error' || alertType === 'gateway_error') && (
          <button
            type="button"
            onClick={hideAlert}
            className="mt-2 w-full rounded-lg px-4 py-2 text-xs text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
          >
            {uiText('auto.components.208')}
          </button>
        )}
      </div>
    </div>
  );

  // 网络异常不改用全屏遮罩：跨境弱网下单次抖动很常见，用阻塞式弹窗会打断正在进行的
  // 浏览与输入。这里只挂右下角浮层提示，任意请求成功或重试成功都会自动关闭。
  if (alertType === 'network_error') {
    return createPortal(
      <div className="pointer-events-none fixed inset-x-0 bottom-4 z-[100] flex justify-end px-4 sm:inset-x-auto sm:right-4 sm:px-0">
        <div className="pointer-events-auto w-full max-w-sm">{card}</div>
      </div>,
      document.body,
    );
  }

  const dialog = (
    <div
      className="fixed inset-0 z-[100] flex items-center justify-center bg-black/60 backdrop-blur-sm transition-all"
      onClick={hideAlert}
    >
      <div className="mx-4 w-full max-w-sm">{card}</div>
    </div>
  );

  return createPortal(dialog, document.body);
};
