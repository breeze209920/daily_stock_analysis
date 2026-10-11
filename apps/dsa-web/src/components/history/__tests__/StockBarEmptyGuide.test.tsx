import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { StockBarEmptyGuide } from '../StockBarEmptyGuide';

describe('StockBarEmptyGuide', () => {
  it('renders the empty title with three clear usage steps', () => {
    render(<StockBarEmptyGuide onStartAdd={vi.fn()} />);

    expect(screen.getByText('暂无个股记录')).toBeInTheDocument();
    expect(screen.getByText('按下面 3 步，1 分钟就能开始：')).toBeInTheDocument();
    expect(screen.getByText('搜索并添加股票')).toBeInTheDocument();
    expect(screen.getByText('等待首次分析完成')).toBeInTheDocument();
    expect(screen.getByText('其他面板为空属正常')).toBeInTheDocument();
  });

  it('triggers the add flow from the primary button', () => {
    const onStartAdd = vi.fn();
    render(<StockBarEmptyGuide onStartAdd={onStartAdd} />);

    fireEvent.click(screen.getByRole('button', { name: '添加第一只股票' }));
    expect(onStartAdd).toHaveBeenCalledTimes(1);
  });

  it('hides the primary button once the add panel is open', () => {
    render(<StockBarEmptyGuide onStartAdd={vi.fn()} addOpen />);

    expect(screen.getByText('暂无个股记录')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '添加第一只股票' })).toBeNull();
  });
});
