import { normalizeStockCode } from './stockCode';

const CACHE_PREFIX = 'dsa_forecast_cache_v1:';
const CACHE_INDEX_KEY = 'dsa_forecast_cache_v1:index';
const MAX_ENTRIES = 12;
const MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;

interface ForecastCacheEntry<T> {
  savedAt: number;
  data: T;
}

function cacheKey(stockCode: string, scope = 'default'): string {
  const normalizedScope = String(scope || 'default').trim() || 'default';
  return `${CACHE_PREFIX}${normalizeStockCode(stockCode).toUpperCase()}:${normalizedScope}`;
}

function readIndex(): string[] {
  try {
    const parsed = JSON.parse(localStorage.getItem(CACHE_INDEX_KEY) || '[]');
    return Array.isArray(parsed) ? parsed.filter((item): item is string => typeof item === 'string') : [];
  } catch {
    return [];
  }
}

function pruneCache(now = Date.now()): void {
  const retained: string[] = [];
  for (const key of readIndex()) {
    try {
      const entry = JSON.parse(localStorage.getItem(key) || 'null') as ForecastCacheEntry<unknown> | null;
      if (entry && now - entry.savedAt <= MAX_AGE_MS) {
        retained.push(key);
      } else {
        localStorage.removeItem(key);
      }
    } catch {
      localStorage.removeItem(key);
    }
  }
  for (const key of retained.slice(MAX_ENTRIES)) {
    localStorage.removeItem(key);
  }
  localStorage.setItem(CACHE_INDEX_KEY, JSON.stringify(retained.slice(0, MAX_ENTRIES)));
}

export function loadForecastCache<T>(stockCode: string, scope = 'default'): T | null {
  if (!stockCode || typeof window === 'undefined') return null;
  const key = cacheKey(stockCode, scope);
  try {
    const entry = JSON.parse(localStorage.getItem(key) || 'null') as ForecastCacheEntry<T> | null;
    if (!entry || Date.now() - entry.savedAt > MAX_AGE_MS) {
      localStorage.removeItem(key);
      return null;
    }
    return entry.data;
  } catch {
    localStorage.removeItem(key);
    return null;
  }
}

export function saveForecastCache<T>(stockCode: string, data: T, scope = 'default'): void {
  if (!stockCode || typeof window === 'undefined') return;
  const key = cacheKey(stockCode, scope);
  const now = Date.now();
  try {
    localStorage.setItem(key, JSON.stringify({ savedAt: now, data } satisfies ForecastCacheEntry<T>));
    const index = readIndex().filter((item) => item !== key);
    index.unshift(key);
    localStorage.setItem(CACHE_INDEX_KEY, JSON.stringify(index.slice(0, MAX_ENTRIES)));
    pruneCache(now);
  } catch {
    // Storage quota or privacy mode should never block prediction rendering.
  }
}

export function clearForecastCache(): void {
  if (typeof window === 'undefined') return;
  for (const key of readIndex()) {
    localStorage.removeItem(key);
  }
  localStorage.removeItem(CACHE_INDEX_KEY);
}
