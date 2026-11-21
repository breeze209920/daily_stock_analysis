import { fireEvent, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ParticleBackground } from '../ParticleBackground';

describe('ParticleBackground', () => {
  let ctx: Record<string, any>;

  beforeEach(() => {
    vi.useFakeTimers();
    const strokeStyles: string[] = [];
    ctx = {
      beginPath: vi.fn(),
      arc: vi.fn(),
      fill: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      stroke: vi.fn(),
      clearRect: vi.fn(),
      fillStyle: '',
      lineWidth: 0,
      set strokeStyle(v: string) {
        strokeStyles.push(v);
      },
      get strokeStyle() {
        return strokeStyles[strokeStyles.length - 1] ?? '';
      },
      __strokeStyles: strokeStyles,
    };
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx as unknown as CanvasRenderingContext2D);
    Object.defineProperty(window, 'innerWidth', { writable: true, configurable: true, value: 1920 });
    Object.defineProperty(window, 'innerHeight', { writable: true, configurable: true, value: 1080 });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('渲染 canvas 并启动动画循环', async () => {
    render(<ParticleBackground />);
    expect(document.querySelector('canvas')).not.toBeNull();

    await vi.advanceTimersByTimeAsync(100);
    // 至少绘制了一帧：清屏 + 粒子填充
    expect(ctx.clearRect).toHaveBeenCalled();
    expect(ctx.arc).toHaveBeenCalled();
    expect(ctx.fill).toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(50);
    expect(ctx.clearRect.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it('鼠标移动触发连线绘制', async () => {
    render(<ParticleBackground />);
    await vi.advanceTimersByTimeAsync(16);

    fireEvent.mouseMove(window, { clientX: 500, clientY: 500 });
    await vi.advanceTimersByTimeAsync(16);
    // 鼠标附近粒子与鼠标连线（青色连线）
    expect(ctx.__strokeStyles.some((s: string) => s.includes('rgba(6, 182, 212'))).toBe(true);
    expect(ctx.lineTo).toHaveBeenCalled();
  });

  it('resize 重建粒子数量', async () => {
    render(<ParticleBackground />);
    await vi.advanceTimersByTimeAsync(16);

    Object.defineProperty(window, 'innerWidth', { writable: true, configurable: true, value: 800 });
    Object.defineProperty(window, 'innerHeight', { writable: true, configurable: true, value: 600 });
    fireEvent(window, new Event('resize'));
    await vi.advanceTimersByTimeAsync(16);

    expect(ctx.arc.mock.calls.length).toBeGreaterThan(1);
  });

  it('卸载时清理动画帧与监听器', async () => {
    const rafSpy = vi.spyOn(window, 'requestAnimationFrame');
    const cafSpy = vi.spyOn(window, 'cancelAnimationFrame');
    const { unmount } = render(<ParticleBackground />);
    await vi.advanceTimersByTimeAsync(16);
    expect(rafSpy).toHaveBeenCalled();

    unmount();
    expect(cafSpy).toHaveBeenCalled();
  });
});
