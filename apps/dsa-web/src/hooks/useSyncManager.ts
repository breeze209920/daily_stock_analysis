import { useCallback, useEffect, useRef } from 'react';
import { useOptionalAuth } from '../contexts/AuthContext';
import { platformApi } from '../api/platform';
import { useT0Store } from '../stores/t0Store';
import { useSyncEvents } from './useSyncEvents';
import { pollIntervalMs } from '../utils/realtime';

const VERSION_KEY = 'dsa:sync:watchlist_version';
// 版本轮询（SSE 之外的兜底）：盘中 30s、收盘后 2 分钟
const POLL_ACTIVE_MS = 30_000;
const POLL_IDLE_MS = 120_000;

function normalizeCode(code: string): string {
  // 剥掉交易所前缀/后缀（含北交所 BJ）；保持「裸码」口径与 t0Store 存储一致，
  // 否则服务端返回 920493.BJ 时会与本地 920493 互不相等，同步永远不收敛。
  return code.toUpperCase().replace(/^(SH|SZ|HK|BJ)(?=\d)/, '').replace(/\.(SH|SZ|HK|BJ)$/, '');
}

function getLastVersion(): string {
  try { return localStorage.getItem(VERSION_KEY) || ''; } catch { return ''; }
}

function setLastVersion(v: string): void {
  try { localStorage.setItem(VERSION_KEY, v); } catch { /* ignore */ }
}

/**
 * 跨端同步管理器（挂载在 App 根组件，全局运行）。
 *
 * 三段式同步骨架：
 *   1. 登录拉取：用户登录后立即从服务端拉取监控列表，覆盖本地
 *   2. 变更上传：订阅 t0Store 的 t0Watchlist 变更，计算 diff 推送到服务端
 *   3. 版本轮询：每 30s 比对服务端版本戳，发现变化则拉取（其他设备的修改）
 *
 * 冲突策略：服务端版本优先（last-write-wins）。
 * 离线兜底：localStorage 缓存的 t0Store 数据始终可用，网络失败不覆盖本地。
 */
export function useSyncManager(): void {
  const auth = useOptionalAuth();
  const isAuthed = Boolean(auth?.platformUser);
  const pollingRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const pullingRef = useRef(false);
  const serverCodesRef = useRef<Set<string>>(new Set());

  const pullWatchlist = useCallback(async () => {
    if (!isAuthed) return;
    pullingRef.current = true;
    try {
      const res = await platformApi.listUserWatchlist();
      const codes = res.items.map((it) => normalizeCode(it.symbol));
      useT0Store.setState({ t0Watchlist: codes });
      serverCodesRef.current = new Set(codes);
      setLastVersion(res.version);
    } catch {
      /* 拉取失败保留本地数据 */
    } finally {
      pullingRef.current = false;
    }
  }, [isAuthed]);

  const pushDiff = useCallback(async (localCodes: string[]) => {
    if (!isAuthed || pullingRef.current) return;
    const localSet = new Set(localCodes);
    const serverSet = serverCodesRef.current;
    const added = localCodes.filter((c) => !serverSet.has(c));
    const removed = [...serverSet].filter((c) => !localSet.has(c));
    try {
      for (const code of added) {
        await platformApi.upsertUserWatchlist({ symbol: code, level: 'watch' });
      }
      for (const code of removed) {
        await platformApi.removeUserWatchlist(code);
      }
      serverCodesRef.current = new Set(localCodes);
      const ver = await platformApi.syncVersions();
      setLastVersion(ver.watchlist_version);
    } catch {
      /* 推送失败不回滚本地，下次轮询校正 */
    }
  }, [isAuthed]);

  // 登录拉取
  useEffect(() => {
    if (isAuthed) void pullWatchlist();
  }, [isAuthed, pullWatchlist]);

  // 订阅本地变更并推送
  useEffect(() => {
    if (!isAuthed) return;
    const unsub = useT0Store.subscribe((state) => {
      void pushDiff(state.t0Watchlist);
    });
    return unsub;
  }, [isAuthed, pushDiff]);

  // 版本轮询：检测其他设备的修改
  useEffect(() => {
    if (!isAuthed) {
      if (pollingRef.current) { clearInterval(pollingRef.current); pollingRef.current = null; }
      return;
    }
    const tick = async () => {
      try {
        const res = await platformApi.syncVersions();
        if (res.watchlist_version && res.watchlist_version !== getLastVersion()) {
          await pullWatchlist();
        }
      } catch { /* ignore */ }
    };
    // 2026-10-14 线上优化：后台标签页同步轮询同样跳过，避免常开页面持续施压。
    pollingRef.current = setInterval(() => {
      if (typeof document !== 'undefined' && document.hidden) {
        return;
      }
      tick();
    }, pollIntervalMs(POLL_ACTIVE_MS, POLL_IDLE_MS));
    return () => {
      if (pollingRef.current) { clearInterval(pollingRef.current); pollingRef.current = null; }
    };
  }, [isAuthed, pullWatchlist]);

  // SSE 实时推送：收到其他设备的变更事件后立即拉取（轮询作为兜底）
  useSyncEvents((domain) => {
    if (domain === 'watchlist') void pullWatchlist();
  });
}
