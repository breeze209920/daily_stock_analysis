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

  it('应该渲染全部和各个分类，采用 flex-wrap 全平铺显示', () => {
    const onSelectCategory = vi.fn();
    render(
      <StockCategoryFilter
        categories={mockCategories}
        selectedCategory="all"
        onSelectCategory={onSelectCategory}
        totalCount={82}
      />
    );

    const bar = screen.getByTestId('stock-category-filter-bar');
    expect(bar.className).toContain('flex-wrap');
    expect(bar.className).not.toContain('overflow-x-auto');

    expect(screen.getByText('全部')).toBeInTheDocument();
    expect(screen.getByText('82')).toBeInTheDocument();
    expect(screen.getByText('科技')).toBeInTheDocument();
    expect(screen.getByText('新能源')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('category-filter-tech'));
    expect(onSelectCategory).toHaveBeenCalledWith('tech');
  });
});
