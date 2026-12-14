import type React from 'react';
import { useState, useEffect } from 'react';
import { motion, useMotionValue, useTransform, useSpring } from "framer-motion";
import './LoginPage.css';
import {
  Check,
  ClipboardPaste,
  Copy,
  Globe2,
  Lock,
  Loader2,
  MessageCircle,
  Cpu,
  TrendingUp,
  Network,
  ShieldCheck,
} from "lucide-react";
import { Button, Input, WarpDriveBackground } from '../components/common';
import { useNavigate, useSearchParams } from 'react-router-dom';
import type { ParsedApiError } from '../api/error';
import { isParsedApiError } from '../api/error';
import { useAuth } from '../hooks';
import { useUiLanguage } from '../contexts/UiLanguageContext';
import { SettingsAlert } from '../components/settings';
import { WebBrowserDeviceNotice } from '../components/tasks/WebBrowserDeviceNotice';
import { uiText } from '../i18n/translate';

const LoginPage: React.FC = () => {
  const {
    login,
    register,
    activateWithRegistrationCode,
    passwordSet,
    setupState,
    // [已禁用] 旧的“简单管理员密码登录”分支不再展示；此处仅保留后端返回值。
    // 实际渲染统一走平台登录，见下方 LEGACY_ADMIN_PASSWORD_LOGIN_ENABLED 开关。
    platformEnabled: platformEnabledFromAuth,
    registrationRequired,
    machineCode,
  } = useAuth();

  // ===================== [已禁用] 旧版“简单管理员密码登录” =====================
  // 背景：平台多用户登录（账号密码 / 激活码激活）已全面启用，旧的“单管理员密码”
  // 登录界面属于历史遗留的冗余入口。为保持行为可预测：**不删除任何代码**，
  // 仅通过下面这个显式开关，把登录页固定为「平台登录」分支。
  //
  // 兼容性说明：
  //   - 后端 legacy 接口（/api/v1/auth/*）、AuthContext 旧字段与相关组件代码均保留未动；
  //   - 如需临时回退旧界面：把开关改为 true，并确保后端 STOCK_PLATFORM_ENABLED=false，
  //     否则仍会走平台登录（平台登录优先级更高）。
  const LEGACY_ADMIN_PASSWORD_LOGIN_ENABLED = false;
  const platformEnabled = LEGACY_ADMIN_PASSWORD_LOGIN_ENABLED
    ? platformEnabledFromAuth
    : true;
  const { t } = useUiLanguage();
  const navigate = useNavigate();

  // Set page title
  useEffect(() => {
    document.title = t('login.pageTitle');
  }, [t]);
  const [searchParams] = useSearchParams();
  const rawRedirect = searchParams.get('redirect') ?? '';
  const redirect =
    rawRedirect.startsWith('/') && !rawRedirect.startsWith('//') ? rawRedirect : '/';

  const [lastPlatformAccount] = useState(() => {
    if (typeof window === 'undefined') return '';
    try {
      return window.localStorage.getItem('dsa:last-platform-account') || '';
    } catch {
      return '';
    }
  });
  const [password, setPassword] = useState('');
  const [passwordConfirm, setPasswordConfirm] = useState('');
  const [username, setUsername] = useState(lastPlatformAccount);
  const [registrationCode, setRegistrationCode] = useState('');
  const [platformMode, setPlatformMode] = useState<'activate' | 'account' | 'register'>('account');
  const [registerDisplayName, setRegisterDisplayName] = useState('');
  const [registerEmail, setRegisterEmail] = useState('');
  const [machineCodeCopied, setMachineCodeCopied] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | ParsedApiError | null>(null);

  const isLegacyFirstTime = !platformEnabled && (setupState === 'no_password' || !passwordSet);
  const isRegistration = registrationRequired || isLegacyFirstTime;

  // 3D Tilt effect values
  const mouseX = useMotionValue(0);
  const mouseY = useMotionValue(0);

  // Smooth out the mouse movement
  const smoothX = useSpring(mouseX, { damping: 30, stiffness: 200 });
  const smoothY = useSpring(mouseY, { damping: 30, stiffness: 200 });

  useEffect(() => {
    const handleMouseMove = (e: MouseEvent) => {
      const x = e.clientX / window.innerWidth - 0.5;
      const y = e.clientY / window.innerHeight - 0.5;
      mouseX.set(x);
      mouseY.set(y);
    };
    const handleTouchMove = (e: TouchEvent) => {
      const t = e.touches[0];
      const x = t.clientX / window.innerWidth - 0.5;
      const y = t.clientY / window.innerHeight - 0.5;
      mouseX.set(x * 0.5);
      mouseY.set(y * 0.5);
    };
    window.addEventListener("mousemove", handleMouseMove, { passive: true });
    window.addEventListener("touchmove", handleTouchMove, { passive: true });
    return () => {
      window.removeEventListener("mousemove", handleMouseMove);
      window.removeEventListener("touchmove", handleTouchMove);
    };
  }, [mouseX, mouseY]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!platformEnabled && isRegistration && password !== passwordConfirm) {
      setError(t('login.passwordMismatch'));
      return;
    }
    if (platformEnabled && platformMode === 'activate') {
      if (!username.trim()) {
        setError(t('login.usernameRequired'));
        return;
      }
      if (password.length < 8) {
        setError(t('login.accountPasswordTooShort'));
        return;
      }
      if (password !== passwordConfirm) {
        setError(t('login.passwordMismatch'));
        return;
      }
    }
    if (platformEnabled && platformMode === 'register') {
      if (!username.trim()) {
        setError(t('login.usernameRequired'));
        return;
      }
      if (password.length < 8) {
        setError(t('login.accountPasswordTooShort'));
        return;
      }
      if (password !== passwordConfirm) {
        setError(t('login.passwordMismatch'));
        return;
      }
    }
    setIsSubmitting(true);
    try {
      const result = platformEnabled
        ? platformMode === 'activate'
          ? await activateWithRegistrationCode(
            registrationCode,
            username.trim(),
            password,
          )
          : platformMode === 'register'
            ? await register(username.trim(), password, registerDisplayName.trim(), registerEmail.trim())
            : await login(username.trim(), password)
        : await login(
          '',
          password,
          isLegacyFirstTime ? passwordConfirm : undefined,
        );
      if (result.success) {
        if (platformEnabled && (platformMode === 'activate' || platformMode === 'register') && username.trim()) {
          try {
            window.localStorage.setItem('dsa:last-platform-account', username.trim());
          } catch {
            // Account login still works when browser storage is unavailable.
          }
        }
        navigate(redirect, { replace: true });
      } else {
        setError(result.error ?? t('login.loginFailed'));
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  const pasteRegistrationCode = async () => {
    try {
      const text = await navigator.clipboard.readText();
      setRegistrationCode(text.trim());
      setError(null);
    } catch {
      setError(t('login.pasteRegistrationCodeFailed'));
    }
  };

  return (
    <div className="relative flex min-h-[100dvh] flex-col justify-center overflow-hidden bg-transparent px-4 py-6 font-sans selection:bg-[var(--login-accent-soft)] sm:px-6 sm:py-10 lg:px-8 [perspective:1500px]">
      {/* Dynamic Background */}
      <WarpDriveBackground />

      {/* Parallax Glowing Orbs */}
      <motion.div
        style={{
          x: useTransform(smoothX, [-0.5, 0.5], [-50, 50]),
          y: useTransform(smoothY, [-0.5, 0.5], [-50, 50]),
        }}
        className="absolute left-[20%] top-[20%] -z-10 h-[300px] w-[300px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-[var(--login-accent-glow)] blur-[100px]"
      />
      <motion.div
        style={{
          x: useTransform(smoothX, [-0.5, 0.5], [60, -60]),
          y: useTransform(smoothY, [-0.5, 0.5], [60, -60]),
        }}
        className="absolute right-[20%] bottom-[10%] -z-10 h-[400px] w-[400px] translate-x-1/2 translate-y-1/2 rounded-full bg-emerald-600/10 blur-[120px]"
      />

      <div className="sm:mx-auto sm:w-full sm:max-w-md relative z-10">
        <motion.div
          initial={{ opacity: 0, y: -20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.5, ease: "easeOut" }}
          className="relative mb-4 flex flex-col items-center justify-center sm:mb-8"
        >
          {/* Immersive Full-Height Background Logo */}
          <motion.div
            style={{
              x: useTransform(smoothX, [-0.5, 0.5], [-8, 8]),
              y: useTransform(smoothY, [-0.5, 0.5], [-8, 8]),
              rotate: useTransform(smoothX, [-0.5, 0.5], [-0.5, 0.5]),
            }}
            className="pointer-events-none absolute -top-[20vh] -z-10 opacity-80"
          >
            <div className="relative flex h-[120vh] w-[120vh] items-center justify-center rounded-full border border-[var(--login-accent-soft)] bg-gradient-to-br from-[var(--login-accent-soft)] to-[hsl(214_100%_20%_/_0.18)] shadow-[inset_0_0_200px_var(--login-accent-glow)] blur-[4px]">
              <Cpu className="h-[70vh] w-[70vh] text-[hsl(200_80%_22%_/_0.4)] brightness-50" />
              <TrendingUp className="absolute h-[25vh] w-[25vh] translate-x-[15vh] translate-y-[15vh] text-emerald-900/30 brightness-50" />
            </div>
          </motion.div>

          <div className="mt-4 flex w-full flex-col items-center gap-2 px-1 sm:mt-8">
            <div className="flex w-full items-center justify-center gap-3">
              <h2 className="flex items-baseline gap-x-2 whitespace-nowrap text-[clamp(1.15rem,5.6vw,2.85rem)] font-extrabold leading-none tracking-normal text-[var(--login-text-primary)]">
                <span className="bg-gradient-to-r from-[var(--login-text-primary)] via-[var(--login-text-primary)] to-[var(--login-text-secondary)] bg-clip-text text-transparent">JIAYI</span>
                <span className="bg-gradient-to-r from-[var(--login-brand-start)] to-[var(--login-brand-end)] bg-clip-text text-transparent drop-shadow-[0_0_20px_var(--login-accent-glow)]">DAILY STOCK</span>
              </h2>
            </div>
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              transition={{ delay: 0.3 }}
              className="flex flex-nowrap items-center justify-center gap-2.5 whitespace-nowrap"
            >
              <h3 className="text-caption font-bold uppercase tracking-[0.24em] text-[var(--login-text-muted)] sm:text-xs">
                Analysis Engine
              </h3>
              <span className="h-3 w-px shrink-0 bg-[var(--login-accent-border)]" aria-hidden="true" />
              <span className="flex items-center gap-1.5 rounded-full border border-[var(--login-accent-border)] bg-[var(--login-accent-soft)] px-2.5 py-1 text-microToken font-medium text-[var(--login-accent-text)] backdrop-blur-sm sm:text-caption">
                <Network className="h-3 w-3" />
                <span>V3.X QUANTITATIVE SYSTEM</span>
              </span>
            </motion.div>
          </div>
        </motion.div>

        <motion.div
          initial={{ opacity: 0, scale: 0.95 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ duration: 0.5, delay: 0.1 }}
          className="relative group z-20 pointer-events-auto"
        >
          {/* Card Border Glow */}
          <div className="pointer-events-none absolute -inset-0.5 rounded-3xl bg-gradient-to-b from-[var(--login-accent-glow)] to-[hsl(214_100%_56%_/_0.18)] opacity-50 blur-sm transition duration-1000 group-hover:opacity-100 group-hover:duration-200" />

          <div className="pointer-events-auto relative flex flex-col overflow-hidden rounded-3xl border border-[var(--login-border-card)] bg-[var(--login-bg-card)]/80 p-4 shadow-2xl backdrop-blur-xl sm:p-6 lg:p-8">
            {/* Inner corner glow */}
            <div className="absolute -right-20 -top-20 h-40 w-40 rounded-full bg-[var(--login-accent-soft)] blur-[50px]" />
            <div className="absolute -bottom-20 -left-20 h-40 w-40 rounded-full bg-blue-600/10 blur-[50px]" />

            <div className="mb-4 sm:mb-6">
              <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight text-[var(--login-text-primary)]">
                {platformEnabled ? (
                  <>
                    <ShieldCheck className="h-6 w-6 text-emerald-400" />
                    <span>
                      {platformMode === 'activate'
                        ? t('login.activationTitle')
                        : platformMode === 'register'
                          ? t('login.selfRegisterTitle')
                          : t('login.accountLoginTitle')}
                    </span>
                  </>
                ) : isRegistration ? (
                  <>
                    <ShieldCheck className="h-6 w-6 text-emerald-400" />
                    <span>{registrationRequired ? t('login.registerTitle') : t('login.setupTitle')}</span>
                  </>
                ) : (
                  <>
                    <Lock className="h-5 w-5 text-[var(--login-accent-text)]" />
                    <span>{t('login.adminLogin')}</span>
                  </>
                )}
              </h1>
              <p className="mt-2 text-sm text-[var(--login-text-secondary)]">
                {platformEnabled
                  ? platformMode === 'activate'
                    ? t('login.activationDescription')
                    : platformMode === 'register'
                      ? t('login.selfRegisterDescription')
                      : t('login.accountLoginDescription')
                  : isRegistration
                  ? (registrationRequired ? t('login.registerDescription') : t('login.setupDescription'))
                  : t('login.loginDescription')}
              </p>
            </div>

            <WebBrowserDeviceNotice mode="inline" />

            <form onSubmit={handleSubmit} className="space-y-3 sm:space-y-4">
              {platformEnabled ? (
                <div className="space-y-3 sm:space-y-4">
                  <div className="grid grid-cols-3 gap-1.5 rounded-xl border border-[var(--login-border-card)] bg-[var(--login-input-toggle-bg)] p-1">
                    <button
                      type="button"
                      onClick={() => {
                        setPlatformMode('account');
                        setError(null);
                      }}
                      className={`h-9 rounded-lg text-sm font-medium transition-colors ${
                        platformMode === 'account'
                          ? 'bg-[var(--login-brand-button-start)] text-white'
                          : 'text-[var(--login-text-secondary)]'
                      }`}
                    >
                      {t('login.accountLoginTab')}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setPlatformMode('activate');
                        setError(null);
                      }}
                      className={`h-9 rounded-lg text-sm font-medium transition-colors ${
                        platformMode === 'activate'
                          ? 'bg-[var(--login-brand-button-start)] text-white'
                          : 'text-[var(--login-text-secondary)]'
                      }`}
                    >
                      {t('login.activationTab')}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setPlatformMode('register');
                        setError(null);
                      }}
                      className={`h-9 rounded-lg text-sm font-medium transition-colors ${
                        platformMode === 'register'
                          ? 'bg-[var(--login-brand-button-start)] text-white'
                          : 'text-[var(--login-text-secondary)]'
                      }`}
                    >
                      {t('login.selfRegisterTab')}
                    </button>
                  </div>
                  {platformMode !== 'register' ? (
                    <Input
                      id="machineCode"
                      appearance="login"
                      label={t('login.machineCode')}
                      value={machineCode}
                      readOnly
                      trailingAction={(
                        <button
                          type="button"
                          className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--login-input-toggle-border)] bg-[var(--login-input-toggle-bg)] text-[var(--login-input-toggle-text)]"
                          onClick={() => {
                            void navigator.clipboard.writeText(machineCode);
                            setMachineCodeCopied(true);
                            window.setTimeout(() => setMachineCodeCopied(false), 1500);
                          }}
                        >
                          {machineCodeCopied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                        </button>
                      )}
                    />
                  ) : null}
                  {platformMode === 'account' ? (
                    <>
                      <div className="grid grid-cols-2 gap-2 sm:gap-3">
                        <Input
                          id="accountUsername"
                          appearance="login"
                          label={t('login.username')}
                          placeholder={t('login.usernamePlaceholder')}
                          value={username}
                          onChange={(event) => setUsername(event.target.value)}
                          disabled={isSubmitting}
                          autoComplete="username"
                        />
                        <Input
                          id="accountPassword"
                          type="password"
                          appearance="login"
                          allowTogglePassword
                          iconType="password"
                          label={t('login.loginPassword')}
                          placeholder={t('login.loginPasswordPlaceholder')}
                          value={password}
                          onChange={(event) => setPassword(event.target.value)}
                          disabled={isSubmitting}
                          autoComplete="current-password"
                        />
                      </div>
                    </>
                  ) : platformMode === 'register' ? (
                    <>
                      <div className="grid grid-cols-2 gap-2 sm:gap-3">
                        <Input
                          id="registerUsername"
                          appearance="login"
                          label={t('login.username')}
                          placeholder={t('login.usernamePlaceholder')}
                          value={username}
                          onChange={(event) => setUsername(event.target.value)}
                          disabled={isSubmitting}
                          autoComplete="username"
                        />
                        <Input
                          id="registerPassword"
                          type="password"
                          appearance="login"
                          allowTogglePassword
                          iconType="password"
                          label={t('login.loginPassword')}
                          placeholder={t('login.loginPasswordPlaceholder')}
                          value={password}
                          onChange={(event) => setPassword(event.target.value)}
                          disabled={isSubmitting}
                          autoComplete="new-password"
                        />
                      </div>
                      <Input
                        id="registerPasswordConfirm"
                        type="password"
                        appearance="login"
                        allowTogglePassword
                        iconType="password"
                        label={t('login.confirmPassword')}
                        placeholder={t('login.confirmPasswordPlaceholder')}
                        value={passwordConfirm}
                        onChange={(event) => setPasswordConfirm(event.target.value)}
                        disabled={isSubmitting}
                        autoComplete="new-password"
                      />
                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 sm:gap-3">
                        <Input
                          id="registerDisplayName"
                          appearance="login"
                          label={t('login.displayName')}
                          placeholder={t('login.selfRegisterDisplayNamePlaceholder')}
                          value={registerDisplayName}
                          onChange={(event) => setRegisterDisplayName(event.target.value)}
                          disabled={isSubmitting}
                          autoComplete="nickname"
                        />
                        <Input
                          id="registerEmail"
                          type="email"
                          appearance="login"
                          label={t('login.email')}
                          placeholder={t('login.selfRegisterEmailPlaceholder')}
                          value={registerEmail}
                          onChange={(event) => setRegisterEmail(event.target.value)}
                          disabled={isSubmitting}
                          autoComplete="email"
                        />
                      </div>
                    </>
                  ) : (
                    <>
                  <div className="flex items-center justify-between gap-3">
                    <label
                      htmlFor="registrationCode"
                      className="text-sm font-medium text-[var(--login-label-text)]"
                    >
                      {t('login.registrationCode')}
                    </label>
                    <button
                      type="button"
                      className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-[var(--login-input-toggle-border)] bg-[var(--login-input-toggle-bg)] px-2.5 text-xs text-[var(--login-input-toggle-text)]"
                      onClick={() => void pasteRegistrationCode()}
                      disabled={isSubmitting}
                      title={t('login.pasteRegistrationCode')}
                    >
                      <ClipboardPaste className="h-3.5 w-3.5" />
                      {t('login.pasteRegistrationCode')}
                    </button>
                  </div>
                  <textarea
                    id="registrationCode"
                    value={registrationCode}
                    onChange={(event) => setRegistrationCode(event.target.value.trim())}
                    disabled={isSubmitting}
                    spellCheck={false}
                    autoFocus
                    className="h-16 w-full resize-none overflow-y-auto rounded-xl border border-[var(--login-border-card)] bg-[var(--login-input-toggle-bg)] px-3 py-2.5 font-mono text-sm text-[var(--login-text-primary)] outline-none"
                  />
                      <div className="grid grid-cols-2 gap-2 sm:gap-3">
                        <Input
                          id="activationUsername"
                          appearance="login"
                          label={t('login.accountUsername')}
                          placeholder={t('login.accountUsernamePlaceholder')}
                          value={username}
                          onChange={(event) => setUsername(event.target.value)}
                          disabled={isSubmitting}
                          autoComplete="username"
                        />
                        <Input
                          id="activationPassword"
                          type="password"
                          appearance="login"
                          allowTogglePassword
                          iconType="password"
                          label={t('login.accountPassword')}
                          placeholder={t('login.accountPasswordPlaceholder')}
                          value={password}
                          onChange={(event) => setPassword(event.target.value)}
                          disabled={isSubmitting}
                          autoComplete="new-password"
                        />
                      </div>
                      <Input
                        id="activationPasswordConfirm"
                        type="password"
                        appearance="login"
                        allowTogglePassword
                        iconType="password"
                        label={t('login.confirmPassword')}
                        placeholder={t('login.confirmPasswordPlaceholder')}
                        value={passwordConfirm}
                        onChange={(event) => setPasswordConfirm(event.target.value)}
                        disabled={isSubmitting}
                        autoComplete="new-password"
                      />
                    </>
                  )}
                </div>
              ) : (
                <div className="space-y-3 sm:space-y-4">
                  <input type="text" name="username" defaultValue="admin" autoComplete="username" style={{ display: 'none' }} />
                  <Input
                    id="password"
                    type="password"
                    appearance="login"
                    allowTogglePassword
                    iconType="password"
                    label={isRegistration ? t('login.adminPassword') : t('login.loginPassword')}
                    placeholder={isRegistration ? t('login.setupPasswordPlaceholder') : t('login.loginPasswordPlaceholder')}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    disabled={isSubmitting}
                    autoFocus
                    autoComplete={isRegistration ? 'new-password' : 'current-password'}
                  />

                  {isRegistration && (
                    <Input
                      id="passwordConfirm"
                      type="password"
                      appearance="login"
                      allowTogglePassword
                      iconType="password"
                      label={t('login.confirmPassword')}
                      placeholder={t('login.confirmPasswordPlaceholder')}
                      value={passwordConfirm}
                      onChange={(e) => setPasswordConfirm(e.target.value)}
                      disabled={isSubmitting}
                      autoComplete="new-password"
                    />
                  )}
                </div>
              )}

              {error && (
                <motion.div
                  initial={{ opacity: 0, height: 0 }}
                  animate={{ opacity: 1, height: 'auto' }}
                  className="overflow-hidden"
                >
                  <SettingsAlert
                    title={platformEnabled
                      ? platformMode === 'activate'
                        ? t('login.activationFailed')
                        : platformMode === 'register'
                          ? t('login.setupFailed')
                          : t('login.validationFailed')
                      : isRegistration ? t('login.setupFailed') : t('login.validationFailed')}
                    message={isParsedApiError(error) ? error.message : error}
                    variant="error"
                    className="!border-[var(--login-error-border)] !bg-[var(--login-error-bg)] !text-[var(--login-error-text)]"
                  />
                </motion.div>
              )}

              <div className="grid grid-cols-1 gap-3">
                <Button
                  type="submit"
                  variant="primary"
                  size="lg"
                  className="group/btn relative h-12 w-full overflow-hidden whitespace-nowrap rounded-xl border-0 bg-gradient-to-r from-[var(--login-brand-button-start)] to-[var(--login-brand-button-end)] px-3 font-medium text-[var(--login-button-text)] shadow-lg shadow-[0_18px_36px_hsl(214_100%_8%_/_0.24)] hover:from-[var(--login-brand-button-start-hover)] hover:to-[var(--login-brand-button-end-hover)]"
                  disabled={
                    isSubmitting
                    || (
                      platformEnabled
                        ? platformMode === 'activate'
                          ? !registrationCode || !username.trim() || password.length < 8 || !passwordConfirm
                          : platformMode === 'register'
                            ? !username.trim() || password.length < 8 || !passwordConfirm
                            : !username.trim() || !password
                        : (!password || (isRegistration && !passwordConfirm))
                    )
                  }
                >
                  <div className="relative z-10 flex items-center justify-center gap-2">
                    {isSubmitting ? (
                      <>
                        <Loader2 className="h-4 w-4 animate-spin" />
                        <span>
                          {platformEnabled
                            ? platformMode === 'activate'
                              ? t('login.activationSubmitting')
                              : platformMode === 'register'
                                ? t('login.selfRegisterSubmitting')
                                : t('login.loginSubmitting')
                            : registrationRequired
                            ? t('login.registerSubmitting')
                            : isLegacyFirstTime
                              ? t('login.setupSubmitting')
                              : t('login.loginSubmitting')}
                        </span>
                      </>
                    ) : (
                      <span>
                        {platformEnabled
                          ? platformMode === 'activate'
                            ? t('login.accountActivateSubmit')
                            : platformMode === 'register'
                              ? t('login.selfRegisterSubmit')
                              : t('login.loginSubmit')
                          : registrationRequired
                          ? t('login.registerSubmit')
                          : isLegacyFirstTime
                            ? t('login.setupSubmit')
                            : t('login.loginSubmit')}
                      </span>
                    )}
                  </div>
                  <div className="pointer-events-none absolute inset-0 z-0 -translate-x-full bg-gradient-to-r from-transparent via-white/10 to-transparent group-hover:animate-[shimmer_1.5s_infinite]" />
                </Button>
              </div>
            </form>
          </div>
        </motion.div>

        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ delay: 0.6 }}
          className="mt-7 flex flex-col items-center gap-3 text-center"
        >
          <div className="flex flex-wrap items-center justify-center gap-x-4 gap-y-2 text-labelToken text-[var(--login-text-secondary)] sm:text-xs">
            <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
              <MessageCircle className="h-3.5 w-3.5 text-[var(--login-accent-text)]" aria-hidden="true" />
              {uiText('auto.pages.227')}
            </span>
            <a
              href="https://www.jiayiai.vip/"
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 whitespace-nowrap transition-colors hover:text-[var(--login-accent-text)]"
            >
              <Globe2 className="h-3.5 w-3.5" aria-hidden="true" />
              https://www.jiayiai.vip/
            </a>
            <a
              href="https://stock.jiayiai.vip/"
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 whitespace-nowrap transition-colors hover:text-[var(--login-accent-text)]"
            >
              <Globe2 className="h-3.5 w-3.5" aria-hidden="true" />
              https://stock.jiayiai.vip/
            </a>
            <a
              href="https://github.com/breeze209920/daily_stock_analysis"
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 whitespace-nowrap transition-colors hover:text-[var(--login-accent-text)]"
            >
              <Globe2 className="h-3.5 w-3.5" aria-hidden="true" />
              github.com/breeze209920/daily_stock_analysis
            </a>
          </div>
        </motion.div>
      </div>
    </div>
  );
};

export default LoginPage;
