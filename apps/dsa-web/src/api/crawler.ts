import apiClient from './index';
import { toCamelCase } from './utils';

export interface CrawlerBar {
  date: string;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number | null;
  volume: number | null;
  ma5?: number | null;
  ma10?: number | null;
  ma20?: number | null;
  macd?: number | null;
  macdSignal?: number | null;
  macdHist?: number | null;
  rsi?: number | null;
  kdjK?: number | null;
  kdjD?: number | null;
  kdjJ?: number | null;
  bollMid?: number | null;
  bollUpper?: number | null;
  bollLower?: number | null;
  atr?: number | null;
}

export interface CrawlerOhlcPayload {
  schemaVersion: number;
  stockCode: string;
  tradeDate: string | null;
  source: string;
  crawlEngine: string;
  runtimeMode: string;
  fetchedAt: string;
  bars: CrawlerBar[];
  latestBar: CrawlerBar | null;
  liveSnapshot?: {
    available: boolean;
    tradeDate: string | null;
    fetchedAt: string;
    sourceCount: number;
    open: number | null;
    high: number | null;
    low: number | null;
    price: number | null;
    close: number | null;
    prevClose: number | null;
    changePct: number | null;
    renderedDom: boolean;
    conflicts: Array<Record<string, unknown>>;
    sources: string[];
  } | null;
  dynamicChannels?: Array<{
    kind: string;
    url: string;
    rendered: boolean;
    contentLength?: number | null;
    dom?: {
      nodeCount: number;
      keyNodeCount: number;
      textNodeCount: number;
      asyncRequestCount: number;
      scanFullPage: boolean;
      scrollSteps: number;
    };
  }>;
  domArtifact?: {
    path: string;
    bytes: number;
    sha256: string;
  } | null;
  indicators: {
    ma?: { ma5?: number | null; ma10?: number | null; ma20?: number | null; alignment?: string };
    macd?: { dif?: number | null; dea?: number | null; hist?: number | null; status?: string };
    rsi?: { value?: number | null; status?: string };
    kdj?: { k?: number | null; d?: number | null; j?: number | null; status?: string };
    boll?: { middle?: number | null; upper?: number | null; lower?: number | null; widthPct?: number | null };
    atr?: number | null;
    atrPct?: number | null;
    changePct?: number | null;
  };
  systemParams: Record<string, unknown>;
  dataQuality: {
    ok: boolean;
    bars: number;
    checks: string[];
    dynamicChannels?: number;
    rendered?: boolean;
    domNodes?: number;
    asyncRequests?: number;
    sourceConflicts?: number;
  };
  checksum: string;
}

export interface CrawlerStatus {
  enabled: boolean;
  available: boolean;
  engine: string;
  runtimeMode: string;
  modulePathConfigured: boolean;
  browserPathConfigured: boolean;
  cacheEntries: number;
  cacheTtlSeconds: number;
  lastRuns: Array<Record<string, unknown>>;
  cachedCodes: Array<{ stockCode: string; ageSeconds: number }>;
  targetRules: Record<string, unknown>;
}

export interface SpiderPageSnapshotUpload {
  stock_code: string;
  run_id: string;
  page_url: string;
  page_title?: string | null;
  round: number;
  progress: number;
  complete: boolean;
  candidate_count: number;
  visited_segments: number;
  total_segments: number;
  coverage: Record<string, unknown>;
  items: Array<Record<string, unknown>>;
}

export interface SpiderPageSnapshotStored {
  runId: string;
  storedItems: number;
  itemCount: number;
  progress: number;
  complete: boolean;
  updatedAt: string;
}

export interface SpiderPageLedgerSnapshot {
  runId: string;
  stockCode: string;
  pageUrl: string;
  pageTitle: string | null;
  scanRound: number;
  progress: number;
  complete: boolean;
  candidateCount: number;
  itemCount: number;
  visitedSegments: number;
  totalSegments: number;
  coverage: Record<string, unknown>;
  startedAt: string;
  updatedAt: string;
  items: Array<Record<string, unknown>>;
  itemsTruncated: boolean;
}

export const crawlerApi = {
  async getStatus(): Promise<CrawlerStatus | null> {
    const response = await apiClient.get<Record<string, unknown>>('/api/v1/crawler/status', { silent: true });
    const parsed = toCamelCase<{ data?: CrawlerStatus | null }>(response.data);
    return parsed?.data ?? null;
  },

  async getLatest(stockCode: string): Promise<CrawlerOhlcPayload | null> {
    const response = await apiClient.get<Record<string, unknown>>(
      `/api/v1/crawler/latest/${encodeURIComponent(stockCode)}`,
      { silent: true },
    );
    const parsed = toCamelCase<{ data?: CrawlerOhlcPayload | null }>(response.data);
    return parsed?.data ?? null;
  },

  async run(stockCode: string, force = true): Promise<CrawlerOhlcPayload> {
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/crawler/run',
      { stock_code: stockCode, force },
      { silent: true },
    );
    const parsed = toCamelCase<{ data: CrawlerOhlcPayload }>(response.data);
    return parsed.data;
  },

  async savePageSnapshot(payload: SpiderPageSnapshotUpload): Promise<SpiderPageSnapshotStored> {
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/crawler/page-snapshot',
      payload,
      { silent: true },
    );
    const parsed = toCamelCase<{ data: SpiderPageSnapshotStored }>(response.data);
    return parsed.data;
  },

  async getLatestPageSnapshot(stockCode: string): Promise<SpiderPageLedgerSnapshot | null> {
    const response = await apiClient.get<Record<string, unknown>>(
      `/api/v1/crawler/page-snapshot/latest/${encodeURIComponent(stockCode)}`,
      { silent: true },
    );
    const parsed = toCamelCase<{ data?: SpiderPageLedgerSnapshot | null }>(response.data);
    return parsed?.data ?? null;
  },
};

