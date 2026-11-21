import { useSyncExternalStore } from 'react';

import { uiTextApi, type UiTextBundle, type UiTextOverridesByLanguage } from '../api/uiText';

/**
 * 文案覆盖的运行时状态。
 *
 * 设计要点：
 * - 默认文案永远来自 `uiText.ts`（代码内置），覆盖值只做「增强」，读不到 / 接口失败 / 版本丢失
 *   时自动回落默认值，界面不会出现空文案；
 * - 服务端每保存一次版本号递增，客户端按版本号去重后热替换，无需重新编译或重启；
 * - 用 `useSyncExternalStore` 驱动 Provider 重渲染，所有 `t()` 调用方即刻拿到新文案。
 */
const EMPTY: UiTextOverridesByLanguage = { zh: {}, en: {} };

let overrides: UiTextOverridesByLanguage = EMPTY;
let currentVersion = 0;
let updatedAt: string | null = null;
let inFlight: Promise<void> | null = null;
const listeners = new Set<() => void>();

function emit() {
  listeners.forEach((listener) => listener());
}

function normalizeBundle(bundle: UiTextBundle | null | undefined): UiTextOverridesByLanguage {
  return {
    zh: { ...(bundle?.entries?.zh ?? {}) },
    en: { ...(bundle?.entries?.en ?? {}) },
  };
}

export function getUiTextOverrides(): UiTextOverridesByLanguage {
  return overrides;
}

export function getUiTextOverrideVersion(): number {
  return currentVersion;
}

export function getUiTextUpdatedAt(): string | null {
  return updatedAt;
}

/** 本地立即应用（保存成功后可先热替换，再等服务端 bundle 拉取做一次对齐）。 */
export function applyUiTextOverrides(
  entries: Partial<UiTextOverridesByLanguage>,
  meta?: { version?: number; updated_at?: string | null },
): void {
  overrides = {
    zh: { ...(entries.zh ?? {}) },
    en: { ...(entries.en ?? {}) },
  };
  if (typeof meta?.version === 'number') {
    currentVersion = Math.max(currentVersion, meta.version);
  }
  if (meta?.updated_at !== undefined) {
    updatedAt = meta.updated_at;
  }
  emit();
}

/**
 * 从服务端拉取覆盖值。
 * @param force 为 true 时忽略版本号直接覆盖（保存后使用）。
 */
export async function refreshUiTextOverrides(force = false): Promise<void> {
  if (inFlight) return inFlight;
  inFlight = (async () => {
    try {
      const bundle = await uiTextApi.getBundle();
      if (!force && bundle.version === currentVersion) return;
      overrides = normalizeBundle(bundle);
      currentVersion = bundle.version;
      updatedAt = bundle.updated_at;
      emit();
    } catch {
      // 文案覆盖是增强能力：接口不可用时保持现有值（默认文案 fallback），不打断界面
    } finally {
      inFlight = null;
    }
  })();
  return inFlight;
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function getSnapshot(): UiTextOverridesByLanguage {
  return overrides;
}

/** 供 React 组件订阅覆盖值变化（Provider 内部使用）。 */
export function useUiTextOverrides(): UiTextOverridesByLanguage {
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
}
