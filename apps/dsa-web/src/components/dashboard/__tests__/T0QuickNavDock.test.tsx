import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { T0QuickNavDock } from '../T0QuickNavDock';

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

  it('竖排：三个按钮在上、数量「x/N」在下（横排改竖列的回归锁）', () => {
    const { container } = render(
      <T0QuickNavDock
        codes={['600519', '000858', '002594']}
        currentCode="000858"
        onSelectStock={vi.fn()}
        onJumpToMatrix={vi.fn()}
      />,
    );
    const root = container.firstElementChild as HTMLElement;

    // 容器本身是竖列
    expect(root.className).toContain('flex-col');

    // DOM 顺序 = 视觉顺序：定位 → 上一只 → 下一只 → 数量
    const labels = Array.from(root.querySelectorAll('button')).map((b) => b.getAttribute('aria-label'));
    expect(labels).toEqual([
      '定位到 T+0 实时监控矩阵',
      '上一只监控个股',
      '下一只监控个股',
    ]);
    expect(root.lastElementChild?.textContent).toBe('2/3');
  });

  it('窄屏与宽屏一致：始终留在右侧浮标竖列（right-6），不再横向偏移', () => {
    const { container } = render(
      <T0QuickNavDock
        codes={['600519']}
        currentCode="600519"
        onSelectStock={vi.fn()}
        onJumpToMatrix={vi.fn()}
      />,
    );
    const root = container.firstElementChild as HTMLElement;

    // 与助手 / 全链路权重 / 今日优选共用同一条竖列
    expect(root.className).toContain('right-6');
    // 旧的「为避开助手而横向偏移」写法不能再回来，否则浮标会脱离竖列
    expect(root.className).not.toContain('right-[4.5rem]');
    expect(root.className).not.toContain('right-3');
    // 窄屏 bottom 必须大于底部 DOCK 导航栏的 4rem，且桌面端回到 1.25rem
    expect(root.className).toContain('bottom-[calc(4.5rem+env(safe-area-inset-bottom))]');
    expect(root.className).toContain('lg:bottom-[calc(1.25rem+env(safe-area-inset-bottom))]');
  });
});
