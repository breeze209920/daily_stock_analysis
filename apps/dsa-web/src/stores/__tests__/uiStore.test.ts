import { beforeEach, describe, expect, it } from 'vitest';
import {
  CONSOLE_WATERMARK_DEFAULTS,
  CONSOLE_WATERMARK_LIMITS,
  CONSOLE_WATERMARK_IRREGULAR_MIN_GAP,
  CONSOLE_WATERMARK_PREFIX_MAX_LENGTH,
  normalizeConsoleWatermark,
  useUIStore,
} from '../uiStore';

describe('uiStore 用户偏好', () => {
  beforeEach(() => {
    useUIStore.setState({
      notificationsEnabled: false,
      consoleWatermark: { ...CONSOLE_WATERMARK_DEFAULTS },
    });
  });

  it('sets notifications enabled', () => {
    useUIStore.getState().setNotificationsEnabled(true);
    expect(useUIStore.getState().notificationsEnabled).toBe(true);
  });
});

describe('uiStore 中控台水印设置', () => {
  beforeEach(() => {
    useUIStore.setState({ consoleWatermark: { ...CONSOLE_WATERMARK_DEFAULTS } });
  });

  it('默认开启并铺满中控台，半透明不遮挡内容', () => {
    expect(useUIStore.getState().consoleWatermark).toEqual(CONSOLE_WATERMARK_DEFAULTS);
    expect(CONSOLE_WATERMARK_DEFAULTS.enabled).toBe(true);
    expect(CONSOLE_WATERMARK_DEFAULTS.repeat).toBe(true);
    expect(CONSOLE_WATERMARK_DEFAULTS.opacity).toBeLessThanOrEqual(20);
  });

  it('局部更新只改传入字段，其余保持当前值', () => {
    useUIStore.getState().setConsoleWatermark({ size: 140, rotate: 30 });
    const settings = useUIStore.getState().consoleWatermark;
    expect(settings.size).toBe(140);
    expect(settings.rotate).toBe(30);
    expect(settings.opacity).toBe(CONSOLE_WATERMARK_DEFAULTS.opacity);
    expect(settings.offsetX).toBe(CONSOLE_WATERMARK_DEFAULTS.offsetX);
  });

  it('越界取值被夹取回合法区间，非法值回落默认值', () => {
    useUIStore.getState().setConsoleWatermark({ size: 9999, opacity: -5, offsetX: 400, offsetY: -400 });
    const settings = useUIStore.getState().consoleWatermark;
    expect(settings.size).toBe(CONSOLE_WATERMARK_LIMITS.size.max);
    expect(settings.opacity).toBe(CONSOLE_WATERMARK_LIMITS.opacity.min);
    expect(settings.offsetX).toBe(CONSOLE_WATERMARK_LIMITS.offsetX.max);
    expect(settings.offsetY).toBe(CONSOLE_WATERMARK_LIMITS.offsetY.min);

    useUIStore.getState().setConsoleWatermark({ size: Number.NaN });
    expect(useUIStore.getState().consoleWatermark.size).toBe(CONSOLE_WATERMARK_DEFAULTS.size);
  });

  it('可以整体关闭水印', () => {
    useUIStore.getState().setConsoleWatermark({ enabled: false });
    expect(useUIStore.getState().consoleWatermark.enabled).toBe(false);
    expect(useUIStore.getState().consoleWatermark.size).toBe(CONSOLE_WATERMARK_DEFAULTS.size);
  });

  it('恢复默认会覆盖所有已调整项', () => {
    useUIStore.getState().setConsoleWatermark({ size: 200, rotate: 60, offsetX: 20, repeat: false, prefix: '改了' });
    useUIStore.getState().resetConsoleWatermark();
    expect(useUIStore.getState().consoleWatermark).toEqual(CONSOLE_WATERMARK_DEFAULTS);
  });

  it('默认开启文字前缀，默认文案为「甲乙分析」', () => {
    expect(CONSOLE_WATERMARK_DEFAULTS.prefixEnabled).toBe(true);
    expect(CONSOLE_WATERMARK_DEFAULTS.prefix).toBe('甲乙分析');
    expect(useUIStore.getState().consoleWatermark.prefix).toBe('甲乙分析');
  });

  it('前缀文字可自定义，且可单独关闭前缀而不丢失文案', () => {
    useUIStore.getState().setConsoleWatermark({ prefix: '自选股' });
    expect(useUIStore.getState().consoleWatermark.prefix).toBe('自选股');
    expect(useUIStore.getState().consoleWatermark.prefixEnabled).toBe(true);

    useUIStore.getState().setConsoleWatermark({ prefixEnabled: false });
    expect(useUIStore.getState().consoleWatermark.prefixEnabled).toBe(false);
    expect(useUIStore.getState().consoleWatermark.prefix).toBe('自选股');

    useUIStore.getState().setConsoleWatermark({ prefixEnabled: true });
    expect(useUIStore.getState().consoleWatermark.prefix).toBe('自选股');
  });
});

describe('normalizeConsoleWatermark', () => {
  it('空值返回默认设置', () => {
    expect(normalizeConsoleWatermark(undefined)).toEqual(CONSOLE_WATERMARK_DEFAULTS);
    expect(normalizeConsoleWatermark(null)).toEqual(CONSOLE_WATERMARK_DEFAULTS);
  });

  it('兼容旧版本持久化数据（缺少水印字段时补默认）', () => {
    expect(normalizeConsoleWatermark({ enabled: false })).toEqual({
      ...CONSOLE_WATERMARK_DEFAULTS,
      enabled: false,
    });
  });

  it('字符串数字也能被规整为数值', () => {
    const settings = normalizeConsoleWatermark({ size: '120' as unknown as number });
    expect(settings.size).toBe(120);
  });

  it('前缀过长会被截断，非字符串回落默认值', () => {
    const tooLong = '一二三四五六七八九十一二三四五六七八';
    expect(normalizeConsoleWatermark({ prefix: tooLong }).prefix).toHaveLength(CONSOLE_WATERMARK_PREFIX_MAX_LENGTH);
    expect(normalizeConsoleWatermark({ prefix: 123 as unknown as string }).prefix).toBe(
      CONSOLE_WATERMARK_DEFAULTS.prefix,
    );
    expect(normalizeConsoleWatermark({ prefixEnabled: 'yes' as unknown as boolean }).prefixEnabled).toBe(true);
  });
});

// persist 配置：name='dsa-ui-preferences'、version=3、默认 localStorage。
// 这里直接对真实的 window.localStorage 断言，验证「设置面板改一下就会存住」。
describe('uiStore 水印设置持久化', () => {
  const STORAGE_KEY = 'dsa-ui-preferences';

  beforeEach(() => {
    window.localStorage.clear();
    useUIStore.setState({ consoleWatermark: { ...CONSOLE_WATERMARK_DEFAULTS } });
  });

  it('修改任意一项都会写入 localStorage，且带版本号', () => {
    useUIStore.getState().setConsoleWatermark({
      size: 132,
      opacity: 9,
      rotate: 24,
      offsetX: -12,
      offsetY: 8,
      repeat: false,
    });

    const raw = window.localStorage.getItem(STORAGE_KEY);
    expect(raw).toBeTruthy();

    const parsed = JSON.parse(raw as string) as {
      state: { consoleWatermark: Record<string, unknown> };
      version: number;
    };
    expect(parsed.version).toBe(5);
    expect(parsed.state.consoleWatermark).toMatchObject({
      size: 132,
      opacity: 9,
      rotate: 24,
      offsetX: -12,
      offsetY: 8,
      repeat: false,
    });
  });

  it('关闭水印 / 恢复默认 同样落盘', () => {
    useUIStore.getState().setConsoleWatermark({ enabled: false });
    let parsed = JSON.parse(window.localStorage.getItem(STORAGE_KEY) as string);
    expect(parsed.state.consoleWatermark.enabled).toBe(false);

    useUIStore.getState().resetConsoleWatermark();
    parsed = JSON.parse(window.localStorage.getItem(STORAGE_KEY) as string);
    expect(parsed.state.consoleWatermark).toEqual(CONSOLE_WATERMARK_DEFAULTS);
  });

  it('刷新页面（rehydrate）后仍恢复已保存的水印设置', async () => {
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        state: {
          notificationsEnabled: true,
          consoleWatermark: { ...CONSOLE_WATERMARK_DEFAULTS, size: 176, rotate: -40, repeat: false },
        },
        version: 4,
      }),
    );

    await useUIStore.persist.rehydrate();

    expect(useUIStore.getState().consoleWatermark).toMatchObject({ size: 176, rotate: 320, repeat: false });
  });

  it('旧版本（version 3，没有文字前缀字段）升级后补齐前缀默认值', async () => {
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        state: {
          notificationsEnabled: true,
          consoleWatermark: {
            enabled: true,
            size: 120,
            opacity: 8,
            rotate: -18,
            offsetX: 0,
            offsetY: 0,
            repeat: true,
          },
        },
        version: 3,
      }),
    );

    await useUIStore.persist.rehydrate();

    const settings = useUIStore.getState().consoleWatermark;
    expect(settings.size).toBe(120);
    expect(settings.prefixEnabled).toBe(true);
    expect(settings.prefix).toBe('甲乙分析');
  });

  it('旧版本（version 2，无水印字段）升级后不丢原有偏好', async () => {
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ state: { notificationsEnabled: true }, version: 2 }),
    );

    await useUIStore.persist.rehydrate();

    expect(useUIStore.getState().notificationsEnabled).toBe(true);
    expect(useUIStore.getState().consoleWatermark).toEqual(CONSOLE_WATERMARK_DEFAULTS);
  });
});

describe('uiStore 水印扩展参数与预设', () => {
  beforeEach(() => {
    useUIStore.setState({
      consoleWatermark: { ...CONSOLE_WATERMARK_DEFAULTS },
      consoleWatermarkPresets: [],
    });
  });

  it('密度与间距越界会夹到合法范围', () => {
    useUIStore.getState().setConsoleWatermark({ density: 99, gapX: -20, gapY: 999 });
    const settings = useUIStore.getState().consoleWatermark;
    expect(settings.density).toBe(CONSOLE_WATERMARK_LIMITS.density.max);
    expect(settings.gapX).toBe(CONSOLE_WATERMARK_LIMITS.gapX.min);
    expect(settings.gapY).toBe(CONSOLE_WATERMARK_LIMITS.gapY.max);
  });

  it('旋转角归一到 0-360，旧的负角度换算成等价正角', () => {
    useUIStore.getState().setConsoleWatermark({ rotate: -18 });
    expect(useUIStore.getState().consoleWatermark.rotate).toBe(342);
    useUIStore.getState().setConsoleWatermark({ rotate: 360 });
    expect(useUIStore.getState().consoleWatermark.rotate).toBe(360);
  });

  it('开启不规则分布时自动抬高过小的间距', () => {
    useUIStore.getState().setConsoleWatermark({ gapX: 4, gapY: 8 });
    useUIStore.getState().setConsoleWatermark({ irregular: true });
    const settings = useUIStore.getState().consoleWatermark;
    expect(settings.gapX).toBeGreaterThanOrEqual(CONSOLE_WATERMARK_IRREGULAR_MIN_GAP);
    expect(settings.gapY).toBeGreaterThanOrEqual(CONSOLE_WATERMARK_IRREGULAR_MIN_GAP);
  });

  it('同时显式指定间距时尊重用户输入，不强行抬高', () => {
    useUIStore.getState().setConsoleWatermark({ irregular: true, gapX: 8, gapY: 12 });
    const settings = useUIStore.getState().consoleWatermark;
    expect(settings.gapX).toBe(8);
    expect(settings.gapY).toBe(12);
  });

  it('预设可保存、同名覆盖、应用与删除', () => {
    useUIStore.getState().setConsoleWatermark({ size: 120, density: 4, irregular: true });
    useUIStore.getState().saveConsoleWatermarkPreset('稀疏版');
    let presets = useUIStore.getState().consoleWatermarkPresets;
    expect(presets).toHaveLength(1);
    expect(presets[0].name).toBe('稀疏版');
    expect(presets[0].settings.size).toBe(120);
    expect(presets[0].settings.density).toBe(4);

    useUIStore.getState().setConsoleWatermark({ size: 60, density: 1, irregular: false });
    useUIStore.getState().applyConsoleWatermarkPreset(presets[0].id);
    expect(useUIStore.getState().consoleWatermark.size).toBe(120);
    expect(useUIStore.getState().consoleWatermark.density).toBe(4);

    // 同名保存只更新快照，不新增第二份
    useUIStore.getState().setConsoleWatermark({ size: 88 });
    useUIStore.getState().saveConsoleWatermarkPreset('稀疏版');
    presets = useUIStore.getState().consoleWatermarkPresets;
    expect(presets).toHaveLength(1);
    expect(presets[0].settings.size).toBe(88);

    useUIStore.getState().deleteConsoleWatermarkPreset(presets[0].id);
    expect(useUIStore.getState().consoleWatermarkPresets).toHaveLength(0);
  });

  it('空名称不会创建预设', () => {
    useUIStore.getState().saveConsoleWatermarkPreset('   ');
    expect(useUIStore.getState().consoleWatermarkPresets).toHaveLength(0);
  });
});
