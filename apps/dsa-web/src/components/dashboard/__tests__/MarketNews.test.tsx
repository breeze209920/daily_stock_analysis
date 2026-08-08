import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { MarketNews } from '../MarketNews';

describe('MarketNews', () => {
  it('returns null for empty news', () => {
    const { container } = render(<MarketNews news={[]} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('renders up to 6 news items with title, source and date', () => {
    const news = Array.from({ length: 8 }, (_, i) => ({
      title: `资讯${i + 1}`,
      snippet: `摘要${i + 1}`,
      source: '财联社',
      published_date: '2026-08-04',
      url: `https://example.com/${i}`,
    }));
    render(<MarketNews news={news} />);

    expect(screen.getByText('资讯动态')).toBeInTheDocument();
    expect(screen.getAllByRole('link')).toHaveLength(6);
    expect(screen.getAllByText('财联社')).toHaveLength(6);
    expect(screen.getAllByText('2026-08-04')).toHaveLength(6);
  });

  it('falls back to defaults for missing fields', () => {
    render(<MarketNews news={[{ url: '#x' }]} />);
    expect(screen.getByText('无标题资讯')).toBeInTheDocument();
    expect(screen.getByText('未知来源')).toBeInTheDocument();
  });
});
