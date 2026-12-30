import { render, screen, fireEvent, within } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import { ConsoleTabBar, type ConsoleTab } from '../ConsoleTabBar';

const TABS: ConsoleTab[] = [
  { id: 'pre-market', label: '开奖前研判' },
  { id: 'sector', label: '板块方向' },
  { id: 'zhuang', label: '庄名单', badge: 12 },
  { id: 'review', label: '大盘复盘', disabled: true },
];

describe('ConsoleTabBar', () => {
  it('渲染全部 TAB，并只把选中项标为 aria-selected', () => {
    render(<ConsoleTabBar tabs={TABS} activeId="sector" onChange={() => {}} />);
    expect(screen.getAllByRole('tab')).toHaveLength(4);
    expect(screen.getByRole('tab', { name: /板块方向/ }).getAttribute('aria-selected')).toBe('true');
    expect(screen.getByRole('tab', { name: /开奖前研判/ }).getAttribute('aria-selected')).toBe('false');
  });

  it('采用漫游 tabIndex：只有选中项可被 Tab 聚焦', () => {
    render(<ConsoleTabBar tabs={TABS} activeId="sector" onChange={() => {}} />);
    expect(screen.getByRole('tab', { name: /板块方向/ }).getAttribute('tabindex')).toBe('0');
    expect(screen.getByRole('tab', { name: /开奖前研判/ }).getAttribute('tabindex')).toBe('-1');
  });

  it('点击 TAB 回调对应 id', () => {
    const onChange = vi.fn();
    render(<ConsoleTabBar tabs={TABS} activeId="pre-market" onChange={onChange} />);
    fireEvent.click(screen.getByRole('tab', { name: /板块方向/ }));
    expect(onChange).toHaveBeenCalledWith('sector');
  });

  it('禁用 TAB 不触发回调', () => {
    const onChange = vi.fn();
    render(<ConsoleTabBar tabs={TABS} activeId="pre-market" onChange={onChange} />);
    fireEvent.click(screen.getByRole('tab', { name: /大盘复盘/ }));
    expect(onChange).not.toHaveBeenCalled();
  });

  it('右方向键切到下一个启用项', () => {
    const onChange = vi.fn();
    render(<ConsoleTabBar tabs={TABS} activeId="pre-market" onChange={onChange} />);
    fireEvent.keyDown(screen.getByRole('tablist'), { key: 'ArrowRight' });
    expect(onChange).toHaveBeenLastCalledWith('sector');
  });

  it('右方向键跳过禁用项并回绕到首个启用项', () => {
    const onChange = vi.fn();
    render(<ConsoleTabBar tabs={TABS} activeId="zhuang" onChange={onChange} />);
    fireEvent.keyDown(screen.getByRole('tablist'), { key: 'ArrowRight' });
    expect(onChange).toHaveBeenLastCalledWith('pre-market');
  });

  it('左方向键从首个启用项回绕到最后一个启用项', () => {
    const onChange = vi.fn();
    render(<ConsoleTabBar tabs={TABS} activeId="pre-market" onChange={onChange} />);
    fireEvent.keyDown(screen.getByRole('tablist'), { key: 'ArrowLeft' });
    expect(onChange).toHaveBeenLastCalledWith('zhuang');
  });

  it('Home / End 跳到首尾启用项', () => {
    const onChange = vi.fn();
    render(<ConsoleTabBar tabs={TABS} activeId="sector" onChange={onChange} />);
    const list = screen.getByRole('tablist');
    fireEvent.keyDown(list, { key: 'End' });
    expect(onChange).toHaveBeenLastCalledWith('zhuang');
    fireEvent.keyDown(list, { key: 'Home' });
    expect(onChange).toHaveBeenLastCalledWith('pre-market');
  });

  it('徽标有值才渲染', () => {
    render(<ConsoleTabBar tabs={TABS} activeId="zhuang" onChange={() => {}} />);
    expect(screen.queryByText('12')).not.toBeNull();
  });

  it('badge 为 0 时不渲染徽标', () => {
    render(
      <ConsoleTabBar
        tabs={[{ id: 'a', label: '甲', badge: 0 }, { id: 'b', label: '乙' }]}
        activeId="a"
        onChange={() => {}}
      />,
    );
    expect(screen.queryByText('0')).toBeNull();
  });

  it('全部禁用时方向键不触发回调', () => {
    const onChange = vi.fn();
    render(
      <ConsoleTabBar
        tabs={[{ id: 'a', label: '甲', disabled: true }, { id: 'b', label: '乙', disabled: true }]}
        activeId="a"
        onChange={onChange}
      />,
    );
    fireEvent.keyDown(screen.getByRole('tablist'), { key: 'ArrowRight' });
    expect(onChange).not.toHaveBeenCalled();
  });

  it('尾部动作区渲染在 tablist 之外，不参与 TAB 键盘循环', () => {
    const onChange = vi.fn();
    render(
      <ConsoleTabBar
        tabs={TABS}
        activeId="sector"
        onChange={onChange}
        trailing={<button type="button" data-testid="trailing-action">快捷操作</button>}
      />,
    );

    const tablist = screen.getByRole('tablist');
    const trailing = screen.getByTestId('trailing-action');
    expect(within(tablist).getAllByRole('tab')).toHaveLength(4);
    expect(tablist.contains(trailing)).toBe(false);

    fireEvent.keyDown(trailing, { key: 'ArrowRight' });
    expect(onChange).not.toHaveBeenCalled();
  });

  it('不传尾部动作区时只渲染 TAB', () => {
    render(<ConsoleTabBar tabs={TABS} activeId="sector" onChange={() => {}} />);
    expect(screen.getByTestId('console-tab-bar').childElementCount).toBe(1);
  });

  it('页签横向溢出时在右侧显示渐隐提示，滚到末尾后提示消失', () => {
    render(<ConsoleTabBar tabs={TABS} activeId="sector" onChange={() => {}} />);
    const list = screen.getByRole('tablist');
    Object.defineProperty(list, 'scrollWidth', { value: 600, configurable: true });
    Object.defineProperty(list, 'clientWidth', { value: 200, configurable: true });
    Object.defineProperty(list, 'scrollLeft', { value: 0, writable: true, configurable: true });

    fireEvent.scroll(list);
    expect(screen.getByTestId('console-tab-overflow-right')).toBeInTheDocument();
    expect(screen.queryByTestId('console-tab-overflow-left')).toBeNull();

    list.scrollLeft = 400;
    fireEvent.scroll(list);
    expect(screen.queryByTestId('console-tab-overflow-right')).toBeNull();
    expect(screen.getByTestId('console-tab-overflow-left')).toBeInTheDocument();
  });
});
