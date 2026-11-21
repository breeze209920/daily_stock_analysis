import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { CrawlerSpiderPanel } from '../CrawlerSpiderPanel';
import { useCrawlerStore } from '../../../stores/crawlerStore';
import type { CrawlerOhlcPayload } from '../../../api/crawler';
import { spiderTelemetryBus } from '../spiderTelemetry';
import { useSpiderSettingsStore } from '../../../stores/spiderSettingsStore';

const themeMock = vi.hoisted(() => ({
  resolvedTheme: 'dark' as 'light' | 'dark',
  setTheme: vi.fn(),
}));

vi.mock('next-themes', () => ({
  useTheme: () => themeMock,
}));

const payload: CrawlerOhlcPayload = {
  schemaVersion: 1,
  stockCode: '600519',
  tradeDate: '2026-10-21',
  source: 'crawl4ai:tencent',
  crawlEngine: 'Crawl4AI',
  runtimeMode: 'isolated_worker',
  fetchedAt: '2026-10-21T10:30:05+08:00',
  bars: [],
  latestBar: {
    date: '2026-10-21',
    open: 10.1,
    high: 10.6,
    low: 9.9,
    close: 10.5,
    volume: 100000,
    ma5: 10.2,
  },
  liveSnapshot: {
    available: true,
    tradeDate: '2026-10-21',
    fetchedAt: '2026-10-21T10:30:05+08:00',
    sourceCount: 2,
    open: 10.1,
    high: 10.6,
    low: 9.9,
    price: 10.5,
    close: 10.5,
    prevClose: 10.2,
    changePct: 2.94,
    renderedDom: true,
    conflicts: [],
    sources: ['tencent_qfqday', 'https://gu.qq.com/sh600519/gp'],
  },
  indicators: {
    ma: { ma5: 10.2, ma10: 10, ma20: 9.8, alignment: 'bullish' },
    macd: { dif: 0.12, dea: 0.08, hist: 0.08, status: 'golden_cross' },
    rsi: { value: 58.2, status: 'bullish' },
    kdj: { k: 66, d: 61, j: 76, status: 'golden_cross' },
    boll: { middle: 10, upper: 10.8, lower: 9.2, widthPct: 16 },
    atr: 0.22,
    atrPct: 2.1,
    changePct: 1.2,
  },
  systemParams: {},
  dataQuality: {
    ok: true,
    bars: 120,
    checks: ['ohlc_envelope', 'rendered_dom', 'async_network_capture'],
    dynamicChannels: 2,
    rendered: true,
    domNodes: 3594,
    asyncRequests: 8,
  },
  domArtifact: { path: '/tmp/600519.html.gz', bytes: 2048, sha256: 'artifact' },
  checksum: '1234567890abcdef',
};

describe('CrawlerSpiderPanel', () => {
  beforeEach(() => {
    spiderTelemetryBus.clear();
    themeMock.resolvedTheme = 'dark';
    themeMock.setTheme.mockClear();
    useSpiderSettingsStore.getState().resetConfig();
    useCrawlerStore.setState({
      enabled: true,
      activeStock: '600519',
      dataByCode: {},
      stateByCode: {},
      pageProgressByCode: {},
    });
  });

  it('renders the spider scan while Crawl4AI is running', () => {
    useCrawlerStore.getState().setPhase('600519', 'running');

    render(<CrawlerSpiderPanel stockCode="600519" />);

    expect(screen.getByTestId('crawler-spider-effect')).toBeInTheDocument();
    expect(screen.getByTestId('crawler-spider-panel')).toHaveTextContent('蜘蛛抓取中');
    expect(screen.getByTestId('crawler-spider-panel')).toHaveTextContent('Crawl4AI');
  });

  it('shows validated crawled OHLC and technical indicators', () => {
    useCrawlerStore.getState().setData('600519', payload);

    render(<CrawlerSpiderPanel stockCode="600519" />);

    const panel = screen.getByTestId('crawler-spider-panel');
    expect(panel).toHaveTextContent('O 10.10 H 10.60 L 9.90 C 10.50');
    expect(panel).toHaveTextContent('校验通过');
    expect(panel).toHaveTextContent('MA5 10.20');
    expect(panel).toHaveTextContent('MACD golden_cross');
    expect(panel).toHaveTextContent('RSI 58.20');
    expect(panel).toHaveTextContent('全页动态渲染');
    expect(panel).toHaveTextContent('DOM 3594');
    expect(panel).toHaveTextContent('XHR 8');
    expect(panel).toHaveTextContent('全量DOM已归档');
    expect(panel).toHaveTextContent('#1234567890');
  });

  it('does not start a spider when the core switch is off', () => {
    useCrawlerStore.setState({ enabled: false });

    render(<CrawlerSpiderPanel stockCode="600519" />);

    expect(screen.queryByTestId('crawler-spider-effect')).not.toBeInTheDocument();
    expect(screen.getByText('Crawl4AI 蜘蛛已关闭')).toBeInTheDocument();
  });

  it('opens the pointer-independent automatic full-page traversal overlay', () => {
    render(<CrawlerSpiderPanel stockCode="600519" />);

    fireEvent.click(screen.getByTestId('spider-fullscreen-open'));

    const overlay = screen.getByTestId('spider-fullscreen');
    expect(overlay).toBeInTheDocument();
    expect(overlay.parentElement).toBe(document.body);
    expect(overlay).toHaveAttribute('data-overlay', 'entire-page');
    expect(screen.getByTestId('prompt-spider-canvas')).toHaveAttribute('data-mode', 'fullscreen');
    expect(screen.getByTestId('prompt-spider-canvas')).toHaveAttribute('data-auto-traversal', 'true');
    expect(overlay).toHaveClass('pointer-events-none');
    expect(screen.queryByLabelText('蜘蛛爬动速度')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('蜘蛛抓取灵敏度')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('蜘蛛心跳频率')).not.toBeInTheDocument();
    expect(screen.getByTestId('spider-auto-traversal-status')).toHaveTextContent('自动遍历');

    fireEvent.click(screen.getByTestId('spider-fullscreen-close'));
    expect(screen.queryByTestId('spider-fullscreen')).not.toBeInTheDocument();
  });

  it('applies light and dark palettes and exposes a fullscreen theme switch', () => {
    themeMock.resolvedTheme = 'light';
    const { rerender } = render(<CrawlerSpiderPanel stockCode="600519" />);

    expect(screen.getByTestId('crawler-spider-panel')).toHaveAttribute('data-theme', 'light');
    expect(screen.getByTestId('prompt-spider-canvas')).toHaveAttribute('data-theme', 'light');

    fireEvent.click(screen.getByTestId('spider-fullscreen-open'));
    const fullscreen = screen.getByTestId('spider-fullscreen');
    expect(fullscreen).toHaveAttribute('data-theme', 'light');
    fireEvent.click(screen.getByTestId('spider-fullscreen-theme'));
    expect(themeMock.setTheme).toHaveBeenCalledWith('dark');

    fireEvent.click(screen.getByTestId('spider-fullscreen-close'));
    themeMock.resolvedTheme = 'dark';
    rerender(<CrawlerSpiderPanel stockCode="600519" />);
    expect(screen.getByTestId('crawler-spider-panel')).toHaveAttribute('data-theme', 'dark');
    expect(screen.getByTestId('prompt-spider-canvas')).toHaveAttribute('data-theme', 'dark');
  });

  it('shows the latest page capture delivered to the Crawl4AI component', () => {
    spiderTelemetryBus.publish({
      stockCode: '600519',
      type: 'content-capture',
      payload: {
        capturedCount: 1,
        pageCapture: {
          id: 'capture-live',
          capturedAt: '2026-10-21T01:55:00.000Z',
          available: true,
          reason: null,
          point: { x: 440, y: 260 },
          pageUrl: 'https://stock.jiayiai.vip/',
          pageTitle: '甲乙每日股票',
          element: {
            tag: 'button',
            role: null,
            ariaLabel: '贵州茅台行情',
            testId: 'quote-button',
            id: null,
            classNames: ['quote-card'],
            text: '贵州茅台 23.40 +2.18%',
            attributes: { 'data-code': '600519' },
            rect: { x: 380, y: 240, width: 120, height: 40 },
          },
          viewport: { width: 1280, height: 800, scrollX: 0, scrollY: 0 },
        },
      },
    });

    render(<CrawlerSpiderPanel stockCode="600519" />);

    const capture = screen.getByTestId('crawler-page-capture');
    expect(capture).toHaveAttribute('data-capture-id', 'capture-live');
    expect(capture).toHaveTextContent('贵州茅台 23.40 +2.18%');
    expect(capture).toHaveTextContent('440,260');
  });
});

