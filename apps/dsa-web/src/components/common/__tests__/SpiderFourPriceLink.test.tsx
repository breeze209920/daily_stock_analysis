import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { SpiderFourPriceLink } from '../SpiderFourPriceLink';
import { spiderTelemetryBus } from '../spiderTelemetry';

describe('SpiderFourPriceLink', () => {
  beforeEach(() => {
    spiderTelemetryBus.clear();
  });

  it('renders live position, web tension, grasp state and dispatch latency in the four-price module', async () => {
    spiderTelemetryBus.publish({
      stockCode: '600519',
      type: 'position',
      payload: {
        position: { x: 132, y: 51 },
        action: 'strike',
        webTension: 0.42,
        triggerCount: 2,
        graspCount: 1,
      },
    });

    render(<SpiderFourPriceLink stockCode="600519" />);

    const link = screen.getByTestId('spider-four-price-link');
    expect(link).toHaveTextContent('蜘蛛联动');
    expect(link).toHaveTextContent('132,51');
    expect(link).toHaveTextContent('张力 42%');
    expect(link).toHaveTextContent('抓取');
    expect(link).toHaveTextContent('抓取 1/2');

    spiderTelemetryBus.publish({
      stockCode: '600519',
      type: 'grasp-commit',
      payload: {
        action: 'feedback',
        webTension: 0.66,
        triggerCount: 3,
        graspCount: 2,
        success: true,
      },
    });
    spiderTelemetryBus.publish({
      stockCode: '600519',
      type: 'content-capture',
      payload: {
        capturedCount: 1,
        pageCapture: {
          id: 'capture-four-price',
          capturedAt: '2026-10-21T01:56:00.000Z',
          available: true,
          reason: null,
          point: { x: 132, y: 51 },
          pageUrl: 'https://stock.jiayiai.vip/',
          pageTitle: '甲乙每日股票',
          element: {
            tag: 'button',
            role: null,
            ariaLabel: '实时行情',
            testId: 'live-quote',
            id: null,
            classNames: ['quote-card'],
            text: '实时行情 23.40',
            attributes: {},
            rect: { x: 110, y: 40, width: 44, height: 22 },
          },
          viewport: { width: 1280, height: 800, scrollX: 0, scrollY: 0 },
        },
      },
    });

    await waitFor(() => expect(link).toHaveTextContent('抓取 2/3'));
    expect(link).toHaveTextContent('反馈');
    expect(screen.getByTestId('spider-captured-content')).toHaveTextContent('内容 1 · 实时行情 23.40');
    spiderTelemetryBus.publish({
      stockCode: '600519',
      type: 'page-snapshot',
      payload: {
        pageSnapshot: {
          id: 'snapshot-four-price',
          capturedAt: '2026-10-21T01:57:00.000Z',
          pageUrl: 'https://stock.jiayiai.vip/',
          pageTitle: '甲乙每日股票',
          items: [{
            id: 'page-1',
            capturedAt: '2026-10-21T01:57:00.000Z',
            available: true,
            reason: null,
            point: { x: 10, y: 10 },
            pageUrl: 'https://stock.jiayiai.vip/',
            pageTitle: '甲乙每日股票',
            element: null,
            viewport: { width: 1280, height: 800, scrollX: 0, scrollY: 0 },
          }],
          candidateCount: 4,
          complete: false,
          progress: 0.6,
          segmentIndex: 2,
          totalSegments: 5,
          scrollX: 0,
          scrollY: 800,
          documentHeight: 2400,
          viewportHeight: 800,
          round: 1,
        },
      },
    });
    await waitFor(() => expect(screen.getByTestId('spider-page-snapshot')).toHaveTextContent('自动 60% · 采集 1 项'));
    expect(link.dataset.latencyMs).toBeDefined();
  });
});
