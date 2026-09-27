import React, { useCallback, useState } from 'react';
import { Globe2, LockKeyhole, MonitorSmartphone, ShieldAlert } from 'lucide-react';
import { Button, InlineAlert, Modal } from '../common';
import { isBrowserWebRuntime } from '../../utils/runtimePlatform';
import { useUiLanguage } from '../../contexts/UiLanguageContext';

const DISMISSED_AT_KEY = 'dsa:web-device-notice-dismissed-at';
const DEFAULT_REMIND_DAYS = 90;

function noticeEnabled(): boolean {
  return import.meta.env.VITE_WEB_DEVICE_NOTICE_ENABLED !== 'false';
}

function remindDays(): number {
  const configured = Number(import.meta.env.VITE_WEB_DEVICE_NOTICE_REMIND_DAYS);
  if (!Number.isFinite(configured)) {
    return DEFAULT_REMIND_DAYS;
  }
  return Math.min(3650, Math.max(1, Math.floor(configured)));
}

function shouldShowFirstUseNotice(): boolean {
  try {
    const dismissedAt = Number(window.localStorage.getItem(DISMISSED_AT_KEY) || '0');
    if (!Number.isFinite(dismissedAt) || dismissedAt <= 0) {
      return true;
    }
    return Date.now() - dismissedAt >= remindDays() * 24 * 60 * 60 * 1000;
  } catch {
    return true;
  }
}

const DeviceNoticeContent: React.FC = () => {
  const { t } = useUiLanguage();
  return (
    <div className="space-y-3 text-sm leading-6">
      <p className="font-medium text-foreground">{t('webDeviceNotice.summary')}</p>
      <div className="space-y-2 rounded-xl border border-amber-500/25 bg-amber-500/10 p-3 text-amber-200">
        <p className="flex items-start gap-2">
          <MonitorSmartphone className="mt-1 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{t('webDeviceNotice.sameBrowser')}</span>
        </p>
        <p className="flex items-start gap-2">
          <LockKeyhole className="mt-1 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{t('webDeviceNotice.keepStorage')}</span>
        </p>
        <p className="flex items-start gap-2">
          <Globe2 className="mt-1 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{t('webDeviceNotice.browserIsolation')}</span>
        </p>
      </div>
      <p className="text-xs text-muted-text">{t('webDeviceNotice.appRuntime')}</p>
    </div>
  );
};

export const WebBrowserDeviceNotice: React.FC<{ mode: 'modal' | 'inline' }> = ({
  mode,
}) => {
  const isWeb = isBrowserWebRuntime();
  const enabled = isWeb && noticeEnabled();
  const { t } = useUiLanguage();
  const [open, setOpen] = useState(() => enabled && shouldShowFirstUseNotice());

  const dismiss = useCallback(() => {
    try {
      window.localStorage.setItem(DISMISSED_AT_KEY, String(Date.now()));
    } catch {
      // The notice remains usable even when browser storage is unavailable.
    }
    setOpen(false);
  }, []);

  if (!enabled) {
    return null;
  }

  if (mode === 'inline') {
    return (
      <InlineAlert
        title={t('webDeviceNotice.inlineTitle')}
        message={t('webDeviceNotice.inlineMessage')}
        variant="warning"
        className="mb-3"
      />
    );
  }

  return (
    <Modal
      open={open}
      onCancel={dismiss}
      maskClosable={false}
      title={
        <span className="flex items-center gap-2">
          <ShieldAlert className="h-5 w-5 text-amber-400" aria-hidden="true" />
          {t('webDeviceNotice.title')}
        </span>
      }
      footer={
        <Button type="button" variant="primary" onClick={dismiss}>
          {t('webDeviceNotice.confirm')}
        </Button>
      }
    >
      <DeviceNoticeContent />
    </Modal>
  );
};

export default WebBrowserDeviceNotice;
