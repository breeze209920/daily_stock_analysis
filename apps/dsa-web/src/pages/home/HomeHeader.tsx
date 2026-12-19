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
import type { AlertLogItem } from '../../stores/alertLogStore';
import type { useUiLanguage } from '../../contexts/UiLanguageContext';
import { uiText } from '../../i18n/translate';
import { openFloatingWidget, type FloatingWidgetSlot } from '../../utils/floatingWidgetBus';
import { cn } from '../../utils/cn';
import { HeaderAlertTicker } from './HeaderAlertTicker';

type Translate = ReturnType<typeof useUiLanguage>['t'];

/** 移动端「更多」菜单里的浮标入口：底部浮动行已移除，入口统一收在这里。 */
const FLOATING_MENU_ENTRIES: Array<{
  slot: FloatingWidgetSlot;
  labelKey: 'home.moreToday' | 'home.moreRobot' | 'home.moreWeight';
}> = [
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
  /** 页眉风控预警条：点击日志条目打开该股控制台详情 */
  onSelectAlertLog?: (log: AlertLogItem) => void;
  setupNeedsAction: boolean;
  setupMissingLabels?: string;
  onOpenSettings: () => void;
  t: Translate;
}

/**
 * 终端式首页命令栏：搜索区 — 操作区 — 状态区 三段布局。
 * 外观使用 ui-shell-* 语义类（实色底、单描边、方形柔角、去渐变发光）；
 * 所有事件处理由页面控制器注入，测试 id / aria-label / 菜单键盘契约保持不变。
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
  onSelectAlertLog,
  setupNeedsAction,
  setupMissingLabels,
  onOpenSettings,
  t,
}) => (
  <>
    <header
      data-fullscreen={isFullscreenOrMaximized ? 'true' : 'false'}
      className={cn(
        'ui-shell-header sticky top-0 z-30 flex min-w-0 flex-shrink-0 items-center overflow-visible',
        'transform-gpu transition-all duration-300 ease-in-out',
        isFullscreenOrMaximized
          ? 'px-3 py-2.5 md:px-5 md:py-3.5'
          : 'px-1 py-1.5 md:px-2.5 md:py-2',
      )}
    >
      <div className="flex min-w-0 flex-1 flex-row items-center gap-2 lg:gap-3">
        {/* ── 区 1：搜索与主键操作 ─────────────────────────────────────── */}
        <div className="flex min-w-0 flex-1 items-center gap-1.5 lg:flex-none lg:gap-2.5">
          <button
            onClick={onOpenSidebar}
            className="ui-shell-icon-btn lg:hidden"
            aria-label={t('home.historyButton')}
          >
            <svg className="h-[18px] w-[18px]" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 12h16M4 18h16" />
            </svg>
          </button>

          <div
            className={cn(
              'relative min-w-0 flex-1 lg:flex-none',
              isFullscreenOrMaximized ? 'lg:w-84' : 'lg:w-80',
            )}
          >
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
                className="ui-shell-icon-btn max-sm:w-10 sm:w-auto sm:gap-2 sm:px-3"
              >
                <SlidersHorizontal className="h-[18px] w-[18px] flex-shrink-0" aria-hidden="true" />
                <span className="hidden max-w-[7rem] truncate sm:inline">{selectedStrategy?.name || t('home.strategy')}</span>
              </button>
              {strategyMenuOpen ? (
                <div
                  id="strategy-menu"
                  role="menu"
                  aria-labelledby="strategy-menu-button"
                  onKeyDown={onStrategyMenuKeyDown}
                  className="absolute right-0 top-11 z-[120] max-h-80 w-[min(18rem,calc(100vw-1.5rem))] overflow-y-auto rounded-lg border border-subtle bg-elevated p-1.5 text-sm text-foreground shadow-2xl"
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
                        className="flex w-full items-start gap-2 rounded-md px-2.5 py-2 text-left transition-colors hover:bg-hover"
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
            className="ui-shell-primary-btn btn-primary flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap"
          >
            {isAnalyzing ? (
              <>
                <svg className="h-3.5 w-3.5 animate-spin" fill="none" viewBox="0 0 24 24" aria-hidden="true">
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
                      className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-foreground transition-colors hover:bg-hover"
                    >
                      {uiText(entry.labelKey)}
                    </button>
                  ))}
                  <div className="my-1 h-px bg-border/60" aria-hidden="true" />
                  <button
                    type="button"
                    onClick={onToggleNotifications}
                    className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-foreground transition-colors hover:bg-hover"
                  >
                    {notificationsEnabled ? <BellRing className="h-4 w-4" aria-hidden="true" /> : <BellOff className="h-4 w-4" aria-hidden="true" />}
                    {uiText('home.notify')}
                  </button>
                  <div className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-foreground">
                    {uiText('theme.toggle')}
                    <ThemeToggle variant="icon" />
                  </div>
                  <button
                    type="button"
                    onClick={onTriggerMarketReview}
                    disabled={isMarketReviewRunning}
                    className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-foreground transition-colors hover:bg-hover disabled:opacity-60"
                  >
                    <BarChart3 className="h-4 w-4" aria-hidden="true" />
                    {t('home.marketReview')}
                  </button>
                  {activeTaskCount > 0 ? (
                    <button
                      type="button"
                      onClick={onOpenTaskDrawer}
                      className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-foreground transition-colors hover:bg-hover"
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
                className="ui-shell-icon-btn"
              >
                <MoreHorizontal className="h-[18px] w-[18px]" aria-hidden="true" />
              </button>
            </Popover>
          </div>
        </div>

        {/* ── 区 2：全局工具与状态 ─────────────────────────────────────── */}
        <div className="hidden min-w-0 items-center gap-2 lg:flex lg:w-auto lg:flex-1">
          <div className="ui-shell-vrule" aria-hidden="true" />

          <button
            onClick={onToggleNotifications}
            data-on={notificationsEnabled ? 'true' : 'false'}
            className="ui-shell-icon-btn"
            aria-label={notificationsEnabled ? uiText('auto.pages.696') : uiText('auto.pages.697')}
          >
            {notificationsEnabled ? (
              <BellRing className="h-[18px] w-[18px]" />
            ) : (
              <BellOff className="h-[18px] w-[18px]" />
            )}
          </button>

          <Tooltip content={t('theme.toggle')}>
            <ThemeToggle
              variant="icon"
              wrapperClassName="h-10 rounded-lg border-border/70 bg-card shadow-none"
            />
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
            className="ui-shell-tool-btn"
          >
            <BarChart3 className="h-[18px] w-[18px] shrink-0" aria-hidden="true" />
            <span className="hidden whitespace-nowrap sm:inline">{t('home.marketReview')}</span>
          </Button>

          <div className="ui-shell-vrule" aria-hidden="true" />

          {/* 今日风控预警日志滚动条，无日志时自渲染常驻开关 */}
          <HeaderAlertTicker className="min-w-0 flex-1" onSelectLog={onSelectAlertLog} />

          {activeTaskCount > 0 ? (
            <button
              type="button"
              onClick={onOpenTaskDrawer}
              aria-label={uiText('auto.pages.673')}
              data-tooltip={`${activeTaskCount} 个任务运行中，点击查看`}
              className="ui-shell-tool-btn text-labelToken font-bold text-cyan"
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
            className="rounded-md px-3 py-2 text-xs shadow-none"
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
                className="-my-1 -mr-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-md opacity-70 transition-colors hover:bg-warning/15 hover:opacity-100"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            )}
            className="rounded-md px-3 py-2 text-xs shadow-none"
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
          className="rounded-md px-3 py-2 text-xs shadow-none"
        />
      </div>
    ) : null}
  </>
);
