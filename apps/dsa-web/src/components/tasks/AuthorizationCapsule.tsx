import React, { useCallback, useEffect, useState } from 'react';
import {
  Building2,
  CalendarClock,
  Check,
  ChevronRight,
  Copy,
  Cpu,
  KeyRound,
  LockKeyhole,
  RefreshCw,
  ServerCog,
  ShieldCheck,
  UserRound,
} from 'lucide-react';
import { Button, InlineAlert, Input, Modal, Spin } from '../common';
import { formatLocalDateTime } from '../../utils/format';
import { useOptionalAuth } from '../../contexts/AuthContext';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import {
  platformApi,
  type PlatformAccessInfo,
  type PlatformAuthorizationDetail,
} from '../../api/platform';
import { getParsedApiError } from '../../api/error';
import { MembershipNotice } from './MembershipNotice';
import { WebBrowserDeviceNotice, OPEN_AUTHORIZATION_DETAIL_EVENT } from './WebBrowserDeviceNotice';

function formatAccessText(
  access: PlatformAccessInfo | null,
  t: ReturnType<typeof useUiLanguage>['t'],
): string {
  if (!access || access.access_type === 'none') return t('authorization.unknown');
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
    if (!Number.isNaN(date.getTime())) {
      return date.toLocaleDateString();
    }
  }
  return access.label || t('authorization.unknown');
}

function statusTone(status: string): string {
  if (status === 'active') return 'border-emerald-500/25 bg-emerald-500/10 text-emerald-400';
  if (status === 'trial') return 'border-amber-500/25 bg-amber-500/10 text-amber-400';
  if (status === 'revoked' || status === 'expired') {
    return 'border-red-500/25 bg-red-500/10 text-red-400';
  }
  return 'border-border/40 bg-surface/50 text-muted-text';
}

function DetailRow({
  label,
  value,
  mono = false,
}: {
  label: string;
  value?: React.ReactNode;
  mono?: boolean;
}) {
  return (
    <div className="grid min-w-0 grid-cols-[6rem_minmax(0,1fr)] items-start gap-3 border-b border-border/20 py-2 last:border-b-0">
      <span className="text-xs text-muted-text">{label}</span>
      <span className={`min-w-0 break-words text-xs text-foreground ${mono ? 'font-mono' : ''}`}>
        {value || '-'}
      </span>
    </div>
  );
}

export const AuthorizationCapsule: React.FC<{ showTrigger?: boolean }> = ({
  showTrigger = true,
}) => {
  const auth = useOptionalAuth();
  const accessInfo = auth?.accessInfo ?? null;
  const platformEnabled = Boolean(auth?.platformEnabled);
  const { language, t } = useUiLanguage();
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState<PlatformAuthorizationDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [rebinding, setRebinding] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [passwordOpen, setPasswordOpen] = useState(false);
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [passwordChanged, setPasswordChanged] = useState(false);
  const [changingPassword, setChangingPassword] = useState(false);
  // 改密前强制进入「核对新密码」步骤，避免漏输字符后被静默保存
  const [passwordVerifyPending, setPasswordVerifyPending] = useState(false);

  const loadDetail = useCallback(async (refresh = false) => {
    setLoading(true);
    setError(null);
    try {
      const next = await platformApi.authorization(refresh);
      setDetail(next);
    } catch (err) {
      setError(getParsedApiError(err).message || t('authorization.loadFailed'));
    } finally {
      setLoading(false);
    }
  }, [t]);

  const handleOpen = useCallback(() => {
    setOpen(true);
    if (!detail) {
      void loadDetail();
    }
  }, [detail, loadDetail]);

  // 只有全局无触发器实例响应「账号授权说明」弹窗的跳转，避免同页多实例重复弹窗。
  useEffect(() => {
    if (showTrigger) return;
    window.addEventListener(OPEN_AUTHORIZATION_DETAIL_EVENT, handleOpen);
    return () => {
      window.removeEventListener(OPEN_AUTHORIZATION_DETAIL_EVENT, handleOpen);
    };
  }, [handleOpen, showTrigger]);

  const handleCopyMachineCode = useCallback(async () => {
    const machineCode = detail?.machine_code || '';
    if (!machineCode) return;
    await navigator.clipboard.writeText(machineCode);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  }, [detail?.machine_code]);

  const handleRebindCurrentDevice = useCallback(async () => {
    setRebinding(true);
    setError(null);
    try {
      const next = await platformApi.rebindCurrentDevice();
      setDetail(next);
      await auth?.refreshStatus();
    } catch (err) {
      setError(getParsedApiError(err).message || t('authorization.rebindFailed'));
    } finally {
      setRebinding(false);
    }
  }, [auth, t]);

  const openPasswordDialog = useCallback(() => {
    setCurrentPassword('');
    setNewPassword('');
    setConfirmPassword('');
    setPasswordError(null);
    setPasswordChanged(false);
    setPasswordVerifyPending(false);
    setOpen(false);
    setPasswordOpen(true);
  }, []);

  const handleChangePassword = useCallback(async (event: React.FormEvent) => {
    event.preventDefault();
    setPasswordError(null);
    setPasswordChanged(false);

    if (!currentPassword.trim()) {
      setPasswordError(t('authorization.passwordRequiredCurrent'));
      return;
    }
    if (!newPassword.trim()) {
      setPasswordError(t('authorization.passwordRequiredNew'));
      return;
    }
    if (newPassword.length < 8) {
      setPasswordError(t('authorization.passwordTooShort'));
      return;
    }
    if (newPassword !== confirmPassword) {
      setPasswordError(t('authorization.passwordMismatch'));
      return;
    }

    // 校验通过后不直接提交，先展示明文供用户逐字核对
    setPasswordVerifyPending(true);
  }, [confirmPassword, currentPassword, newPassword, t]);

  const handleConfirmedChangePassword = useCallback(async () => {
    setPasswordError(null);
    setChangingPassword(true);
    try {
      await platformApi.changePassword(currentPassword, newPassword);
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
      setPasswordChanged(true);
      setPasswordVerifyPending(false);
      await auth?.refreshStatus();
    } catch (err) {
      setPasswordError(
        getParsedApiError(err).message || t('authorization.passwordChangeFailed'),
      );
      setPasswordVerifyPending(false);
    } finally {
      setChangingPassword(false);
    }
  }, [auth, currentPassword, newPassword, t]);

  if (!auth || (!platformEnabled && !accessInfo)) {
    return null;
  }

  const capsuleStatus = detail?.registration.status
    || (accessInfo?.access_type === 'trial' ? 'trial' : accessInfo?.access_type === 'licensed' ? 'active' : 'unknown');
  const capsuleText = detail?.registration.status_label || formatAccessText(accessInfo, t);
  const dateLocale = language === 'en' ? 'en-US' : 'zh-CN';
  const formatDate = (value?: string | null) =>
    formatLocalDateTime(value, { locale: dateLocale, empty: '-' });

  const remainingText = (() => {
    if (!detail) return formatAccessText(accessInfo, t);
    if (detail.registration.is_permanent) return t('authorization.permanent');
    if (detail.registration.days_remaining != null && detail.registration.days_remaining > 0) {
      return t('authorization.days', { count: detail.registration.days_remaining });
    }
    const seconds = detail.registration.remaining_seconds ?? detail.access.remaining_seconds;
    if (seconds != null) {
      const hours = Math.floor(Math.max(0, seconds) / 3600);
      return hours > 0
        ? t('authorization.hours', { count: hours })
        : t('authorization.minutes', { count: Math.floor(Math.max(0, seconds) / 60) });
    }
    if (detail.registration.days_remaining != null) {
      return t('authorization.days', { count: detail.registration.days_remaining });
    }
    return t('authorization.permanent');
  })();

  const registrationCodeLabel = detail?.registration.registration_code_label
    || (accessInfo?.access_type === 'trial' ? t('authorization.trialBound') : t('authorization.unknown'));
  const maxSessions = Math.max(1, Number(detail?.registration.max_sessions) || 1);
  const sessionPolicyLabel = maxSessions > 1
    ? t('authorization.multiSession', { count: maxSessions })
    : t('authorization.singleSession');

  return (
    <>
      {showTrigger ? (
        <button
          type="button"
          onClick={handleOpen}
          aria-label={t('authorization.openAria', { status: capsuleText })}
          className={`group flex w-full min-w-0 items-center gap-2 rounded-xl border px-3 py-2 text-left transition-colors hover:bg-surface/70 ${statusTone(capsuleStatus)}`}
        >
          <ShieldCheck className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span className="min-w-0 flex-1 truncate text-xs font-semibold">{capsuleText}</span>
          <span className="hidden shrink-0 text-labelToken opacity-75 sm:inline">{remainingText}</span>
          <ChevronRight className="h-3.5 w-3.5 shrink-0 transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
        </button>
      ) : null}

      <Modal
        open={open}
        onCancel={() => setOpen(false)}
        title={t('authorization.title')}
        footer={null}
        size="large"
      >
        <div className="mx-auto w-full max-w-5xl">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
            <div className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-sm font-semibold ${statusTone(detail?.registration.status || capsuleStatus)}`}>
              <ShieldCheck className="h-4 w-4" aria-hidden="true" />
              {detail?.registration.status_label || capsuleText}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={openPasswordDialog}
              >
                <LockKeyhole className="mr-1.5 h-4 w-4" aria-hidden="true" />
                {t('authorization.changePassword')}
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void loadDetail(true)}
                disabled={loading}
              >
                <RefreshCw className={`mr-1.5 h-4 w-4 ${loading ? 'animate-spin' : ''}`} aria-hidden="true" />
                {loading ? t('authorization.refreshing') : t('authorization.refresh')}
              </Button>
            </div>
          </div>

          {error ? (
            <InlineAlert
              title={t('authorization.loadFailed')}
              message={error}
              variant="danger"
              className="mb-4"
            />
          ) : null}

          <WebBrowserDeviceNotice mode="inline" />

          {detail && !detail.machine_matches_entitlement ? (
            <InlineAlert
              title={t('authorization.machineMismatchTitle')}
              message={t('authorization.machineMismatchMessage', {
                current: detail.machine_code,
                bound: detail.entitlement_machine_code,
              })}
              variant="warning"
              className="mb-4"
              action={(
                <Button
                  type="button"
                  variant="primary"
                  size="sm"
                  disabled={rebinding}
                  onClick={() => void handleRebindCurrentDevice()}
                >
                  {rebinding ? t('authorization.rebinding') : t('authorization.rebindCurrent')}
                </Button>
              )}
            />
          ) : null}

          {loading && !detail ? (
            <Spin tip={t('common.loading')} className="py-16" />
          ) : detail ? (
            <>
              <div className="grid gap-4 lg:grid-cols-2">
                <section className="rounded-2xl border border-border/60 bg-surface/30 p-4">
                  <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-foreground">
                    <KeyRound className="h-4 w-4 text-cyan" aria-hidden="true" />
                    {t('authorization.registrationTitle')}
                  </div>
                  <div>
                    <DetailRow label={t('authorization.status')} value={detail.registration.status_label} />
                    <DetailRow label={t('authorization.registrationCode')} value={registrationCodeLabel} />
                    <DetailRow
                      label={t('authorization.sessionPolicy')}
                      value={
                        maxSessions === 1 ? (
                          <span className="flex flex-col gap-1">
                            <span>{sessionPolicyLabel}</span>
                            <span className="text-labelToken text-muted-text">
                              {t('authorization.sessionUpgradeHint')}
                            </span>
                          </span>
                        ) : (
                          <span className="flex flex-col gap-1">
                            <span>{sessionPolicyLabel}</span>
                            <span className="text-labelToken text-muted-text">
                              {t('authorization.multiSessionCloudRetention')}
                            </span>
                            <span className="text-labelToken text-muted-text">
                              {t('authorization.personalDataRetention')}
                            </span>
                          </span>
                        )
                      }
                    />
                    <DetailRow label={t('authorization.plan')} value={detail.registration.license_type || detail.access.plan} />
                    <DetailRow
                      label={t('authorization.expiresAt')}
                      value={detail.registration.is_permanent ? t('authorization.permanent') : formatDate(detail.registration.expires_at)}
                    />
                    <DetailRow label={t('authorization.remaining')} value={remainingText} />
                    <DetailRow label={t('authorization.licenseId')} value={detail.registration.license_id} mono />
                    <DetailRow label={t('authorization.licenseUser')} value={detail.registration.license_user_name || detail.user.display_name} />
                    <DetailRow label={t('authorization.company')} value={detail.registration.company_name} />
                    <DetailRow label={t('authorization.contact')} value={detail.registration.contact_phone} />
                    <DetailRow label={t('authorization.email')} value={detail.registration.email} />
                    <DetailRow label={t('authorization.remark')} value={detail.registration.remark} />
                    <DetailRow label={t('authorization.lastChecked')} value={formatDate(detail.registration.last_checked_at)} />
                  </div>
                  {detail.registration.remote_error ? (
                    <InlineAlert
                      message={detail.registration.remote_error}
                      variant="warning"
                      className="mt-3"
                    />
                  ) : null}
                </section>

                <div className="grid gap-4">
                  <section className="rounded-2xl border border-border/60 bg-surface/30 p-4">
                    <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-foreground">
                      <Cpu className="h-4 w-4 text-cyan" aria-hidden="true" />
                      {t('authorization.deviceTitle')}
                    </div>
                    <div>
                      <DetailRow
                        label={t('authorization.machineCode')}
                        value={(
                          <span className="flex min-w-0 items-start gap-2">
                            <code className="min-w-0 break-all font-mono text-labelToken text-cyan">
                              {detail.machine_code}
                            </code>
                            <button
                              type="button"
                              onClick={() => void handleCopyMachineCode()}
                              aria-label={t('authorization.copyMachineCode')}
                              title={copied ? t('authorization.copied') : t('authorization.copyMachineCode')}
                              className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded text-muted-text hover:bg-surface hover:text-foreground"
                            >
                              {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                            </button>
                          </span>
                        )}
                      />
                      {detail.entitlement_machine_code && !detail.machine_matches_entitlement ? (
                        <DetailRow
                          label={t('authorization.entitlementMachineCode')}
                          value={(
                            <code className="break-all font-mono text-labelToken text-warning">
                              {detail.entitlement_machine_code}
                            </code>
                          )}
                        />
                      ) : null}
                      <DetailRow label={t('authorization.hostname')} value={detail.device.hostname} />
                      <DetailRow
                        label={t('authorization.os')}
                        value={[detail.device.os_name, detail.device.os_version].filter(Boolean).join(' ')}
                      />
                      <DetailRow label={t('authorization.architecture')} value={detail.device.architecture} />
                      <DetailRow label={t('authorization.cores')} value={detail.device.logical_cores ?? '-'} />
                      <DetailRow label={t('authorization.python')} value={`Python ${detail.device.python_version}`} />
                    </div>
                  </section>

                  <section className="rounded-2xl border border-border/60 bg-surface/30 p-4">
                    <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-foreground">
                      <Building2 className="h-4 w-4 text-cyan" aria-hidden="true" />
                      {t('authorization.vendorTitle')}
                    </div>
                    <div>
                      <DetailRow label={t('authorization.vendor')} value={detail.vendor.name} />
                      <DetailRow label={t('authorization.product')} value={detail.vendor.product_name} />
                      <DetailRow label={t('authorization.appCode')} value={detail.vendor.app_code} mono />
                      <DetailRow label={t('authorization.licenseService')} value={detail.vendor.license_service} />
                      <DetailRow label={t('authorization.supportChannel')} value={detail.vendor.support_channel} />
                    </div>
                    <div className="mt-3 flex items-center gap-2 text-labelToken text-muted-text">
                      <ServerCog className="h-3.5 w-3.5" aria-hidden="true" />
                      <UserRound className="h-3.5 w-3.5" aria-hidden="true" />
                      <CalendarClock className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>{detail.user.role} · {detail.user.username}</span>
                    </div>
                  </section>
                </div>
              </div>
              <div className="-mx-2 mt-2">
                <MembershipNotice source="authorization" fallbackText="" />
              </div>
            </>
          ) : null}
        </div>
      </Modal>

      <Modal
        open={passwordOpen}
        onCancel={() => { setPasswordOpen(false); setPasswordVerifyPending(false); }}
        title={t('authorization.changePasswordTitle')}
        footer={null}
      >
        {passwordVerifyPending ? (
          <div className="space-y-4">
            <div className="space-y-3 rounded-xl border border-warning/40 bg-warning/5 p-4">
              <p className="text-sm font-semibold text-foreground">{t('common.passwordVerifyTitle')}</p>
              <p className="text-xs leading-5 text-muted-text">{t('common.passwordVerifyHint')}</p>
              <div className="flex flex-wrap items-baseline gap-2 rounded-lg border border-border/50 bg-background/60 px-3 py-2">
                <span className="break-all font-mono text-base font-bold text-foreground">{newPassword}</span>
                <span className="text-xs text-muted-text">
                  {t('common.passwordVerifyLength', { count: newPassword.length })}
                </span>
              </div>
            </div>

            {passwordError ? (
              <InlineAlert
                title={t('authorization.passwordChangeFailed')}
                message={passwordError}
                variant="danger"
              />
            ) : null}

            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                onClick={() => setPasswordVerifyPending(false)}
                disabled={changingPassword}
              >
                {t('common.passwordVerifyBack')}
              </Button>
              <Button
                type="button"
                variant="primary"
                onClick={handleConfirmedChangePassword}
                isLoading={changingPassword}
              >
                {t('common.passwordVerifyConfirm')}
              </Button>
            </div>
          </div>
        ) : (
        <form className="space-y-4" onSubmit={handleChangePassword}>
          <Input
            id="authorization-current-password"
            type="password"
            allowTogglePassword
            iconType="password"
            label={t('authorization.currentPassword')}
            value={currentPassword}
            onChange={(event) => setCurrentPassword(event.target.value)}
            autoComplete="current-password"
            disabled={changingPassword}
          />
          <Input
            id="authorization-new-password"
            type="password"
            allowTogglePassword
            iconType="password"
            label={t('authorization.newPassword')}
            value={newPassword}
            onChange={(event) => setNewPassword(event.target.value)}
            autoComplete="new-password"
            disabled={changingPassword}
          />
          <Input
            id="authorization-confirm-password"
            type="password"
            allowTogglePassword
            iconType="password"
            label={t('authorization.confirmPassword')}
            value={confirmPassword}
            onChange={(event) => setConfirmPassword(event.target.value)}
            autoComplete="new-password"
            disabled={changingPassword}
          />

          {passwordError ? (
            <InlineAlert
              title={t('authorization.passwordChangeFailed')}
              message={passwordError}
              variant="danger"
            />
          ) : null}
          {passwordChanged ? (
            <InlineAlert
              message={t('authorization.passwordChanged')}
              variant="success"
            />
          ) : null}

          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setPasswordOpen(false)}
              disabled={changingPassword}
            >
              {t('authorization.cancel')}
            </Button>
            <Button type="submit" variant="primary" isLoading={changingPassword}>
              {t('authorization.passwordSave')}
            </Button>
          </div>
        </form>
        )}
      </Modal>
    </>
  );
};

export default AuthorizationCapsule;
