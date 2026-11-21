import { create } from 'zustand';
import type { CrawlerOhlcPayload, SpiderPageLedgerSnapshot } from '../api/crawler';
import type {
  SpiderPageCapture,
  SpiderPageSnapshot,
} from '../components/common/spiderPageCapture';

const STORAGE_KEY = 'dsa:crawler:spider-enabled';

const readEnabled = (): boolean => true;

export interface CrawlerCodeState {
  phase: 'idle' | 'queued' | 'running' | 'ready' | 'error';
  error: string | null;
  updatedAt: string | null;
}

export interface SpiderPageProgress {
  id: string;
  runId: string;
  progress: number;
  complete: boolean;
  phase: 'scanning' | 'settling' | 'complete' | 'limited';
  itemCount: number;
  candidateCount: number;
  persistedItems: number;
  storageState: 'idle' | 'saving' | 'saved' | 'error';
  storageError: string | null;
  recentItems: SpiderPageCapture[];
  coverage: Record<string, unknown>;
  updatedAt: string;
}

interface CrawlerState {
  enabled: boolean;
  activeStock: string | null;
  dataByCode: Record<string, CrawlerOhlcPayload>;
  stateByCode: Record<string, CrawlerCodeState>;
  pageProgressByCode: Record<string, SpiderPageProgress>;
  setEnabled: (enabled: boolean) => void;
  setActiveStock: (stockCode: string | null) => void;
  setPhase: (stockCode: string, phase: CrawlerCodeState['phase'], error?: string | null) => void;
  setData: (stockCode: string, payload: CrawlerOhlcPayload) => void;
  ingestPageSnapshot: (stockCode: string, snapshot: SpiderPageSnapshot) => void;
  setPagePersistence: (
    stockCode: string,
    update: {
      persistedItems?: number;
      storageState?: SpiderPageProgress['storageState'];
      storageError?: string | null;
      complete?: boolean;
    },
  ) => void;
  hydratePageSnapshot: (stockCode: string, snapshot: SpiderPageLedgerSnapshot) => void;
}

export const useCrawlerStore = create<CrawlerState>((set) => ({
  enabled: readEnabled(),
  activeStock: null,
  dataByCode: {},
  stateByCode: {},
  pageProgressByCode: {},

  setEnabled: () => {
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(STORAGE_KEY, '1');
    }
    set({ enabled: true });
  },

  setActiveStock: (stockCode) => set({ activeStock: stockCode }),

  setPhase: (stockCode, phase, error = null) => set((state) => ({
    stateByCode: {
      ...state.stateByCode,
      [stockCode]: {
        phase,
        error,
        updatedAt: new Date().toISOString(),
      },
    },
  })),

  setData: (stockCode, payload) => set((state) => ({
    dataByCode: {
      ...state.dataByCode,
      [stockCode]: payload,
    },
    stateByCode: {
      ...state.stateByCode,
      [stockCode]: {
        phase: 'ready',
        error: null,
        updatedAt: new Date().toISOString(),
      },
    },
  })),

  ingestPageSnapshot: (stockCode, snapshot) => set((state) => ({
    pageProgressByCode: {
      ...state.pageProgressByCode,
      [stockCode]: {
        id: snapshot.id,
        runId: snapshot.runId || snapshot.id,
        progress: snapshot.progress,
        complete: snapshot.complete,
        phase: (
          snapshot.coverage?.phase === 'complete' || snapshot.complete
            ? 'complete'
            : snapshot.coverage?.phase === 'settling'
              ? 'settling'
              : snapshot.coverage?.phase === 'limited'
                ? 'limited'
                : 'scanning'
        ),
        itemCount: snapshot.itemCount ?? snapshot.items.length,
        candidateCount: snapshot.candidateCount,
        persistedItems: state.pageProgressByCode[stockCode]?.persistedItems ?? 0,
        storageState: 'saving',
        storageError: null,
        recentItems: snapshot.items.slice(-24),
        coverage: snapshot.coverage ?? {},
        updatedAt: snapshot.capturedAt,
      },
    },
  })),

  setPagePersistence: (stockCode, update) => set((state) => {
    const current = state.pageProgressByCode[stockCode];
    if (!current) return state;
    return {
      pageProgressByCode: {
        ...state.pageProgressByCode,
        [stockCode]: {
          ...current,
          persistedItems: update.persistedItems ?? current.persistedItems,
          storageState: update.storageState ?? current.storageState,
          storageError: update.storageError === undefined
            ? current.storageError
            : update.storageError,
          complete: update.complete ?? current.complete,
        },
      },
    };
  }),

  hydratePageSnapshot: (stockCode, snapshot) => set((state) => ({
    pageProgressByCode: {
      ...state.pageProgressByCode,
      [stockCode]: {
        id: `${snapshot.runId}:persisted`,
        runId: snapshot.runId,
        progress: snapshot.progress,
        complete: snapshot.complete,
        phase: snapshot.complete ? 'complete' : 'scanning',
        itemCount: snapshot.itemCount,
        candidateCount: snapshot.candidateCount,
        persistedItems: snapshot.itemCount,
        storageState: 'saved',
        storageError: null,
        recentItems: snapshot.items.slice(-24) as unknown as SpiderPageCapture[],
        coverage: snapshot.coverage,
        updatedAt: snapshot.updatedAt,
      },
    },
  })),
}));

