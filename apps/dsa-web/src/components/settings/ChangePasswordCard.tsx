import type React from 'react';
import { useState } from 'react';
import type { ParsedApiError } from '../../api/error';
import { isParsedApiError } from '../../api/error';
import { useAuth } from '../../hooks';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { Button, Input } from '../common';
import { SettingsAlert } from './SettingsAlert';
import { SettingsSectionCard } from './SettingsSectionCard';

export const ChangePasswordCard: React.FC = () => {
  const { changePassword } = useAuth();
  const { t } = useUiLanguage();
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [newPasswordConfirm, setNewPasswordConfirm] = useState('');
  
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | ParsedApiError | null>(null);
  const [success, setSuccess] = useState(false);
  // 改密前强制进入「核对新密码」步骤，避免漏输字符后被静默保存
  const [verifyPending, setVerifyPending] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccess(false);

    if (!currentPassword.trim()) {
      setError(t('settings.changePasswordRequiredCurrent'));
      return;
    }
    if (!newPassword.trim()) {
      setError(t('settings.changePasswordRequiredNew'));
      return;
    }
    if (newPassword.length < 6) {
      setError(t('settings.changePasswordShort'));
      return;
    }
    if (newPassword !== newPasswordConfirm) {
      setError(t('login.passwordMismatch'));
      return;
    }

    // 校验通过后不直接提交，先展示明文供用户逐字核对
    setVerifyPending(true);
  };

  const handleConfirmedSubmit = async () => {
    setError(null);
    setIsSubmitting(true);
    try {
      const result = await changePassword(currentPassword, newPassword, newPasswordConfirm);
      if (result.success) {
        setSuccess(true);
        setVerifyPending(false);
        setCurrentPassword('');
        setNewPassword('');
        setNewPasswordConfirm('');
        setTimeout(() => setSuccess(false), 4000);
      } else {
        setError(result.error ?? t('settings.changePasswordFailure'));
        setVerifyPending(false);
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <SettingsSectionCard
      title={t('settings.changePasswordTitle')}
      description={t('settings.changePasswordDescription')}
    >
      {verifyPending ? (
        <div className="space-y-3">
          <div className="rounded-xl border border-warning/40 bg-warning/5 p-4 space-y-3">
            <p className="text-sm font-semibold text-foreground">{t('common.passwordVerifyTitle')}</p>
            <p className="text-xs leading-5 text-muted-text">{t('common.passwordVerifyHint')}</p>
            <div className="flex flex-wrap items-baseline gap-2 rounded-lg border border-border/50 bg-background/60 px-3 py-2">
              <span className="break-all font-mono text-base font-bold text-foreground">{newPassword}</span>
              <span className="text-xs text-muted-text">
                {t('common.passwordVerifyLength', { count: newPassword.length })}
              </span>
            </div>
          </div>

          {error
            ? isParsedApiError(error)
              ? <SettingsAlert title={t('settings.changePasswordFailure')} message={error.message} variant="error" />
              : <SettingsAlert title={t('settings.changePasswordFailure')} message={error} variant="error" />
            : null}

          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => setVerifyPending(false)}
              disabled={isSubmitting}
            >
              {t('common.passwordVerifyBack')}
            </Button>
            <Button type="button" variant="primary" onClick={handleConfirmedSubmit} isLoading={isSubmitting}>
              {t('common.passwordVerifyConfirm')}
            </Button>
          </div>
        </div>
      ) : (
      <form onSubmit={handleSubmit} className="space-y-3">
        {/* Hidden username field for accessibility / password managers */}
        <input  name="username" defaultValue="admin" autoComplete="username" style={{ display: 'none' }} />
        <div className="grid gap-4 md:grid-cols-2">
          <div className="space-y-3">
            <Input
              id="change-pass-current"
              type="password"
              allowTogglePassword
              iconType="password"
              label={t('settings.changePasswordCurrent')}
              placeholder={t('settings.changePasswordCurrentPlaceholder')}
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              disabled={isSubmitting}
              autoComplete="current-password"
            />
          </div>

          <div className="space-y-3">
            <Input
              id="change-pass-new"
              type="password"
              allowTogglePassword
              iconType="password"
              label={t('settings.changePasswordNew')}
              hint={t('settings.changePasswordNewHint')}
              placeholder={t('settings.changePasswordNewPlaceholder')}
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              disabled={isSubmitting}
              autoComplete="new-password"
            />
          </div>
        </div>

        <div className="space-y-3 md:max-w-md">
          <Input
            id="change-pass-confirm"
            type="password"
            allowTogglePassword
            iconType="password"
            label={t('settings.changePasswordConfirm')}
            placeholder={t('settings.changePasswordConfirmPlaceholder')}
            value={newPasswordConfirm}
            onChange={(e) => setNewPasswordConfirm(e.target.value)}
            disabled={isSubmitting}
            autoComplete="new-password"
          />
        </div>

        {error
          ? isParsedApiError(error)
            ? <SettingsAlert title={t('settings.changePasswordFailure')} message={error.message} variant="error" className="!mt-3" />
            : <SettingsAlert title={t('settings.changePasswordFailure')} message={error} variant="error" className="!mt-3" />
          : null}
        {success ? (
          <SettingsAlert title={t('settings.changePasswordSuccess')} message={t('settings.changePasswordSuccessMessage')} variant="success" />
        ) : null}

        <Button type="submit" variant="primary" isLoading={isSubmitting}>
          {t('settings.changePasswordSave')}
        </Button>
      </form>
      )}
    </SettingsSectionCard>
  );
};
