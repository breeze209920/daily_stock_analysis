import apiClient from './index';
import { toCamelCase } from './utils';
import type {
  WatchlistDeleteResponse,
  WatchlistItem,
  WatchlistPatchRequest,
  WatchlistResponse,
  WatchlistUpsertRequest,
} from '../types/watchlist';

export const watchlistApi = {
  async list(): Promise<WatchlistResponse> {
    const response = await apiClient.get<Record<string, unknown>>('/api/v1/watchlist');
    return toCamelCase<WatchlistResponse>(response.data);
  },

  async upsert(payload: WatchlistUpsertRequest): Promise<WatchlistItem> {
    const response = await apiClient.post<Record<string, unknown>>('/api/v1/watchlist', {
      symbol: payload.symbol,
      market: payload.market ?? null,
      level: payload.level,
      buy_price: payload.buyPrice ?? null,
      n1_info: payload.n1Info ?? null,
      n2_info: payload.n2Info ?? null,
      note: payload.note ?? null,
    });
    return toCamelCase<WatchlistItem>(response.data);
  },

  async patch(symbol: string, payload: WatchlistPatchRequest): Promise<WatchlistItem> {
    const response = await apiClient.patch<Record<string, unknown>>(
      `/api/v1/watchlist/${encodeURIComponent(symbol)}`,
      {
        level: payload.level ?? undefined,
        market: payload.market ?? undefined,
        buy_price: payload.buyPrice ?? undefined,
        clear_buy_price: payload.clearBuyPrice ?? false,
        n1_info: payload.n1Info ?? undefined,
        n2_info: payload.n2Info ?? undefined,
        note: payload.note ?? undefined,
      },
    );
    return toCamelCase<WatchlistItem>(response.data);
  },

  async remove(symbol: string): Promise<WatchlistDeleteResponse> {
    const response = await apiClient.delete<Record<string, unknown>>(
      `/api/v1/watchlist/${encodeURIComponent(symbol)}`,
    );
    return toCamelCase<WatchlistDeleteResponse>(response.data);
  },
};
