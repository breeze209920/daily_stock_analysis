import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { klineApi } from '../../../api/kline';
import { AgentTradingScene } from '../AgentTradingScene';

// 单测不触网：行情接口统一返回空 bars，组件应保持演示序列而不抛错。
vi.mock('../../../api/kline', () => ({
  klineApi: {
    getMultiPeriodKLine: vi.fn().mockResolvedValue({
      stockCode: 'SH000001',
      periods: [{ period: 'day', bars: [] }],
    }),
  },
}));

/**
 * 首页大屏场景的回归点：
 * 1) 必须挂载一张带无障碍描述的 canvas（这是纯绘制组件唯一的可测 DOM 契约）；
 * 2) jsdom 没有 2D 上下文时不得抛错 —— 首页不能让仪表盘因为装饰性动画而白屏；
 * 3) 挂载后必须按上证指数日线口径请求真实行情，接口失败/空数据时静默回退演示序列。
 */
describe('AgentTradingScene', () => {
  let getContextSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    // jsdom 未实现 canvas 2D，显式返回 null，避免 "Not implemented" 噪声
    getContextSpy = vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  });

  afterEach(() => {
    getContextSpy.mockRestore();
    vi.clearAllMocks();
  });

  it('renders an accessible canvas scene', () => {
    render(<AgentTradingScene />);

    const canvas = screen.getByRole('img', {
      name: /智能体盯盘大屏/,
    }) as HTMLCanvasElement;

    expect(canvas).toBeInTheDocument();
    expect(canvas.tagName).toBe('CANVAS');
  });

  it('degrades quietly without a 2d context', () => {
    expect(() => render(<AgentTradingScene />)).not.toThrow();
    expect(screen.getByRole('img')).toBeInTheDocument();
    expect(getContextSpy).toHaveBeenCalledWith('2d');
  });

  it('accepts an extra className on the frame', () => {
    const { container } = render(<AgentTradingScene className="custom-scene" />);
    expect(container.firstElementChild).toHaveClass('custom-scene');
  });

  it('requests real index daily bars on mount', async () => {
    render(<AgentTradingScene />);

    await waitFor(() => {
      expect(klineApi.getMultiPeriodKLine).toHaveBeenCalledWith('SH000001', {
        periods: ['day'],
        withAnnotations: false,
        fast: true,
      });
    });
  });

  it('always shows the signed-in account and its entitlement tier', () => {
    render(
      <AgentTradingScene
        operatorName="Breeze"
        operatorTier="高级用户"
        operatorBinding="本机已绑定 · A1B2"
      />,
    );

    // 账号铭牌必须常驻 DOM，不能只存在于「人物场景」的画布帧里
    expect(screen.getByText('Breeze')).toBeInTheDocument();
    expect(screen.getByText('高级用户')).toBeInTheDocument();
    expect(screen.getByText('本机已绑定 · A1B2')).toBeInTheDocument();
  });
});
