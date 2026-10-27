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

  it('keeps the operator badge in the canvas and leaves a single hub chip in the DOM', () => {
    render(
      <AgentTradingScene
        operatorName="breeze"
        operatorTier="授权用户"
        operatorBinding="本机已绑定 · 8668"
      />,
    );

    // 账号铭牌只画在人物头顶的 canvas 帧里，右下角不再叠一份同名卡片（避免「高级用户 高级用户」重复）
    expect(screen.queryByText('breeze')).not.toBeInTheDocument();
    expect(screen.queryByText('授权用户')).not.toBeInTheDocument();
    expect(screen.queryByText('本机已绑定 · 8668')).not.toBeInTheDocument();
    // 右下角常驻叠层只保留一个推理中枢状态胶囊
    expect(screen.getByText(/推理中枢 · /)).toBeInTheDocument();
  });
});
