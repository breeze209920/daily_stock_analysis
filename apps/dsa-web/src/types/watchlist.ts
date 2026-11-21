export type WatchlistLevel = 'watch' | 'special';

export interface WatchlistItem {
  id: number;
  symbol: string;
  market?: string | null;
  level: WatchlistLevel;
  buyPrice?: number | null;
  n1Info?: string | null;
  n2Info?: string | null;
  note?: string | null;
  createdAt?: string | null;
  updatedAt?: string | null;
}

export interface WatchlistResponse {
  items: WatchlistItem[];
  total: number;
}

export interface WatchlistUpsertRequest {
  symbol: string;
  market?: string | null;
  level: WatchlistLevel;
  buyPrice?: number | null;
  n1Info?: string | null;
  n2Info?: string | null;
  note?: string | null;
}

export interface WatchlistPatchRequest {
  level?: WatchlistLevel | null;
  market?: string | null;
  buyPrice?: number | null;
  clearBuyPrice?: boolean;
  n1Info?: string | null;
  n2Info?: string | null;
  note?: string | null;
}

export interface WatchlistDeleteResponse {
  deleted: number;
}

/** 实时行情叠加 watchlist 元数据，供监控面板使用 */
export interface WatchlistQuoteItem extends WatchlistItem {
  currentPrice?: number | null;
  stockName?: string | null;
  changePercent?: number | null;
  quoteError?: string | null;
  quoteLoading?: boolean;
  lastQuoteAt?: number; // Date.now()
}
