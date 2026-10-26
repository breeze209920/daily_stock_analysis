import { create } from 'zustand';
import {
  DEFAULT_SPIDER_CONFIG,
  normalizeSpiderConfig,
  type SpiderRuntimeConfig,
} from '../components/common/promptSpiderEngine';

const STORAGE_KEY = 'dsa:crawler:runtime-config';

const readConfig = (): SpiderRuntimeConfig => {
  if (typeof window === 'undefined') return { ...DEFAULT_SPIDER_CONFIG };
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    return normalizeSpiderConfig(stored ? JSON.parse(stored) : null);
  } catch {
    return { ...DEFAULT_SPIDER_CONFIG };
  }
};

const persist = (config: SpiderRuntimeConfig): void => {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(config));
  } catch {
    // Runtime tuning remains available when storage is blocked.
  }
};

interface SpiderSettingsState {
  config: SpiderRuntimeConfig;
  updateConfig: (patch: Partial<SpiderRuntimeConfig>) => void;
  resetConfig: () => void;
}

export const useSpiderSettingsStore = create<SpiderSettingsState>((set) => ({
  config: readConfig(),
  updateConfig: (patch) => set((state) => {
    const config = normalizeSpiderConfig({ ...state.config, ...patch });
    persist(config);
    return { config };
  }),
  resetConfig: () => {
    const config = { ...DEFAULT_SPIDER_CONFIG };
    persist(config);
    return set({ config });
  },
}));
