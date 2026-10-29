import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { CrawlerOhlcPayload, CrawlerStatus } from '../../../api/crawler';
import type { DashboardCapabilities, OhlcForecast, WeeklyReport } from '../../../api/dashboard';
import { AgentDashboardInsights } from '../AgentDashboardInsights';

const {
  getCapabilitiesMock,
  getWeeklyReportMock,
  getOhlcForecastMock,
  crawlerGetStatusMock,
  crawlerRunMock,
  getFourPriceRankMock,
  poolStatsMock,
  viewport,
} = vi.hoisted(() => ({
  getCapabilitiesMock: vi.fn(),
  getWeeklyReportMock: vi.fn(),
  getOhlcForecastMock: vi.fn(),
  crawlerGetStatusMock: vi.fn(),
  crawlerRunMock: vi.fn(),
  getFourPriceRankMock: vi.fn(),
  poolStatsMock: vi.fn(),
  viewport: { inView: true },
}));

// 「强弱榜」并入中枢后会在本文件里真实挂载：只桩取数，URL 等纯函数走真实实现。
vi.mock('../../../api/jiayiScore', async () => {
  const actual = await vi.importActual<typeof import('../../../api/jiayiScore')>('../../../api/jiayiScore');
  return { ...actual, getFourPriceRank: getFourPriceRankMock };
});

vi.mock('../../../api/poolAnalysis', () => ({
  poolAnalysisApi: {
    stats: poolStatsMock,
    get: vi.fn(),
  },
}));

vi.mock('../../../api/dashboard', () => ({
  dashboardApi: {
    getCapabilities: getCapabilitiesMock,
    getWeeklyReport: getWeeklyReportMock,
    getOhlcForecast: getOhlcForecastMock,
    getOhlcAccuracy: vi.fn(),
  },
}));

vi.mock('../../../api/crawler', () => ({
  crawlerApi: {
    getStatus: crawlerGetStatusMock,
    run: crawlerRunMock,
  },
}));

/**
 * 视口开关可控：
 * - 常规用例直接视为已进入视口，验证数据面板的真实取数行为；
 * - 停用门禁用例先保持「未进入视口」，等能力清单落地后再放行，
 *   确保断言的是「停用后不取数」，而不是「默认启用时的首帧请求」。
 */
vi.mock('../../../hooks/useInViewport', () => ({
  useInViewport: () => [{ current: null }, viewport.inView],
}));

const CAPABILITIES: DashboardCapabilities = {
  schemaVersion: 1,
  ohlcSchemaVersion: 1,
  weatherEnabled: true,
  crawlerEnabled: true,
  weeklyReportEnabled: true,
  ohlcForecastEnabled: true,
  themes: ['dark', 'light'],
  defaultTheme: 'dark',
};

const WEEKLY: WeeklyReport = {
  schemaVersion: 1,
  available: true,
  code: 'SH000001',
  name: '上证指数',
  source: 'akshare',
  generatedAt: '2026-10-24T15:05:00',
  bars: [
    { date: '2026-10-16', open: 3480.1, high: 3520.4, low: 3466.2, close: 3502.7, volume: 1200000 },
    { date: '2026-10-23', open: 3505.3, high: 3560.9, low: 3490.5, close: 3544.6, volume: 1400000 },
  ],
  metrics: {
    available: true,
    weeks: 2,
    lastClose: 3544.6,
    weekChangePct: 1.2,
    trend: 'up',
    ma12: 3480.5,
    ma12Slope: 0.4,
    returns: { w4Pct: 2.1, w12Pct: 5.3, w26Pct: 8.7 },
    macd: { dif: 12.3, dea: 9.8, hist: 2.5, bullish: true, bearish: false },
    support: 3466.2,
    resistance: 3560.9,
    yearHigh: 3674.4,
    yearLow: 3050.2,
    yearPositionPct: 84.2,
    volumeRatio: 1.13,
    streak: 2,
  },
};

const FORECAST: OhlcForecast = {
  schemaVersion: 1,
  available: true,
  code: 'SH000001',
  target: '2026-10-27',
  asOf: '2026-10-24',
  prevClose: 3544.6,
  open: 3550.2,
  high: 3578.9,
  low: 3536.4,
  close: 3565.8,
  changePct: 0.6,
  rangePct: 1.2,
  limitPct: 10,
  band: { low: 3528, high: 3584.5 },
  confidence: { level: '中', score: 0.62 },
  method: 'atr-reasoning',
  reasoning: {
    score: 68,
    action: '偏多',
    weeklyTrend: 'up',
    scoreTiltPct: 0.3,
    actionTiltPct: 0.2,
    weeklyTiltPct: 0.1,
    totalTiltPct: 0.6,
  },
  inputs: { atrPct: 1.1, momentumPct: 0.8, driftPct: 0.2, gapPct: 0.05, wickPct: 0.3 },
  market: {
    available: true,
    code: 'SH000001',
    asOf: '2026-10-24',
    changePct: 0.42,
    momentumPct: 1.1,
    atrPct: 0.95,
    weight: 0.35,
  },
  valid: true,
  issues: [],
  deviation: {
    available: true,
    stats: {
      verified: 12,
      mapeMeanPct: 0.82,
      hitRatePct: 66.7,
      directionHitRatePct: 75,
      rangeCoveragePct: 91.7,
      anchorMapeMeanPct: 2.4,
      grades: { 精准: 5, 标准: 5, 偏离: 2, 错误: 0 },
    },
    recent: [],
  },
};

const CRAWLER_STATUS: CrawlerStatus = {
  enabled: true,
  available: true,
  engine: 'crawl4ai',
  runtimeMode: 'http',
  modulePathConfigured: true,
  browserPathConfigured: false,
  cacheEntries: 3,
  cacheTtlSeconds: 900,
  lastRuns: [],
  cachedCodes: [],
  targetRules: {},
};

const CRAWLER_PAYLOAD: CrawlerOhlcPayload = {
  schemaVersion: 1,
  stockCode: 'SH000001',
  tradeDate: '2026-10-24',
  source: 'eastmoney',
  crawlEngine: 'crawl4ai',
  runtimeMode: 'http',
  fetchedAt: '2026-10-24T15:10:00',
  bars: [
    {
      date: '2026-10-24',
      open: 3550.2,
      high: 3578.9,
      low: 3536.4,
      close: 3565.8,
      volume: 1400000,
    },
  ],
  latestBar: null,
  indicators: {},
  systemParams: {},
  dataQuality: { ok: true, bars: 1, checks: ['ohlc-consistent'] },
  checksum: 'abcdef1234567890',
};

describe('AgentDashboardInsights', () => {
  beforeEach(() => {
    viewport.inView = true;
    getCapabilitiesMock.mockResolvedValue(CAPABILITIES);
    getWeeklyReportMock.mockResolvedValue(WEEKLY);
    getOhlcForecastMock.mockResolvedValue(FORECAST);
    crawlerGetStatusMock.mockResolvedValue(CRAWLER_STATUS);
    crawlerRunMock.mockResolvedValue(CRAWLER_PAYLOAD);
    getFourPriceRankMock.mockResolvedValue({
      targetDate: '2026-10-27',
      asOf: '2026-10-24T20:30:00',
      cohortSize: 0,
      gainers: [],
      losers: [],
      caliber: '每只票取最新一次写入',
    });
    poolStatsMock.mockResolvedValue({ total: 0 });
  });

  afterEach(() => {
    vi.clearAllMocks();
  });

  const openTab = (id: string) => {
    fireEvent.click(screen.getByTestId(`agent-hub-tab-${id}`));
  };

  it('mounts the merged console panels only after their tab is opened', async () => {
    render(<AgentDashboardInsights />);

    // 四个面板原先在中控台，现并入中枢：页签必须都在，但默认「天气」页签下不挂载任何一块。
    for (const id of ['four-price-rank', 'industry', 'screening', 'quant']) {
      expect(screen.getByTestId(`agent-hub-tab-${id}`)).toBeInTheDocument();
    }
    expect(screen.queryByTestId('four-price-rank-panel')).not.toBeInTheDocument();
    expect(screen.queryByTestId('industry-force-map-frame')).not.toBeInTheDocument();

    openTab('four-price-rank');
    expect(screen.getByTestId('agent-hub-tab-four-price-rank')).toHaveAttribute('aria-selected', 'true');
    // 懒加载面板：切到页签后才下载 chunk 并取数
    expect(await screen.findByTestId('four-price-rank-panel')).toBeInTheDocument();
    expect(getFourPriceRankMock).toHaveBeenCalled();
  });

  it('shows one module at a time behind a single tab strip', () => {
    render(<AgentDashboardInsights weatherSlot={<div data-testid="weather-slot" />} />);

    // 默认停在「天气」页签：天气雷达必须在首页可见，不能被折进二级入口
    expect(screen.getByTestId('weather-slot')).toBeInTheDocument();
    expect(screen.queryByTestId('dashboard-weekly-report')).not.toBeInTheDocument();
    expect(screen.queryByTestId('dashboard-ohlc-forecast')).not.toBeInTheDocument();
    expect(screen.queryByTestId('dashboard-crawler-console')).not.toBeInTheDocument();

    openTab('weekly');
    expect(screen.getByTestId('dashboard-weekly-report')).toBeInTheDocument();
    expect(screen.queryByTestId('weather-slot')).not.toBeInTheDocument();
    expect(screen.getByTestId('agent-hub-tab-weekly')).toHaveAttribute('aria-selected', 'true');
  });

  it('renders weekly, forecast and crawler panels with OHLC payloads', async () => {
    render(<AgentDashboardInsights />);

    openTab('weekly');
    const weekly = await screen.findByTestId('dashboard-weekly-report');
    // 周报必须按 OHLC 契约渲染最新一根，而不是只给一个涨跌幅
    expect(await within(weekly).findByText(/O 3505\.30 H 3560\.90 L 3490\.50 C 3544\.60/)).toBeInTheDocument();
    expect(within(weekly).getByText('上证指数')).toBeInTheDocument();

    openTab('forecast');
    const forecast = screen.getByTestId('dashboard-ohlc-forecast');
    expect(await within(forecast).findByText('3550.20')).toBeInTheDocument();
    expect(within(forecast).getByText('3578.90')).toBeInTheDocument();
    expect(within(forecast).getByText('3536.40')).toBeInTheDocument();
    expect(within(forecast).getByText('3565.80')).toBeInTheDocument();
    expect(getOhlcForecastMock).toHaveBeenCalledWith('SH000001', false);
    // 偏差校验区必须来自台账统计，不能是占位文案
    expect(within(forecast).getByText('12')).toBeInTheDocument();
    expect(within(forecast).getByText(/区间覆盖/)).toBeInTheDocument();
    // 大盘指数 OHLC 锚必须随预测一起透出，便于核对四价的大盘来源
    expect(within(forecast).getByTestId('dashboard-ohlc-market')).toBeInTheDocument();

    openTab('crawler');
    const crawler = await screen.findByTestId('dashboard-crawler-console');
    await waitFor(() => expect(within(crawler).getByText('crawl4ai')).toBeInTheDocument());
  });

  it('honours capability switches and explains disabled modules', async () => {
    viewport.inView = false;
    getCapabilitiesMock.mockResolvedValue({
      ...CAPABILITIES,
      weatherEnabled: false,
      weeklyReportEnabled: false,
      ohlcForecastEnabled: false,
      crawlerEnabled: false,
    });

    const { rerender } = render(<AgentDashboardInsights />);

    // 未进入视口时只挂骨架，先不占用首屏请求
    expect(screen.queryByTestId('dashboard-weekly-report')).not.toBeInTheDocument();
    expect(await screen.findByText(/天气预测已按配置停用/)).toBeInTheDocument();

    viewport.inView = true;
    rerender(<AgentDashboardInsights />);

    openTab('weekly');
    expect(await screen.findByText(/个股周报已按配置停用/)).toBeInTheDocument();
    openTab('forecast');
    expect(await screen.findByText(/四价预测已按配置停用/)).toBeInTheDocument();
    openTab('crawler');
    expect(await screen.findByText(/爬虫已按配置停用/)).toBeInTheDocument();
    // 停用后不得再发起取数
    expect(getWeeklyReportMock).not.toHaveBeenCalled();
    expect(getOhlcForecastMock).not.toHaveBeenCalled();
  });

  it('forces revalidation when the weekly panel is refreshed manually', async () => {
    render(<AgentDashboardInsights />);

    openTab('weekly');
    await screen.findByTestId('dashboard-weekly-report');
    await waitFor(() => expect(getWeeklyReportMock).toHaveBeenCalledWith('SH000001', false));

    const refresh = screen.getByTestId('dashboard-weekly-refresh');
    await waitFor(() => expect(refresh).toBeEnabled());
    fireEvent.click(refresh);

    await waitFor(() => expect(getWeeklyReportMock).toHaveBeenCalledWith('SH000001', true));
  });

  it('reloads mounted panels when the target code changes', async () => {
    render(<AgentDashboardInsights />);

    openTab('forecast');
    await screen.findByTestId('dashboard-ohlc-forecast');
    const input = screen.getByTestId('agent-dashboard-code-input');
    fireEvent.change(input, { target: { value: '600519' } });
    fireEvent.submit(input.closest('form') as HTMLFormElement);

    await waitFor(() => expect(getOhlcForecastMock).toHaveBeenCalledWith('600519', false));
    // 标的代码只在输入框里显示一次，不再额外渲染「当前标的」文本节点
    expect(screen.getByTestId('agent-dashboard-code-input')).toHaveValue('600519');

    // 切到周报时按切换后的标的取数，不复用旧代码
    openTab('weekly');
    await waitFor(() => expect(getWeeklyReportMock).toHaveBeenCalledWith('600519', false));
  });

  it('runs the crawler on demand and renders the returned OHLC bar', async () => {
    render(<AgentDashboardInsights />);

    openTab('crawler');
    const crawler = await screen.findByTestId('dashboard-crawler-console');
    await waitFor(() => expect(within(crawler).getByText('crawl4ai')).toBeInTheDocument());

    fireEvent.click(within(crawler).getByTestId('dashboard-crawler-run'));

    await waitFor(() => expect(crawlerRunMock).toHaveBeenCalledWith('SH000001', true));
    await waitFor(() => expect(within(crawler).getByText(/校验 通过/)).toBeInTheDocument());
    expect(within(crawler).getByText(/O 3550\.20 H 3578\.90 L 3536\.40 C 3565\.80/)).toBeInTheDocument();
  });
});
