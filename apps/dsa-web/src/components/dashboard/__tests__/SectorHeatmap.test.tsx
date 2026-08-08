import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { SectorHeatmap } from '../SectorHeatmap';

describe('SectorHeatmap', () => {
  it('shows empty state without sectors', () => {
    render(<SectorHeatmap sectors={{ top: [], bottom: [] }} />);
    expect(screen.getByText('暂无板块轮动数据')).toBeInTheDocument();
  });

  it('renders sectors with signs and title tooltips', () => {
    render(
      <SectorHeatmap
        sectors={{
          top: [{ name: '白酒', changePct: 2.5 }],
          bottom: [{ name: '半导体', changePct: -1.8 }],
        }}
      />,
    );

    expect(screen.getByText('今日板块异动 (Sector Heatmap)')).toBeInTheDocument();
    expect(screen.getByText('白酒')).toBeInTheDocument();
    expect(screen.getByText('+2.5%')).toBeInTheDocument();
    expect(screen.getByText('半导体')).toBeInTheDocument();
    expect(screen.getByText('-1.8%')).toBeInTheDocument();
    expect(screen.getByTitle('白酒: +2.5%')).toBeInTheDocument();
    expect(screen.getByTitle('半导体: -1.8%')).toBeInTheDocument();
  });

  it('sorts sectors by absolute change', () => {
    render(
      <SectorHeatmap
        sectors={{
          top: [{ name: 'A', changePct: 1.0 }],
          bottom: [{ name: 'B', changePct: -5.0 }, { name: 'C', changePct: 0.3 }],
        }}
      />,
    );
    const names = screen.getAllByText(/^[ABC]$/).map((el) => el.textContent);
    expect(names).toEqual(['B', 'A', 'C']);
  });
});
