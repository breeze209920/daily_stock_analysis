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

/** 水印总份数：铺满时 density × 行数 */
export const watermarkItemCount = (settings: ConsoleWatermarkSettings): number =>
  settings.repeat ? settings.density * CONSOLE_WATERMARK_ROWS : 1;

/**
 * 容器只负责排布：整体旋转/偏移，铺满时用网格让「密度」与「间距」都精确生效。
 * 用 grid 而不是 flex 均分，是因为 flex 的 align-content 会吃掉垂直间距，
 * 导致用户把垂直间距调到 0 时视觉上仍然很散。
 */
export const buildWatermarkContainerStyle = (settings: ConsoleWatermarkSettings): React.CSSProperties => {
  const base: React.CSSProperties = {
    opacity: settings.opacity / 100,
    transform: `rotate(${settings.rotate}deg) translate(${settings.offsetX}%, ${settings.offsetY}%)`,
  };
  if (!settings.repeat) {
    return { ...base, display: 'flex', alignItems: 'center', justifyContent: 'center' };
  }
  return {
    ...base,
    display: 'grid',
    gridTemplateColumns: `repeat(${watermarkColumnCount(settings)}, minmax(0, 1fr))`,
    gridTemplateRows: `repeat(${CONSOLE_WATERMARK_ROWS}, minmax(0, 1fr))`,
    gap: `${settings.gapY}px ${settings.gapX}px`,
    placeItems: 'center',
  };
};

/**
 * 单个水印的宽度：flex 布局下按密度均分一行；grid 布局已由模板列控制，
 * 这里保留返回值用于兼容既有调用与测试断言。
 */
export const buildWatermarkItemWidthStyle = (settings: ConsoleWatermarkSettings): React.CSSProperties => {
  if (!settings.repeat) {
    return {};
  }
  const columns = watermarkColumnCount(settings);
  const gapCost = (settings.gapX * (columns - 1)) / columns;
  return {
    flex: `0 0 calc(${100 / columns}% - ${gapCost}px)`,
    maxWidth: `calc(${100 / columns}% - ${gapCost}px)`,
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
