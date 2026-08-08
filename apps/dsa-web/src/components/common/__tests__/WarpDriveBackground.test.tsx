import { act, fireEvent, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { WarpDriveBackground } from '../WarpDriveBackground';

const ctx2dMock = {
  fillStyle: '',
  strokeStyle: '',
  lineWidth: 0,
  fillRect: vi.fn(),
  beginPath: vi.fn(),
  moveTo: vi.fn(),
  lineTo: vi.fn(),
  stroke: vi.fn(),
  arc: vi.fn(),
  fill: vi.fn(),
};

const rafCbRef: { current: (() => void) | null } = { current: null };

function setupCanvas() {
  HTMLCanvasElement.prototype.getContext = vi.fn(() => ctx2dMock) as unknown as typeof HTMLCanvasElement.prototype.getContext;
  Object.defineProperty(HTMLCanvasElement.prototype, 'offsetWidth', { configurable: true, get: () => 800 });
  Object.defineProperty(HTMLCanvasElement.prototype, 'offsetHeight', { configurable: true, get: () => 600 });
  vi.stubGlobal('requestAnimationFrame', vi.fn((cb: () => void) => {
    rafCbRef.current = cb;
    return 1;
  }));
  vi.stubGlobal('cancelAnimationFrame', vi.fn());
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(Math, 'random').mockReturnValue(0.5);
  setupCanvas();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('WarpDriveBackground', () => {
  it('renders the canvas and drives the animation loop', () => {
    const { container } = render(<WarpDriveBackground />);
    const canvas = container.querySelector('canvas');
    expect(canvas).not.toBeNull();
    expect(canvas!.width).toBe(800);
    expect(canvas!.height).toBe(600);
    expect(requestAnimationFrame).toHaveBeenCalled();
    // 执行一轮 draw：填充背景、绘制星轨
    act(() => {
      rafCbRef.current?.();
    });
    expect(ctx2dMock.fillRect).toHaveBeenCalled();
    expect(ctx2dMock.stroke).toHaveBeenCalled();
    expect(ctx2dMock.fill).toHaveBeenCalled();
  });

  it('recreates stars on window resize and cleans up listeners on unmount', () => {
    const removeEventListenerSpy = vi.spyOn(window, 'removeEventListener');
    const { unmount } = render(<WarpDriveBackground />);
    const firstStrokeCalls = ctx2dMock.stroke.mock.calls.length;

    act(() => {
      fireEvent(window, new Event('resize'));
    });
    act(() => {
      rafCbRef.current?.();
    });
    expect(ctx2dMock.stroke.mock.calls.length).toBeGreaterThan(firstStrokeCalls);

    unmount();
    expect(cancelAnimationFrame).toHaveBeenCalled();
    expect(removeEventListenerSpy).toHaveBeenCalledWith('resize', expect.any(Function));
    expect(removeEventListenerSpy).toHaveBeenCalledWith('mousemove', expect.any(Function));
    expect(removeEventListenerSpy).toHaveBeenCalledWith('touchmove', expect.any(Function));
  });

  it('reacts to mouse and touch movement', () => {
    render(<WarpDriveBackground />);
    fireEvent.mouseMove(window, { clientX: 400, clientY: 300 });
    act(() => {
      rafCbRef.current?.();
    });
    fireEvent.touchMove(window, { touches: [{ clientX: 100, clientY: 100 }] });
    act(() => {
      rafCbRef.current?.();
    });
    expect(ctx2dMock.stroke).toHaveBeenCalled();
  });
});
