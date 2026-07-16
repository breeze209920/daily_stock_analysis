import React from 'react';
import { createPortal } from 'react-dom';
import { AlertCircle, LogIn, WifiOff, X, CreditCard, ServerCrash } from 'lucide-react';
import { useGlobalAlertStore } from '../../stores/globalAlertStore';

export const GlobalAlertModal: React.FC = () => {
  const { alertType, retryCallback, hideAlert } = useGlobalAlertStore();

  if (!alertType) return null;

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
    case 'no_token':
      title = '未检测到登录信息';
      message = '您需要登录才能继续访问系统功能。';
      icon = <LogIn className="h-6 w-6 text-cyan" />;
      actionText = '立即登录';
      onAction = handleGoToLogin;
      break;
    case 'token_expired':
      title = '登录信息已过期';
      message = '出于安全考虑，您的登录状态已失效，请重新登录。';
      icon = <AlertCircle className="h-6 w-6 text-amber-500" />;
      actionText = '重新登录';
      onAction = handleGoToLogin;
      break;
    case 'network_error':
      title = '网络连接异常';
      message = '无法连接服务器，请检查您的网络设置后重试。';
      icon = <WifiOff className="h-6 w-6 text-red-500" />;
      actionText = '重试连接';
      onAction = () => {
        hideAlert();
        if (retryCallback) retryCallback();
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

  const dialog = (
    <div
      className="fixed inset-0 z-[100] flex items-center justify-center bg-black/60 backdrop-blur-sm transition-all"
      onClick={hideAlert}
    >
      <div
        className="relative mx-4 w-full max-w-sm rounded-xl border border-border/70 bg-elevated p-6 shadow-2xl animate-in fade-in zoom-in duration-200"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          onClick={hideAlert}
          className="absolute right-4 top-4 rounded-md p-1 text-secondary-text hover:bg-hover hover:text-foreground transition-colors"
          aria-label="关闭"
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
        </div>
      </div>
    </div>
  );

  return createPortal(dialog, document.body);
};
