import { beforeEach, describe, expect, it, vi } from 'vitest';

const { savePageSnapshot } = vi.hoisted(() => ({
  savePageSnapshot: vi.fn(),
}));

vi.mock('../../../api/crawler', () => ({
  crawlerApi: { savePageSnapshot },
}));

import { persistSpiderSnapshot } from '../spiderPersistence';
import type { SpiderPageSnapshotUpload } from '../../../api/crawler';

const payload = (items: Array<Record<string, unknown>>): SpiderPageSnapshotUpload => ({
  stock_code: '600519',
  run_id: 'run-1',
  page_url: 'http://localhost:3000/app',
  round: 1,
  progress: 1,
  complete: true,
  candidate_count: items.length,
  visited_segments: 1,
  total_segments: 1,
  coverage: {},
  items,
  page_key: 'http://localhost:3000/app',
});

const stored = (overrides: Record<string, unknown> = {}) => ({
  itemCount: 3,
  pageItemCount: 3,
  pageCount: 1,
  storedItems: 2,
  complete: true,
  ...overrides,
});

describe('spider snapshot persistence', () => {
  beforeEach(() => {
    savePageSnapshot.mockReset();
  });

  it('chunks one page and only marks the final chunk as complete', async () => {
    savePageSnapshot.mockResolvedValue(stored({ storedItems: 1 }));

    const outcome = await persistSpiderSnapshot(payload([{ id: 'a' }, { id: 'b' }, { id: 'c' }]), {
      chunkSize: 2,
    });

    expect(savePageSnapshot).toHaveBeenCalledTimes(2);
    const [first, second] = savePageSnapshot.mock.calls.map(([chunk]) => chunk);
    expect(first).toMatchObject({ chunk_index: 0, total_chunks: 2, final_chunk: false, complete: false });
    expect(second).toMatchObject({ chunk_index: 1, total_chunks: 2, final_chunk: true, complete: true });
    expect(first.items).toHaveLength(2);
    expect(second.items).toHaveLength(1);
    expect(outcome.itemCount).toBe(3);
  });

  it('retries transient server failures with backoff', async () => {
    const serverError = Object.assign(new Error('upstream 500'), { response: { status: 500 } });
    savePageSnapshot
      .mockRejectedValueOnce(serverError)
      .mockResolvedValueOnce(stored());
    const sleep = vi.fn(async () => undefined);

    const outcome = await persistSpiderSnapshot(payload([{ id: 'a' }]), {
      attempts: 3,
      baseDelayMs: 100,
      deps: { sleep },
    });

    expect(savePageSnapshot).toHaveBeenCalledTimes(2);
    expect(sleep).toHaveBeenCalledWith(100);
    expect(outcome.complete).toBe(true);
  });

  it('does not retry non-retryable 4xx responses', async () => {
    const clientError = Object.assign(new Error('bad request'), { response: { status: 400 } });
    savePageSnapshot.mockRejectedValue(clientError);
    const sleep = vi.fn(async () => undefined);

    await expect(persistSpiderSnapshot(payload([{ id: 'a' }]), {
      attempts: 4,
      deps: { sleep },
    })).rejects.toMatchObject({ response: { status: 400 } });
    expect(savePageSnapshot).toHaveBeenCalledTimes(1);
    expect(sleep).not.toHaveBeenCalled();
  });

  it('waits for connectivity before retrying when offline', async () => {
    savePageSnapshot.mockResolvedValue(stored());
    const waitForOnline = vi.fn(async () => true);

    const outcome = await persistSpiderSnapshot(payload([{ id: 'a' }]), {
      attempts: 2,
      deps: { isOnline: () => false, waitForOnline },
    });

    expect(waitForOnline).toHaveBeenCalledTimes(1);
    expect(savePageSnapshot).toHaveBeenCalledTimes(1);
    expect(outcome.storedItems).toBe(2);
  });

  it('fails fast when the network never comes back', async () => {
    const waitForOnline = vi.fn(async () => false);

    await expect(persistSpiderSnapshot(payload([{ id: 'a' }]), {
      attempts: 2,
      offlineWaitMs: 1000,
      deps: { isOnline: () => false, waitForOnline },
    })).rejects.toThrow(/网络不可用/);
    expect(savePageSnapshot).not.toHaveBeenCalled();
  });
});
