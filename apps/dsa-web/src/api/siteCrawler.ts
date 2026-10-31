import apiClient from './index';

export type SiteCrawlJobStatus = 'queued' | 'running' | 'succeeded' | 'failed';

export interface SiteCrawlRequest {
  url: string;
  max_pages: number;
  max_depth: number;
  navigation_mode: 'http' | 'browser';
  llm_mode: 'off' | 'auto' | 'full';
  respect_robots: boolean;
  follow_sitemaps: boolean;
  same_site_only: boolean;
  max_pagination_pages: number;
  request_interval: number;
  include_patterns: string[];
  exclude_patterns: string[];
  inline_html: boolean;
}

export interface SiteCrawlStats {
  start_url?: string;
  site?: string;
  duration_seconds?: number;
  pages_crawled?: number;
  pages_failed?: number;
  pages_skipped?: number;
  requests_total?: number;
  bytes_downloaded?: number;
  links_discovered?: number;
  links_followed?: number;
  robots_blocked?: number;
  sitemap_urls?: number;
  max_depth_reached?: number;
  pagination_pages?: number;
  llm_calls?: number;
  llm_failures?: number;
  llm_fallbacks?: number;
  dynamic_pages?: number;
  started_at?: string;
  finished_at?: string;
}

export interface SiteCrawlJob {
  jobId: string;
  status: SiteCrawlJobStatus;
  createdAt?: string | null;
  startedAt?: string | null;
  finishedAt?: string | null;
  request?: SiteCrawlRequest | null;
  error?: string | null;
  runDir?: string | null;
  stats?: SiteCrawlStats;
  summary?: {
    stopReason?: string;
    stats?: SiteCrawlStats;
    failures?: unknown[];
    [key: string]: unknown;
  };
}

export interface SiteCrawlJobList {
  items: SiteCrawlJob[];
  limit?: number;
}

export const siteCrawlerApi = {
  createJob: async (payload: SiteCrawlRequest): Promise<SiteCrawlJob> => {
    const response = await apiClient.post<SiteCrawlJob>(
      '/api/v1/site-crawler/jobs',
      payload,
      { silent: true },
    );
    return response.data;
  },

  listJobs: async (): Promise<SiteCrawlJobList> => {
    const response = await apiClient.get<SiteCrawlJobList>(
      '/api/v1/site-crawler/jobs',
      { silent: true },
    );
    return response.data;
  },

  getJob: async (jobId: string): Promise<SiteCrawlJob> => {
    const response = await apiClient.get<SiteCrawlJob>(
      `/api/v1/site-crawler/jobs/${encodeURIComponent(jobId)}`,
      { silent: true },
    );
    return response.data;
  },

  downloadJob: async (jobId: string): Promise<Blob> => {
    const response = await apiClient.get<Blob>(
      `/api/v1/site-crawler/jobs/${encodeURIComponent(jobId)}/download`,
      { responseType: 'blob', silent: true },
    );
    return response.data;
  },
};
