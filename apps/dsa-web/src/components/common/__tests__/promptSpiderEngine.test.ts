import { describe, expect, it } from 'vitest';
import type { CrawlerOhlcPayload } from '../../../api/crawler';
import {
  SpiderSimulation,
  buildCrawlerSpiderEvents,
  promptSpiderHeartbeat,
  promptSpiderLegPose,
} from '../promptSpiderEngine';

const payload: CrawlerOhlcPayload = {
  schemaVersion: 1,
  stockCode: '600519',
  tradeDate: '2026-10-21',
  source: 'crawl4ai:tencent+dynamic_dom',
  crawlEngine: 'Crawl4AI',
  runtimeMode: 'isolated_worker',
  fetchedAt: '2026-10-21T10:30:00+08:00',
  bars: [{ date: '2026-10-21', open: 10, high: 11, low: 9, close: 10.5, volume: 1 }],
  latestBar: { date: '2026-10-21', open: 10, high: 11, low: 9, close: 10.5, volume: 1 },
  liveSnapshot: {
    available: true,
    tradeDate: '2026-10-21',
    fetchedAt: '2026-10-21T10:30:00+08:00',
    sourceCount: 2,
    open: 10,
    high: 11,
    low: 9,
    price: 10.5,
    close: 10.5,
    prevClose: 10,
    changePct: 5,
    renderedDom: true,
    conflicts: [],
    sources: ['kline', 'dom'],
  },
  dynamicChannels: [{
    kind: 'dynamic_quote',
    url: 'https://gu.qq.com/sh600519/gp',
    rendered: true,
    dom: {
      nodeCount: 1800,
      keyNodeCount: 500,
      textNodeCount: 2000,
      asyncRequestCount: 8,
      scanFullPage: true,
      scrollSteps: 5,
    },
  }],
  indicators: {},
  systemParams: {},
  dataQuality: {
    ok: true,
    bars: 120,
    checks: ['rendered_dom'],
    domNodes: 1800,
    asyncRequests: 8,
  },
  checksum: 'abc123',
};

describe('prompt spider crawler engine', () => {
  it('maps real crawl stages to spider events and routes', () => {
    const events = buildCrawlerSpiderEvents(payload, 'ready');

    expect(events.map((event) => event.id)).toEqual([
      'kline', 'dom', 'scroll', 'xhr', 'validate', 'prediction', 'review',
    ]);
    expect(events.every((event) => event.status === 'completed')).toBe(true);
    expect(events.find((event) => event.id === 'prediction')?.route).toBe('model');
    expect(events.find((event) => event.id === 'review')?.route).toBe('you');
  });

  it('shows live running stages before the first payload arrives', () => {
    const events = buildCrawlerSpiderEvents(undefined, 'running');

    expect(events.find((event) => event.id === 'kline')?.status).toBe('running');
    expect(events.find((event) => event.id === 'prediction')?.status).toBe('pending');
  });

  it('keeps the eight-leg gait deterministic and motion-safe', () => {
    const moving = promptSpiderLegPose({ time: 1.25, side: 1, index: 3, speed: 24 });
    const again = promptSpiderLegPose({ time: 1.25, side: 1, index: 3, speed: 24 });
    const reducedA = promptSpiderLegPose({ time: 1, side: -1, index: 5, reducedMotion: true });
    const reducedB = promptSpiderLegPose({ time: 9, side: -1, index: 5, reducedMotion: true });

    expect(moving).toEqual(again);
    expect(reducedA).toEqual(reducedB);
    expect(Math.abs(moving.foot.x - moving.root.x)).toBeGreaterThan(5);
    expect(promptSpiderHeartbeat(0.138).glow).toBeGreaterThan(promptSpiderHeartbeat(0.7).glow);
  });

  it('uses exactly eight legs alternating in two tetrapod groups', () => {
    const legs = ([-1, 1] as const).flatMap((side) => (
      [0, 1, 2, 3].map((index) => promptSpiderLegPose({ time: 1.1, side, index, speed: 50 }))
    ));

    expect(legs).toHaveLength(8);
    expect(new Set(legs.map((leg) => leg.group))).toEqual(new Set([0, 1]));
    expect(new Set(legs.map((leg) => `${leg.foot.x.toFixed(2)}:${leg.foot.y.toFixed(2)}`)).size).toBe(8);
  });

  it('moves autonomously and transfers web tension from spider motion', () => {
    const simulation = new SpiderSimulation(420, 220, {
      crawlSpeed: 80,
      autoGrasp: false,
    }, { seed: 19 });
    const start = { ...simulation.position };
    let snapshot: ReturnType<SpiderSimulation['step']> = simulation.snapshot(0);

    for (let index = 0; index < 30; index += 1) {
      snapshot = simulation.step(1 / 60, index * 16.67);
    }

    expect(Math.hypot(snapshot.position.x - start.x, snapshot.position.y - start.y)).toBeGreaterThan(2);
    expect(snapshot.webTension).toBeGreaterThan(0);
    expect(snapshot.position.x).toBeGreaterThanOrEqual(0);
    expect(snapshot.position.x).toBeLessThanOrEqual(420);
    expect(snapshot.position.y).toBeGreaterThanOrEqual(0);
    expect(snapshot.position.y).toBeLessThanOrEqual(220);
  });

  it('runs grasp windup, strike, judgment and feedback through one state machine', () => {
    const simulation = new SpiderSimulation(420, 220, {
      autoGrasp: false,
      graspSensitivity: 0.9,
    }, { seed: 3 });
    const target = { x: simulation.position.x + 20, y: simulation.position.y + 8 };

    expect(simulation.triggerGrasp(target, 1000, 'pointer')).toBe(true);
    expect(simulation.action).toBe('windup');
    expect(simulation.drainEvents().map((event) => event.type)).toEqual(['grasp-windup']);

    simulation.step(0.02, 1130);
    expect(simulation.action).toBe('strike');
    expect(simulation.drainEvents().map((event) => event.type)).toEqual(['grasp-strike']);

    simulation.step(0.02, 1230);
    expect(simulation.action).toBe('feedback');
    expect(simulation.drainEvents().find((event) => event.type === 'grasp-commit')?.success).toBe(true);

    simulation.step(0.02, 1580);
    expect(simulation.action).toBe('release');
    expect(simulation.graspCount).toBe(1);
  });

  it('rejects an out-of-reach capture but still completes visible feedback', () => {
    const simulation = new SpiderSimulation(640, 260, {
      autoGrasp: false,
      graspSensitivity: 0.1,
    }, { seed: 5 });

    simulation.triggerGrasp({ x: 620, y: 240 }, 2000, 'pointer');
    simulation.step(0.02, 2130);
    simulation.step(0.02, 2230);
    const commit = simulation.drainEvents().find((event) => event.type === 'grasp-commit');

    expect(commit?.success).toBe(false);
    expect(simulation.graspCount).toBe(0);
  });
});

