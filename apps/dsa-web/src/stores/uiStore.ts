import { create } from 'zustand';
import { persist } from 'zustand/middleware';

/** 中控台「正在浏览」水印的可调外观（设置在“系统 → 中控台水印”里） */
export interface ConsoleWatermarkSettings {
  /** 是否显示水印 */
  enabled: boolean;
  /** 是否在个股名前加自定义文字前缀 */
  prefixEnabled: boolean;
  /** 自定义前缀文字（如「正在浏览」） */
  prefix: string;
  /** 字号（px） */
  size: number;
  /** 不透明度（%，1-20） */
  opacity: number;
  /** 旋转角度（deg，-90 ~ 90） */
  rotate: number;
  /** 水平偏移（%，-50 ~ 50） */
  offsetX: number;
  /** 垂直偏移（%，-50 ~ 50） */
  offsetY: number;
  /** 铺满整块中控台（关掉则只在中间显示一处） */
  repeat: boolean;
}

export const CONSOLE_WATERMARK_DEFAULTS: ConsoleWatermarkSettings = {
  enabled: true,
  prefixEnabled: true,
  prefix: '甲乙分析',
  size: 96,
  opacity: 6,
  rotate: -18,
  offsetX: 0,
  offsetY: 0,
  repeat: true,
};

/** 各字段取值范围：设置面板与中控台渲染端共用同一份，避免两边漂移 */
export const CONSOLE_WATERMARK_LIMITS = {
  size: { min: 40, max: 220, step: 4 },
  opacity: { min: 1, max: 20, step: 1 },
  rotate: { min: -90, max: 90, step: 1 },
  offsetX: { min: -50, max: 50, step: 1 },
  offsetY: { min: -50, max: 50, step: 1 },
} as const;

/** 铺满时的水印复制份数：沿中控台高度均匀分布 */
export const CONSOLE_WATERMARK_REPEAT_COUNT = 8;

/** 自定义前缀的最大长度：太长会把水印撑出容器 */
export const CONSOLE_WATERMARK_PREFIX_MAX_LENGTH = 16;

const clampNumber = (value: unknown, min: number, max: number, fallback: number): number => {
  const num = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(num)) {
    return fallback;
  }
  return Math.min(max, Math.max(min, num));
};

/** 前缀文字：非字符串回落默认值，超出上限直接截断（保留用户输入的空格等原样） */
const normalizePrefix = (raw: unknown): string =>
  typeof raw === 'string' ? raw.slice(0, CONSOLE_WATERMARK_PREFIX_MAX_LENGTH) : CONSOLE_WATERMARK_DEFAULTS.prefix;

/** 把任意来源（旧版本持久化数据 / 手改 localStorage）规整成合法设置 */
export const normalizeConsoleWatermark = (
  raw?: Partial<ConsoleWatermarkSettings> | null,
): ConsoleWatermarkSettings => ({
  enabled: typeof raw?.enabled === 'boolean' ? raw.enabled : CONSOLE_WATERMARK_DEFAULTS.enabled,
  prefixEnabled:
    typeof raw?.prefixEnabled === 'boolean' ? raw.prefixEnabled : CONSOLE_WATERMARK_DEFAULTS.prefixEnabled,
  prefix: normalizePrefix(raw?.prefix),
  size: clampNumber(raw?.size, CONSOLE_WATERMARK_LIMITS.size.min, CONSOLE_WATERMARK_LIMITS.size.max, CONSOLE_WATERMARK_DEFAULTS.size),
  opacity: clampNumber(raw?.opacity, CONSOLE_WATERMARK_LIMITS.opacity.min, CONSOLE_WATERMARK_LIMITS.opacity.max, CONSOLE_WATERMARK_DEFAULTS.opacity),
  rotate: clampNumber(raw?.rotate, CONSOLE_WATERMARK_LIMITS.rotate.min, CONSOLE_WATERMARK_LIMITS.rotate.max, CONSOLE_WATERMARK_DEFAULTS.rotate),
  offsetX: clampNumber(raw?.offsetX, CONSOLE_WATERMARK_LIMITS.offsetX.min, CONSOLE_WATERMARK_LIMITS.offsetX.max, CONSOLE_WATERMARK_DEFAULTS.offsetX),
  offsetY: clampNumber(raw?.offsetY, CONSOLE_WATERMARK_LIMITS.offsetY.min, CONSOLE_WATERMARK_LIMITS.offsetY.max, CONSOLE_WATERMARK_DEFAULTS.offsetY),
  repeat: typeof raw?.repeat === 'boolean' ? raw.repeat : CONSOLE_WATERMARK_DEFAULTS.repeat,
});

interface UIState {
  notificationsEnabled: boolean;
  setNotificationsEnabled: (enabled: boolean) => void;
  consoleWatermark: ConsoleWatermarkSettings;
  setConsoleWatermark: (patch: Partial<ConsoleWatermarkSettings>) => void;
  resetConsoleWatermark: () => void;
}

export const useUIStore = create<UIState>()(
  persist(
    (set) => ({
      notificationsEnabled: true,
      setNotificationsEnabled: (enabled: boolean) => set({ notificationsEnabled: enabled }),
      consoleWatermark: { ...CONSOLE_WATERMARK_DEFAULTS },
      setConsoleWatermark: (patch: Partial<ConsoleWatermarkSettings>) =>
        set((state) => ({
          consoleWatermark: normalizeConsoleWatermark({ ...state.consoleWatermark, ...patch }),
        })),
      resetConsoleWatermark: () => set({ consoleWatermark: { ...CONSOLE_WATERMARK_DEFAULTS } }),
    }),
    {
      name: 'dsa-ui-preferences',
      // v4：水印新增「文字前缀」（prefixEnabled / prefix），
      // 升版本号是为了让旧数据走 migrate → normalizeConsoleWatermark 补齐新字段
      version: 4,
      migrate: (persistedState) => {
        const previous = persistedState as
          | {
              notificationsEnabled?: boolean;
              consoleWatermark?: Partial<ConsoleWatermarkSettings>;
            }
          | undefined;
        return {
          notificationsEnabled: previous?.notificationsEnabled ?? true,
          consoleWatermark: normalizeConsoleWatermark(previous?.consoleWatermark),
        };
      },
    }
  )
);
