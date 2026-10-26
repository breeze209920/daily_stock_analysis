/**
 * Adapted for the Jiayi crawler panel from Prompt Spider UI:
 * https://github.com/Kirito14IT/prompt-spider-ui
 *
 * Upstream portions (`app/spider.js`, `app/probes.js`) are MIT licensed,
 * Copyright (c) 2026 Kirito14IT. This adaptation adds a deterministic
 * simulation, damped web physics and an explicit grasp state machine.
 */

import type { CrawlerOhlcPayload } from '../../api/crawler';

const TAU = Math.PI * 2;
const finite = (value: number, fallback = 0): number => (
  Number.isFinite(value) ? value : fallback
);
const clamp = (value: number, minimum: number, maximum: number): number => (
  Math.min(maximum, Math.max(minimum, value))
);
const fraction = (value: number): number => value - Math.floor(value);
const smooth = (value: number): number => value * value * (3 - 2 * value);
const nowMs = (): number => (
  typeof performance !== 'undefined' && Number.isFinite(performance.now())
    ? performance.now()
    : Date.now()
);

export interface SpiderPoint {
  x: number;
  y: number;
}

export interface SpiderBounds {
  width: number;
  height: number;
}

export type SpiderDisplayMode = 'local' | 'fullscreen';
export type SpiderRenderTheme = 'light' | 'dark';
export type SpiderActionPhase = 'idle' | 'windup' | 'strike' | 'feedback' | 'release';

interface SpiderPalette {
  webSpoke: string;
  webRing: string;
  legGlow: string;
  legStroke: string;
  footRaised: string;
  footPlanted: string;
  feeler: string;
  bodyFill: string;
  bodyStroke: string;
  bodyPattern: string;
  route: Record<SpiderCrawlEvent['route'], string>;
  thread: string;
  success: string;
  failure: string;
  successDot: string;
  failureDot: string;
}

const SPIDER_PALETTES: Record<SpiderRenderTheme, SpiderPalette> = {
  dark: {
    webSpoke: '80,220,173',
    webRing: '110,240,197',
    legGlow: '72,215,166',
    legStroke: '131,245,207',
    footRaised: 'rgba(133,223,195,0.72)',
    footPlanted: 'rgba(225,255,243,0.96)',
    feeler: '118,211,184',
    bodyFill: 'rgba(72,215,166,0.10)',
    bodyStroke: 'rgba(90,233,193,0.88)',
    bodyPattern: 'rgba(97,230,191,0.30)',
    route: { code: '#8fe3c1', model: '#f23c83', you: '#f0ca57' },
    thread: '154,245,211',
    success: '114,255,198',
    failure: '255,105,150',
    successDot: 'rgba(155,255,218,0.90)',
    failureDot: 'rgba(255,162,188,0.90)',
  },
  light: {
    webSpoke: '13,126,94',
    webRing: '18,145,109',
    legGlow: '16,144,104',
    legStroke: '9,103,77',
    footRaised: 'rgba(12,134,99,0.68)',
    footPlanted: 'rgba(5,76,59,0.94)',
    feeler: '28,145,112',
    bodyFill: 'rgba(23,171,126,0.12)',
    bodyStroke: 'rgba(5,109,81,0.88)',
    bodyPattern: 'rgba(9,121,89,0.26)',
    route: { code: '#087c5d', model: '#c02663', you: '#a26b00' },
    thread: '8,119,90',
    success: '0,146,96',
    failure: '204,48,93',
    successDot: 'rgba(0,118,79,0.92)',
    failureDot: 'rgba(190,35,78,0.92)',
  },
};

export interface SpiderRuntimeConfig {
  /** Autonomous crawling speed in CSS pixels per second. */
  crawlSpeed: number;
  /** 0..1. Higher values enlarge both tentacle reach and capture tolerance. */
  graspSensitivity: number;
  /** Resting heartbeat rate. Action phases temporarily accelerate it. */
  heartbeatBpm: number;
  /** Number of simultaneous tentacles used by the capture animation. */
  tentacleCount: number;
  /** Damped spring stiffness for web nodes. */
  webStiffness: number;
  /** Damped spring damping for web nodes. */
  webDamping: number;
  /** Enables autonomous captures when the spider reaches a live crawl event. */
  autoGrasp: boolean;
}

export const DEFAULT_SPIDER_CONFIG: SpiderRuntimeConfig = {
  crawlSpeed: 72,
  graspSensitivity: 0.65,
  heartbeatBpm: 72,
  tentacleCount: 4,
  webStiffness: 22,
  webDamping: 7.2,
  autoGrasp: true,
};

export function normalizeSpiderConfig(
  partial?: Partial<SpiderRuntimeConfig> | null,
): SpiderRuntimeConfig {
  const merged = { ...DEFAULT_SPIDER_CONFIG, ...(partial ?? {}) };
  return {
    crawlSpeed: clamp(finite(merged.crawlSpeed, DEFAULT_SPIDER_CONFIG.crawlSpeed), 4, 220),
    graspSensitivity: clamp(finite(merged.graspSensitivity, 0.65), 0.05, 1),
    heartbeatBpm: clamp(finite(merged.heartbeatBpm, 72), 30, 180),
    tentacleCount: Math.round(clamp(finite(merged.tentacleCount, 4), 1, 8)),
    webStiffness: clamp(finite(merged.webStiffness, 22), 4, 60),
    webDamping: clamp(finite(merged.webDamping, 7.2), 1, 24),
    autoGrasp: merged.autoGrasp !== false,
  };
}

export interface SpiderCrawlEvent {
  id: string;
  label: string;
  route: 'code' | 'model' | 'you';
  status: 'pending' | 'running' | 'completed' | 'failed';
}

export function buildCrawlerSpiderEvents(
  payload: CrawlerOhlcPayload | undefined,
  phase: string,
): SpiderCrawlEvent[] {
  const running = phase === 'queued' || phase === 'running';
  const failed = phase === 'error';
  const barsReady = Boolean(payload?.bars?.length);
  const rendered = Boolean(payload?.liveSnapshot?.renderedDom);
  const scrolled = Boolean(payload?.dynamicChannels?.some((item) => (item.dom?.scrollSteps ?? 0) > 0));
  const asyncCaptured = (payload?.dataQuality?.asyncRequests ?? 0) > 0;
  const validated = payload?.dataQuality?.ok === true;
  const predictionReady = Boolean(payload?.liveSnapshot?.available);
  const state = (ready: boolean, pendingWhileRunning = false): SpiderCrawlEvent['status'] => (
    failed ? 'failed' : ready ? 'completed' : running && pendingWhileRunning ? 'running' : 'pending'
  );
  return [
    { id: 'kline', label: 'K线通道', route: 'code', status: state(barsReady, true) },
    { id: 'dom', label: '整页渲染', route: 'code', status: state(rendered, true) },
    { id: 'scroll', label: '滚动加载', route: 'code', status: state(scrolled, rendered) },
    { id: 'xhr', label: 'XHR监听', route: 'code', status: state(asyncCaptured, rendered) },
    { id: 'validate', label: '清洗校验', route: 'code', status: state(validated, barsReady) },
    { id: 'prediction', label: '四价接入', route: 'model', status: state(predictionReady, validated) },
    { id: 'review', label: '风险复核', route: 'you', status: failed ? 'failed' : payload ? 'completed' : 'pending' },
  ];
}

export interface SpiderLegPose {
  root: SpiderPoint;
  knee: SpiderPoint;
  ankle: SpiderPoint;
  foot: SpiderPoint;
  lift: number;
  group: 0 | 1;
}

function strideAt(cycle: number, stride: number): { along: number; lift: number } {
  const phase = fraction(cycle);
  if (phase < 0.62) {
    return { along: (0.5 - phase / 0.62) * stride, lift: 0 };
  }
  const swing = (phase - 0.62) / 0.38;
  return {
    along: (smooth(swing) - 0.5) * stride,
    lift: Math.sin(swing * Math.PI),
  };
}

/**
 * Four legs per side, alternating in two tetrapod groups. The returned pose is
 * in body-local coordinates and is deterministic for a given clock/config.
 */
export function promptSpiderLegPose({
  time = 0,
  phase = 0,
  speed = 0,
  side = -1,
  index = 0,
  reducedMotion = false,
}: {
  time?: number;
  phase?: number;
  speed?: number;
  side?: -1 | 1;
  index?: number;
  reducedMotion?: boolean;
}): SpiderLegPose {
  const legIndex = clamp(Math.round(index), 0, 3);
  const group = ((legIndex + (side > 0 ? 1 : 0)) % 2) as 0 | 1;
  const stride = reducedMotion ? 0 : 13 + Math.min(speed * 0.09, 11);
  const frequency = 1.42 + Math.min(speed / 180, 0.75);
  const row = (legIndex - 1.5) / 1.55;
  const spread = 0.72 + 0.28 * Math.cos(row * Math.PI * 0.62);
  const cycle = reducedMotion
    ? 0
    : time * frequency + phase + group * 0.5 + legIndex * 0.045;
  const step = strideAt(cycle, stride);
  const curl = reducedMotion ? 0 : Math.sin(cycle * TAU) * 2.8;
  const root = {
    x: side * (15.5 * Math.sqrt(Math.max(0.2, 1 - row * row * 0.42))),
    y: row * 19,
  };
  const foot = {
    x: side * (36 + spread * 18 + legIndex * 2.6) + step.along - side * step.lift * 7 + side * curl,
    y: row * 39 + step.along * 0.34 - step.lift * 10 + curl * 0.55,
  };
  const knee = {
    x: side * (24 + spread * 11 + legIndex * 1.2) - side * step.lift * 4,
    y: row * 27 + (legIndex < 2 ? -5 : 5) - step.lift * 5 + curl * 0.35,
  };
  const ankle = {
    x: foot.x - side * (3.2 + legIndex * 0.25),
    y: foot.y + (legIndex < 2 ? 1.3 : -1.3),
  };
  return { root, knee, ankle, foot, lift: step.lift, group };
}

export function promptSpiderHeartbeat(
  time: number,
  reducedMotion = false,
  bpm = DEFAULT_SPIDER_CONFIG.heartbeatBpm,
) {
  if (reducedMotion) return { size: 7, glow: 3, intensity: 0.75, phase: 0 };
  const period = 60 / clamp(bpm, 30, 180);
  const phase = fraction(finite(time) / period);
  const beat = Math.min(
    1,
    Math.exp(-(((phase - 0.15) / 0.05) ** 2))
      + 0.62 * Math.exp(-(((phase - 0.37) / 0.07) ** 2)),
  );
  return {
    size: 6 + 4.5 * beat,
    glow: 3 + 8 * beat,
    intensity: 0.62 + 0.38 * beat,
    phase,
  };
}

interface WebNode {
  base: SpiderPoint;
  dx: number;
  dy: number;
  vx: number;
  vy: number;
  tension: number;
}

export interface SpiderWebState {
  width: number;
  height: number;
  center: SpiderPoint;
  radiusX: number;
  radiusY: number;
  spokes: number;
  rings: number;
  nodes: WebNode[];
}

export function createSeededRandom(seed = 1): () => number {
  let state = (Math.trunc(seed) || 1) >>> 0;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 0x100000000;
  };
}

export function createSpiderWeb(width: number, height: number, seed = 7): SpiderWebState {
  const safeWidth = Math.max(80, width);
  const safeHeight = Math.max(60, height);
  const center = { x: safeWidth * 0.52, y: safeHeight * 0.5 };
  const radiusX = safeWidth * 0.43;
  const radiusY = safeHeight * 0.43;
  const spokes = 12;
  const rings = 3;
  const random = createSeededRandom(seed);
  const nodes: WebNode[] = [];
  for (let ring = 1; ring <= rings; ring += 1) {
    for (let spoke = 0; spoke < spokes; spoke += 1) {
      const angle = (spoke / spokes) * TAU + (ring % 2) * 0.055;
      const radius = ring / rings;
      nodes.push({
        base: {
          x: center.x + Math.cos(angle) * radiusX * radius * (0.94 + random() * 0.08),
          y: center.y + Math.sin(angle) * radiusY * radius * (0.94 + random() * 0.08),
        },
        dx: 0,
        dy: 0,
        vx: 0,
        vy: 0,
        tension: 0,
      });
    }
  }
  return { width: safeWidth, height: safeHeight, center, radiusX, radiusY, spokes, rings, nodes };
}

export function disturbSpiderWeb(
  web: SpiderWebState,
  point: SpiderPoint,
  strength = 1,
): void {
  const candidates = web.nodes
    .map((node, index) => ({
      index,
      distance: Math.hypot(node.base.x - point.x, node.base.y - point.y),
    }))
    .sort((left, right) => left.distance - right.distance)
    .slice(0, 6);
  for (const candidate of candidates) {
    const node = web.nodes[candidate.index];
    const dx = node.base.x - point.x;
    const dy = node.base.y - point.y;
    const distance = Math.max(1, Math.hypot(dx, dy));
    const impulse = clamp(strength * (1 - candidate.distance / 180), 0.05, 1) * 42;
    node.vx += (dx / distance) * impulse;
    node.vy += (dy / distance) * impulse;
  }
}

export function stepSpiderWeb(
  web: SpiderWebState,
  dt: number,
  spider: SpiderPoint,
  velocity: SpiderPoint,
  config: SpiderRuntimeConfig,
  actionBoost = 1,
): number {
  const delta = clamp(dt, 0, 0.04);
  const speed = Math.hypot(velocity.x, velocity.y);
  for (const node of web.nodes) {
    const dx = node.base.x - spider.x;
    const dy = node.base.y - spider.y;
    const distance = Math.max(1, Math.hypot(dx, dy));
    const proximity = clamp(1 - distance / 145, 0, 1) * actionBoost;
    const targetX = (dx / distance) * proximity * (5 + Math.min(speed, 120) * 0.055);
    const targetY = (dy / distance) * proximity * (5 + Math.min(speed, 120) * 0.055);
    const ax = (targetX - node.dx) * config.webStiffness - node.vx * config.webDamping;
    const ay = (targetY - node.dy) * config.webStiffness - node.vy * config.webDamping;
    node.vx += ax * delta;
    node.vy += ay * delta;
    node.dx += node.vx * delta;
    node.dy += node.vy * delta;
    node.tension = clamp(Math.hypot(node.dx, node.dy) / 11, 0, 1);
  }
  return webTension(web);
}

export function webTension(web: SpiderWebState): number {
  if (!web.nodes.length) return 0;
  const total = web.nodes.reduce((sum, node) => sum + node.tension, 0);
  return clamp(total / web.nodes.length, 0, 1);
}

export type SpiderMotionEventType =
  | 'crawl-target'
  | 'grasp-windup'
  | 'grasp-strike'
  | 'grasp-commit'
  | 'grasp-feedback'
  | 'action-idle';

export interface SpiderMotionEvent {
  type: SpiderMotionEventType;
  timestamp: number;
  point?: SpiderPoint;
  success?: boolean;
  source?: 'pointer' | 'crawl-event' | 'external';
  message?: string;
}

export interface SpiderGraspRecord {
  target: SpiderPoint;
  source: 'pointer' | 'crawl-event' | 'external';
  startedAt: number;
  distance: number;
  success: boolean;
}

export interface SpiderSimulationSnapshot {
  position: SpiderPoint;
  velocity: SpiderPoint;
  facing: number;
  action: SpiderActionPhase;
  webTension: number;
  triggerCount: number;
  graspCount: number;
  lastGrasp: SpiderGraspRecord | null;
}

const ACTION_DURATION_MS = {
  windup: 120,
  strike: 90,
  feedback: 340,
  release: 180,
} as const;

export class SpiderSimulation {
  config: SpiderRuntimeConfig;
  bounds: SpiderBounds;
  reducedMotion: boolean;
  active: boolean;
  position: SpiderPoint;
  velocity: SpiderPoint = { x: 0, y: 0 };
  facing = 0;
  action: SpiderActionPhase = 'idle';
  web: SpiderWebState;
  triggerCount = 0;
  graspCount = 0;
  lastGrasp: SpiderGraspRecord | null = null;

  private target: SpiderPoint | null = null;
  private externalTargets: SpiderPoint[] = [];
  private captureTargets: SpiderPoint[] = [];
  private actionStartedAt = 0;
  private lastAutoGraspAt = -Infinity;
  private lastCapturePoint: SpiderPoint | null = null;
  private events: SpiderMotionEvent[] = [];
  private random: () => number;
  private seed: number;

  constructor(
    width: number,
    height: number,
    config?: Partial<SpiderRuntimeConfig> | null,
    options?: { reducedMotion?: boolean; seed?: number },
  ) {
    this.config = normalizeSpiderConfig(config);
    this.bounds = { width: Math.max(80, width), height: Math.max(60, height) };
    this.reducedMotion = options?.reducedMotion === true;
    this.active = true;
    this.seed = options?.seed ?? 7;
    this.random = createSeededRandom(this.seed);
    this.position = { x: this.bounds.width * 0.3, y: this.bounds.height * 0.5 };
    this.web = createSpiderWeb(this.bounds.width, this.bounds.height, this.seed);
  }

  setConfig(config?: Partial<SpiderRuntimeConfig> | null): void {
    this.config = normalizeSpiderConfig(config);
  }

  setActive(active: boolean): void {
    this.active = active;
  }

  setExternalTargets(points: SpiderPoint[], captureTargets: SpiderPoint[] = []): void {
    this.externalTargets = points.filter((point) => (
      Number.isFinite(point.x) && Number.isFinite(point.y)
    ));
    this.captureTargets = captureTargets.filter((point) => (
      Number.isFinite(point.x) && Number.isFinite(point.y)
    ));
  }

  resize(width: number, height: number): void {
    const safeWidth = Math.max(80, width);
    const safeHeight = Math.max(60, height);
    const nx = this.position.x / Math.max(1, this.bounds.width);
    const ny = this.position.y / Math.max(1, this.bounds.height);
    this.bounds = { width: safeWidth, height: safeHeight };
    this.position = { x: nx * safeWidth, y: ny * safeHeight };
    this.target = null;
    this.web = createSpiderWeb(safeWidth, safeHeight, this.seed);
  }

  step(dt: number, time = nowMs()): SpiderSimulationSnapshot {
    const delta = clamp(dt, 0, 0.04);
    this.updateAction(time);
    const moving = this.action === 'idle';
    if (moving) {
      this.updateCrawl(delta, time);
    } else {
      this.velocity = { x: 0, y: 0 };
    }
    const actionBoost = this.action === 'idle' ? 1 : 1.7;
    const tension = stepSpiderWeb(
      this.web,
      delta,
      this.position,
      this.velocity,
      this.config,
      actionBoost,
    );
    if (moving && Math.hypot(this.velocity.x, this.velocity.y) > 1) {
      this.facing = Math.atan2(this.velocity.y, this.velocity.x) - Math.PI / 2;
    }
    return {
      position: { ...this.position },
      velocity: { ...this.velocity },
      facing: this.facing,
      action: this.action,
      webTension: tension,
      triggerCount: this.triggerCount,
      graspCount: this.graspCount,
      lastGrasp: this.lastGrasp,
    };
  }

  triggerGrasp(
    target: SpiderPoint,
    time = nowMs(),
    source: SpiderGraspRecord['source'] = 'external',
  ): boolean {
    if (this.action !== 'idle') return false;
    const safeTarget = {
      x: clamp(finite(target.x), 0, this.bounds.width),
      y: clamp(finite(target.y), 0, this.bounds.height),
    };
    const distance = Math.hypot(
      safeTarget.x - this.position.x,
      safeTarget.y - this.position.y,
    );
    const maxReach = 44 + this.config.graspSensitivity * 118;
    const success = distance <= maxReach;
    this.triggerCount += 1;
    this.lastGrasp = {
      target: safeTarget,
      source,
      startedAt: time,
      distance,
      success,
    };
    if (source === 'crawl-event') {
      this.lastCapturePoint = { ...safeTarget };
    }
    this.action = 'windup';
    this.actionStartedAt = time;
    this.events.push({
      type: 'grasp-windup',
      timestamp: time,
      point: safeTarget,
      success,
      source,
    });
    return true;
  }

  drainEvents(): SpiderMotionEvent[] {
    if (!this.events.length) return [];
    const events = this.events;
    this.events = [];
    return events;
  }

  snapshot(time = nowMs()): SpiderSimulationSnapshot & { actionElapsed: number } {
    return {
      position: { ...this.position },
      velocity: { ...this.velocity },
      facing: this.facing,
      action: this.action,
      webTension: webTension(this.web),
      triggerCount: this.triggerCount,
      graspCount: this.graspCount,
      lastGrasp: this.lastGrasp,
      actionElapsed: this.action === 'idle' ? 0 : Math.max(0, time - this.actionStartedAt),
    };
  }

  private updateAction(time: number): void {
    if (this.action === 'idle' || !this.lastGrasp) return;
    const elapsed = time - this.actionStartedAt;
    if (this.action === 'windup' && elapsed >= ACTION_DURATION_MS.windup) {
      this.action = 'strike';
      this.actionStartedAt = time;
      this.events.push({
        type: 'grasp-strike',
        timestamp: time,
        point: this.lastGrasp.target,
        source: this.lastGrasp.source,
      });
      return;
    }
    if (this.action === 'strike' && elapsed >= ACTION_DURATION_MS.strike) {
      this.action = 'feedback';
      this.actionStartedAt = time;
      if (this.lastGrasp.success) this.graspCount += 1;
      this.events.push({
        type: 'grasp-commit',
        timestamp: time,
        point: this.lastGrasp.target,
        success: this.lastGrasp.success,
        source: this.lastGrasp.source,
        message: this.lastGrasp.success ? 'capture-confirmed' : 'capture-missed',
      });
      return;
    }
    if (this.action === 'feedback' && elapsed >= ACTION_DURATION_MS.feedback) {
      this.action = 'release';
      this.actionStartedAt = time;
      this.events.push({
        type: 'grasp-feedback',
        timestamp: time,
        point: this.lastGrasp.target,
        success: this.lastGrasp.success,
        source: this.lastGrasp.source,
      });
      return;
    }
    if (this.action === 'release' && elapsed >= ACTION_DURATION_MS.release) {
      this.action = 'idle';
      this.actionStartedAt = time;
      this.events.push({ type: 'action-idle', timestamp: time });
    }
  }

  private updateCrawl(dt: number, time: number): void {
    if (!this.active || this.reducedMotion) {
      this.velocity = { x: 0, y: 0 };
      return;
    }
    if (!this.target) {
      this.target = this.chooseTarget();
      this.events.push({ type: 'crawl-target', timestamp: time, point: { ...this.target } });
    } else if (Math.hypot(this.target.x - this.position.x, this.target.y - this.position.y) < 9) {
      const eventTarget = this.captureTargets.find((point) => (
        Math.hypot(point.x - this.position.x, point.y - this.position.y) < 50
      ));
      if (
        this.config.autoGrasp
        && time - this.lastAutoGraspAt > 850
        && eventTarget
      ) {
        this.lastAutoGraspAt = time;
        this.target = null;
        this.triggerGrasp(eventTarget, time, 'crawl-event');
        return;
      }
      this.target = this.chooseTarget();
      this.events.push({ type: 'crawl-target', timestamp: time, point: { ...this.target } });
    }
    const dx = this.target.x - this.position.x;
    const dy = this.target.y - this.position.y;
    const distance = Math.max(1, Math.hypot(dx, dy));
    const speed = this.config.crawlSpeed;
    this.velocity = { x: (dx / distance) * speed, y: (dy / distance) * speed };
    this.position = {
      x: clamp(this.position.x + this.velocity.x * dt, 28, this.bounds.width - 28),
      y: clamp(this.position.y + this.velocity.y * dt, 26, this.bounds.height - 26),
    };
  }

  private chooseTarget(): SpiderPoint {
    const allCaptureTargets = this.captureTargets.filter((point) => (
      point.x >= 20 && point.x <= this.bounds.width - 20
      && point.y >= 18 && point.y <= this.bounds.height - 18
    ));
    const captureTargets = this.lastCapturePoint && allCaptureTargets.length > 1
      ? allCaptureTargets.filter((point) => (
        Math.hypot(
          point.x - this.lastCapturePoint!.x,
          point.y - this.lastCapturePoint!.y,
        ) > 24
      ))
      : allCaptureTargets;
    if (captureTargets.length && this.random() < 0.8) {
      return captureTargets[Math.floor(this.random() * captureTargets.length)];
    }
    const liveTargets = this.externalTargets.filter((point) => (
      point.x >= 20 && point.x <= this.bounds.width - 20
      && point.y >= 18 && point.y <= this.bounds.height - 18
    ));
    if (liveTargets.length) {
      return liveTargets[Math.floor(this.random() * liveTargets.length)];
    }
    return {
      x: 30 + this.random() * Math.max(1, this.bounds.width - 60),
      y: 28 + this.random() * Math.max(1, this.bounds.height - 56),
    };
  }
}

export function promptSpiderTentaclePose({
  root,
  target,
  index,
  count,
  progress,
  success,
  reducedMotion = false,
}: {
  root: SpiderPoint;
  target: SpiderPoint;
  index: number;
  count: number;
  progress: number;
  success: boolean;
  reducedMotion?: boolean;
}) {
  const safeCount = Math.max(1, Math.round(count));
  const offset = (index - (safeCount - 1) / 2) * 10;
  const p = clamp(progress, 0, 1);
  const tip = {
    x: root.x + (target.x - root.x) * p,
    y: root.y + (target.y - root.y) * p,
  };
  const normalX = -(target.y - root.y);
  const normalY = target.x - root.x;
  const normalLength = Math.max(1, Math.hypot(normalX, normalY));
  const curl = reducedMotion ? 0 : Math.sin(p * Math.PI * 2 + index) * 8 * p;
  const control1 = {
    x: root.x + (target.x - root.x) * 0.32 + (normalX / normalLength) * (offset + curl),
    y: root.y + (target.y - root.y) * 0.32 + (normalY / normalLength) * (offset + curl),
  };
  const control2 = {
    x: root.x + (target.x - root.x) * 0.72 + (normalX / normalLength) * (offset - curl * 0.5),
    y: root.y + (target.y - root.y) * 0.72 + (normalY / normalLength) * (offset - curl * 0.5),
  };
  return {
    root,
    tip,
    control1,
    control2,
    progress: p,
    color: success ? 'rgba(126,255,202,0.94)' : 'rgba(255,122,164,0.92)',
  };
}

export function spiderEventPositions(
  events: SpiderCrawlEvent[],
  width: number,
  height: number,
): SpiderPoint[] {
  return events.map((_, index) => ({
    x: 18 + (index / Math.max(1, events.length - 1)) * (width - 72),
    y: height * (0.24 + (index % 2) * 0.43),
  }));
}

function line(ctx: CanvasRenderingContext2D, points: SpiderPoint[], color: string, width: number) {
  if (!points.length) return;
  ctx.beginPath();
  ctx.moveTo(points[0].x, points[0].y);
  points.slice(1).forEach((point) => ctx.lineTo(point.x, point.y));
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.stroke();
}

function drawWeb(
  ctx: CanvasRenderingContext2D,
  web: SpiderWebState,
  time: number,
  palette: SpiderPalette,
) {
  const offsetPoint = (index: number): SpiderPoint => {
    const node = web.nodes[index];
    return { x: node.base.x + node.dx, y: node.base.y + node.dy };
  };
  for (let spoke = 0; spoke < web.spokes; spoke += 1) {
    const points: SpiderPoint[] = [web.center];
    for (let ring = 0; ring < web.rings; ring += 1) {
      points.push(offsetPoint(ring * web.spokes + spoke));
    }
    const tension = points.slice(1).reduce((max, _point, index) => (
      Math.max(max, web.nodes[index * web.spokes + spoke]?.tension ?? 0)
    ), 0);
    line(
      ctx,
      points,
      `rgba(${palette.webSpoke},${0.08 + tension * 0.15})`,
      0.55 + tension * 1.1,
    );
  }
  for (let ring = 0; ring < web.rings; ring += 1) {
    const points = Array.from({ length: web.spokes }, (_, spoke) => (
      offsetPoint(ring * web.spokes + spoke)
    ));
    points.push(points[0]);
    const pulse = 0.08 + 0.025 * Math.sin(time * 1.7 + ring);
    line(ctx, points, `rgba(${palette.webRing},${pulse})`, 0.5 + ring * 0.12);
  }
}

function drawLegs(
  ctx: CanvasRenderingContext2D,
  time: number,
  speed: number,
  reducedMotion: boolean,
  palette: SpiderPalette,
) {
  for (const side of [-1, 1] as const) {
    for (let index = 0; index < 4; index += 1) {
      const pose = promptSpiderLegPose({ time, speed, reducedMotion, side, index });
      line(ctx, [pose.root, pose.knee, pose.ankle, pose.foot], `rgba(${palette.legGlow},0.14)`, 2.6);
      line(ctx, [pose.root, pose.knee, pose.ankle, pose.foot], `rgba(${palette.legStroke},0.84)`, 0.92);
      ctx.fillStyle = pose.lift > 0.35 ? palette.footRaised : palette.footPlanted;
      ctx.fillRect(pose.foot.x - 1.2, pose.foot.y - 1.2, 2.4, 2.4);
    }
  }
}

function drawFeelers(
  ctx: CanvasRenderingContext2D,
  time: number,
  reducedMotion: boolean,
  palette: SpiderPalette,
) {
  for (let index = 0; index < 12; index += 1) {
    const angle = (index / 12) * TAU + 0.06;
    const outward = 34 + 9 * (0.5 + 0.5 * Math.sin(time * 2.5 + index * 4.7));
    const sway = reducedMotion ? 0 : Math.sin(time * 2.8 + index * 2.17) * 4;
    const root = { x: Math.cos(angle) * 15, y: Math.sin(angle) * 20 };
    const tip = { x: Math.cos(angle) * outward + sway, y: Math.sin(angle) * outward };
    const bend = { x: root.x * 0.4 + tip.x * 0.6, y: root.y * 0.4 + tip.y * 0.6 };
    ctx.beginPath();
    ctx.moveTo(root.x, root.y);
    ctx.quadraticCurveTo(bend.x, bend.y, tip.x, tip.y);
    ctx.strokeStyle = `rgba(${palette.feeler},0.24)`;
    ctx.lineWidth = 0.55;
    ctx.stroke();
  }
}

function drawSpiderBody(
  ctx: CanvasRenderingContext2D,
  time: number,
  reducedMotion: boolean,
  heartbeatBpm: number,
  actionBoost: number,
  palette: SpiderPalette,
) {
  ctx.fillStyle = palette.bodyFill;
  ctx.strokeStyle = palette.bodyStroke;
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.ellipse(0, 0, 19, 24, 0, 0, TAU);
  ctx.fill();
  ctx.stroke();
  ctx.save();
  ctx.clip();
  for (let index = -3; index <= 3; index += 1) {
    ctx.strokeStyle = palette.bodyPattern;
    ctx.beginPath();
    ctx.ellipse(index * 4, 0, 6, 24, 0, 0, TAU);
    ctx.stroke();
  }
  ctx.restore();
  const heart = promptSpiderHeartbeat(time, reducedMotion, heartbeatBpm * actionBoost);
  ctx.shadowColor = '#f23c83';
  ctx.shadowBlur = heart.glow;
  ctx.fillStyle = `rgba(242,60,131,${heart.intensity})`;
  ctx.fillRect(-heart.size / 2, -heart.size / 2, heart.size, heart.size);
  ctx.shadowBlur = 0;
}

function drawGraspTentacles(
  ctx: CanvasRenderingContext2D,
  simulation: SpiderSimulation,
  snapshot: SpiderSimulationSnapshot & { actionElapsed: number },
  time: number,
  reducedMotion: boolean,
  palette: SpiderPalette,
) {
  const grasp = snapshot.lastGrasp;
  if (!grasp || snapshot.action === 'idle') {
    drawFeelers(ctx, time, reducedMotion, palette);
    return;
  }
  const elapsed = snapshot.actionElapsed;
  let progress = 0;
  if (snapshot.action === 'windup') progress = 0.08 + (elapsed / 120) * 0.12;
  if (snapshot.action === 'strike') progress = 0.2 + (elapsed / 90) * 0.8;
  if (snapshot.action === 'feedback') progress = 1;
  if (snapshot.action === 'release') progress = Math.max(0, 1 - elapsed / 180);
  const localTarget = {
    x: grasp.target.x - snapshot.position.x,
    y: grasp.target.y - snapshot.position.y,
  };
  for (let index = 0; index < simulation.config.tentacleCount; index += 1) {
    const pose = promptSpiderTentaclePose({
      root: { x: (index - (simulation.config.tentacleCount - 1) / 2) * 4, y: 4 },
      target: localTarget,
      index,
      count: simulation.config.tentacleCount,
      progress,
      success: grasp.success,
      reducedMotion,
    });
    ctx.beginPath();
    ctx.moveTo(pose.root.x, pose.root.y);
    ctx.bezierCurveTo(
      pose.control1.x,
      pose.control1.y,
      pose.control2.x,
      pose.control2.y,
      pose.tip.x,
      pose.tip.y,
    );
    ctx.strokeStyle = pose.color;
    ctx.lineWidth = snapshot.action === 'strike' ? 1.5 : 1.1;
    ctx.stroke();
  }
}

function drawGraspFeedback(
  ctx: CanvasRenderingContext2D,
  simulation: SpiderSimulation,
  snapshot: SpiderSimulationSnapshot & { actionElapsed: number },
  palette: SpiderPalette,
) {
  const grasp = snapshot.lastGrasp;
  if (!grasp || snapshot.action === 'idle' || snapshot.action === 'windup') return;
  const progress = snapshot.action === 'feedback'
    ? clamp(snapshot.actionElapsed / 340, 0, 1)
    : snapshot.action === 'release'
      ? clamp(snapshot.actionElapsed / 180, 0, 1)
      : 0;
  const radius = 8 + progress * 28;
  ctx.beginPath();
  ctx.arc(grasp.target.x, grasp.target.y, radius, 0, TAU);
  ctx.strokeStyle = grasp.success
    ? `rgba(${palette.success},${0.7 * (1 - progress)})`
    : `rgba(${palette.failure},${0.7 * (1 - progress)})`;
  ctx.lineWidth = 1.2;
  ctx.stroke();
  if (simulation.config.tentacleCount) {
    ctx.fillStyle = grasp.success ? palette.successDot : palette.failureDot;
    ctx.fillRect(grasp.target.x - 1.5, grasp.target.y - 1.5, 3, 3);
  }
}

function drawEventTokens(
  ctx: CanvasRenderingContext2D,
  events: SpiderCrawlEvent[],
  width: number,
  height: number,
  palette: SpiderPalette,
): SpiderPoint[] {
  const positions = spiderEventPositions(events, width, height);
  events.forEach((event, index) => {
    const point = positions[index];
    const color = palette.route[event.route];
    const alpha = event.status === 'pending' ? 0.34 : 1;
    ctx.globalAlpha = alpha;
    ctx.fillStyle = `${color}20`;
    ctx.strokeStyle = `${color}b8`;
    ctx.lineWidth = 0.75;
    ctx.fillRect(point.x - 12, point.y - 7, 58, 15);
    ctx.strokeRect(point.x - 12, point.y - 7, 58, 15);
    ctx.fillStyle = color;
    ctx.font = '8px Consolas, monospace';
    ctx.textBaseline = 'middle';
    ctx.fillText(event.label, point.x - 8, point.y + 1);
    ctx.fillRect(point.x + 40, point.y - 2.5, 4, 5);
    ctx.globalAlpha = 1;
  });
  return positions;
}

export function drawPromptSpiderFrame(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  time: number,
  events: SpiderCrawlEvent[],
  active: boolean,
  reducedMotion: boolean,
  simulation: SpiderSimulation,
  theme: SpiderRenderTheme = 'dark',
) {
  ctx.clearRect(0, 0, width, height);
  const palette = SPIDER_PALETTES[theme];
  const positions = drawEventTokens(ctx, events, width, height, palette);
  const snapshot = simulation.snapshot(nowMs());
  const speed = Math.hypot(snapshot.velocity.x, snapshot.velocity.y);
  drawWeb(ctx, simulation.web, time, palette);
  const nearestIndex = positions.length
    ? positions.reduce((best, point, index) => (
      Math.abs(point.x - snapshot.position.x) < Math.abs(positions[best].x - snapshot.position.x)
        ? index
        : best
    ), 0)
    : -1;
  if (nearestIndex >= 0) {
    const target = positions[nearestIndex];
    ctx.save();
    ctx.beginPath();
    ctx.moveTo(snapshot.position.x + 12, snapshot.position.y - 4);
    ctx.quadraticCurveTo(
      (snapshot.position.x + target.x) / 2,
      target.y - 34,
      target.x + 10,
      target.y,
    );
    ctx.setLineDash([2, 4]);
    ctx.strokeStyle = `rgba(${palette.thread},${0.35 + snapshot.webTension * 0.45})`;
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.restore();
  }
  drawGraspFeedback(ctx, simulation, snapshot, palette);
  ctx.save();
  ctx.translate(snapshot.position.x, snapshot.position.y);
  ctx.rotate(reducedMotion ? 0 : snapshot.facing * 0.24);
  drawGraspTentacles(ctx, simulation, snapshot, time, reducedMotion, palette);
  drawLegs(ctx, time, active ? speed : 0, reducedMotion, palette);
  const actionBoost = snapshot.action === 'idle' ? 1 : 1.35;
  drawSpiderBody(ctx, time, reducedMotion, simulation.config.heartbeatBpm, actionBoost, palette);
  ctx.restore();
}
