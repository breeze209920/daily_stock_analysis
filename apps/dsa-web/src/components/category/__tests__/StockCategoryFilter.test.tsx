import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import { StockCategoryFilter } from '../StockCategoryFilter';
import type { StockCategoryItem } from '../../../types/stockCategory';

describe('StockCategoryFilter Component', () => {
  const mockCategories: StockCategoryItem[] = [
    {
      code: 'tech',
      name: '科技',
      color: '#8b5cf6',
      stock_count: 9,
      description: '科技板块',
      keywords: ['芯片', '半导体'],
      priority: 1,
      sort_order: 1,
      is_system: true,
      is_active: true,
    },
    {
      code: 'energy',
      name: '新能源',
      color: '#10b981',
      stock_count: 5,
      description: '新能源板块',
      keywords: ['电池', '光伏'],
      priority: 2,
      sort_order: 2,
      is_system: true,
      is_active: true,
    },
  ];

  it('分类条按个股栏宽度自适应成网格（不横向滚动），chip 上给当日实时涨跌（A 股口径：红涨绿跌）', () => {
    const onSelectCategory = vi.fn();
    render(
      <StockCategoryFilter
        categories={mockCategories}
        selectedCategory="all"
        onSelectCategory={onSelectCategory}
        totalCount={82}
        marketAvgChangePct={0.85}
        insights={[
          {
            category_code: 'tech',
            category_name: '科技',
            category_color: '#8b5cf6',
            stock_count: 30,
            avg_change_pct: 2.15,
            up_count: 24,
            down_count: 6,
            strong_stocks: [],
          },
          {
            category_code: 'energy',
            category_name: '新能源',
            category_color: '#10b981',
            stock_count: 20,
            avg_change_pct: -1.4,
            up_count: 3,
            down_count: 17,
            strong_stocks: [],
          },
        ]}
      />
    );

    const bar = screen.getByTestId('stock-category-filter-bar');
    // 2026-10-11：按个股栏宽度自适应成网格——不做横向滚动，也不靠 flex-wrap 参差折断
    expect(bar.className).not.toContain('overflow-x-auto');
    expect(bar.className).toContain('grid-cols-[repeat(auto-fill,minmax(76px,1fr))]');

    expect(screen.getByText('全部')).toBeInTheDocument();
    expect(screen.getByText('82')).toBeInTheDocument();
    expect(screen.getByText('科技')).toBeInTheDocument();
    expect(screen.getByText('新能源')).toBeInTheDocument();

    const upBadge = screen.getByTestId('category-momentum-tech');
    expect(upBadge.textContent).toBe('+2.15%');
    expect(upBadge.className).toContain('text-danger');

    const downBadge = screen.getByTestId('category-momentum-energy');
    expect(downBadge.textContent).toBe('-1.40%');
    expect(downBadge.className).toContain('text-success');

    // 「全部」chip 同时给全市场当日平均涨跌
    expect(screen.getByText('+0.85%')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('category-filter-tech'));
    expect(onSelectCategory).toHaveBeenCalledWith('tech');
  });
});
