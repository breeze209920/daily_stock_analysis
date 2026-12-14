import { uiText } from '../i18n/translate';
import type { VisibilityMode } from '../hooks/useSmartVisibility';

/**
 * 面板「智能可见性」切换按钮的共享文案与配色。
 * 收敛 LatestScreening / MarketWeatherRadar / PreMarketAnalysis / T0Watchlist
 * 四处逐字复制的 aria-label 三元表达式与 tone class 三元表达式。
 */
type UiTextArg = Parameters<typeof uiText>[0];

const ARIA_KEYS: Record<VisibilityMode, UiTextArg> = {
  'auto': 'auto.components.2518' as UiTextArg,
  'pinned-closed': 'auto.components.2519' as UiTextArg,
  'pinned-open': 'auto.components.2520' as UiTextArg,
};

const TONE_CLASSES: Record<VisibilityMode, string> = {
  'auto': 'bg-primary/10 text-primary hover:bg-primary/20',
  'pinned-open': 'bg-emerald-500/10 text-emerald-400 hover:bg-emerald-500/20',
  'pinned-closed': 'bg-amber-500/10 text-amber-400 hover:bg-amber-500/20',
};

export function getVisibilityToggleAriaLabel(mode: VisibilityMode): string {
  return uiText(ARIA_KEYS[mode]);
}

export function getVisibilityToggleTone(mode: VisibilityMode): string {
  return TONE_CLASSES[mode];
}
