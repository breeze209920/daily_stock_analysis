import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';

import { siteCrawlerApi } from '../../../api/siteCrawler';
import { SiteCrawlFab } from '../SiteCrawlFab';

vi.mock('../../../api/siteCrawler', () => ({
  siteCrawlerApi: { listJobs: vi.fn() },
}));

const LocationProbe = () => {
  const { pathname } = useLocation();
  return <span data-testid="location">{pathname}</span>;
};

const renderFab = (path = '/') =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <LocationProbe />
      <SiteCrawlFab />
    </MemoryRouter>,
  );

const listJobs = vi.mocked(siteCrawlerApi.listJobs);

describe('SiteCrawlFab', () => {
  beforeEach(() => {
    listJobs.mockResolvedValue({ items: [] });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('shows the running pill with crawled page counts', async () => {
    listJobs.mockResolvedValue({
      items: [
        {
          jobId: 'job-1',
          status: 'running',
          stats: { pages_crawled: 5 },
          request: { max_pages: 20 },
        },
      ],
    } as any);

    renderFab();

    const pill = await screen.findByRole('button', { name: '全页自动采集中' });
    expect(pill).toHaveTextContent('5/20 页');
    expect(screen.getByRole('button', { name: '全站爬虫' })).toBeInTheDocument();
  });

  it('falls back to the idle button when no job is active', async () => {
    listJobs.mockResolvedValue({
      items: [{ jobId: 'job-2', status: 'succeeded' }],
    } as any);

    renderFab();

    expect(screen.getByRole('button', { name: '全站爬虫' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '全页自动采集中' })).not.toBeInTheDocument();
  });

  it('navigates to the crawler console when clicked', async () => {
    renderFab();

    fireEvent.click(await screen.findByRole('button', { name: '全站爬虫' }));
    expect(screen.getByTestId('location')).toHaveTextContent('/site-crawler');
  });

  it('renders nothing while already on the crawler console', () => {
    renderFab('/site-crawler');

    expect(screen.queryByRole('button', { name: '全站爬虫' })).not.toBeInTheDocument();
  });
});
