import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { AlertCircle, Loader2, WifiOff, X, CreditCard, ServerCrash } from 'lucide-react';
import { useGlobalAlertStore } from '../../stores/globalAlertStore';
import { probeServerConnection } from '../../api';
import { AppMessage } from './Message';
import { uiText } from '../../i18n/translate';

/** 网络异常弹窗自动重试：展示后延迟自动重连，最多尝试 2 次，避免用户反复手动点击 */
const AUTO_RETRY_DELAY_MS = 4000;
const MAX_AUTO_RETRY = 2;

export const GlobalAlertModal: React.FC = () => {
  const { alertType, retryCallback, detail, alertId, hideAlert } = useGlobalAlertStore();
  const [isOnline, setIsOnline] = useState(
    () => typeof navigator === 'undefined' || navigator.onLine,
  );
  // 重试状态与当前提示文案绑定：新提示出现时旧状态自动失效，无需额外重置副作用
  const [retryState, setRetryState] = useState<{
    alertKey: string;
    retrying: boolean;
    feedback: string | null;
  }>({ alertKey: '', retrying: false, feedback: null });
  const autoRetryCountRef = useRef(0);
  const prevTypeRef = useRef(alertType);
  const retryingRef = useRef(false);
  const primaryBtnRef = useRef<HTMLButtonElement | null>(null);

  const networkAlertKey = `${alertId}:${detail ?? ''}`;
  const retrying = retryState.alertKey === networkAlertKey && retryState.retrying;
  const retryFeedback = retryState.alertKey === networkAlertKey ? retryState.feedback : null;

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
    if (!isOnline || autoRetryCountRef.current >= MAX_AUTO_RETRY) return;
    autoRetryCountRef.current += 1;
    const reconnect = retryCallback ?? probeServerConnection;
    const timer = window.setTimeout(() => {
      if (retryingRef.current) return;
      Promise.resolve(reconnect())
        .then(() => {
          AppMessage.success({ message: '连接已恢复', description: '服务端已重新响应，数据已恢复同步' });
          hideAlert(); // 重试成功：网络已恢复，自动关闭弹窗，避免一直挂屏
        })
        .catch(() => {
          // 自动重试仍失败：保留弹窗，并给出下一步操作反馈
          setRetryState({
            alertKey: networkAlertKey,
            retrying: false,
            feedback: typeof navigator !== 'undefined' && navigator.onLine === false
              ? '当前网络已断开，请恢复网络后再试。'
              : '自动重试未成功，请检查本地网络设置后重试。',
          });
        });
    }, AUTO_RETRY_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [alertType, isOnline, retryCallback, hideAlert, networkAlertKey]);

  // 手动重试：先进入「正在重试」态，等待真实连接结果后再关闭或展示失败反馈
  const runNetworkRetry = useCallback(async () => {
    if (retryingRef.current) return;
    retryingRef.current = true;
    setRetryState({ alertKey: networkAlertKey, retrying: true, feedback: null });
    let feedback: string | null = null;
    try {
      const reconnect = retryCallback ?? probeServerConnection;
      await reconnect();
      AppMessage.success({ message: '连接已恢复', description: '服务端已重新响应，数据已恢复同步' });
      hideAlert();
    } catch {
      feedback = typeof navigator !== 'undefined' && navigator.onLine === false
        ? '当前网络已断开，请恢复网络后再试。'
        : '仍然无法连接服务器，请检查本地网络设置后重试。';
    } finally {
      retryingRef.current = false;
      // 若期间已切换到别的提示，只更新属于当前提示的状态
      setRetryState((prev) => (
        prev.alertKey === networkAlertKey
          ? { alertKey: networkAlertKey, retrying: false, feedback: feedback ?? prev.feedback }
          : prev
      ));
    }
  }, [hideAlert, retryCallback, networkAlertKey]);

  // Esc 关闭当前提示，与「稍后再说」行为一致
  useEffect(() => {
    if (!alertType || alertType === 'no_token') return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') hideAlert();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [alertType, hideAlert]);

  // 打开时把焦点交给主操作按钮，关闭后还给触发元素，键盘用户不会丢失位置
  useEffect(() => {
    if (!alertType || alertType === 'no_token') return;
    const previous = document.activeElement as HTMLElement | null;
    primaryBtnRef.current?.focus();
    return () => {
      if (previous && typeof previous.focus === 'function') previous.focus();
    };
  }, [alertType]);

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
        void runNetworkRetry();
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
        if (retryCallback) void retryCallback();
      };
      break;
  }

  const isNetworkError = alertType === 'network_error';
  const isOffline = isNetworkError && !isOnline;
  const showAutoProgress = isNetworkError && isOnline && !retrying && !retryFeedback;

  const card = (
    <div
      role={isNetworkError ? 'alertdialog' : 'dialog'}
      aria-modal={isNetworkError ? false : true}
      aria-live={isNetworkError ? 'assertive' : undefined}
      aria-labelledby="global-alert-title"
      aria-describedby="global-alert-message"
      className={`relative w-full max-w-sm overflow-hidden rounded-xl border bg-elevated p-6 shadow-2xl animate-in fade-in zoom-in duration-200 ${
        isNetworkError && !isOffline ? 'border-red-500/25' : 'border-border/70'
      }`}
      onClick={(e) => e.stopPropagation()}
    >
      {showAutoProgress && (
        <div
          className="pointer-events-none absolute inset-x-0 top-0 h-0.5 overflow-hidden bg-red-500/10"
          aria-hidden="true"
          data-testid="network-auto-progress"
        >
          <div
            className="h-full w-full origin-left bg-red-500"
            style={{ animation: `netAlertCountdown ${AUTO_RETRY_DELAY_MS}ms linear forwards` }}
          />
        </div>
      )}
      <button
        onClick={hideAlert}
        className="absolute right-4 top-4 rounded-md p-1 text-secondary-text hover:bg-hover hover:text-foreground transition-colors"
        aria-label={uiText('auto.components.207')}
      >
        <X className="h-4 w-4" />
      </button>

      <div className="flex flex-col items-center text-center">
        <div className={`mb-4 rounded-full p-3 ${isNetworkError && !isOffline ? 'bg-red-500/10' : 'bg-hover'}`}>
          {icon}
        </div>
        <h3 id="global-alert-title" className="mb-2 text-lg font-medium text-foreground">{title}</h3>
        <p
          id="global-alert-message"
          className={`text-sm text-secondary-text leading-relaxed ${
            isNetworkError && retryFeedback ? 'mb-3' : 'mb-6'
          }`}
        >
          {message}
        </p>

        {isNetworkError && retryFeedback && (
          <p
            role="status"
            aria-live="polite"
            className="mb-4 flex w-full items-start gap-1.5 text-left text-xs leading-relaxed text-red-500"
          >
            <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{retryFeedback}</span>
          </p>
        )}

        <button
          type="button"
          ref={primaryBtnRef}
          onClick={onAction}
          disabled={isNetworkError && retrying}
          aria-busy={isNetworkError ? retrying : undefined}
          className={`w-full rounded-lg px-4 py-2.5 text-sm font-medium transition-colors shadow-lg focus-visible:outline-none focus-visible:ring-4 disabled:cursor-not-allowed disabled:opacity-70 ${
            alertType === 'network_error' ? 'bg-red-500 text-white hover:bg-red-600 shadow-red-500/20 focus-visible:ring-red-500/25' :
            alertType === 'gateway_error' ? 'bg-orange-500/80 text-foreground hover:bg-orange-500 shadow-orange-500/20 focus-visible:ring-orange-500/20' :
            alertType === 'payment_required' ? 'bg-purple-500/80 text-foreground hover:bg-purple-500 shadow-purple-500/20 focus-visible:ring-purple-500/20' :
            'bg-cyan/80 text-foreground hover:bg-cyan shadow-cyan/20 focus-visible:ring-cyan/20'
          }`}
        >
          {isNetworkError && retrying ? (
            <span className="inline-flex items-center justify-center gap-2">
              <Loader2 className="h-4 w-4 animate-spin" />
              {uiText('auto.components.2622')}
            </span>
          ) : actionText}
        </button>

        {(alertType === 'network_error' || alertType === 'gateway_error') && (
          <button
            type="button"
            onClick={hideAlert}
            className="mt-2 w-full rounded-lg px-4 py-2 text-xs text-secondary-text transition-colors hover:bg-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-cyan/10"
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
      <div className="pointer-events-none fixed inset-x-0 dock-safe-bottom z-toast flex justify-end px-4 sm:inset-x-auto sm:right-4 sm:px-0">
        <div className="pointer-events-auto w-full max-w-sm">{card}</div>
      </div>,
      document.body,
    );
  }

  const dialog = (
    <div
      className="fixed inset-0 z-modal flex items-center justify-center bg-black/60 backdrop-blur-sm transition-all"
      onClick={hideAlert}
    >
      <div className="mx-4 w-full max-w-sm">{card}</div>
    </div>
  );

  return createPortal(dialog, document.body);
};
