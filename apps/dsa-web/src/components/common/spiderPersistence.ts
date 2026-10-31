/**
 * 蜘蛛采集结果的落库通道：分片 + 幂等重试 + 断网等待。
 *
 * 后端按 itemKey 合并分片，因此同一分片重试不会产生重复条目或覆盖其它分片。
 * 这里只负责把「一页的采集结果」拆成稳定的小请求，并在瞬时故障/断网后重试。
 */

import { crawlerApi, type SpiderPageSnapshotUpload } from '../../api/crawler';

export interface PersistOptions {
  chunkSize?: number;
  attempts?: number;
  baseDelayMs?: number;
  offlineWaitMs?: number;
  /** 测试注入点；生产环境使用 window/navigator 与 setTimeout。 */
  deps?: {
    sleep?: (ms: number) => Promise<void>;
    isOnline?: () => boolean;
    waitForOnline?: (ms: number) => Promise<boolean>;
  };
}

export interface PersistOutcome {
  itemCount: number;
  pageItemCount: number;
  pageCount: number;
  storedItems: number;
  complete: boolean;
}

const defaultSleep = (ms: number): Promise<void> => new Promise((resolve) => {
  if (typeof window !== 'undefined') window.setTimeout(resolve, ms);
  else setTimeout(resolve, ms);
});

const isOnline = (): boolean => {
  try {
    return typeof navigator === 'undefined' || navigator.onLine !== false;
  } catch {
    return true;
  }
};

const waitForOnline = (ms: number): Promise<boolean> => {
  if (isOnline()) return Promise.resolve(true);
  if (typeof window === 'undefined') return Promise.resolve(false);
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value: boolean) => {
      if (settled) return;
      settled = true;
      window.removeEventListener('online', onOnline);
      window.clearTimeout(timer);
      resolve(value);
    };
    const onOnline = () => finish(true);
    const timer = window.setTimeout(() => finish(isOnline()), ms);
    window.addEventListener('online', onOnline, { once: true });
  });
};

const isRetryable = (error: unknown): boolean => {
  if (!isOnline() && typeof navigator !== 'undefined') return true;
  const candidate = error as { response?: { status?: number }; code?: string };
  const status = candidate?.response?.status;
  if (typeof status === 'number') {
    return status === 408 || status === 425 || status === 429 || status >= 500;
  }
  return true;
};

const chunksOf = <T,>(items: T[], size: number): T[][] => {
  if (!items.length) return [[]];
  const chunks: T[][] = [];
  for (let index = 0; index < items.length; index += size) {
    chunks.push(items.slice(index, index + size));
  }
  return chunks;
};

/**
 * 持久化一页（或一页的一个分片）。分片失败时按指数退避重试；
 * 断网时先等待恢复，超时仍不通再抛错，由调用方标记页面失败并进入 run 的重试队列。
 */
export async function persistSpiderSnapshot(
  payload: SpiderPageSnapshotUpload,
  options: PersistOptions = {},
): Promise<PersistOutcome> {
  const sleep = options.deps?.sleep ?? defaultSleep;
  const online = options.deps?.isOnline ?? isOnline;
  const waitOnline = options.deps?.waitForOnline ?? waitForOnline;
  const attempts = Math.max(1, Math.round(options.attempts ?? 4));
  const chunkSize = Math.max(1, Math.round(options.chunkSize ?? 500));
  const baseDelay = Math.max(100, Math.round(options.baseDelayMs ?? 400));
  const offlineWait = Math.max(1000, Math.round(options.offlineWaitMs ?? 15000));
  const chunks = chunksOf(payload.items ?? [], chunkSize);
  let outcome: PersistOutcome = {
    itemCount: 0,
    pageItemCount: 0,
    pageCount: 0,
    storedItems: 0,
    complete: false,
  };

  for (let index = 0; index < chunks.length; index += 1) {
    const finalChunk = index === chunks.length - 1;
    const chunk: SpiderPageSnapshotUpload = {
      ...payload,
      items: chunks[index],
      chunk_index: index,
      total_chunks: chunks.length,
      final_chunk: finalChunk,
      complete: Boolean(payload.complete) && finalChunk,
    };
    let lastError: unknown = null;
    let stored = false;
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      if (!online()) {
        const restored = await waitOnline(offlineWait);
        if (!restored) {
          lastError = new Error('网络不可用，采集结果暂未落库');
          continue;
        }
      }
      try {
        const response = await crawlerApi.savePageSnapshot(chunk);
        outcome = {
          itemCount: response.itemCount ?? outcome.itemCount,
          pageItemCount: response.pageItemCount ?? outcome.pageItemCount,
          pageCount: response.pageCount ?? outcome.pageCount,
          storedItems: response.storedItems ?? outcome.storedItems,
          complete: Boolean(response.complete),
        };
        stored = true;
        break;
      } catch (error) {
        lastError = error;
        if (attempt === attempts - 1 || !isRetryable(error)) break;
        await sleep(baseDelay * (2 ** attempt));
      }
    }
    if (!stored) {
      throw lastError instanceof Error
        ? lastError
        : new Error('采集结果落库失败');
    }
  }
  return outcome;
}
