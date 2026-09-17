/**
 * Stock Index Loader
 *
 * Responsible for loading and parsing stock index data
 */

import type { StockIndexData, StockIndexItem, StockIndexTuple } from '../types/stockIndex';
import { INDEX_FIELD } from './stockIndexFields';

export interface IndexLoadResult {
  /** Index data */
  data: StockIndexItem[];
  /** Successfully loaded */
  loaded: boolean;
  /** Error information */
  error?: Error;
  /** Whether fallback mode is used */
  fallback: boolean;
}

/**
 * Load stock index
 *
 * @returns Index load result
 */
/**
 * 核心索引（非美股）的候选地址。
 *
 * 后端 `/stocks.index.core.json` 只返回 CN/HK/BSE/JP/KR；索引由上游仓库每 48 小时
 * 刷新覆盖，所以分片是后端按市场过滤出来的，本地不拆数据文件。
 * 第二个地址是回退：后端尚未提供分片接口时仍能工作（此时会拿到整包）。
 */
const CORE_INDEX_URLS = ['/stocks.index.core.json', '/stocks.index.json'];

/** 美股分片（懒加载用）。 */
const US_INDEX_URL = '/stocks.index.us.json';

async function fetchIndexRows(url: string): Promise<StockIndexItem[]> {
  // 不带 cache-buster：后端响应带 ETag + Cache-Control: no-cache，内容未变时走
  // 304（约 200 字节），变了才重新下载。原先的 ?_t=<小时> 会让浏览器每小时重下整包。
  const response = await fetch(url);

  if (!response.ok) {
    throw new Error(`Failed to load index: ${response.status} ${response.statusText}`);
  }

  const data: StockIndexData = await response.json();

  // Uncompress format (if array format)
  return isCompressedFormat(data)
    ? unpackTuples(data as StockIndexTuple[])
    : data as StockIndexItem[];
}

export async function loadStockIndex(retries = 2): Promise<IndexLoadResult> {
  let lastError: Error | undefined;

  for (let attempt = 0; attempt <= retries; attempt++) {
    for (const url of CORE_INDEX_URLS) {
      try {
        return {
          data: await fetchIndexRows(url),
          loaded: true,
          fallback: false,
        };
      } catch (error) {
        console.warn(`[StockIndexLoader] ${url} failed (attempt ${attempt + 1}):`, error);
        lastError = error as Error;
      }
    }
    if (attempt < retries) {
      // Wait before retrying (exponential backoff: 1s, 2s)
      await new Promise((resolve) => setTimeout(resolve, 1000 * (attempt + 1)));
    }
  }

  console.error('[StockIndexLoader] All attempts failed to load stock index:', lastError);
  return {
    data: [],
    loaded: false,
    error: lastError,
    fallback: true,  // Load failed, fallback to old mode
  };
}

/**
 * 加载美股分片（懒加载）。
 *
 * 失败时返回空数组而不是抛错：美股只是核心索引之外的补充，缺了不该让搜索不可用。
 */
export async function loadUsStockIndex(): Promise<StockIndexItem[]> {
  try {
    return await fetchIndexRows(US_INDEX_URL);
  } catch (error) {
    console.warn('[StockIndexLoader] failed to load US index part:', error);
    return [];
  }
}

/**
 * Check if data is in compressed format
 */
function isCompressedFormat(data: StockIndexData): data is StockIndexTuple[] {
  if (!Array.isArray(data) || data.length === 0) return false;
  const firstItem = data[0];
  return Array.isArray(firstItem) && typeof firstItem[0] === 'string';
}

/**
 * Uncompress tuple format to object format
 */
function unpackTuples(tuples: StockIndexTuple[]): StockIndexItem[] {
  return tuples.map(tuple => ({
    canonicalCode: tuple[INDEX_FIELD.CANONICAL_CODE],
    displayCode: tuple[INDEX_FIELD.DISPLAY_CODE],
    nameZh: tuple[INDEX_FIELD.NAME_ZH],
    pinyinFull: tuple[INDEX_FIELD.PINYIN_FULL],
    pinyinAbbr: tuple[INDEX_FIELD.PINYIN_ABBR],
    aliases: tuple[INDEX_FIELD.ALIASES],
    market: tuple[INDEX_FIELD.MARKET],
    assetType: tuple[INDEX_FIELD.ASSET_TYPE],
    active: tuple[INDEX_FIELD.ACTIVE],
    popularity: tuple[INDEX_FIELD.POPULARITY],
  }));
}

/**
 * Compress object format to tuple format
 *
 * For reducing index file size
 */
export function compressIndex(items: StockIndexItem[]): StockIndexTuple[] {
  return items.map(item => [
    item.canonicalCode,
    item.displayCode,
    item.nameZh,
    item.pinyinFull,
    item.pinyinAbbr,
    item.aliases || [],
    item.market,
    item.assetType,
    item.active,
    item.popularity,
  ]);
}

/**
 * Find stock in index
 *
 * @param canonicalCode - Canonical code
 * @param index - Stock index
 * @returns Stock index item or null
 */
export function findStockInIndex(
  canonicalCode: string,
  index: StockIndexItem[]
): StockIndexItem | null {
  return index.find(item => item.canonicalCode === canonicalCode) || null;
}

/**
 * Get popular stocks list
 *
 * @param index - Stock index
 * @param limit - Number of results to return
 * @returns Popular stocks list
 */
export function getPopularStocks(
  index: StockIndexItem[],
  limit: number = 20
): StockIndexItem[] {
  return [...index]
    .filter(item => item.active)
    .sort((a, b) => (b.popularity || 0) - (a.popularity || 0))
    .slice(0, limit);
}

/**
 * Group stocks by market
 *
 * @param index - Stock index
 * @returns Map of stocks grouped by market
 */
export function groupStocksByMarket(
  index: StockIndexItem[]
): Map<string, StockIndexItem[]> {
  const grouped = new Map<string, StockIndexItem[]>();

  for (const item of index) {
    if (!item.active) continue;

    const market = item.market;
    if (!grouped.has(market)) {
      grouped.set(market, []);
    }
    const group = grouped.get(market);
    if (group) {
      group.push(item);
    }
  }

  return grouped;
}
