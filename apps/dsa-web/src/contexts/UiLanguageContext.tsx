import type React from 'react';
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { formatUiText, UI_TEXT, type UiLanguage, type UiTextKey, type UiTextParams } from '../i18n/uiText';
import { setTranslateLanguage } from '../i18n/translate';
import { refreshUiTextOverrides, useUiTextOverrides } from '../i18n/uiTextOverrides';
import {
  UI_LANGUAGE_STORAGE_KEY,
  getRuntimeInitialLanguage,
  getUiLanguageStorage,
  normalizeUiLanguage,
  persistUiLanguage,
} from '../utils/uiLanguage';

type UiLanguageContextValue = {
  language: UiLanguage;
  setLanguage: (language: UiLanguage) => void;
  t: (key: UiTextKey, params?: UiTextParams) => string;
};

const fallbackContext: UiLanguageContextValue = {
  language: 'zh',
  setLanguage: () => undefined,
  t: (key, params) => formatUiText(UI_TEXT.zh[key], params),
};

const UiLanguageContext = createContext<UiLanguageContextValue | null>(null);

export const UiLanguageProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [language, setLanguageState] = useState<UiLanguage>(getRuntimeInitialLanguage);
  const overrides = useUiTextOverrides();

  const setLanguage = useCallback((nextLanguage: UiLanguage) => {
    const normalized = normalizeUiLanguage(nextLanguage) ?? 'zh';
    setLanguageState(normalized);
    persistUiLanguage(getUiLanguageStorage(), normalized);
  }, []);

  useEffect(() => {
    // 同步非 Hook 文案解析器（tx）的当前语言，保证工具函数与常量表取到同一份语言文案
    setTranslateLanguage(language);
    if (typeof document !== 'undefined') {
      document.documentElement.lang = language === 'en' ? 'en' : 'zh-CN';
      document.documentElement.setAttribute('translate', 'no');
      document.documentElement.classList.add('notranslate');
    }
  }, [language]);

  useEffect(() => {
    const handleStorage = (event: StorageEvent) => {
      if (event.key !== UI_LANGUAGE_STORAGE_KEY) return;
      const nextLanguage = normalizeUiLanguage(event.newValue);
      if (nextLanguage) {
        setLanguageState(nextLanguage);
      }
    };
    window.addEventListener('storage', handleStorage);
    return () => window.removeEventListener('storage', handleStorage);
  }, []);

  // 文案覆盖：启动即拉取，之后每分钟与页面重新可见时按版本号对齐；
  // 后台保存成功后由「文案配置」页主动 refresh，实现免编译/免重启的热生效。
  useEffect(() => {
    void refreshUiTextOverrides();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refreshUiTextOverrides();
    }, 60_000);
    const handleVisible = () => {
      if (document.visibilityState === 'visible') void refreshUiTextOverrides();
    };
    document.addEventListener('visibilitychange', handleVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', handleVisible);
    };
  }, []);

  const value = useMemo<UiLanguageContextValue>(() => {
    const messages = UI_TEXT[language] ?? UI_TEXT.zh;
    // 优先级：服务端覆盖值 → 当前语言默认值 → 中文默认值（保证任何配置丢失都有兜底文案）
    const resolve = (key: UiTextKey) =>
      overrides[language]?.[key] ?? messages[key] ?? overrides.zh?.[key] ?? UI_TEXT.zh[key] ?? key;
    return {
      language,
      setLanguage,
      t: (key, params) => formatUiText(resolve(key), params),
    };
  }, [language, setLanguage, overrides]);

  return (
    <UiLanguageContext.Provider value={value}>
      {children}
    </UiLanguageContext.Provider>
  );
};

// eslint-disable-next-line react-refresh/only-export-components -- useUiLanguage is a hook, co-located for context access
export function useUiLanguage(): UiLanguageContextValue {
  return useContext(UiLanguageContext) ?? fallbackContext;
}
