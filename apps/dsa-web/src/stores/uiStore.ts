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
  /** 不透明度（%，0-100） */
  opacity: number;
  /** 旋转角度（deg，0-360） */
  rotate: number;
  /** 水平偏移（%，-50 ~ 50） */
  offsetX: number;
  /** 垂直偏移（%，-50 ~ 50） */
  offsetY: number;
  /** 铺满整块中控台（关掉则只在中间显示一处） */
  repeat: boolean;
  /** 分布密度（每行水印数量，1-5；越大越密） */
  density: number;
  /** 不规则分布：每个水印随机偏移与轻微旋转，不再严格对齐网格 */
  irregular: boolean;
  /** 大小错落：每个水印随机缩放，呈现参差效果 */
  sizeJitter: boolean;
  /** 相邻水印水平间距（px） */
  gapX: number;
  /** 相邻水印垂直间距（px） */
  gapY: number;
}

export const CONSOLE_WATERMARK_DEFAULTS: ConsoleWatermarkSettings = {
  enabled: true,
  prefixEnabled: true,
  prefix: '甲乙分析',
  size: 96,
  opacity: 6,
  // 342° 与旧的 -18° 视觉等价；旋转范围改为 0-360 后统一用正值表达
  rotate: 342,
  offsetX: 0,
  offsetY: 0,
  repeat: true,
  density: 2,
  irregular: false,
  sizeJitter: false,
  gapX: 40,
  gapY: 40,
};

/** 各字段取值范围：设置面板与中控台渲染端共用同一份，避免两边漂移 */
export const CONSOLE_WATERMARK_LIMITS = {
  size: { min: 40, max: 220, step: 4 },
  opacity: { min: 0, max: 100, step: 1 },
  rotate: { min: 0, max: 360, step: 1 },
  offsetX: { min: -50, max: 50, step: 1 },
  offsetY: { min: -50, max: 50, step: 1 },
  density: { min: 1, max: 5, step: 1 },
  gapX: { min: 0, max: 160, step: 4 },
  gapY: { min: 0, max: 160, step: 4 },
} as const;

/** 铺满时的水印行数：与 density（列数）相乘得到总份数 */
export const CONSOLE_WATERMARK_ROWS = 4;

/** 默认密度下的水印复制份数：保留旧导出，等价于 density=2 时的 2×4 */
export const CONSOLE_WATERMARK_REPEAT_COUNT = 8;

/** 不规则分布开启后的最小间距：避免抖动后的元素互相重叠 */
export const CONSOLE_WATERMARK_IRREGULAR_MIN_GAP = 60;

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

/** 旋转角统一归一到 [0, 360)：旧版本允许负角度，迁移时换算成等价正角 */
const normalizeRotate = (raw: unknown): number => {
  const num = typeof raw === 'number' ? raw : Number(raw);
  if (!Number.isFinite(num)) {
    return CONSOLE_WATERMARK_DEFAULTS.rotate;
  }
  const clamped = Math.min(360, Math.max(-360, num));
  // 保留 360 这个端点，否则用户拖到最右会被归一成 0 导致滑杆跳回
  if (clamped === 360 || clamped === -360) {
    return 360;
  }
  return ((clamped % 360) + 360) % 360;
};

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
  rotate: normalizeRotate(raw?.rotate ?? CONSOLE_WATERMARK_DEFAULTS.rotate),
  offsetX: clampNumber(raw?.offsetX, CONSOLE_WATERMARK_LIMITS.offsetX.min, CONSOLE_WATERMARK_LIMITS.offsetX.max, CONSOLE_WATERMARK_DEFAULTS.offsetX),
  offsetY: clampNumber(raw?.offsetY, CONSOLE_WATERMARK_LIMITS.offsetY.min, CONSOLE_WATERMARK_LIMITS.offsetY.max, CONSOLE_WATERMARK_DEFAULTS.offsetY),
  repeat: typeof raw?.repeat === 'boolean' ? raw.repeat : CONSOLE_WATERMARK_DEFAULTS.repeat,
  density: clampNumber(raw?.density, CONSOLE_WATERMARK_LIMITS.density.min, CONSOLE_WATERMARK_LIMITS.density.max, CONSOLE_WATERMARK_DEFAULTS.density),
  irregular: typeof raw?.irregular === 'boolean' ? raw.irregular : CONSOLE_WATERMARK_DEFAULTS.irregular,
  sizeJitter: typeof raw?.sizeJitter === 'boolean' ? raw.sizeJitter : CONSOLE_WATERMARK_DEFAULTS.sizeJitter,
  gapX: clampNumber(raw?.gapX, CONSOLE_WATERMARK_LIMITS.gapX.min, CONSOLE_WATERMARK_LIMITS.gapX.max, CONSOLE_WATERMARK_DEFAULTS.gapX),
  gapY: clampNumber(raw?.gapY, CONSOLE_WATERMARK_LIMITS.gapY.min, CONSOLE_WATERMARK_LIMITS.gapY.max, CONSOLE_WATERMARK_DEFAULTS.gapY),
});

/** 一套已保存的水印预设：只存外观参数，不改变当前是否启用 */
export interface ConsoleWatermarkPreset {
  id: string;
  name: string;
  settings: ConsoleWatermarkSettings;
}

/** 预设数量上限：避免 localStorage 被无限份快照撑大 */
export const CONSOLE_WATERMARK_PRESET_LIMIT = 10;

interface UIState {
  notificationsEnabled: boolean;
  setNotificationsEnabled: (enabled: boolean) => void;
  consoleWatermark: ConsoleWatermarkSettings;
  setConsoleWatermark: (patch: Partial<ConsoleWatermarkSettings>) => void;
  resetConsoleWatermark: () => void;
  consoleWatermarkPresets: ConsoleWatermarkPreset[];
  saveConsoleWatermarkPreset: (name: string) => void;
  applyConsoleWatermarkPreset: (id: string) => void;
  deleteConsoleWatermarkPreset: (id: string) => void;
}

export const useUIStore = create<UIState>()(
  persist(
    (set) => ({
      notificationsEnabled: true,
      setNotificationsEnabled: (enabled: boolean) => set({ notificationsEnabled: enabled }),
      consoleWatermark: { ...CONSOLE_WATERMARK_DEFAULTS },
      setConsoleWatermark: (patch: Partial<ConsoleWatermarkSettings>) =>
        set((state) => {
          const merged = { ...state.consoleWatermark, ...patch };
          // 联动：开启不规则分布时，间距太小时抖动后的元素会互相重叠，抬到安全下限
          if (patch.irregular === true && patch.gapX === undefined) {
            merged.gapX = Math.max(merged.gapX, CONSOLE_WATERMARK_IRREGULAR_MIN_GAP);
          }
          if (patch.irregular === true && patch.gapY === undefined) {
            merged.gapY = Math.max(merged.gapY, CONSOLE_WATERMARK_IRREGULAR_MIN_GAP);
          }
          return { consoleWatermark: normalizeConsoleWatermark(merged) };
        }),
      resetConsoleWatermark: () => set({ consoleWatermark: { ...CONSOLE_WATERMARK_DEFAULTS } }),
      consoleWatermarkPresets: [],
      saveConsoleWatermarkPreset: (name: string) =>
        set((state) => {
          const trimmed = name.trim();
          if (!trimmed) {
            return state;
          }
          const snapshot = normalizeConsoleWatermark(state.consoleWatermark);
          const existing = state.consoleWatermarkPresets.find((preset) => preset.name === trimmed);
          if (existing) {
            return {
              consoleWatermarkPresets: state.consoleWatermarkPresets.map((preset) =>
                preset.id === existing.id ? { ...preset, settings: snapshot } : preset,
              ),
            };
          }
          const preset: ConsoleWatermarkPreset = {
            id: `preset-${Date.now().toString(36)}`,
            name: trimmed.slice(0, 24),
            settings: snapshot,
          };
          return {
            consoleWatermarkPresets: [preset, ...state.consoleWatermarkPresets].slice(0, CONSOLE_WATERMARK_PRESET_LIMIT),
          };
        }),
      applyConsoleWatermarkPreset: (id: string) =>
        set((state) => {
          const preset = state.consoleWatermarkPresets.find((item) => item.id === id);
          if (!preset) {
            return state;
          }
          return {
            // 预设只负责外观：应用时保留当前开关状态，避免点一下预设把水印整体关掉/打开
            consoleWatermark: {
              ...normalizeConsoleWatermark(preset.settings),
              enabled: state.consoleWatermark.enabled,
            },
          };
        }),
      deleteConsoleWatermarkPreset: (id: string) =>
        set((state) => ({
          consoleWatermarkPresets: state.consoleWatermarkPresets.filter((preset) => preset.id !== id),
        })),
    }),
    {
      name: 'dsa-ui-preferences',
      // v5：水印新增密度 / 不规则分布 / 大小错落 / 水平垂直间距与预设列表，
      // 升版本号让旧数据走 migrate → normalizeConsoleWatermark 补齐新字段
      version: 5,
      migrate: (persistedState) => {
        const previous = persistedState as
          | {
              notificationsEnabled?: boolean;
              consoleWatermark?: Partial<ConsoleWatermarkSettings>;
              consoleWatermarkPresets?: ConsoleWatermarkPreset[];
            }
          | undefined;
        return {
          notificationsEnabled: previous?.notificationsEnabled ?? true,
          consoleWatermark: normalizeConsoleWatermark(previous?.consoleWatermark),
          consoleWatermarkPresets: Array.isArray(previous?.consoleWatermarkPresets)
            ? previous.consoleWatermarkPresets
                .filter((preset) => preset && typeof preset.id === 'string' && typeof preset.name === 'string')
                .map((preset) => ({
                  id: preset.id,
                  name: preset.name.slice(0, 24),
                  settings: normalizeConsoleWatermark(preset.settings),
                }))
                .slice(0, CONSOLE_WATERMARK_PRESET_LIMIT)
            : [],
        };
      },
    }
  )
);
