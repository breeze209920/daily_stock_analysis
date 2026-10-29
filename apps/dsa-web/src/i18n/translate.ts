import { formatUiText, UI_TEXT, type UiLanguage, type UiTextKey, type UiTextParams } from './uiText';
import { getUiTextOverrides } from './uiTextOverrides';

/**
 * 非 Hook 场景的文案解析（JSX 文本、JSX 属性、工具函数里使用）。
 *
 * 与 `useUiLanguage().t()` 的区别：
 * - `t()` 通过 React 上下文提供，适合组件内已持有 `t` 的场景；
 * - `uiText()` 直接读模块级覆盖值 + 当前语言，无需组件传入 `t`，因此可以被
 *   自动抽取出来的 JSX 文案直接调用；
 * - 覆盖值变更后，`UiLanguageProvider` 的上下文更新会驱动整棵路由树重渲染，
 *   `uiText()` 的调用点随之重新求值，实现免编译 / 免重启的热生效。
 */
let currentLanguage: UiLanguage = 'zh';

export function setTranslateLanguage(language: UiLanguage): void {
  currentLanguage = language;
}

export function getTranslateLanguage(): UiLanguage {
  return currentLanguage;
}

/** 优先级：服务端覆盖值 → 当前语言默认值 → 中文覆盖值 → 中文默认值，任何一层缺失都有兜底。 */
export function uiText(key: UiTextKey, params?: UiTextParams): string {
  const overrides = getUiTextOverrides();
  const template =
    overrides[currentLanguage]?.[key]
    ?? UI_TEXT[currentLanguage]?.[key]
    ?? overrides.zh?.[key]
    ?? UI_TEXT.zh[key]
    ?? key;
  return formatUiText(template ?? key, params);
}
