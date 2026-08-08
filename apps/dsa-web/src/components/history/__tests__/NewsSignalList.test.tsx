import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { NewsSignalList } from '../NewsSignalList';
import type { NewsLinkStock } from '../../../api/newsLink';

const stock: NewsLinkStock = {
  code: '600519',
  name: '贵州茅台',
  impact: 60,
  news_count: 2,
  fused_score: 56.4,
  stance: '偏多关注',
  explanation: '融合评估：资讯面偏多（权重 70%）+ 外围姿态偏多（权重 30%）',
  top_news: [{ title: '贵州茅台业绩预增超预期', source: '财联社', sentiment: 'positive' }],
  factors: [{ category: 'industry', category_label: '行业动态', keyword: '白酒' }],
};

describe('NewsSignalList 资讯影响信号列表', () => {
  it('渲染股票信号、姿态、影响分与关键因素', () => {
    render(
      <NewsSignalList
        stocks={[stock]}
        meta={{ lookback_hours: 24, event_count: 128, global_posture: 'risk_on', global_score: 1.2 }}
      />,
    );
    expect(screen.getByText(/全球资讯 → 个股影响信号/)).toBeInTheDocument();
    expect(screen.getByText(/外围偏多/)).toBeInTheDocument();
    expect(screen.getByText(/128 条资讯/)).toBeInTheDocument();
    expect(screen.getAllByText(/贵州茅台/).length).toBeGreaterThan(0);
    expect(screen.getByText(/偏多关注/)).toBeInTheDocument();
    expect(screen.getByText('+56.4')).toBeInTheDocument();
    expect(screen.getByText(/贵州茅台业绩预增超预期/)).toBeInTheDocument();
    expect(screen.getByText('利好')).toBeInTheDocument();
    expect(screen.getByText('白酒')).toBeInTheDocument();
  });

  it('空列表展示空态文案，加载中展示加载提示', () => {
    const { rerender } = render(<NewsSignalList stocks={[]} />);
    expect(screen.getByText(/暂无高影响关联资讯/)).toBeInTheDocument();

    rerender(<NewsSignalList stocks={[]} isLoading />);
    expect(screen.getByText(/正在分析全球资讯与个股关联/)).toBeInTheDocument();
  });

  it('点击卡片回调选中代码', () => {
    const onSelect = vi.fn();
    render(<NewsSignalList stocks={[stock]} onSelect={onSelect} />);
    fireEvent.click(screen.getByRole('button', { name: /贵州茅台/ }));
    expect(onSelect).toHaveBeenCalledWith('600519');
  });
});
