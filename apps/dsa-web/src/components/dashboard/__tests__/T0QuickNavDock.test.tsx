import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { T0QuickNavDock } from '../T0QuickNavDock';
import { useRobotStore } from '../../../stores/robotStore';

describe('T0QuickNavDock', () => {
  it('按监控顺序切换上一只 / 下一只', () => {
    const onSelectStock = vi.fn();
    render(
      <T0QuickNavDock
        codes={['600519', '000858', '002594']}
        currentCode="000858"
        onSelectStock={onSelectStock}
        onJumpToMatrix={vi.fn()}
      />,
    );

    expect(screen.getByText('2/3')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '下一只监控个股' }));
    expect(onSelectStock).toHaveBeenLastCalledWith('002594');

    fireEvent.click(screen.getByRole('button', { name: '上一只监控个股' }));
    expect(onSelectStock).toHaveBeenLastCalledWith('600519');
  });

  it('定位回调生效 / 当前股票不在监控列表时从第一只开始 / 空列表不渲染', () => {
    const onSelectStock = vi.fn();
    const onJumpToMatrix = vi.fn();
    const { rerender } = render(
      <T0QuickNavDock
        codes={['600519']}
        currentCode="002594"
        onSelectStock={onSelectStock}
        onJumpToMatrix={onJumpToMatrix}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: '定位到 T+0 实时监控矩阵' }));
    expect(onJumpToMatrix).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: '下一只监控个股' }));
    expect(onSelectStock).toHaveBeenLastCalledWith('600519');

    rerender(
      <T0QuickNavDock
        codes={[]}
        currentCode={undefined}
        onSelectStock={onSelectStock}
        onJumpToMatrix={onJumpToMatrix}
      />,
    );
    expect(screen.queryByRole('button', { name: '下一只监控个股' })).not.toBeInTheDocument();
  });

  it('甲乙智能助手隐藏时浮标自动贴回最右侧', () => {
    const props = {
      codes: ['600519'],
      currentCode: '600519',
      onSelectStock: vi.fn(),
      onJumpToMatrix: vi.fn(),
    };

    useRobotStore.setState({ isWidgetVisible: true });
    const { container, rerender } = render(<T0QuickNavDock {...props} />);
    expect((container.firstElementChild as HTMLElement).className).toContain('right-[4.5rem]');

    useRobotStore.setState({ isWidgetVisible: false });
    rerender(<T0QuickNavDock {...props} />);
    expect((container.firstElementChild as HTMLElement).className).toContain('right-3');
  });
});
