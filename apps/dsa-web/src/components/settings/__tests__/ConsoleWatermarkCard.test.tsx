import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { ConsoleWatermarkCard } from '../ConsoleWatermarkCard';
import { CONSOLE_WATERMARK_DEFAULTS, useUIStore } from '../../../stores/uiStore';

const readSettings = () => useUIStore.getState().consoleWatermark;

describe('ConsoleWatermarkCard', () => {
  beforeEach(() => {
    window.localStorage.clear();
    useUIStore.setState({ consoleWatermark: { ...CONSOLE_WATERMARK_DEFAULTS }, consoleWatermarkPresets: [] });
  });

  it('渲染开关与全部外观参数，初始值与默认设置一致', () => {
    render(<ConsoleWatermarkCard />);

    expect(screen.getByRole('heading', { name: '中控台水印' })).toBeInTheDocument();
    expect(screen.getByLabelText('显示水印')).toBeChecked();
    expect(screen.getByLabelText('铺满整块中控台')).toBeChecked();

    expect(screen.getByLabelText('大小')).toHaveValue(String(CONSOLE_WATERMARK_DEFAULTS.size));
    expect(screen.getByLabelText('不透明度')).toHaveValue(String(CONSOLE_WATERMARK_DEFAULTS.opacity));
    expect(screen.getByLabelText('旋转')).toHaveValue(String(CONSOLE_WATERMARK_DEFAULTS.rotate));
    expect(screen.getByLabelText('左右位置')).toHaveValue(String(CONSOLE_WATERMARK_DEFAULTS.offsetX));
    expect(screen.getByLabelText('上下位置')).toHaveValue(String(CONSOLE_WATERMARK_DEFAULTS.offsetY));
  });

  it('拖动滑杆即时写回 store，并同步到预览样式', () => {
    render(<ConsoleWatermarkCard />);

    fireEvent.change(screen.getByLabelText('大小'), { target: { value: '160' } });
    fireEvent.change(screen.getByLabelText('不透明度'), { target: { value: '12' } });
    fireEvent.change(screen.getByLabelText('旋转'), { target: { value: '45' } });
    fireEvent.change(screen.getByLabelText('左右位置'), { target: { value: '20' } });
    fireEvent.change(screen.getByLabelText('上下位置'), { target: { value: '-15' } });

    expect(readSettings()).toMatchObject({
      size: 160,
      opacity: 12,
      rotate: 45,
      offsetX: 20,
      offsetY: -15,
    });

    const preview = screen.getByTestId('console-watermark-preview');
    // 预览按一半比例渲染字号（下限 14px），透明度/旋转/位移与设置保持一致
    expect(preview.style.fontSize).toBe('80px');
    expect(preview.style.opacity).toBe('0.12');
    expect(preview.style.transform).toBe('rotate(45deg) translate(20%, -15%)');
  });

  it('密度 / 间距 / 不规则 / 大小错落控件即时写回 store', () => {
    render(<ConsoleWatermarkCard />);

    expect(screen.getByLabelText('分布密度')).toHaveValue(String(CONSOLE_WATERMARK_DEFAULTS.density));
    expect(screen.getByLabelText('水平间距')).toHaveValue(String(CONSOLE_WATERMARK_DEFAULTS.gapX));
    expect(screen.getByLabelText('垂直间距')).toHaveValue(String(CONSOLE_WATERMARK_DEFAULTS.gapY));
    expect(screen.getByLabelText('不规则分布')).not.toBeChecked();
    expect(screen.getByLabelText('大小错落')).not.toBeChecked();

    fireEvent.change(screen.getByLabelText('分布密度'), { target: { value: '4' } });
    fireEvent.change(screen.getByLabelText('水平间距'), { target: { value: '80' } });
    fireEvent.change(screen.getByLabelText('垂直间距'), { target: { value: '100' } });
    fireEvent.click(screen.getByLabelText('不规则分布'));
    fireEvent.click(screen.getByLabelText('大小错落'));

    expect(readSettings()).toMatchObject({
      density: 4,
      gapX: 80,
      gapY: 100,
      irregular: true,
      sizeJitter: true,
    });

    // 预览按新密度渲染：4 列 × 4 行
    expect(screen.getAllByTestId('console-watermark-preview-item')).toHaveLength(16);
    // 不规则关闭后只是恢复规则网格，密度不受影响
    fireEvent.click(screen.getByLabelText('不规则分布'));
    expect(readSettings().density).toBe(4);
    expect(screen.getAllByTestId('console-watermark-preview-item')).toHaveLength(16);
  });

  it('预设可保存、一键恢复并删除', () => {
    render(<ConsoleWatermarkCard />);

    fireEvent.change(screen.getByLabelText('分布密度'), { target: { value: '4' } });
    fireEvent.change(screen.getByLabelText('不透明度'), { target: { value: '18' } });
    fireEvent.change(screen.getByLabelText('预设名称'), { target: { value: '密集版' } });
    fireEvent.click(screen.getByRole('button', { name: '保存当前为预设' }));

    expect(screen.getByRole('button', { name: '密集版' })).toBeInTheDocument();

    // 改到另一组参数，再点预设名恢复
    fireEvent.change(screen.getByLabelText('分布密度'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('不透明度'), { target: { value: '3' } });
    fireEvent.click(screen.getByRole('button', { name: '密集版' }));

    expect(readSettings().density).toBe(4);
    expect(readSettings().opacity).toBe(18);

    fireEvent.click(screen.getByRole('button', { name: '删除预设 密集版' }));
    expect(screen.queryByRole('button', { name: '密集版' })).not.toBeInTheDocument();
  });

  it('关闭开关后写入 enabled=false，参数区变灰但仍可恢复', () => {
    render(<ConsoleWatermarkCard />);

    fireEvent.click(screen.getByLabelText('显示水印'));

    expect(readSettings().enabled).toBe(false);
    expect(screen.getByText('水印已关闭')).toBeInTheDocument();
    expect(screen.getByLabelText('大小')).toBeDisabled();

    fireEvent.click(screen.getByLabelText('显示水印'));
    expect(readSettings().enabled).toBe(true);
    expect(screen.getByText('水印已开启')).toBeInTheDocument();
  });

  it('渲染文字前缀开关与输入框，默认值来自设置', () => {
    render(<ConsoleWatermarkCard />);

    expect(screen.getByLabelText('在个股名前加文字前缀')).toBeChecked();
    expect(screen.getByLabelText('前缀文字')).toHaveValue('甲乙分析');
  });

  it('自定义前缀文字会写回 store 并同步到预览', () => {
    render(<ConsoleWatermarkCard />);

    fireEvent.change(screen.getByLabelText('前缀文字'), { target: { value: '自选股' } });

    expect(readSettings().prefix).toBe('自选股');
    expect(screen.getByTestId('console-watermark-preview')).toHaveTextContent('自选股 华谊集团 600623');
  });

  it('关闭前缀开关只停用前缀，输入框禁用且文案保留', () => {
    render(<ConsoleWatermarkCard />);

    fireEvent.click(screen.getByLabelText('在个股名前加文字前缀'));

    expect(readSettings().prefixEnabled).toBe(false);
    expect(readSettings().prefix).toBe('甲乙分析');
    expect(screen.getByLabelText('前缀文字')).toBeDisabled();
    expect(screen.getByTestId('console-watermark-preview')).toHaveTextContent('华谊集团 600623');
  });

  it('取消铺满后写入 repeat=false', () => {
    render(<ConsoleWatermarkCard />);

    fireEvent.click(screen.getByLabelText('铺满整块中控台'));

    expect(readSettings().repeat).toBe(false);
  });

  it('点击恢复默认会覆盖全部已调整项', () => {
    render(<ConsoleWatermarkCard />);

    fireEvent.change(screen.getByLabelText('大小'), { target: { value: '200' } });
    fireEvent.click(screen.getByLabelText('铺满整块中控台'));
    fireEvent.click(screen.getByRole('button', { name: '恢复默认' }));

    expect(readSettings()).toEqual(CONSOLE_WATERMARK_DEFAULTS);
    expect(screen.getByLabelText('大小')).toHaveValue(String(CONSOLE_WATERMARK_DEFAULTS.size));
    expect(screen.getByLabelText('铺满整块中控台')).toBeChecked();
  });
});
