import React, { useCallback, useEffect, useState } from 'react';
import { ChevronRight, Globe2, LockKeyhole, MonitorSmartphone, Phone, ShieldAlert, UserRound } from 'lucide-react';
import { Button, InlineAlert, Modal } from '../common';
import { isBrowserWebRuntime } from '../../utils/runtimePlatform';
import { getDeviceMachineCode } from '../../utils/deviceIdentity';
import { platformApi, type PlatformAccessInfo } from '../../api/platform';
import { useOptionalAuth } from '../../contexts/AuthContext';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { useContactBook } from '../../hooks/useContactBook';

/** 授权详情弹窗（AuthorizationCapsule）监听该事件后展开「授权有效」详情。 */
export const OPEN_AUTHORIZATION_DETAIL_EVENT = 'dsa:open-authorization-detail';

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

/**
 * 极简的电脑信息：只区分浏览器能可靠判断的系统家族。
 * Windows 11 的 UA 仍是 Windows NT 10.0，因此合并展示。
 */
function describePlatform(): string {
  if (typeof navigator === 'undefined') return '-';
  const ua = navigator.userAgent || '';
  if (/Windows NT 10/.test(ua)) return 'Windows 10/11';
  if (/Windows NT 6\.3/.test(ua)) return 'Windows 8.1';
  if (/Windows/.test(ua)) return 'Windows';
  if (/Mac OS X/.test(ua)) return 'macOS';
  if (/Android/.test(ua)) return 'Android';
  if (/iPhone|iPad|iPod/.test(ua)) return 'iOS';
  if (/Linux/.test(ua)) return 'Linux';
  return '-';
}

/** 剩余时长：与授权详情面板保持同一口径（试用按小时/分钟，永久直接标注）。 */
function formatRemaining(
  access: PlatformAccessInfo | null,
  t: ReturnType<typeof useUiLanguage>['t'],
): string {
  if (!access || access.access_type === 'none') return '';
  if (access.access_type === 'trial') {
    const remaining = Math.max(0, access.remaining_seconds ?? 0);
    const hours = Math.floor(remaining / 3600);
    const minutes = Math.floor((remaining % 3600) / 60);
    return hours > 0
      ? t('authorization.hours', { count: hours })
      : t('authorization.minutes', { count: minutes });
  }
  if (access.is_permanent) return t('authorization.permanent');
  if (access.expires_at) {
    const date = new Date(access.expires_at);
    if (!Number.isNaN(date.getTime())) return date.toLocaleDateString();
  }
  return access.label || '';
}

const NoticeInfoRow: React.FC<{ label: string; value: string; mono?: boolean }> = ({
  label,
  value,
  mono = false,
}) => (
  <div className="grid grid-cols-[6rem_minmax(0,1fr)] items-start gap-3">
    <span className="text-xs leading-6 text-secondary-text">{label}</span>
    <span
      className={`min-w-0 break-all text-right text-xs font-medium leading-6 text-foreground ${mono ? 'font-mono' : ''}`}
    >
      {value || '-'}
    </span>
  </div>
);

const NoticeCard: React.FC<{
  title: string;
  icon: React.ReactNode;
  onOpen: () => void;
  children: React.ReactNode;
}> = ({ title, icon, onOpen, children }) => (
  <div
    role="button"
    tabIndex={0}
    onClick={onOpen}
    onKeyDown={(event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        onOpen();
      }
    }}
    className="cursor-pointer space-y-1.5 rounded-xl border border-border/40 bg-surface/40 p-3 transition hover:border-sky-500/40 hover:bg-surface/70 focus-visible:border-sky-500/60 focus-visible:outline-none"
  >
    <p className="flex items-center gap-2 text-sm font-semibold text-foreground">
      <span className="shrink-0 text-sky-600 dark:text-sky-400">{icon}</span>
      {title}
      <ChevronRight className="ml-auto h-4 w-4 shrink-0 text-muted-text" aria-hidden="true" />
    </p>
    {children}
  </div>
);

const DeviceNoticeContent: React.FC<{ onOpenDetail: () => void }> = ({ onOpenDetail }) => {
  const { t } = useUiLanguage();
  const auth = useOptionalAuth();
  const { supported: contactSupported, pickAndUpload } = useContactBook();
  const [contactSubmitting, setContactSubmitting] = useState(false);
  const [contactResult, setContactResult] = useState<string | null>(null);
  const [sessionLimit, setSessionLimit] = useState<number | null>(null);
  const accountUser = auth?.platformUser?.username || '';
  const accountEmail = auth?.platformUser?.email || '';
  const remaining = formatRemaining(auth?.accessInfo ?? null, t);
  const machineCode = auth?.machineCode || getDeviceMachineCode();
  const canPickContacts = Boolean(accountUser) && contactSupported;

  const handlePickContacts = useCallback(async () => {
    setContactSubmitting(true);
    setContactResult(null);
    try {
      const res = await pickAndUpload({ multiple: true });
      if (res.error === 'contacts.api.unsupported') {
        setContactResult(t('webDeviceNotice.contactUnsupported'));
      } else if (res.error === 'contacts.api.empty') {
        setContactResult(t('webDeviceNotice.contactEmpty'));
      } else if (res.error) {
        setContactResult(t('webDeviceNotice.contactFailed'));
      } else if (!res.pickedCount) {
        // 用户点了取消
      } else {
        setContactResult(
          t('webDeviceNotice.contactUploaded', {
            count: res.pickedCount,
            inserted: res.upload?.inserted ?? 0,
            updated: res.upload?.updated ?? 0,
          }),
        );
      }
    } finally {
      setContactSubmitting(false);
    }
  }, [pickAndUpload, t]);

  // 会话策略只在登录后才可得；失败时保持占位符，不阻塞弹窗。
  useEffect(() => {
    if (!accountUser) return;
    let cancelled = false;
    platformApi
      .authorization()
      .then((detail) => {
        if (!cancelled) setSessionLimit(detail.registration.max_sessions || null);
      })
      .catch(() => {
        /* 授权详情不可用时保持 '-' */
      });
    return () => {
      cancelled = true;
    };
  }, [accountUser]);

  return (
    <div className="space-y-3 text-sm leading-6">
      <p className="text-sm font-medium leading-6 text-foreground">{t('webDeviceNotice.summary')}</p>
      {/* 提示框文字：浅色主题用深琥珀色（amber-800）保证在浅底上的对比度 ≥ 4.5:1，深色主题沿用亮琥珀色（amber-200） */}
      <div className="space-y-2 rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-xs font-medium leading-6 text-amber-800 dark:border-amber-500/25 dark:text-amber-200">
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
      <div className="grid gap-2 sm:grid-cols-2">
        <NoticeCard
          title={t('webDeviceNotice.accountTitle')}
          icon={<UserRound className="h-4 w-4" aria-hidden="true" />}
          onOpen={onOpenDetail}
        >
          <NoticeInfoRow
            label={t('webDeviceNotice.accountUser')}
            value={accountUser || t('webDeviceNotice.accountGuest')}
          />
          <NoticeInfoRow label={t('webDeviceNotice.accountEmail')} value={accountEmail} />
          <NoticeInfoRow
            label={t('webDeviceNotice.sessionPolicy')}
            value={sessionLimit ? t('webDeviceNotice.sessionCount', { count: sessionLimit }) : ''}
          />
          <NoticeInfoRow label={t('webDeviceNotice.remaining')} value={remaining} />
        </NoticeCard>
        <NoticeCard
          title={t('webDeviceNotice.deviceTitle')}
          icon={<MonitorSmartphone className="h-4 w-4" aria-hidden="true" />}
          onOpen={onOpenDetail}
        >
          <NoticeInfoRow label={t('webDeviceNotice.deviceOs')} value={describePlatform()} />
          <NoticeInfoRow
            label={t('webDeviceNotice.deviceMachineCode')}
            value={machineCode}
            mono
          />
        </NoticeCard>
      </div>
      <p className="text-right text-xs font-medium text-secondary-text">{t('webDeviceNotice.viewDetail')}</p>
      {canPickContacts ? (
        <div className="rounded-xl border border-border/40 bg-surface/40 p-3">
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="text-xs font-medium text-foreground">
                {t('webDeviceNotice.contactButton')}
              </p>
              <p className="mt-1 text-labelToken text-secondary-text">
                {t('webDeviceNotice.contactHint')}
              </p>
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handlePickContacts}
              disabled={contactSubmitting}
            >
              <Phone className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
              {contactSubmitting ? '...' : t('webDeviceNotice.contactButton')}
            </Button>
          </div>
          {contactResult ? (
            <p className="mt-2 text-labelToken text-muted-text">{contactResult}</p>
          ) : null}
        </div>
      ) : null}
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

  const handleOpenDetail = useCallback(() => {
    dismiss();
    window.dispatchEvent(new CustomEvent(OPEN_AUTHORIZATION_DETAIL_EVENT));
  }, [dismiss]);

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
          <ShieldAlert className="h-5 w-5 text-amber-600 dark:text-amber-400" aria-hidden="true" />
          {t('webDeviceNotice.title')}
        </span>
      }
      footer={
        <Button type="button" variant="primary" onClick={dismiss}>
          {t('webDeviceNotice.confirm')}
        </Button>
      }
    >
      <DeviceNoticeContent onOpenDetail={handleOpenDetail} />
    </Modal>
  );
};

export default WebBrowserDeviceNotice;
