import type React from 'react';
import { useMemo } from 'react';
import { Button, Checkbox, Input } from '../common';
import { SettingsSectionCard } from './SettingsSectionCard';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import {
  CONSOLE_WATERMARK_LIMITS,
  CONSOLE_WATERMARK_PREFIX_MAX_LENGTH,
  useUIStore,
} from '../../stores/uiStore';
import { cn } from '../../utils/cn';

interface SliderRowProps {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  suffix?: string;
  disabled?: boolean;
  onChange: (value: number) => void;
}

/** 单个参数滑杆：左侧名称、右侧当前值（等宽字体便于对齐比较） */
const SliderRow: React.FC<SliderRowProps> = ({
  label,
  value,
  min,
  max,
  step,
  suffix = '',
  disabled = false,
  onChange,
}) => (
  <div className="space-y-2">
    <div className="flex items-center justify-between text-xs">
      <span className="text-secondary-text">{label}</span>
      <span className="font-mono text-foreground/80">
        {value}
        {suffix}
      </span>
    </div>
    <input
      type="range"
      min={min}
      max={max}
      step={step}
      value={value}
      disabled={disabled}
      aria-label={label}
      onChange={(event) => onChange(Number(event.target.value))}
      className="h-1.5 w-full cursor-pointer appearance-none rounded-full bg-border accent-cyan disabled:cursor-not-allowed"
    />
  </div>
);

/**
 * 中控台「正在浏览」水印设置：开关 + 大小 / 不透明度 / 旋转 / 左右上下位置 + 是否铺满。
 * 取值实时写入 uiStore（localStorage 持久化），中控台立即生效，无需保存按钮。
 */
export const ConsoleWatermarkCard: React.FC = () => {
  const { t } = useUiLanguage();
  const settings = useUIStore((state) => state.consoleWatermark);
  const setSettings = useUIStore((state) => state.setConsoleWatermark);
  const resetSettings = useUIStore((state) => state.resetConsoleWatermark);

  // 预览按中控台的一半比例展示，避免设置面板被撑爆
  const previewStyle = useMemo<React.CSSProperties>(
    () => ({
      fontSize: Math.max(14, Math.round(settings.size / 2)),
      opacity: Math.max(0.05, settings.opacity / 100),
      transform: `rotate(${settings.rotate}deg) translate(${settings.offsetX}%, ${settings.offsetY}%)`,
    }),
    [settings.opacity, settings.offsetX, settings.offsetY, settings.rotate, settings.size],
  );

  // 预览文字与中控台同一规则：开启前缀时显示「前缀 + 个股名」
  const previewText = useMemo(() => {
    const sample = t('settings.watermarkPreviewSample');
    const prefix = settings.prefixEnabled ? settings.prefix.trim() : '';
    return prefix ? `${prefix} ${sample}` : sample;
  }, [settings.prefix, settings.prefixEnabled, t]);

  const disabled = !settings.enabled;

  return (
    <SettingsSectionCard
      title={t('settings.watermarkTitle')}
      description={t('settings.watermarkDescription')}
    >
      <div className="flex flex-col gap-4 rounded-2xl border settings-border bg-background/35 px-4 py-4 md:flex-row md:items-center md:justify-between">
        <div className="min-w-0">
          <p className="text-sm font-semibold text-foreground">
            {settings.enabled ? t('settings.watermarkEnabled') : t('settings.watermarkDisabled')}
          </p>
          <p className="mt-1 text-xs leading-6 text-muted-text">{t('settings.watermarkSummary')}</p>
        </div>
        <Checkbox
          checked={settings.enabled}
          onChange={(event) => setSettings({ enabled: event.target.checked })}
          label={t('settings.watermarkToggle')}
          containerClassName="shrink-0"
        />
      </div>

      <div className={cn('space-y-5', disabled && 'opacity-50')}>
        <div className="space-y-3 rounded-2xl border settings-border bg-background/35 px-4 py-4">
          <Checkbox
            checked={settings.prefixEnabled}
            disabled={disabled}
            onChange={(event) => setSettings({ prefixEnabled: event.target.checked })}
            label={t('settings.watermarkPrefixToggle')}
          />
          <Input
            label={t('settings.watermarkPrefix')}
            hint={t('settings.watermarkPrefixHint')}
            value={settings.prefix}
            maxLength={CONSOLE_WATERMARK_PREFIX_MAX_LENGTH}
            placeholder={t('settings.watermarkPrefixPlaceholder')}
            disabled={disabled || !settings.prefixEnabled}
            onChange={(event) => setSettings({ prefix: event.target.value })}
          />
        </div>
        <SliderRow
          label={t('settings.watermarkSize')}
          value={settings.size}
          min={CONSOLE_WATERMARK_LIMITS.size.min}
          max={CONSOLE_WATERMARK_LIMITS.size.max}
          step={CONSOLE_WATERMARK_LIMITS.size.step}
          suffix="px"
          disabled={disabled}
          onChange={(size) => setSettings({ size })}
        />
        <SliderRow
          label={t('settings.watermarkOpacity')}
          value={settings.opacity}
          min={CONSOLE_WATERMARK_LIMITS.opacity.min}
          max={CONSOLE_WATERMARK_LIMITS.opacity.max}
          step={CONSOLE_WATERMARK_LIMITS.opacity.step}
          suffix="%"
          disabled={disabled}
          onChange={(opacity) => setSettings({ opacity })}
        />
        <SliderRow
          label={t('settings.watermarkRotate')}
          value={settings.rotate}
          min={CONSOLE_WATERMARK_LIMITS.rotate.min}
          max={CONSOLE_WATERMARK_LIMITS.rotate.max}
          step={CONSOLE_WATERMARK_LIMITS.rotate.step}
          suffix="°"
          disabled={disabled}
          onChange={(rotate) => setSettings({ rotate })}
        />
        <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
          <SliderRow
            label={t('settings.watermarkOffsetX')}
            value={settings.offsetX}
            min={CONSOLE_WATERMARK_LIMITS.offsetX.min}
            max={CONSOLE_WATERMARK_LIMITS.offsetX.max}
            step={CONSOLE_WATERMARK_LIMITS.offsetX.step}
            suffix="%"
            disabled={disabled}
            onChange={(offsetX) => setSettings({ offsetX })}
          />
          <SliderRow
            label={t('settings.watermarkOffsetY')}
            value={settings.offsetY}
            min={CONSOLE_WATERMARK_LIMITS.offsetY.min}
            max={CONSOLE_WATERMARK_LIMITS.offsetY.max}
            step={CONSOLE_WATERMARK_LIMITS.offsetY.step}
            suffix="%"
            disabled={disabled}
            onChange={(offsetY) => setSettings({ offsetY })}
          />
        </div>
        <Checkbox
          checked={settings.repeat}
          disabled={disabled}
          onChange={(event) => setSettings({ repeat: event.target.checked })}
          label={t('settings.watermarkRepeat')}
        />
      </div>

      <div className="space-y-2">
        <p className="text-[11px] font-semibold uppercase tracking-[0.18em] text-muted-text">
          {t('settings.watermarkPreview')}
        </p>
        <div className="relative h-32 overflow-hidden rounded-2xl border settings-border bg-background/40">
          <div className="absolute inset-0 flex items-center justify-center">
            <span
              data-testid="console-watermark-preview"
              className="pointer-events-none select-none whitespace-nowrap font-black tracking-tighter text-foreground"
              style={previewStyle}
            >
              {previewText}
            </span>
          </div>
        </div>
      </div>

      <div className="flex justify-end">
        <Button variant="settings-secondary" size="sm" onClick={resetSettings}>
          {t('settings.watermarkReset')}
        </Button>
      </div>
    </SettingsSectionCard>
  );
};

export default ConsoleWatermarkCard;
