import type React from 'react';
import {
  BarChart3,
  BellOff,
  BellRing,
  Check,
  MoreHorizontal,
  SlidersHorizontal,
  X,
} from 'lucide-react';
import { Button } from '../../components/common/Button';
import { InlineAlert } from '../../components/common/InlineAlert';
import { Popover } from '../../components/common/Popover';
import { Tooltip } from '../../components/common/Tooltip';
import { ThemeToggle } from '../../components/theme/ThemeToggle';
import { StockAutocomplete } from '../../components/StockAutocomplete';
import type { useUiLanguage } from '../../contexts/UiLanguageContext';
import { uiText } from '../../i18n/translate';
import { openFloatingWidget, type FloatingWidgetSlot } from '../../utils/floatingWidgetBus';

type Translate = ReturnType<typeof useUiLanguage>['t'];

/** 移动端「更多」菜单里的四个浮标入口：底部浮动行已移除，入口统一收在这里。 */
const FLOATING_MENU_ENTRIES: Array<{
  slot: FloatingWidgetSlot;
  labelKey: 'home.moreSpider' | 'home.moreToday' | 'home.moreRobot' | 'home.moreWeight';
}> = [
  { slot: 'spider', labelKey: 'home.moreSpider' },
  { slot: 'today', labelKey: 'home.moreToday' },
  { slot: 'robot', labelKey: 'home.moreRobot' },
  { slot: 'weight', labelKey: 'home.moreWeight' },
];

export interface HomeStrategyOption {
  id: string;
  name: string;
  description: string;
}

export interface HomeHeaderProps {
  query: string;
  onQueryChange: (value: string) => void;
  onAnalyze: (code: string) => void;
  inputError: string | null;
  duplicateError: string | null;
  duplicateBannerVisible: boolean;
  onDismissDuplicateBanner: () => void;
  isAnalyzing: boolean;
  isFullscreenOrMaximized: boolean;
  stockBarVisible: boolean;
  onToggleStockBar: () => void;
  onOpenSidebar: () => void;
  showStrategyMenu: boolean;
  strategyMenuOpen: boolean;
  onToggleStrategyMenu: () => void;
  onStrategyButtonKeyDown: (event: React.KeyboardEvent<HTMLButtonElement>) => void;
  onStrategyMenuKeyDown: (event: React.KeyboardEvent<HTMLDivElement>) => void;
  strategyButtonRef: React.RefObject<HTMLButtonElement | null>;
  strategyMenuRef: React.RefObject<HTMLDivElement | null>;
  strategyItemRefs: React.MutableRefObject<Array<HTMLButtonElement | null>>;
  strategyOptions: HomeStrategyOption[];
  selectedStrategyId: string;
  selectedStrategy?: HomeStrategyOption;
  onSelectStrategy: (strategyId: string) => void;
  notificationsEnabled: boolean;
  onToggleNotifications: () => void;
  isMarketReviewRunning: boolean;
  onTriggerMarketReview: () => void;
  activeTaskCount: number;
  onOpenTaskDrawer: () => void;
  setupNeedsAction: boolean;
  setupMissingLabels?: string;
  onOpenSettings: () => void;
  t: Translate;
}

/**
 * Presentation-only homepage command bar and non-blocking status banners.
 * Interaction handlers are owned by the page controller and passed in.
 */
export const HomeHeader: React.FC<HomeHeaderProps> = ({
  query,
  onQueryChange,
  onAnalyze,
  inputError,
  duplicateError,
  duplicateBannerVisible,
  onDismissDuplicateBanner,
  isAnalyzing,
  isFullscreenOrMaximized,
  stockBarVisible,
  onToggleStockBar,
  onOpenSidebar,
  showStrategyMenu,
  strategyMenuOpen,
  onToggleStrategyMenu,
  onStrategyButtonKeyDown,
  onStrategyMenuKeyDown,
  strategyButtonRef,
  strategyMenuRef,
  strategyItemRefs,
  strategyOptions,
  selectedStrategyId,
  selectedStrategy,
  onSelectStrategy,
  notificationsEnabled,
  onToggleNotifications,
  isMarketReviewRunning,
  onTriggerMarketReview,
  activeTaskCount,
  onOpenTaskDrawer,
  setupNeedsAction,
  setupMissingLabels,
  onOpenSettings,
  t,
}) => (
  <>
    <header
      className={`sticky top-0 z-30 flex min-w-0 flex-shrink-0 items-center overflow-visible bg-background/95 backdrop-blur-sm transform-gpu transition-all duration-300 ease-in-out ${
        isFullscreenOrMaximized
          ? 'px-3 py-2.5 md:px-5 md:py-3.5'
          : 'px-1 py-1.5 md:px-2.5 md:py-2'
      }`}
    >
      <div className="flex min-w-0 flex-1 flex-row items-center gap-1.5 lg:gap-2.5">
        <div className="flex min-w-0 flex-1 items-center gap-1.5 lg:gap-2.5">
          <button
            onClick={onOpenSidebar}
            className="lg:hidden -ml-1 flex-shrink-0 rounded-lg p-1.5 text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
            aria-label={t('home.historyButton')}
          >
            <svg className="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 12h16M4 18h16" />
            </svg>
          </button>
          <button
            type="button"
            onClick={onToggleStockBar}
            className="hidden lg:flex -ml-1 flex-shrink-0 rounded-lg p-1.5 text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
            aria-label={stockBarVisible ? uiText('auto.pages.694') : uiText('auto.pages.695')}
          >
            {stockBarVisible ? (
              <svg className="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17.94 17.94A10.07 10.07 0 0112 20c-7 0-11-8-11-8a18.45 18.45 0 015.06-5.94M9.9 4.24A9.12 9.12 0 0112 4c7 0 11 8 11 8a18.5 18.5 0 01-2.16 3.19m-6.72-1.07a3 3 0 11-4.24-4.24M1 1l22 22" />
              </svg>
            ) : (
              <svg className="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                <circle cx="12" cy="12" r="3" />
              </svg>
            )}
          </button>
          <div className="relative min-w-0 flex-1">
            <StockAutocomplete
              value={query}
              onChange={onQueryChange}
              onSubmit={onAnalyze}
              placeholder={t('home.placeholder')}
              disabled={isAnalyzing}
              className={inputError ? 'min-w-0 border-danger/50' : 'min-w-0'}
            />
          </div>
          {showStrategyMenu ? (
            <div ref={strategyMenuRef} className="relative flex-shrink-0">
              <button
                ref={strategyButtonRef}
                id="strategy-menu-button"
                type="button"
                aria-haspopup="menu"
                aria-label={selectedStrategy?.name || t('home.strategy')}
                aria-expanded={strategyMenuOpen}
                aria-controls={strategyMenuOpen ? 'strategy-menu' : undefined}
                onClick={onToggleStrategyMenu}
                onKeyDown={onStrategyButtonKeyDown}
                disabled={isAnalyzing}
                className="home-surface-button flex h-10 max-w-[8.5rem] items-center gap-1.5 rounded-xl px-3 text-xs text-foreground disabled:cursor-not-allowed disabled:opacity-60 max-sm:w-10 max-sm:justify-center max-sm:px-0 sm:max-w-[11rem]"
              >
                <SlidersHorizontal className="h-4 w-4 flex-shrink-0" aria-hidden="true" />
                <span className="hidden truncate sm:inline">{selectedStrategy?.name || t('home.strategy')}</span>
              </button>
              {strategyMenuOpen ? (
                <div
                  id="strategy-menu"
                  role="menu"
                  aria-labelledby="strategy-menu-button"
                  onKeyDown={onStrategyMenuKeyDown}
                  className="absolute right-0 top-11 z-[120] max-h-80 w-[min(18rem,calc(100vw-1.5rem))] overflow-y-auto rounded-xl border border-subtle bg-elevated p-1.5 text-sm text-foreground shadow-2xl"
                >
                  {strategyOptions.map((option, index) => {
                    const selected = selectedStrategyId === option.id;
                    return (
                      <button
                        key={option.id || 'default'}
                        ref={(node) => {
                          strategyItemRefs.current[index] = node;
                        }}
                        type="button"
                        role="menuitemradio"
                        aria-checked={selected}
                        tabIndex={-1}
                        onClick={() => onSelectStrategy(option.id)}
                        className="flex w-full items-start gap-2 rounded-lg px-2.5 py-2 text-left transition-colors hover:bg-hover"
                      >
                        <Check className={`mt-0.5 h-4 w-4 flex-shrink-0 ${selected ? 'opacity-100' : 'opacity-0'}`} aria-hidden="true" />
                        <span className="min-w-0">
                          <span className="block font-medium">{option.name}</span>
                          <span className="mt-0.5 line-clamp-2 block text-xs leading-5 text-muted-text">{option.description}</span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              ) : null}
            </div>
          ) : null}

          <button
            type="button"
            onClick={() => onAnalyze(query)}
            disabled={!query || isAnalyzing}
            className="btn-primary flex h-10 shrink-0 items-center justify-center gap-1.5 whitespace-nowrap px-3 text-xs sm:px-4"
          >
            {isAnalyzing ? (
              <>
                <svg className="h-3.5 w-3.5 animate-spin" fill="none" viewBox="0 0 24 24">
                  <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                  <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z" />
                </svg>
                {t('home.analyzing')}
              </>
            ) : t('home.analyze')}
          </button>

          <div className="flex-shrink-0 lg:hidden">
            <Popover
              trigger="click"
              placement="bottomRight"
              closeOnSelect
              content={(
                <div className="flex flex-col p-1 text-xs">
                  {FLOATING_MENU_ENTRIES.map((entry) => (
                    <button
                      key={entry.slot}
                      type="button"
                      onClick={() => openFloatingWidget(entry.slot)}
                      className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-foreground transition-colors hover:bg-hover"
                    >
                      {uiText(entry.labelKey)}
                    </button>
                  ))}
                  <div className="my-1 h-px bg-border/60" aria-hidden="true" />
                  <button
                    type="button"
                    onClick={onToggleNotifications}
                    className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-foreground transition-colors hover:bg-hover"
                  >
                    {notificationsEnabled ? <BellRing className="h-4 w-4" aria-hidden="true" /> : <BellOff className="h-4 w-4" aria-hidden="true" />}
                    {uiText('home.notify')}
                  </button>
                  <div className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-foreground">
                    {uiText('theme.toggle')}
                    <ThemeToggle variant="icon" />
                  </div>
                  <button
                    type="button"
                    onClick={onTriggerMarketReview}
                    disabled={isMarketReviewRunning}
                    className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-foreground transition-colors hover:bg-hover disabled:opacity-60"
                  >
                    <BarChart3 className="h-4 w-4" aria-hidden="true" />
                    {t('home.marketReview')}
                  </button>
                  {activeTaskCount > 0 ? (
                    <button
                      type="button"
                      onClick={onOpenTaskDrawer}
                      className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-foreground transition-colors hover:bg-hover"
                    >
                      <span className="h-1.5 w-1.5 rounded-full bg-cyan" aria-hidden="true" />
                      {activeTaskCount} {uiText('auto.pages.674')}
                    </button>
                  ) : null}
                </div>
              )}
            >
              <button
                type="button"
                aria-label={uiText('home.moreTools')}
                aria-haspopup="menu"
                className="flex h-10 w-10 items-center justify-center rounded-xl border border-subtle bg-surface/60 text-secondary-text transition-colors hover:border-subtle-hover hover:text-foreground"
              >
                <MoreHorizontal className="h-4 w-4" aria-hidden="true" />
              </button>
            </Popover>
          </div>
        </div>

        <div className="hidden min-w-0 items-center gap-2.5 lg:flex lg:w-auto lg:flex-1">
          <button
            onClick={onToggleNotifications}
            className={`flex h-10 w-10 flex-shrink-0 items-center justify-center rounded-xl border transition-all ${
              notificationsEnabled
                ? 'border-blue-500/40 bg-blue-500/10 text-blue-500 hover:bg-blue-500/20'
                : 'border-subtle bg-surface/60 text-secondary-text hover:border-subtle-hover hover:text-foreground'
            }`}
            aria-label={notificationsEnabled ? uiText('auto.pages.696') : uiText('auto.pages.697')}
          >
            {notificationsEnabled ? (
              <BellRing className="h-4 w-4" />
            ) : (
              <BellOff className="h-4 w-4" />
            )}
          </button>

          <Tooltip content={t('theme.toggle')}>
            <ThemeToggle variant="icon" />
          </Tooltip>

          <Button
            type="button"
            variant="secondary"
            size="md"
            isLoading={isMarketReviewRunning}
            loadingText={t('home.submitMarketReview')}
            onClick={onTriggerMarketReview}
            aria-label={t('home.marketReview')}
            title={t('home.marketReview')}
            className="h-10 w-10 shrink-0 whitespace-nowrap px-0 sm:w-auto sm:px-4"
          >
            <BarChart3 className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="hidden whitespace-nowrap sm:inline">{t('home.marketReview')}</span>
          </Button>

          {activeTaskCount > 0 ? (
            <button
              type="button"
              onClick={onOpenTaskDrawer}
              aria-label={uiText('auto.pages.673')}
              data-tooltip={`${activeTaskCount} 个任务运行中，点击查看`}
              className="flex h-10 shrink-0 items-center gap-1 rounded-xl border border-cyan/30 bg-cyan/15 px-2.5 text-[11px] font-bold text-cyan transition-all hover:bg-cyan/25 sm:gap-1.5 sm:px-3"
            >
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-cyan" aria-hidden="true" />
              <span className="hidden whitespace-nowrap sm:inline">{activeTaskCount} {uiText('auto.pages.674')}</span>
              <span className="whitespace-nowrap sm:hidden">{activeTaskCount}</span>
            </button>
          ) : null}
        </div>
      </div>
    </header>

    {inputError || (duplicateError && duplicateBannerVisible) ? (
      <div className="px-3 pb-2 md:px-4">
        {inputError ? (
          <InlineAlert
            variant="danger"
            title={t('home.inputInvalid')}
            message={inputError}
            className="rounded-xl px-3 py-2 text-xs shadow-none"
          />
        ) : null}
        {!inputError && duplicateError && duplicateBannerVisible ? (
          <InlineAlert
            variant="warning"
            title={t('home.duplicateTask')}
            message={duplicateError}
            action={(
              <button
                type="button"
                onClick={onDismissDuplicateBanner}
                aria-label={t('common.close')}
                className="-my-1 -mr-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg opacity-70 transition-colors hover:bg-warning/15 hover:opacity-100"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            )}
            className="rounded-xl px-3 py-2 text-xs shadow-none"
          />
        ) : null}
      </div>
    ) : null}

    {setupNeedsAction ? (
      <div className="px-3 pb-2 md:px-4">
        <InlineAlert
          variant="warning"
          title={t('home.setupIncomplete')}
          message={
            setupMissingLabels
              ? t('home.setupMissingWithLabels', { labels: setupMissingLabels })
              : t('home.setupMissingGeneric')
          }
          action={(
            <Button type="button" variant="secondary" size="sm" onClick={onOpenSettings}>
              {t('home.goSettings')}
            </Button>
          )}
          className="rounded-xl px-3 py-2 text-xs shadow-none"
        />
      </div>
    ) : null}
  </>
);
