import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { UiLanguageProvider } from '../../../contexts/UiLanguageContext';
import { UI_TEXT } from '../../../i18n/uiText';
import { applyUiTextOverrides } from '../../../i18n/uiTextOverrides';
import { MARKET_INSIGHT_KEYS, MarketInsightTicker } from '../MarketInsightTicker';

describe('MarketInsightTicker', () => {
  // jsdom 的 navigator.language 是 en-US，会让 Provider 初始化为英文；
  // 这里显式锁定中文，断言才能与 UI_TEXT.zh 对齐（也贴合大屏默认语言）。
  beforeEach(() => {
    window.localStorage.setItem('dsa.uiLanguage', 'zh');
  });

  afterEach(() => {
    window.localStorage.removeItem('dsa.uiLanguage');
  });

  it('renders the five trading insights as a single scrolling strip', () => {
    render(
      <UiLanguageProvider>
        <MarketInsightTicker />
      </UiLanguageProvider>,
    );

    expect(screen.getByTestId('market-insight-ticker')).toBeInTheDocument();
    expect(screen.getByText(UI_TEXT.zh['dashboard.insight.label'])).toBeInTheDocument();

    // 每条文案出现两次：主轨 + 无缝循环副本（副本对读屏隐藏）
    for (const key of MARKET_INSIGHT_KEYS) {
      expect(screen.getAllByText(UI_TEXT.zh[key])).toHaveLength(2);
    }
  });

  it('applies config overrides to the strip without rebuilding', () => {
    render(
      <UiLanguageProvider>
        <MarketInsightTicker />
      </UiLanguageProvider>,
    );

    act(() => {
      applyUiTextOverrides(
        { zh: { 'dashboard.insight.1': '概率优先：只做高胜算' }, en: {} },
        { version: 1, updated_at: '2026-10-29T00:00:00' },
      );
    });

    expect(screen.getAllByText('概率优先：只做高胜算')).toHaveLength(2);
  });

  it('hides the seamless clone from the accessibility tree', () => {
    const { container } = render(
      <UiLanguageProvider>
        <MarketInsightTicker />
      </UiLanguageProvider>,
    );
    const clone = container.querySelector('.market-insight-ticker__clone');

    expect(clone).not.toBeNull();
    expect(clone).toHaveAttribute('aria-hidden', 'true');
  });

  it('drives the loop by a duration computed from content width', () => {
    const { container } = render(
      <UiLanguageProvider>
        <MarketInsightTicker />
      </UiLanguageProvider>,
    );
    const track = container.querySelector('.market-insight-ticker__track');

    // jsdom 量不到真实宽度时回落到最短一圈（20s），保证匀速且不出现极端时长
    expect(track).not.toBeNull();
    expect((track as HTMLElement).style.animationDuration).toBe('20s');
  });
});
