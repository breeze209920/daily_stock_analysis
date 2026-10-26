import type {
  SpiderActionPhase,
  SpiderDisplayMode,
  SpiderGraspRecord,
  SpiderPoint,
} from './promptSpiderEngine';
import type {
  SpiderPageCapture,
  SpiderPageSnapshot,
} from './spiderPageCapture';

export type SpiderTelemetryType =
  | 'position'
  | 'state'
  | 'web-tension'
  | 'trigger'
  | 'grasp-windup'
  | 'grasp-strike'
  | 'grasp-commit'
  | 'grasp-feedback'
  | 'content-capture'
  | 'page-snapshot'
  | 'action-idle';

export interface SpiderTelemetryPayload {
  position?: SpiderPoint;
  velocity?: SpiderPoint;
  facing?: number;
  action?: SpiderActionPhase;
  webTension?: number;
  triggerCount?: number;
  graspCount?: number;
  lastGrasp?: SpiderGraspRecord | null;
  pageCapture?: SpiderPageCapture;
  pageSnapshot?: SpiderPageSnapshot;
  capturedCount?: number;
  success?: boolean;
  source?: SpiderGraspRecord['source'];
  message?: string;
  mode?: SpiderDisplayMode;
}

export interface SpiderTelemetryEvent {
  sequence: number;
  stockCode: string;
  type: SpiderTelemetryType;
  timestamp: number;
  wallTime: string;
  mode: SpiderDisplayMode;
  payload: SpiderTelemetryPayload;
  /** Listener delivery time in milliseconds. */
  latencyMs: number;
}

export interface SpiderTelemetryState {
  stockCode: string;
  position: SpiderPoint;
  velocity: SpiderPoint;
  facing: number;
  action: SpiderActionPhase;
  webTension: number;
  triggerCount: number;
  graspCount: number;
  lastGrasp: SpiderGraspRecord | null;
  capturedCount: number;
  lastCapture: SpiderPageCapture | null;
  captureHistory: SpiderPageCapture[];
  pageSnapshot: SpiderPageSnapshot | null;
  pageSnapshotHistory: SpiderPageSnapshot[];
  mode: SpiderDisplayMode;
  lastEventType: SpiderTelemetryType;
  latencyMs: number;
  updatedAt: number;
  sequence: number;
}

type SpiderTelemetryListener = (event: SpiderTelemetryEvent) => void;

const monoNow = (): number => (
  typeof performance !== 'undefined' && Number.isFinite(performance.now())
    ? performance.now()
    : Date.now()
);

const emptyState = (
  stockCode: string,
  mode: SpiderDisplayMode,
): SpiderTelemetryState => ({
  stockCode,
  position: { x: 0, y: 0 },
  velocity: { x: 0, y: 0 },
  facing: 0,
  action: 'idle',
  webTension: 0,
  triggerCount: 0,
  graspCount: 0,
  lastGrasp: null,
  capturedCount: 0,
  lastCapture: null,
  captureHistory: [],
  pageSnapshot: null,
  pageSnapshotHistory: [],
  mode,
  lastEventType: 'state',
  latencyMs: 0,
  updatedAt: 0,
  sequence: 0,
});

/**
 * In-process, synchronous telemetry bus.
 *
 * The graphics loop owns the simulation; the dynamic-four-price module only
 * subscribes and snapshots state. No network round-trip is involved, so event
 * delivery normally completes in well under one frame. Each event records its
 * own listener-delivery latency for diagnostics and tests.
 */
export class SpiderTelemetryBus {
  private listeners = new Map<string, Set<SpiderTelemetryListener>>();
  private states = new Map<string, SpiderTelemetryState>();
  private sequence = 0;

  publish(input: {
    stockCode: string;
    type: SpiderTelemetryType;
    mode?: SpiderDisplayMode;
    payload?: SpiderTelemetryPayload;
  }): SpiderTelemetryEvent {
    const dispatchStarted = monoNow();
    const stockCode = String(input.stockCode || '').trim();
    const mode = input.mode ?? 'local';
    const previous = this.states.get(stockCode) ?? emptyState(stockCode, mode);
    const payload = input.payload ?? {};
    const captureHistory = payload.pageCapture
      ? [...previous.captureHistory, payload.pageCapture].slice(-64)
      : previous.captureHistory;
    const pageSnapshotHistory = payload.pageSnapshot
      ? [...previous.pageSnapshotHistory, payload.pageSnapshot].slice(-8)
      : previous.pageSnapshotHistory;
    const state: SpiderTelemetryState = {
      ...previous,
      stockCode,
      mode,
      position: payload.position ?? previous.position,
      velocity: payload.velocity ?? previous.velocity,
      facing: payload.facing ?? previous.facing,
      action: payload.action ?? previous.action,
      webTension: payload.webTension ?? previous.webTension,
      triggerCount: payload.triggerCount ?? previous.triggerCount,
      graspCount: payload.graspCount ?? previous.graspCount,
      lastGrasp: payload.lastGrasp === undefined ? previous.lastGrasp : payload.lastGrasp,
      capturedCount: payload.capturedCount ?? previous.capturedCount,
      lastCapture: payload.pageCapture ?? previous.lastCapture,
      captureHistory,
      pageSnapshot: payload.pageSnapshot ?? previous.pageSnapshot,
      pageSnapshotHistory,
      lastEventType: input.type,
      updatedAt: Date.now(),
      sequence: this.sequence + 1,
    };
    const event: SpiderTelemetryEvent = {
      sequence: state.sequence,
      stockCode,
      type: input.type,
      timestamp: dispatchStarted,
      wallTime: new Date().toISOString(),
      mode,
      payload,
      latencyMs: 0,
    };
    this.sequence += 1;
    this.states.set(stockCode, state);
    const listeners = this.listeners.get(stockCode);
    if (listeners) {
      listeners.forEach((listener) => {
        event.latencyMs = Math.max(0, monoNow() - dispatchStarted);
        state.latencyMs = event.latencyMs;
        this.states.set(stockCode, state);
        try {
          listener(event);
        } catch {
          // A visualization consumer must never break the animation loop.
        }
      });
    }
    event.latencyMs = Math.max(0, monoNow() - dispatchStarted);
    state.latencyMs = event.latencyMs;
    this.states.set(stockCode, state);
    return event;
  }

  subscribe(stockCode: string, listener: SpiderTelemetryListener): () => void {
    const code = String(stockCode || '').trim();
    const listeners = this.listeners.get(code) ?? new Set<SpiderTelemetryListener>();
    listeners.add(listener);
    this.listeners.set(code, listeners);
    return () => {
      listeners.delete(listener);
      if (!listeners.size) this.listeners.delete(code);
    };
  }

  getState(stockCode: string): SpiderTelemetryState | null {
    return this.states.get(String(stockCode || '').trim()) ?? null;
  }

  clear(stockCode?: string): void {
    if (stockCode) {
      const code = String(stockCode).trim();
      this.states.delete(code);
      this.listeners.delete(code);
      return;
    }
    this.states.clear();
    this.listeners.clear();
  }
}

export const spiderTelemetryBus = new SpiderTelemetryBus();
