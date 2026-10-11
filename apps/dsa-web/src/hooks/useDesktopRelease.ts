import { useCallback, useEffect, useState } from 'react';
import {
  DESKTOP_RELEASE_API,
  normalizeRelease,
  type DesktopReleaseInfo,
} from '../utils/desktopRelease';

export type DesktopReleaseStatus = 'idle' | 'loading' | 'ready' | 'error';

export interface DesktopReleaseState {
  status: DesktopReleaseStatus;
  release: DesktopReleaseInfo | null;
  error: string;
}

/** 版本信息变化不快，缓存 30 分钟足够，也避免每次进首页都打 GitHub API。 */
const CACHE_TTL_MS = 30 * 60 * 1000;

let cachedRelease: { release: DesktopReleaseInfo; fetchedAt: number } | null = null;
let inflightRequest: Promise<DesktopReleaseInfo> | null = null;

const readCachedRelease = (): DesktopReleaseInfo | null => {
  if (!cachedRelease) return null;
  if (Date.now() - cachedRelease.fetchedAt > CACHE_TTL_MS) return null;
  return cachedRelease.release;
};

const fetchLatestRelease = async (): Promise<DesktopReleaseInfo> => {
  const response = await fetch(DESKTOP_RELEASE_API, {
    headers: { Accept: 'application/vnd.github+json' },
  });
  if (!response.ok) {
    throw new Error(`GitHub API Error: ${response.status}`);
  }
  const release = normalizeRelease(await response.json());
  if (!release) {
    throw new Error('Invalid release payload');
  }
  cachedRelease = { release, fetchedAt: Date.now() };
  return release;
};

const loadLatestRelease = (): Promise<DesktopReleaseInfo> => {
  const cached = readCachedRelease();
  if (cached) return Promise.resolve(cached);
  if (!inflightRequest) {
    inflightRequest = fetchLatestRelease().finally(() => {
      inflightRequest = null;
    });
  }
  return inflightRequest;
};

/** 仅测试用：清掉模块级缓存，避免用例之间串味。 */
export const __resetDesktopReleaseCache = () => {
  cachedRelease = null;
  inflightRequest = null;
};

/**
 * 读取 GitHub Releases 的最新正式版，供「桌面端下载」入口匹配安装包。
 * 结果在模块级缓存，多个挂载点（如首页多处入口）共享同一次请求。
 */
export function useDesktopRelease(autoLoad = true) {
  const [state, setState] = useState<DesktopReleaseState>(() => {
    const cached = readCachedRelease();
    return cached
      ? { status: 'ready', release: cached, error: '' }
      : { status: 'idle', release: null, error: '' };
  });

  const load = useCallback(async () => {
    setState((prev) => (prev.status === 'ready' ? prev : { ...prev, status: 'loading' }));
    try {
      const release = await loadLatestRelease();
      setState({ status: 'ready', release, error: '' });
    } catch (error) {
      setState((prev) => ({
        status: 'error',
        release: prev.release,
        error: error instanceof Error ? error.message : String(error),
      }));
    }
  }, []);

  useEffect(() => {
    if (autoLoad) {
      void load();
    }
  }, [autoLoad, load]);

  return { state, load };
}
