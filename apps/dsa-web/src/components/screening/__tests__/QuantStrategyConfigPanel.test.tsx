import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { QuantStrategyConfigPanel } from '../QuantStrategyConfigPanel';

const { getMock, postMock } = vi.hoisted(() => ({
  getMock: vi.fn(),
  postMock: vi.fn(),
}));

vi.mock('../../../api/index', () => ({
  default: { get: getMock, post: postMock },
}));

vi.mock('../../common', () => ({
  Checkbox: ({ label, checked, onChange, className }: any) => (
    <input
      type="checkbox"
      checked={checked}
      onChange={onChange}
      aria-label={label || undefined}
      className={className}
    />
  ),
  Input: ({ label, ...rest }: any) => <input aria-label={label} {...rest} />,
  Button: ({ children, onClick, disabled, isLoading, loadingText }: any) => (
    <button type="button" onClick={onClick} disabled={disabled || isLoading}>
      {isLoading ? loadingText : children}
    </button>
  ),
}));

describe('QuantStrategyConfigPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getMock.mockResolvedValue({ status: 200, data: {} });
    vi.spyOn(window, 'alert').mockImplementation(() => {});
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('挂载时拉取云端配置', async () => {
    render(<QuantStrategyConfigPanel />);
    await waitFor(() => {
      expect(getMock).toHaveBeenCalledWith('/api/v1/screening/quant-config');
    });
    expect(screen.getByText('全局大盘风控 (Market Risk Control)')).toBeInTheDocument();
  });

  it('加载中显示占位文案', () => {
    let resolveGet: (v?: any) => void = () => {};
    getMock.mockReturnValue(new Promise((r) => { resolveGet = r; }));
    render(<QuantStrategyConfigPanel />);
    expect(screen.getByText('正在从云端拉取多端配置...')).toBeInTheDocument();
    resolveGet({ status: 200, data: {} });
  });

  it('拉取失败时降级为默认配置', async () => {
    getMock.mockRejectedValue(new Error('net'));
    render(<QuantStrategyConfigPanel />);
    await waitFor(() => {
      expect(console.error).toHaveBeenCalled();
    });
    expect(screen.getByText('全局大盘风控 (Market Risk Control)')).toBeInTheDocument();
  });

  it('游资打板接力预设：开启突破20日高点与动量', async () => {
    render(<QuantStrategyConfigPanel />);
    await screen.findByText('全局大盘风控 (Market Risk Control)');
    fireEvent.click(screen.getByRole('button', { name: /游资打板接力/ }));
    expect(screen.getByLabelText('突破20日高点')).toBeChecked();
    expect(screen.getByRole('button', { name: /情绪接力/ })).toHaveClass('bg-purple-500/20');
  });

  it('核心资产回踩预设：开启缩量回踩与底背离', async () => {
    render(<QuantStrategyConfigPanel />);
    await screen.findByText('全局大盘风控 (Market Risk Control)');
    fireEvent.click(screen.getByRole('button', { name: /核心资产回踩/ }));
    // 缩量回踩 MA 复选框（无 label，位于 震荡 区之前）
    const checkboxes = screen.getAllByRole('checkbox');
    expect(checkboxes[4]).toBeChecked(); // pullbackToMa.enabled
    expect(screen.getByLabelText('发生量价底背离 (股价新低但动能未新低)')).toBeChecked();
  });

  it('均线多头共振预设：开启筹码密集', async () => {
    render(<QuantStrategyConfigPanel />);
    await screen.findByText('全局大盘风控 (Market Risk Control)');
    fireEvent.click(screen.getByRole('button', { name: /均线多头共振/ }));
    // 筹码单峰密集（资金区第一个复选框）
    expect(screen.getAllByRole('checkbox')[7]).toBeChecked();
  });

  it('切换复选框与 LLM 偏好', async () => {
    render(<QuantStrategyConfigPanel />);
    await screen.findByText('全局大盘风控 (Market Risk Control)');
    fireEvent.click(screen.getByLabelText('收盘价 > MA20'));
    expect(screen.getByLabelText('收盘价 > MA20')).not.toBeChecked();

    fireEvent.click(screen.getByRole('button', { name: /防守避险/ }));
    expect(screen.getByRole('button', { name: /防守避险/ })).toHaveClass('bg-purple-500/20');
  });

  it('均线交汇：新增与删除一组', async () => {
    render(<QuantStrategyConfigPanel />);
    await screen.findByText('全局大盘风控 (Market Risk Control)');
    expect(screen.getAllByRole('spinbutton').length).toBeGreaterThanOrEqual(2);
    fireEvent.click(screen.getByRole('button', { name: /新增一组/ }));
    // 删除按钮（Trash2 无文本，空按钮出现在均线区）
    const deleteBtns = screen.getAllByRole('button').filter((b) => b.textContent?.trim() === '');
    expect(deleteBtns.length).toBeGreaterThan(0);
    fireEvent.click(deleteBtns[0]);
  });

  it('因子权重合计非 100 时禁用提交并提示', async () => {
    render(<QuantStrategyConfigPanel />);
    await screen.findByText('全局大盘风控 (Market Risk Control)');
    const weightInput = screen.getByLabelText('动量20日 (%)');
    fireEvent.change(weightInput, { target: { value: '30' } });
    // 默认 15+15+15+25+10+20 = 100，改 30 后 = 115
    expect(screen.getByText(/合计必须为100%/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /拉取数据并双轨筛选/ })).toBeDisabled();
  });

  it('权重合计 100 时提交打包', async () => {
    const alertSpy = vi.spyOn(window, 'alert');
    render(<QuantStrategyConfigPanel />);
    await screen.findByText('全局大盘风控 (Market Risk Control)');
    const submit = screen.getByRole('button', { name: /拉取数据并双轨筛选/ });
    expect(submit).toBeEnabled();
    fireEvent.click(submit);
    expect(alertSpy).toHaveBeenCalledWith(expect.stringContaining('策略已打包'));
  });

  it('保存至云端成功', async () => {
    postMock.mockResolvedValue({});
    const alertSpy = vi.spyOn(window, 'alert');
    render(<QuantStrategyConfigPanel />);
    await screen.findByText('全局大盘风控 (Market Risk Control)');
    fireEvent.click(screen.getByRole('button', { name: /保存至云端同步/ }));
    await waitFor(() => {
      expect(postMock).toHaveBeenCalledWith('/api/v1/screening/quant-config', expect.any(Object));
    });
    expect(alertSpy).toHaveBeenCalledWith(expect.stringContaining('已成功同步保存'));
  });

  it('保存至云端失败提示', async () => {
    postMock.mockRejectedValue(new Error('net'));
    const alertSpy = vi.spyOn(window, 'alert');
    render(<QuantStrategyConfigPanel />);
    await screen.findByText('全局大盘风控 (Market Risk Control)');
    fireEvent.click(screen.getByRole('button', { name: /保存至云端同步/ }));
    await waitFor(() => {
      expect(alertSpy).toHaveBeenCalledWith('云端保存失败，请检查网络。');
    });
  });
  it('toggles nested strategy switches and number inputs', async () => {
    render(<QuantStrategyConfigPanel />);
    await screen.findByText('全局大盘风控 (Market Risk Control)');

    // 全局风控 + 结构支撑开关
    fireEvent.click(screen.getByLabelText('启用大盘情绪防线'));
    expect(screen.getByLabelText('启用大盘情绪防线')).not.toBeChecked();
    fireEvent.click(screen.getByLabelText('MA20 > MA60'));
    fireEvent.click(screen.getByLabelText('突破20日高点'));

    // 缩量回踩 MA：启用 + 未跌破 + 目标均线输入
    const pullbackEnabled = screen.getAllByRole('checkbox').find((c) => (c as HTMLInputElement).checked === false && !c.getAttribute('aria-label'));
    fireEvent.click(pullbackEnabled!);
    fireEvent.click(screen.getByLabelText('且未跌破'));

    // 资金与筹码：筹码单峰密集 + 成交额排名 + 缩量 + 量比 + 动量
    const checkboxes = screen.getAllByRole('checkbox');
    fireEvent.click(checkboxes[7]); // chipDensity.enabled
    fireEvent.click(checkboxes[8]); // topTurnover.enabled
    fireEvent.click(checkboxes[9]); // volumeShrink.enabled
    fireEvent.click(checkboxes[11]); // volRatio.enabled
    fireEvent.click(screen.getByLabelText('20日和60日中长线动量均为正'));

    // 震荡指标
    fireEvent.click(screen.getByLabelText('MACD金叉'));
    fireEvent.click(screen.getByLabelText('MACD零轴上方 (快线>慢线)'));
    fireEvent.click(screen.getByLabelText('MACD柱体 > 0'));
    fireEvent.click(screen.getByLabelText('KDJ金叉'));
    const rsiEnabled = screen.getAllByRole('checkbox').find((c) => !(c as HTMLInputElement).checked && !c.getAttribute('aria-label') && !c.className.includes('mt-2'));
    fireEvent.click(rsiEnabled!);

    // 数字输入：筹码获利盘比例、成交额排名、量比、RSI 区间
    const spinbuttons = screen.getAllByRole('spinbutton');
    fireEvent.change(spinbuttons[4], { target: { value: '80' } }); // profitRatioMin
    fireEvent.change(spinbuttons[5], { target: { value: '50' } }); // topTurnover limit
    fireEvent.change(spinbuttons[9], { target: { value: '2.0' } }); // volRatio.min
    fireEvent.change(spinbuttons[10], { target: { value: '35' } }); // rsiRange.min
    fireEvent.change(spinbuttons[11], { target: { value: '65' } }); // rsiRange.max

    // 因子权重输入
    fireEvent.change(screen.getByLabelText('动量60日 (%)'), { target: { value: '20' } });
    fireEvent.change(screen.getByLabelText('MACD强度 (%)'), { target: { value: '10' } });

    // LLM 偏好切换
    fireEvent.click(screen.getByRole('button', { name: /主线题材/ }));
    expect(screen.getByRole('button', { name: /主线题材/ })).toHaveClass('bg-purple-500/20');
  });

});
