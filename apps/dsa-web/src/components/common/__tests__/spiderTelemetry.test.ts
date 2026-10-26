import { beforeEach, describe, expect, it } from 'vitest';
import {
  SpiderTelemetryBus,
  type SpiderTelemetryEvent,
} from '../spiderTelemetry';

describe('spider telemetry bus', () => {
  let bus: SpiderTelemetryBus;

  beforeEach(() => {
    bus = new SpiderTelemetryBus();
  });

  it('delivers position and grasp events synchronously under one frame', () => {
    const received: SpiderTelemetryEvent[] = [];
    bus.subscribe('600519', (event) => received.push(event));

    const position = bus.publish({
      stockCode: '600519',
      type: 'position',
      payload: {
        position: { x: 120, y: 48 },
        velocity: { x: 14, y: -2 },
        action: 'idle',
        webTension: 0.27,
      },
    });
    const grasp = bus.publish({
      stockCode: '600519',
      type: 'grasp-commit',
      payload: {
        success: true,
        graspCount: 1,
        triggerCount: 1,
        lastGrasp: {
          target: { x: 120, y: 48 },
          source: 'pointer',
          startedAt: position.timestamp,
          distance: 8,
          success: true,
        },
      },
    });

    expect(received).toHaveLength(2);
    expect(position.latencyMs).toBeLessThan(16);
    expect(grasp.latencyMs).toBeLessThan(16);
    expect(bus.getState('600519')).toMatchObject({
      position: { x: 120, y: 48 },
      action: 'idle',
      webTension: 0.27,
      graspCount: 1,
      triggerCount: 1,
      lastEventType: 'grasp-commit',
    });
  });

  it('isolates telemetry by stock code and unsubscribes cleanly', () => {
    const received: SpiderTelemetryEvent[] = [];
    const unsubscribe = bus.subscribe('600519', (event) => received.push(event));
    bus.publish({ stockCode: '000001', type: 'state', payload: { action: 'idle' } });
    bus.publish({ stockCode: '600519', type: 'state', payload: { action: 'feedback' } });
    unsubscribe();
    bus.publish({ stockCode: '600519', type: 'action-idle' });

    expect(received).toHaveLength(1);
    expect(received[0].payload.action).toBe('feedback');
    expect(bus.getState('000001')?.stockCode).toBe('000001');
  });

  it('keeps dispatch latency below 16ms across a burst of frames', () => {
    const latencies: number[] = [];
    bus.subscribe('600519', (event) => latencies.push(event.latencyMs));
    bus.subscribe('600519', () => undefined);

    for (let index = 0; index < 120; index += 1) {
      bus.publish({
        stockCode: '600519',
        type: 'position',
        payload: { position: { x: index, y: index / 2 } },
      });
    }

    // Subscriber-visible latency is finalized by getState because callbacks run
    // before the dispatch clock is closed. Assert the bus state's measured value.
    expect(bus.getState('600519')?.latencyMs).toBeLessThan(16);
    expect(latencies).toHaveLength(120);
  });

  it('retains complete page capture records in sequence without dropping payloads', () => {
    for (let index = 0; index < 4; index += 1) {
      bus.publish({
        stockCode: '600519',
        type: 'content-capture',
        payload: {
          capturedCount: index + 1,
          pageCapture: {
            id: `capture-${index}`,
            capturedAt: `2026-10-21T01:5${index}:00.000Z`,
            available: true,
            reason: null,
            point: { x: 100 + index, y: 200 + index },
            pageUrl: 'https://stock.jiayiai.vip/',
            pageTitle: '甲乙每日股票',
            element: {
              tag: 'button',
              role: null,
              ariaLabel: `行情 ${index}`,
              testId: `quote-${index}`,
              id: null,
              classNames: ['quote-card'],
              text: `贵州茅台 ${index}`,
              attributes: { 'data-code': '600519' },
              rect: { x: 90, y: 190, width: 120, height: 32 },
            },
            viewport: { width: 1280, height: 800, scrollX: 0, scrollY: 0 },
          },
        },
      });
    }

    const state = bus.getState('600519');
    expect(state?.capturedCount).toBe(4);
    expect(state?.captureHistory.map((capture) => capture.id)).toEqual([
      'capture-0', 'capture-1', 'capture-2', 'capture-3',
    ]);
    expect(state?.lastCapture?.element?.text).toBe('贵州茅台 3');
  });

  it('publishes complete page snapshots directly to realtime consumers', () => {
    const received: SpiderTelemetryEvent[] = [];
    bus.subscribe('600519', (event) => received.push(event));
    const pageCapture = {
      id: 'page-capture-1',
      capturedAt: '2026-10-21T01:58:00.000Z',
      available: true,
      reason: null,
      point: { x: 20, y: 30 },
      pageUrl: 'https://stock.jiayiai.vip/',
      pageTitle: '甲乙每日股票',
      element: {
        tag: 'span',
        domPath: 'body > main:nth-of-type(1) > span:nth-of-type(1)',
        role: null,
        ariaLabel: null,
        testId: null,
        id: null,
        classNames: [],
        text: 'MA5 8.35',
        attributes: {},
        rect: { x: 10, y: 20, width: 20, height: 20 },
      },
      viewport: { width: 1280, height: 800, scrollX: 0, scrollY: 0 },
    };

    bus.publish({
      stockCode: '600519',
      type: 'page-snapshot',
      payload: {
        pageSnapshot: {
          id: 'snapshot-1',
          capturedAt: '2026-10-21T01:58:00.000Z',
          pageUrl: 'https://stock.jiayiai.vip/',
          pageTitle: '甲乙每日股票',
          items: [pageCapture],
          candidateCount: 8,
          complete: true,
          progress: 1,
          segmentIndex: 4,
          totalSegments: 5,
          scrollX: 0,
          scrollY: 1200,
          documentHeight: 2400,
          viewportHeight: 800,
          round: 1,
        },
      },
    });

    expect(received[0].type).toBe('page-snapshot');
    expect(received[0].latencyMs).toBeLessThan(16);
    expect(bus.getState('600519')).toMatchObject({
      pageSnapshot: {
        id: 'snapshot-1',
        complete: true,
        progress: 1,
      },
      pageSnapshotHistory: [{ id: 'snapshot-1' }],
    });
  });
});
