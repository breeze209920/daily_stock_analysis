import type React from 'react';
import { CONSOLE_WATERMARK_ROWS, type ConsoleWatermarkSettings } from '../stores/uiStore';

/**
 * 水印布局计算：中控台真实渲染与设置面板预览共用同一份规则，
 * 避免「预览看着是这样、实际铺出来是另一样」。
 */

/** 确定性伪随机（0~1）：基于下标的 sin 散列，保证每次渲染位置一致，不出现抖动 */
const hash01 = (seed: number): number => {
  const value = Math.sin(seed * 127.1 + 311.7) * 43758.5453123;
  return value - Math.floor(value);
};

/** 每行水印数量：关闭铺满时只有一份，不按密度分行 */
export const watermarkColumnCount = (settings: ConsoleWatermarkSettings): number =>
  settings.repeat ? settings.density : 1;

/**
 * 容器只负责排布：整体旋转/偏移，铺满时用网格让「密度」与「间距」都精确生效。
 * 用 grid 而不是 flex 均分，是因为 flex 的 align-content 会吃掉垂直间距，
 * 导致用户把垂直间距调到 0 时视觉上仍然很散。
 *
 * `layout` 由 `computeWatermarkLayout` 依据实测容器尺寸算出；未测量时退回
 * 「密度 × 固定行数」，与旧版渲染一致。
 */
export const buildWatermarkContainerStyle = (
  settings: ConsoleWatermarkSettings,
  layout?: WatermarkLayout,
): React.CSSProperties => {
  const base: React.CSSProperties = {
    opacity: settings.opacity / 100,
    transform: `rotate(${settings.rotate}deg) translate(${settings.offsetX}%, ${settings.offsetY}%)`,
  };
  if (!settings.repeat) {
    return { ...base, display: 'flex', alignItems: 'center', justifyContent: 'center' };
  }
  const columns = layout?.columns ?? watermarkColumnCount(settings);
  const rows = layout?.rows ?? CONSOLE_WATERMARK_ROWS;
  return {
    ...base,
    display: 'grid',
    gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`,
    gridTemplateRows: `repeat(${rows}, minmax(0, 1fr))`,
    gap: `${settings.gapY}px ${settings.gapX}px`,
    placeItems: 'center',
  };
};

/** 单个水印旋转后的包围盒（单位 em，1em = 字号） */
const emBoxMetrics = (
  settings: ConsoleWatermarkSettings,
  text: string,
): { width: number; height: number } => {
  const chars = Math.max(1, Array.from(text.replace(/\s+/g, '')).length);
  const rad = (settings.rotate * Math.PI) / 180;
  const cos = Math.abs(Math.cos(rad));
  const sin = Math.abs(Math.sin(rad));
  // 「大小错落」最大放大到 1.28 倍，按最坏情况预留，避免放大后又压回相邻瓦片
  const scaleGuard = settings.sizeJitter ? 1.28 : 1;
  // 宽 = 字数×cos + 行高×sin；高 = 字数×sin + 行高×cos
  return {
    width: (chars * cos + sin) * scaleGuard * 1.06,
    height: (chars * sin + cos) * scaleGuard * 1.06,
  };
};

export interface WatermarkLayout {
  columns: number;
  rows: number;
  /** 实测出的字号（px）；容器尚未测量时为 undefined，沿用 CSS 变量 */
  fontSize?: number;
}

/**
 * 按「用户设定的字号」反推能平铺几份，而不是为了塞满格子去缩小字号。
 *
 * 旧做法把字号钳到格子内，结果是长文本（前缀 + 个股名）在 4 行布局下最大只有
 * 约 28px，字号滑杆完全失效。现在字号优先：字号越大，能放下的行列越少
 * （行数上限 4、列数上限即「密度」），再大则整块只剩一份，也不会互相压字。
 */
export const computeWatermarkLayout = (
  settings: ConsoleWatermarkSettings,
  text: string,
  box: { width: number; height: number },
): WatermarkLayout => {
  const maxColumns = watermarkColumnCount(settings);
  if (!settings.repeat) {
    return { columns: 1, rows: 1 };
  }
  if (!(box.width > 0 && box.height > 0)) {
    return { columns: maxColumns, rows: CONSOLE_WATERMARK_ROWS };
  }
  const em = emBoxMetrics(settings, text);
  // 连一份都放不下时才收缩字号（窄屏兜底），否则严格按滑杆
  const fontSize = Math.max(
    8,
    Math.floor(Math.min(settings.size, box.width / em.width, box.height / em.height)),
  );
  const perColumn = em.width * fontSize + settings.gapX;
  const perRow = em.height * fontSize + settings.gapY;
  const fitColumns = Math.max(1, Math.floor((box.width + settings.gapX) / perColumn));
  const fitRows = Math.max(1, Math.floor((box.height + settings.gapY) / perRow));
  return {
    columns: Math.min(maxColumns, fitColumns),
    rows: Math.min(CONSOLE_WATERMARK_ROWS, fitRows),
    fontSize,
  };
};

/**
 * 单个水印的宽度：旧版 flex 布局下按密度均分一行；现在铺满时容器是 grid，
 * 列宽由 `gridTemplateColumns` 控制，这里只保留 flexBasis 兼容既有调用与测试断言。
 *
 * 注意：不能再加 `maxWidth`。grid 项上的 maxWidth 会把文字盒压到 1/密度 宽，
 * 再配合 `whitespace-nowrap` 与容器的 overflow-hidden，长名称（前缀 + 个股名 + 代号）
 * 会被居中裁掉尾部，表现为「名称显示不完整」。
 */
export const buildWatermarkItemWidthStyle = (settings: ConsoleWatermarkSettings): React.CSSProperties => {
  if (!settings.repeat) {
    return {};
  }
  const columns = watermarkColumnCount(settings);
  const gapCost = (settings.gapX * (columns - 1)) / columns;
  return {
    flex: `0 0 calc(${100 / columns}% - ${gapCost}px)`,
  };
};

/**
 * 单个水印的抖动：不规则分布做位移 + 轻微额外旋转，大小错落做缩放。
 * 关闭时返回空对象，渲染结果与旧版完全一致。
 */
export const buildWatermarkJitterStyle = (
  settings: ConsoleWatermarkSettings,
  index: number,
  scaleBias = 0,
): React.CSSProperties => {
  const parts: string[] = [];
  if (settings.irregular) {
    const shiftX = (hash01(index + 1) - 0.5) * settings.gapX * 0.9;
    const shiftY = (hash01(index + 101) - 0.5) * settings.gapY * 0.9;
    const extraRotate = (hash01(index + 201) - 0.5) * 12;
    parts.push(`rotate(${extraRotate.toFixed(1)}deg)`);
    if (Math.abs(shiftX) > 0.05 || Math.abs(shiftY) > 0.05) {
      parts.push(`translate(${shiftX.toFixed(1)}px, ${shiftY.toFixed(1)}px)`);
    }
  }
  if (settings.sizeJitter) {
    const scale = 0.72 + hash01(index + 301) * 0.56 + scaleBias;
    parts.push(`scale(${scale.toFixed(2)})`);
  }
  return parts.length ? { transform: parts.join(' ') } : {};
};
