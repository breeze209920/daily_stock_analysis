import type React from 'react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Button, Checkbox, Input } from '../common';
import { SettingsSectionCard } from './SettingsSectionCard';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import {
  CONSOLE_WATERMARK_LIMITS,
  CONSOLE_WATERMARK_PREFIX_MAX_LENGTH,
  useUIStore,
  type ConsoleWatermarkSettings,
} from '../../stores/uiStore';
import {
  buildWatermarkContainerStyle,
  buildWatermarkItemWidthStyle,
  buildWatermarkJitterStyle,
  computeWatermarkLayout,
} from '../../utils/watermarkLayout';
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

/** 预览按中控台的一半比例展示，避免设置面板被撑爆 */
const previewSettings = (settings: ConsoleWatermarkSettings): ConsoleWatermarkSettings => ({
  ...settings,
  size: Math.max(14, Math.round(settings.size / 2)),
  gapX: Math.round(settings.gapX * 0.5),
  gapY: Math.round(settings.gapY * 0.5),
});

/**
 * 中控台「正在浏览」水印设置：开关 + 大小 / 不透明度 / 旋转 / 位置 / 铺满 /
 * 密度 / 不规则分布 / 大小错落 / 水平垂直间距 + 预设管理。
 * 取值实时写入 uiStore（localStorage 持久化），中控台立即生效，无需保存按钮。
 */
export const ConsoleWatermarkCard: React.FC = () => {
  const { t } = useUiLanguage();
  const settings = useUIStore((state) => state.consoleWatermark);
  const setSettings = useUIStore((state) => state.setConsoleWatermark);
  const resetSettings = useUIStore((state) => state.resetConsoleWatermark);
  const presets = useUIStore((state) => state.consoleWatermarkPresets);
  const savePreset = useUIStore((state) => state.saveConsoleWatermarkPreset);
  const applyPreset = useUIStore((state) => state.applyConsoleWatermarkPreset);
  const deletePreset = useUIStore((state) => state.deleteConsoleWatermarkPreset);

  const [presetName, setPresetName] = useState('');

  const preview = useMemo(() => previewSettings(settings), [settings]);

  // 预览文字与中控台同一规则：开启前缀时显示「前缀 + 个股名」
  const previewText = useMemo(() => {
    const sample = t('settings.watermarkPreviewSample');
    const prefix = settings.prefixEnabled ? settings.prefix.trim() : '';
    return prefix ? `${prefix} ${sample}` : sample;
  }, [settings.prefix, settings.prefixEnabled, t]);

  // 预览盒实测尺寸：与中控台共用 computeWatermarkLayout，字号跟着滑杆走
  const previewBoxRef = useRef<HTMLDivElement | null>(null);
  const [previewBox, setPreviewBox] = useState({ width: 0, height: 0 });
  useEffect(() => {
    const node = previewBoxRef.current;
    if (!node) {
      return undefined;
    }
    const update = () => {
      const rect = node.getBoundingClientRect();
      setPreviewBox((prev) =>
        Math.abs(prev.width - rect.width) < 1 && Math.abs(prev.height - rect.height) < 1
          ? prev
          : { width: rect.width, height: rect.height },
      );
    };
    update();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update);
    observer?.observe(node);
    window.addEventListener('resize', update);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', update);
    };
  }, []);

  const previewLayout = useMemo(
    () => computeWatermarkLayout(preview, previewText, previewBox),
    [preview, previewText, previewBox],
  );
  const previewContainerStyle = useMemo<React.CSSProperties>(
    () =>
      ({
        ...buildWatermarkContainerStyle(preview, previewLayout),
        fontSize: `${preview.size}px`,
        '--console-wm-size': `${preview.size}px`,
      }) as React.CSSProperties,
    [preview, previewLayout],
  );
  const previewItemWidthStyle = useMemo(() => buildWatermarkItemWidthStyle(preview), [preview]);
  const previewCount = preview.repeat ? previewLayout.columns * previewLayout.rows : 1;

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
        <SliderRow
          label={t('settings.watermarkDensity')}
          value={settings.density}
          min={CONSOLE_WATERMARK_LIMITS.density.min}
          max={CONSOLE_WATERMARK_LIMITS.density.max}
          step={CONSOLE_WATERMARK_LIMITS.density.step}
          suffix={t('settings.watermarkDensitySuffix')}
          disabled={disabled || !settings.repeat}
          onChange={(density) => setSettings({ density })}
        />
        <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
          <SliderRow
            label={t('settings.watermarkGapX')}
            value={settings.gapX}
            min={CONSOLE_WATERMARK_LIMITS.gapX.min}
            max={CONSOLE_WATERMARK_LIMITS.gapX.max}
            step={CONSOLE_WATERMARK_LIMITS.gapX.step}
            suffix="px"
            disabled={disabled || !settings.repeat}
            onChange={(gapX) => setSettings({ gapX })}
          />
          <SliderRow
            label={t('settings.watermarkGapY')}
            value={settings.gapY}
            min={CONSOLE_WATERMARK_LIMITS.gapY.min}
            max={CONSOLE_WATERMARK_LIMITS.gapY.max}
            step={CONSOLE_WATERMARK_LIMITS.gapY.step}
            suffix="px"
            disabled={disabled || !settings.repeat}
            onChange={(gapY) => setSettings({ gapY })}
          />
        </div>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <Checkbox
            checked={settings.irregular}
            disabled={disabled || !settings.repeat}
            onChange={(event) => setSettings({ irregular: event.target.checked })}
            label={t('settings.watermarkIrregular')}
          />
          <Checkbox
            checked={settings.sizeJitter}
            disabled={disabled || !settings.repeat}
            onChange={(event) => setSettings({ sizeJitter: event.target.checked })}
            label={t('settings.watermarkSizeJitter')}
          />
        </div>
      </div>

      <div className="space-y-3 rounded-2xl border settings-border bg-background/35 px-4 py-4">
        <p className="text-xs font-semibold text-foreground">{t('settings.watermarkPresets')}</p>
        <div className="flex flex-col gap-3 md:flex-row md:items-end">
          <div className="min-w-0 flex-1">
            <Input
              label={t('settings.watermarkPresetName')}
              value={presetName}
              maxLength={24}
              placeholder={t('settings.watermarkPresetPlaceholder')}
              onChange={(event) => setPresetName(event.target.value)}
            />
          </div>
          <Button
            variant="settings-secondary"
            size="sm"
            disabled={!presetName.trim()}
            onClick={() => {
              savePreset(presetName);
              setPresetName('');
            }}
          >
            {t('settings.watermarkPresetSave')}
          </Button>
        </div>
        {presets.length === 0 ? (
          <p className="text-xs text-muted-text">{t('settings.watermarkPresetEmpty')}</p>
        ) : (
          <div className="flex flex-wrap gap-2">
            {presets.map((preset) => (
              <div
                key={preset.id}
                className="flex items-center gap-1 rounded-full border settings-border bg-background/60 pl-3 pr-1"
              >
                <button
                  type="button"
                  className="py-1 text-xs text-foreground/80 hover:text-foreground"
                  onClick={() => applyPreset(preset.id)}
                >
                  {preset.name}
                </button>
                <button
                  type="button"
                  aria-label={`${t('settings.watermarkPresetDelete')} ${preset.name}`}
                  className="rounded-full px-2 py-1 text-xs text-muted-text hover:text-red-400"
                  onClick={() => deletePreset(preset.id)}
                >
                  ×
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="space-y-2">
        <p className="text-labelToken font-semibold uppercase tracking-[0.18em] text-muted-text">
          {t('settings.watermarkPreview')}
        </p>
        <div className="relative h-40 overflow-hidden rounded-2xl border settings-border bg-background/40">
          <div
            ref={previewBoxRef}
            data-testid="console-watermark-preview"
            className="absolute inset-0 flex flex-wrap overflow-hidden"
            style={previewContainerStyle}
          >
            {Array.from({ length: previewCount }).map((_, index) => (
              <span
                key={index}
                data-testid="console-watermark-preview-item"
                className="pointer-events-none select-none whitespace-nowrap font-black tracking-tighter text-foreground"
                style={{
                  ...previewItemWidthStyle,
                  ...buildWatermarkJitterStyle(preview, index),
                  fontSize: previewLayout.fontSize ? `${previewLayout.fontSize}px` : undefined,
                }}
              >
                {previewText}
              </span>
            ))}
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
