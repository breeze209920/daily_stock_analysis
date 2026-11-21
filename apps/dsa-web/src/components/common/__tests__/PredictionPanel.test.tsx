import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ForecastKLineBar, ForecastResponse } from '../../../types/analysis';
import { useGlobalAlertStore } from '../../../stores/globalAlertStore';
import { saveForecastCache } from '../../../utils/forecastCache';
import { getTodayInShanghai } from '../../../utils/format';
import { PredictionPanel, forecastCacheSession, decideConsoleBalanceStep, nextCompactLevel, pickBalanceFoldTarget } from '../PredictionPanel';

const { forecastMock, getMultiPeriodKLineMock, toggleT0Mock, sendNotificationMock, addTrackedPredictionMock } = vi.hoisted(() => ({
  forecastMock: vi.fn(),
  getMultiPeriodKLineMock: vi.fn(),
  toggleT0Mock: vi.fn(),
  sendNotificationMock: vi.fn(),
  addTrackedPredictionMock: vi.fn().mockResolvedValue({ id: 1 }),
}));

let realtimeQuoteValue: any = null;
let isT0Value: boolean = false;
let notificationsValue: boolean = false;

vi.mock('../../../api/analysis', () => ({
  analysisApi: {
    forecast: forecastMock,
    // 台账面板（NextDayForecastHistory）挂载即拉取；测试里给空台账，不产生网络副作用。
    nextDayHistory: vi.fn().mockResolvedValue({
      days: 7,
      count: 0,
      items: [],
      stats: { verified: 0, grades: {} },
    }),
    nextDayHistoryCsvUrl: () => '/api/v1/kronos/next-day-history.csv?days=7',
    // 台账面板同时拉取「次日实时跟踪」快照；给空快照，避免未定义方法在 effect 里抛错。
    nextDayLive: vi.fn().mockResolvedValue({
      code: '',
      target_date: null,
      as_of: null,
      items: [],
      alerts: [],
    }),
  },
}));

vi.mock('../../../api/kline', () => ({
  klineApi: {
    getMultiPeriodKLine: getMultiPeriodKLineMock,
    getCachedMultiPeriodKLine: vi.fn().mockReturnValue(null),
  },
}));

vi.mock('../../../hooks/useRealtimeQuote', () => ({
  useRealtimeQuote: () => ({
    quote: realtimeQuoteValue,
    isLoading: false,
    error: null,
    refresh: vi.fn(),
  }),
}));

vi.mock('../../../stores/t0Store', () => ({
  useT0Store: () => ({ isT0: () => isT0Value, toggleT0: toggleT0Mock }),
}));

vi.mock('../../../stores/uiStore', () => ({
  useUIStore: () => ({ notificationsEnabled: notificationsValue }),
}));

vi.mock('../../../utils/notificationUtils', () => ({
  sendNotification: sendNotificationMock,
}));

vi.mock('../../../api/trackedPredictions', () => ({
  trackedPredictionsApi: {
    addTrackedPrediction: addTrackedPredictionMock,
  },
}));

const { getStocksMock } = vi.hoisted(() => ({ getStocksMock: vi.fn() }));

vi.mock('../../../api/jiayiScore', async (importOriginal) => {
  // 部分 mock：保留 JIAYI_DIMENSION_ORDER 等常量（JiayiScoreCard 渲染依赖它们）
  const actual = await importOriginal<typeof import('../../../api/jiayiScore')>();
  return { ...actual, jiayiScoreApi: { ...actual.jiayiScoreApi, getStocks: getStocksMock } };
});

vi.mock('../../charts/MultiPeriodKLineChart', () => ({
  MultiPeriodKLineChart: ({
    historicalData,
    predictedData,
    showMA,
    showPrediction,
    showFunnel,
    showMACD,
    showRSI,
    showKDJ,
    showBOLL,
    showTaoT,
    height,
  }: any) => (
    <div
      data-testid="kline-chart"
      data-hist={historicalData?.length ?? 0}
      data-pred={predictedData?.length ?? 0}
      data-pred-dates={(predictedData ?? []).map((bar: any) => String(bar.date ?? bar.time ?? '')).join(',')}
      data-ma={String(showMA)}
      data-prediction={String(showPrediction)}
      data-funnel={String(showFunnel)}
      data-macd={String(showMACD)}
      data-rsi={String(showRSI)}
      data-kdj={String(showKDJ)}
      data-boll={String(showBOLL)}
      data-taot={String(showTaoT)}
      data-height={height}
    >
      KLineChart mock
    </div>
  ),
}));

const HISTORICAL: ForecastKLineBar[] = Array.from({ length: 40 }, (_, i) => {
  const close = 100 + i * 0.5 + Math.sin(i / 3) * 2;
  return {
    date: `2026-05-${String((i % 28) + 1).padStart(2, '0')}`,
    open: close - 0.5,
    high: close + 1.5,
    low: close - 1.5,
    close,
    volume: 100000 + i * 1000,
    // 注入 ma5 供 MA5 策略计算
    ma5: close - 1,
  } as ForecastKLineBar & { ma5: number };
});

const PREDICTED: ForecastKLineBar[] = Array.from({ length: 5 }, (_, i) => ({
  date: `2026-06-0${i + 1}`,
  open: 120 + i,
  high: 122 + i,
  low: 119 + i,
  close: 121 + i,
  volume: 80000,
  upperBound: 125 + i,
  lowerBound: 117 + i,
}));

function makeResponse(over: Partial<ForecastResponse> = {}): ForecastResponse {
  return {
    success: true,
    stockCode: '600519',
    stockName: '贵州茅台',
    modelType: 'kronos-mini',
    nextTradingDate: '2026-08-10',
    asOfDate: '2026-08-07',
    generatedAt: '2026-08-07T15:30:00+08:00',
    historicalData: HISTORICAL,
    predictedData: PREDICTED,
    summary: {
      lastClose: 1824.5,
      predFinalClose: 1880,
      predChangePct: 3.04,
      predMaxClose: 1900,
      predMinClose: 1800,
      upDays: 4,
      downDays: 1,
      upRatio: 80,
      confidence: 72,
      dispersionPct: 2.1,
      nextDayGapPct: 0.8,
      maxIntradayAmplitudePct: 3.2,
      nextDayOpen: 1828.0,
      nextDayHigh: 1885.0,
      nextDayLow: 1815.0,
      nextDayClose: 1880.0,
      nextDayChangePct: 3.04,
      nextDayProbUp: 65,
      nextDayConfidence: 70,
      nextDayRangeLow: 1815,
      nextDayRangeHigh: 1885,
      bullBearRatio: 78.5,
      bullScore: 12.4,
      bearScore: 3.4,
      intervalWidthPct: 4.8,
      confidenceComponents: {
        rawConfidence: 72,
        calibratedConfidence: 74,
        evidenceScore: 82,
        sampleComponent: 100,
        consensusComponent: 88,
        qualityComponent: 95,
        agreementComponent: 60,
        dispersionComponent: 79,
      },
      horizonForecasts: {
        '1d': { horizon: 1, label: '次日', predClose: 1830, changePct: 0.3, predHigh: 1840, predLow: 1818, probUp: 65, confidence: 74, bullBearRatio: 70, intervalLow: 1815, intervalHigh: 1885 },
        '3d': { horizon: 3, label: '3日', predClose: 1880, changePct: 3.04, predHigh: 1900, predLow: 1800, probUp: 65, confidence: 72, bullBearRatio: 78.5, intervalLow: 1815, intervalHigh: 1885 },
        '5d': { horizon: 5, label: '5日', predClose: 1880, changePct: 3.04, predHigh: 1900, predLow: 1800, probUp: 65, confidence: 69, bullBearRatio: 78.5, intervalLow: 1815, intervalHigh: 1885 },
        '7d': { horizon: 7, label: '7日', predClose: 1880, changePct: 3.04, predHigh: 1900, predLow: 1800, probUp: 65, confidence: 66, bullBearRatio: 78.5, intervalLow: 1815, intervalHigh: 1885 },
      },
      dataFreshness: {
        asOfDate: '2026-08-07',
        effectiveTradingDate: '2026-08-10',
        lagTradingDays: 1,
        isStale: false,
        marketPhase: 'postclose',
        switchedToNextTradingDay: true,
      },
    },
    aiJudgment: '主力资金持续净流入，短期趋势向好，建议逢低买入。',
    quality: {
      consensusScore: 88,
      consensusDetail: '多模型共识偏多',
      marketRegime: '震荡上行',
      regimeRiskLevel: 'low',
      dataAnomalies: [],
      dataQualityScore: 95,
      reliableHorizon: 3,
      adjustedConfidence: 70,
    },
    scenario: {
      advice: { bias: '偏多', action: '逢低建仓', score: 82, reason: '回踩MA5企稳，量价配合良好' },
      scenarios: [
        { tag: 'base', label: '基准情景', prob: 60, target: 1860, desc: '震荡上行' },
        { tag: 'bull', label: '乐观情景', prob: 25, target: 1900, desc: '放量突破' },
        { tag: 'note', label: '风险提示', prob: null, target: null, desc: '注意大盘系统性风险' },
      ],
      keyLevels: { support: [1800, 1780], resistance: [1880, 1900], predHigh: 1900, predLow: 1800, vwapEst: 1830 },
      reliability: { reliableHorizon: 3, consensusScore: 88, marketRegime: '震荡上行', dataSource: 'kronos-v2' },
    },
    evaluation: {
      success: true,
      stockCode: '600519',
      predLen: 5,
      evaluatedSteps: 12,
      metrics: {
        directionAccuracy: 78.5,
        nextDayHitRate: 65,
        overallMape: 1.2,
        overallBiasPct: 0.3,
        profitFactor: 1.6,
      },
    },
    ...over,
  };
}

function renderPanel(props: Partial<React.ComponentProps<typeof PredictionPanel>> = {}) {
  return render(<PredictionPanel stockCode="600519" {...props} />);
}

describe('PredictionPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    realtimeQuoteValue = null;
    isT0Value = false;
    notificationsValue = false;
    useGlobalAlertStore.setState({ alertType: null, retryCallback: undefined });
    forecastMock.mockResolvedValue(makeResponse());
    getMultiPeriodKLineMock.mockResolvedValue({ periods: [{ period: '1min', bars: HISTORICAL.slice(0, 10) }] });
    getStocksMock.mockResolvedValue({ items: {}, missing: [], meta: null });
  });

  afterEach(() => {
    vi.useRealTimers();
    Object.defineProperty(document, 'hidden', { configurable: true, value: false });
  });

  it('renders snapshot data immediately without waiting for the network', async () => {
    renderPanel({
      initialData: {
        success: true,
        stock_code: '600519',
        model_type: 'kronos-mini',
        historical_data: HISTORICAL,
        predicted_data: PREDICTED,
        summary: {
          last_close: 1824.5,
          pred_final_close: 1880,
          pred_change_pct: 3.04,
          pred_max_close: 1900,
          pred_min_close: 1800,
          up_days: 4,
          down_days: 1,
          up_ratio: 80,
          confidence: 72,
          dispersion_pct: 2.1,
        },
        ai_judgment: '主力资金持续净流入，建议逢低买入。',
      },
    });

    expect(screen.getByText('甲乙分析 · 个股研判与 3 日 K 线预测')).toBeInTheDocument();
    // 重复的五项摘要已删除，预测信息只保留左框动态预测与右框策略/指标。
    expect(screen.queryByText('当前收盘')).not.toBeInTheDocument();
    expect(screen.queryByText('预测终值')).not.toBeInTheDocument();
    expect(screen.getByTestId('kronos-next-day-strip')).toBeInTheDocument();
    expect(screen.getByTestId('kronos-second-day-projection')).toBeInTheDocument();
    const leftColumn = screen.getByTestId('jiayi-left-column');
    const rightColumn = screen.getByTestId('jiayi-right-column');
    // 同批第 2 根 K 线与次日预测同属「K 线分析」栏，避免右栏被评分卡单独撑高。
    expect(within(leftColumn).getByTestId('kronos-second-day-projection')).toBeInTheDocument();
    expect(within(rightColumn).queryByTestId('kronos-second-day-projection')).toBeNull();
    await waitFor(() => expect(screen.getByText('下一交易日（8月10日 周一）建议')).toBeInTheDocument());
    // 次日交易动作已于 2026-10-07 下线（回测显示方向相反），统一中性标注
    expect(screen.getAllByText('非交易信号').length).toBeGreaterThan(0);
    expect(screen.queryByText('方向偏多')).not.toBeInTheDocument();
    // 量化信号矩阵
    expect(screen.getAllByText('MACD').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('RSI(14)')).toBeInTheDocument();
    expect(screen.getAllByText('KDJ').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('BOLL')).toBeInTheDocument();
    const kronosNextDayStrip = screen.getByTestId('kronos-next-day-strip');
    expect(kronosNextDayStrip).toBeInTheDocument();
    expect(screen.getByText('甲乙K线分析')).toBeInTheDocument();
    expect(screen.getByText('“2026-08-10（周一）”')).toBeInTheDocument();
    expect(screen.getByText('数据截至')).toBeInTheDocument();
    expect(screen.getByText('收盘后已切换至下一交易日')).toBeInTheDocument();
    expect(
      kronosNextDayStrip.compareDocumentPosition(screen.getByText('BOLL')) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(within(kronosNextDayStrip).getByText('1828.00')).toHaveAttribute('data-tone', 'flat');
    expect(within(kronosNextDayStrip).getByText('1815.00')).toHaveAttribute('data-tone', 'down');
    expect(within(kronosNextDayStrip).getByText('0.00%')).toHaveAttribute('data-tone', 'flat');
    expect(within(kronosNextDayStrip).getByText('+2.84%')).toHaveAttribute('data-tone', 'up');
    // 「上涨概率 / 胜率」两项展示已随交易语义下线（见 KronosNextDayProjection 内注释：
    // 1 日回测显示上涨概率无预测力），该模块不再渲染 65% / 70% 两个概率值。
    // 「AI 综合趋势判定」模组已整体下线：后端仍在返回 ai_judgment（用于买入信号提醒），
    // 但中控台不再把它渲染成独立卡片，避免与核心洞察重复。
    expect(screen.queryByTestId('ai-trend-judgment')).not.toBeInTheDocument();
    expect(screen.queryByText('AI 综合趋势判定')).not.toBeInTheDocument();
    // 自动后台刷新仍会发起
    await waitFor(() => expect(forecastMock).toHaveBeenCalled());
  });

  it('reserves N future K-line slots before the forecast request resolves', () => {
    forecastMock.mockImplementation(() => new Promise(() => {}));
    const history = Array.from({ length: 12 }, (_, index) => ({
      date: `2026-09-${String(index + 7).padStart(2, '0')}`,
      open: 100,
      high: 101,
      low: 99,
      close: 100.5,
      volume: 1000,
    }));

    renderPanel({
      initialData: {
        success: true,
        stock_code: '600519',
        historical_data: history,
        predicted_data: [],
        next_trading_date: '2026-09-21',
      } as any,
    });

    const chart = screen.getByTestId('kline-chart');
    expect(chart).toHaveAttribute('data-pred', '3');
    expect(chart).toHaveAttribute('data-pred-dates', '2026-09-21,2026-09-22,2026-09-23');
  });

  it('renders the last local forecast immediately while the background refresh is pending', async () => {
      saveForecastCache(
        '600519',
        makeResponse(),
        `180:3:kronos-mini:0.3:0.88:5:1:${forecastCacheSession()}`,
      );
    forecastMock.mockImplementation(() => new Promise(() => {}));

    renderPanel();

    expect(screen.getByTestId('kline-chart')).toHaveAttribute('data-hist', String(HISTORICAL.length));
    expect(screen.queryByText('正在推理预测…')).not.toBeInTheDocument();
    expect(screen.getByTestId('kronos-next-day-strip')).toBeInTheDocument();
  });

  it('renders the score snapshot four prices while the first Kronos inference is pending', async () => {
    getStocksMock.mockResolvedValue({
      items: {
        '600519': {
          code: '600519',
          name: '贵州茅台',
          tradeDate: '2026-10-20',
          compositeScore: 68.2,
          rating: 'B',
          ratingLabel: 'B · 上涨潜力较强',
          prediction: {
            open: 1835,
            high: 1860,
            low: 1810,
            close: 1845,
            prevClose: 1824.5,
            confidence: 70,
            probUp: 65,
            changePct: 1.12,
            source: 'panel',
            asOfDate: '2026-10-20',
            targetDate: '2026-10-21',
          },
          dimensions: {},
          weightsUsed: {},
          missingDimensions: [],
          missingLabels: [],
          reasons: [],
        },
      },
      missing: [],
      meta: {
        available: true,
        generatedAt: '2026-10-20T15:30:00+08:00',
        tradeDate: '2026-10-20',
        counts: {},
        ttlSeconds: 600,
        weights: {},
        ratingBands: [],
      },
    });
    forecastMock.mockImplementation(() => new Promise<never>(() => {}));

    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <PredictionPanel stockCode="600519" />
      </SWRConfig>,
    );

    const strip = await screen.findByTestId('kronos-next-day-strip');
    expect(within(strip).getByText('1835.00')).toBeInTheDocument();
    expect(within(strip).getByText('1845.00')).toBeInTheDocument();
    expect(within(strip).getAllByText(/2026-10-21/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Kronos 推理中/)).not.toBeInTheDocument();
  });

  it('does not start a background refresh while the first inference is still in flight', async () => {
    vi.useFakeTimers();
    let resolveForecast: (value: ForecastResponse) => void = () => {};
    forecastMock.mockImplementation(() => new Promise<ForecastResponse>((resolve) => {
      resolveForecast = resolve;
    }));
    try {
      renderPanel();
      await act(async () => { await Promise.resolve(); });
      expect(forecastMock).toHaveBeenCalledTimes(1);

      await act(async () => { await vi.advanceTimersByTimeAsync(61_000); });
      expect(forecastMock).toHaveBeenCalledTimes(1);

      await act(async () => {
        resolveForecast(makeResponse());
        await Promise.resolve();
      });
    } finally {
      vi.clearAllTimers();
      vi.useRealTimers();
    }
  });

  it('quickOnly（浏览态）只请求确定性引擎，不做 8s 后的 Kronos 静默升级', async () => {
    vi.useFakeTimers();
    try {
      renderPanel({ quickOnly: true });
      await act(async () => { await vi.advanceTimersByTimeAsync(0); });
      expect(forecastMock).toHaveBeenCalled();
      expect(forecastMock.mock.calls[0][0]).toMatchObject({ fastOnly: true });

      // 默认逻辑会在拿到引擎结果 8s 后升级成 Kronos；浏览态不能排这条重推理
      await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
      expect(
        forecastMock.mock.calls.every(
          ([payload]) => (payload as { fastOnly?: boolean }).fastOnly === true,
        ),
      ).toBe(true);
    } finally {
      vi.clearAllTimers();
      vi.useRealTimers();
    }
  });

  it('discards a cached intraday forecast whose anchor is stale', () => {
    // 盘中取数全失败时后端回落仓库，锚点停在上一交易日；这种降级预测不能从缓存复现
    const base = makeResponse();
    saveForecastCache(
      '600519',
      makeResponse({
        asOfDate: '2026-08-07',
        summary: {
          ...base.summary!,
          dataFreshness: { marketPhase: 'intraday', asOfDate: '2026-08-07' },
        },
      }),
      `180:3:kronos-mini:0.3:0.88:5:1:${forecastCacheSession()}`,
    );
    forecastMock.mockImplementation(() => new Promise(() => {}));

    renderPanel();

    // 锚点过期的缓存被丢弃 → 不渲染旧预测，回到推理中的空状态
    expect(screen.queryByTestId('kronos-next-day-strip')).not.toBeInTheDocument();
  });

  it('keeps a cached intraday forecast when the anchor is today', () => {
    const today = getTodayInShanghai().slice(0, 10);
    const base = makeResponse();
    saveForecastCache(
      '600519',
      makeResponse({
        asOfDate: today,
        summary: {
          ...base.summary!,
          dataFreshness: { marketPhase: 'intraday', asOfDate: today },
        },
      }),
      `180:3:kronos-mini:0.3:0.88:5:1:${forecastCacheSession()}`,
    );
    forecastMock.mockImplementation(() => new Promise(() => {}));

    renderPanel();

    // 锚点就是今天 → 属于正常盘中预测，缓存照旧用于首屏
    expect(screen.getByTestId('kronos-next-day-strip')).toBeInTheDocument();
  });

  it('browse mode shows today OHLC from response.todayPrediction when no score snapshot exists', async () => {
    // 从未分析过的个股：没有评分快照；盘中锚点未收盘 → 次日预测被拦截。
    // 后端随预测返回本交易日四价（全量四价 / 台账），面板必须把它渲染出来。
    const today = getTodayInShanghai().slice(0, 10);
    const base = makeResponse();
    forecastMock.mockResolvedValue(makeResponse({
      asOfDate: today,
      summary: {
        ...base.summary!,
        dataFreshness: {
          asOfDate: today,
          effectiveTradingDate: today,
          lagTradingDays: 0,
          isStale: false,
          marketPhase: 'intraday',
          switchedToNextTradingDay: false,
          anchorUnfinishedToday: true,
        },
      },
      todayPrediction: {
        open: 10.1, high: 10.5, low: 10.0, close: 10.4,
        prevClose: 10.0, targetDate: today, asOfDate: today, source: 'engine',
      },
    }));

    renderPanel({ quickOnly: true });

    const todayBlock = await screen.findByTestId('kronos-today-prediction');
    for (const price of ['10.10', '10.50', '10.00', '10.40']) {
      expect(within(todayBlock).getAllByText(price).length).toBeGreaterThan(0);
    }
    expect(screen.queryByText(/今日尚未收盘，下一交易日预测将在/)).not.toBeInTheDocument();
  });

  it('falls back to the blocked hint when todayPrediction targets another day', async () => {
    const today = getTodayInShanghai().slice(0, 10);
    const base = makeResponse();
    forecastMock.mockResolvedValue(makeResponse({
      asOfDate: today,
      summary: {
        ...base.summary!,
        dataFreshness: {
          asOfDate: today,
          marketPhase: 'intraday',
          anchorUnfinishedToday: true,
        },
      },
      todayPrediction: {
        open: 10.1, high: 10.5, low: 10.0, close: 10.4,
        prevClose: 10.0, targetDate: '2026-08-11', asOfDate: '2026-08-10', source: 'engine',
      },
    }));

    renderPanel({ quickOnly: true });

    // 目标日不是今天 → 不得冒充「本交易日预测」（旧数据/外推一律不展示）
    await screen.findByTestId('kronos-next-day-blocked');
    expect(screen.queryByTestId('kronos-today-prediction')).not.toBeInTheDocument();
  });

  it('ignores the decommissioned next-day action label', async () => {
    forecastMock.mockResolvedValue(makeResponse({
      summary: {
        lastClose: 10.96,
        predFinalClose: 10.29,
        predChangePct: -6.13,
        predMaxClose: 10.4,
        predMinClose: 10.29,
        upDays: 0,
        downDays: 3,
        upRatio: 0,
        direction: 'range',
        confidence: 52,
        nextDayDirection: 'down',
        nextDayChangePct: -1.2,
        nextDayProbUp: 28,
        nextDayAction: 'hold',
        nextDayActionLabel: '震荡观望',
        nextDayActionReason: '模型偏弱，但技术共识不足，等待方向确认',
        nextDayConsensusScore: 32,
        pathCalibrated: true,
      },
      aiJudgment: '**核心结论**：震荡观望。模型偏弱，但技术共识不足。',
    }));
    renderPanel();

    // nextDayActionLabel / nextDayActionReason 已下线，不再进入 UI
    expect((await screen.findAllByText('非交易信号')).length).toBeGreaterThan(0);
    expect(screen.queryByText('震荡观望')).not.toBeInTheDocument();
    expect(screen.queryByText('逢高抛出')).not.toBeInTheDocument();
  });

  it('renders engine tier badge when backend marks degradation', async () => {
    forecastMock.mockResolvedValue(makeResponse({
      engineTier: 'engine',
      degradedReason: 'Kronos 模型依赖缺失（未安装 requirements-ml）。',
      modelType: 'engine-v3',
    }));
    renderPanel();
    await waitFor(() => expect(forecastMock).toHaveBeenCalled());
    expect(await screen.findByText('本系统引擎')).toBeInTheDocument();
    expect(screen.getByText('engine-v3')).toBeInTheDocument();
  });

  it('renders degraded reason as a light hint below confidence', async () => {
    forecastMock.mockResolvedValue(makeResponse({
      engineTier: 'engine',
      degradedReason: '历史数据仅 10 个交易日（少于 20 个），本次预测已降级为有限历史模式，置信度上限 35%，结果仅供参考',
      modelType: 'engine-v3',
    }));
    renderPanel();
    expect(await screen.findByText(/本次预测已降级为有限历史模式/)).toBeInTheDocument();
  });

  it('renders AI tier badge for kronos predictions', async () => {
    forecastMock.mockResolvedValue(makeResponse({ engineTier: 'kronos' }));
    renderPanel();
    await waitFor(() => expect(forecastMock).toHaveBeenCalled());
    expect(await screen.findByText('AI 预测')).toBeInTheDocument();
  });

  it('renders a neutral non-trading label instead of the engine signal badge', async () => {
    forecastMock.mockResolvedValue(makeResponse({
      engineTier: 'kronos',
      engineSignal: {
        score: 76.5,
        actionCn: '买入',
        bias: '看多',
        climaxFlags: 1,
        climaxDetail: 'MACD加速',
        weeklyTrend: 'up',
      },
    }));
    renderPanel();
    await waitFor(() => expect(forecastMock).toHaveBeenCalled());
    expect(await screen.findByText('AI 预测')).toBeInTheDocument();
    // 引擎评分 / 动作 徽标已于 2026-10-07 下线（见 ENABLE_ENGINE_SIGNAL_CHIP），改显中性标注；
    // 若把该开关置回 true，应同步恢复对「引擎 76.5 买入 · 高潮 1/4」与高潮旗标 aria-label 的断言。
    expect(screen.queryByText('引擎 76.5 买入 · 高潮 1/4')).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/情绪高潮旗标/)).not.toBeInTheDocument();
    expect(screen.getByTestId('engine-non-trading-signal')).toHaveTextContent('非交易信号');
  });

  it('fetches the prediction on mount and reports the last close upward', async () => {
    const onPriceUpdate = vi.fn();
    const onForecastUpdate = vi.fn();
    renderPanel({ onPriceUpdate, onForecastUpdate });

    await waitFor(() => expect(forecastMock).toHaveBeenCalledWith(expect.objectContaining({ stockCode: '600519', predLen: 3 }), expect.anything()));
    expect(forecastMock).toHaveBeenCalledWith(
      expect.objectContaining({ stockCode: '600519', predLen: 3, fastOnly: true }),
      expect.objectContaining({ silent: false }),
    );
    expect((await screen.findAllByText('+2.84%')).length).toBeGreaterThanOrEqual(1);
    expect(onPriceUpdate).toHaveBeenCalledWith(1824.5, undefined);
    expect(onForecastUpdate).toHaveBeenCalledWith(
      expect.objectContaining({
        lastClose: 1824.5,
        predFinalClose: 1880,
        predChangePct: 3.04,
      }),
      '2026-08-10',
    );
  });

  it('merges the next-trading-day suggestion into the MA5 banner as one module', async () => {
    renderPanel({
      initialData: {
        success: true,
        stock_code: '600519',
        model_type: 'kronos-mini',
        historical_data: HISTORICAL,
        predicted_data: PREDICTED,
        summary: {
          last_close: 1824.5,
          pred_final_close: 1880,
          pred_change_pct: 3.04,
          pred_max_close: 1900,
          pred_min_close: 1800,
          up_days: 4,
          down_days: 1,
          up_ratio: 80,
          confidence: 72,
          dispersion_pct: 2.1,
        },
        ai_judgment: '主力资金持续净流入，建议逢低买入。',
      },
    });

    // 单一提示模块：中性标注 + MA5 参数（次日交易动作已于 2026-10-07 下线）
    expect((await screen.findAllByText('非交易信号')).length).toBeGreaterThan(0);
    expect(screen.queryByText('🚫 破线空头')).not.toBeInTheDocument();
    // 注：MA5 入场状态现以中性徽标（可入场 / 谨慎 / 禁止入场）并入同一卡片展示，
    // 只有「✅/⚠️/🚫 + 结论」形式的旧状态徽章已下线，故不再断言其文案不存在。
    expect(screen.getByText('下一交易日（8月10日 周一）建议')).toBeInTheDocument();
    // MA5 参数（偏MA5 / 连续破MA5）作为中性数据并入同一卡片
    expect(screen.getByText(/偏MA5/)).toBeInTheDocument();
    // 副信息行（胜率/免责）随横幅展示，不再作为悬浮层遮挡 K 线
    expect(screen.getByText('AI 仅供参考')).toBeInTheDocument();
  });

  it('passes the MA5 strategy snapshot to the backend forecast request', async () => {
    vi.useFakeTimers();
    try {
      renderPanel({
        initialData: {
          success: true,
          stock_code: '600519',
          model_type: 'kronos-mini',
          historical_data: HISTORICAL,
          predicted_data: PREDICTED,
          summary: { last_close: 1824.5, pred_final_close: 1880, pred_change_pct: 3.04 },
        },
      });
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
      });
      await act(async () => { vi.advanceTimersByTime(61000); });
      expect(forecastMock.mock.calls.length).toBeGreaterThanOrEqual(2);
      const refreshCall = forecastMock.mock.calls[forecastMock.mock.calls.length - 1];
      expect(refreshCall[0].ma5Strategy).toMatchObject({
        entryStatus: 'forbidden',
        entryReason: expect.stringContaining('大阳线'),
      });
    } finally {
      vi.useRealTimers();
    }
  });

  it('MA5 状态不影响已下线的交易动作（统一显示非交易信号）', async () => {
    const cautionBars: ForecastKLineBar[] = Array.from({ length: 40 }, (_, i) => {
      const close = 100 + i * 0.5;
      return {
        date: `2026-05-${String((i % 28) + 1).padStart(2, '0')}`,
        // 最后两根构造大阳线（主力进场），随后价格大幅偏离MA5 → caution
        open: i >= 38 ? close * 0.9 : close - 0.5,
        high: close + 1.5,
        low: close - 1.5,
        close,
        volume: 100000 + i * 1000,
        ma5: close * 0.8,
      } as ForecastKLineBar & { ma5: number };
    });
    forecastMock.mockResolvedValue(makeResponse({
      historicalData: cautionBars,
      summary: { ...makeResponse().summary!, upRatio: 80, predChangePct: 3.04 },
    }));
    renderPanel();
    // 次日动作已下线：不再输出「逢低买入 / 逢高抛出」，统一显示非交易信号
    expect(screen.queryByText('逢低买入')).not.toBeInTheDocument();
    expect((await screen.findAllByText('非交易信号')).length).toBeGreaterThan(0);
    expect(screen.queryByText(/方向偏多/)).not.toBeInTheDocument();
    expect(screen.queryByText(/谨慎观望|禁止入场/)).not.toBeInTheDocument();
  });

  it('shows the fast-preview hint while the first prediction is pending', () => {
    forecastMock.mockImplementation(() => new Promise<never>(() => {}));
    renderPanel();
    expect(screen.getByText(/快速研判生成中/)).toBeInTheDocument();
  });

  it('surfaces the backend error and raises the global network alert on failure', async () => {
    forecastMock.mockResolvedValue({ success: false, error: '服务暂时不可用' });
    renderPanel();
    expect(await screen.findByText('服务暂时不可用')).toBeInTheDocument();
    expect(useGlobalAlertStore.getState().alertType).toBe('network_error');
  });

  it('retries background refreshes and clears the retry banner once a retry succeeds', async () => {
    vi.useFakeTimers();
    try {
      forecastMock
        .mockResolvedValueOnce(makeResponse())
        .mockRejectedValueOnce(new Error('socket hang up'))
        .mockResolvedValueOnce(makeResponse());
      renderPanel();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60000); // 首个 60s 周期触发后台刷新 -> 失败
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000); // 重试 #1 -> 成功
      });
      expect(screen.queryByText(/正在尝试重新连接/)).not.toBeInTheDocument();
      expect(forecastMock.mock.calls.length).toBeGreaterThanOrEqual(3);
    } finally {
      vi.clearAllTimers();
      vi.useRealTimers();
    }
  });

  it('gives up background retries after 3 attempts with in-panel error only (no global alert)', async () => {
    vi.useFakeTimers();
    try {
      forecastMock
        .mockResolvedValueOnce(makeResponse())
        .mockRejectedValue(new Error('connection lost'));
      renderPanel();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60000);
      });
      // 后台重连退避为 3s / 8s / 15s（覆盖跨境链路抖动），按实际窗口推进
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000);
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(8000);
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(15000);
      });
      expect(screen.getByText('connection lost')).toBeInTheDocument();
      // 后台刷新失败仅面板内提示，不弹全局网络异常弹窗（避免「一直跳出」打扰）
      expect(useGlobalAlertStore.getState().alertType).toBeNull();
    } finally {
      vi.clearAllTimers();
      vi.useRealTimers();
    }
  });

  it('switches intraday periods and renders intraday bars in the chart', async () => {
    renderPanel();
    expect(await screen.findByTestId('kline-chart')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '分时' }));
    await waitFor(() =>
      expect(getMultiPeriodKLineMock).toHaveBeenCalledWith('600519', { periods: ['1min'], withAnnotations: false, fast: true }),
    );
    await waitFor(() => {
      const chart = screen.getByTestId('kline-chart');
      expect(chart).toHaveAttribute('data-hist', '10');
      expect(chart).toHaveAttribute('data-pred', '0');
    });

    fireEvent.click(screen.getByRole('button', { name: '5分' }));
    await waitFor(() =>
      expect(getMultiPeriodKLineMock).toHaveBeenCalledWith('600519', { periods: ['5min'], withAnnotations: false, fast: true }),
    );

    fireEvent.click(screen.getByRole('button', { name: '日K' }));
  });

  it('toggles chart layers from the toolbar', async () => {
    renderPanel();
    expect(await screen.findByTestId('kline-chart')).toBeInTheDocument();
    expect(screen.getByTestId('kline-chart')).toHaveAttribute('data-ma', 'true');

    fireEvent.click(screen.getByRole('button', { name: '均线' }));
    expect(screen.getByTestId('kline-chart')).toHaveAttribute('data-ma', 'false');

    fireEvent.click(screen.getByRole('button', { name: '预测 K线' }));
    expect(screen.getByTestId('kline-chart')).toHaveAttribute('data-prediction', 'false');

    fireEvent.click(screen.getByRole('button', { name: '置信漏斗' }));
    expect(screen.getByTestId('kline-chart')).toHaveAttribute('data-funnel', 'false');

    fireEvent.click(screen.getByRole('button', { name: 'MACD' }));
    expect(screen.getByTestId('kline-chart')).toHaveAttribute('data-macd', 'true');

    fireEvent.click(screen.getByRole('button', { name: 'RSI' }));
    expect(screen.getByTestId('kline-chart')).toHaveAttribute('data-rsi', 'true');
  });

  it('opens the T+0 analysis panel and closes it again', async () => {
    renderPanel();
    expect(await screen.findByTestId('kline-chart')).toBeInTheDocument();
    expect(screen.queryByText('做T系统分析')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /做T/ }));
    expect(await screen.findByText('做T系统分析')).toBeInTheDocument();
    expect(screen.getByText('操盘系统五大规则 (趋势与底仓)')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('kline-chart'));
    fireEvent.click(screen.getByRole('button', { name: /做T/ }));
    expect(screen.queryByText('做T系统分析')).not.toBeInTheDocument();
  });

  it('toggles T+0 tracking membership from the header', async () => {
    renderPanel();
    await screen.findByTestId('kronos-next-day-strip');
    expect(screen.getByRole('button', { name: '+入监控' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '+入监控' }));
    expect(toggleT0Mock).toHaveBeenCalledWith('600519');
    await waitFor(() => expect(addTrackedPredictionMock).toHaveBeenCalledWith(expect.objectContaining({
      code: '600519',
      screeningTag: '甲乙分析',
      predictionPrice: 1824.5,
    })));

    isT0Value = true;
    renderPanel();
    expect(screen.getByRole('button', { name: '已加监控' })).toBeInTheDocument();
  });

  it('re-runs the forecast when the user picks a different prediction horizon', async () => {
    renderPanel();
    await waitFor(() => expect(forecastMock).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole('button', { name: '7日' }));
    await waitFor(() =>
      expect(forecastMock).toHaveBeenCalledWith(
        expect.objectContaining({
          predLen: 7,
          lookback: 300,
          temperature: 0.42,
          topP: 0.92,
          sampleCount: 6,
        }),
        expect.anything(),
      ),
    );
    expect(screen.getByText('甲乙分析 · 个股研判与 7 日 K 线预测')).toBeInTheDocument();
  });

  it('shows horizon calibration and confidence evidence in advanced mode', async () => {
    renderPanel();
    await waitFor(() => expect(forecastMock).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole('button', { name: '展开高级参数' }));
    expect(await screen.findByTestId('prediction-horizon-calibration')).toBeInTheDocument();
    expect(screen.getByText('周期校准与证据分解')).toBeInTheDocument();
    expect(screen.getByText('加权多空')).toBeInTheDocument();
    expect(screen.getByText('证据分')).toBeInTheDocument();
    expect(screen.getByText('区间宽度')).toBeInTheDocument();
  });

  it('maps the prediction background only to future bars within the selected N days', async () => {
    const history = Array.from({ length: 12 }, (_, index) => ({
      date: `2026-09-${String(index + 7).padStart(2, '0')}`,
      open: 100,
      high: 101,
      low: 99,
      close: 100.5,
      volume: 1000,
    }));
    const predicted = Array.from({ length: 7 }, (_, index) => ({
      date: `2026-09-${String(index + 15).padStart(2, '0')}`,
      open: 101,
      high: 102,
      low: 100,
      close: 101.5,
      volume: 900,
    }));

    forecastMock.mockResolvedValue(makeResponse({ historicalData: history, predictedData: predicted }));
    renderPanel();

    const chart = await screen.findByTestId('kline-chart');
    await waitFor(() => expect(chart).toHaveAttribute('data-pred', '3'));
    expect(chart).toHaveAttribute('data-pred-dates', '2026-09-19,2026-09-20,2026-09-21');
  });

  it('appends N future trading dates before mapping stale cached prediction bars', async () => {
    const history = Array.from({ length: 12 }, (_, index) => ({
      date: `2026-09-${String(index + 7).padStart(2, '0')}`,
      open: 100,
      high: 101,
      low: 99,
      close: 100.5,
      volume: 1000,
    }));
    const stalePredicted = Array.from({ length: 3 }, (_, index) => ({
      date: `2026-09-${String(index + 15).padStart(2, '0')}`,
      open: 101,
      high: 102,
      low: 100,
      close: 101.5,
      volume: 900,
    }));

    forecastMock.mockResolvedValue(makeResponse({
      historicalData: history,
      predictedData: stalePredicted,
      nextTradingDate: '2026-09-21',
    }));
    renderPanel();

    const chart = await screen.findByTestId('kline-chart');
    await waitFor(() => expect(chart).toHaveAttribute('data-pred', '3'));
    expect(chart).toHaveAttribute('data-pred-dates', '2026-09-21,2026-09-22,2026-09-23');
  });

  it('expands advanced parameters and submits them with the next forecast', async () => {
    renderPanel();
    await waitFor(() => expect(forecastMock).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole('button', { name: '展开高级参数' }));

    // 基础参数
    fireEvent.change(screen.getByLabelText(/模型：/), { target: { value: 'kronos-base' } });
    fireEvent.change(screen.getByLabelText(/历史K线：/), { target: { value: '120' } });
    fireEvent.change(screen.getAllByLabelText(/预测天数：/)[0], { target: { value: '10' } });
    fireEvent.click(screen.getByLabelText('A股涨跌停限制'));

    // 高级参数行
    fireEvent.change(screen.getByLabelText(/Temperature：/), { target: { value: '0.8' } });
    fireEvent.change(screen.getByLabelText(/Top-P：/), { target: { value: '0.85' } });
    fireEvent.change(screen.getByLabelText(/采样次数：/), { target: { value: '5' } });

    // 量化指标复选框
    fireEvent.click(screen.getByLabelText('KDJ'));
    fireEvent.click(screen.getByLabelText('BOLL通道'));

    fireEvent.click(screen.getByRole('button', { name: '预测走势' }));
    await waitFor(() =>
      expect(forecastMock).toHaveBeenLastCalledWith(
        expect.objectContaining({
          lookback: 120,
          predLen: 10,
          modelType: 'kronos-base',
          temperature: 0.8,
          topP: 0.85,
          sampleCount: 5,
          applyPriceLimit: false,
        }),
        expect.anything(),
      ),
    );

    // 高级参数区 10/15/20 日快捷按钮
    fireEvent.click(screen.getAllByRole('button', { name: '15日' })[0]);
    await waitFor(() =>
      expect(forecastMock).toHaveBeenLastCalledWith(expect.objectContaining({ predLen: 15 }), expect.anything()),
    );
  });

  it('renders the quality, scenario and evaluation sections from the response', async () => {
    renderPanel();
    expect(await screen.findByText('预测剧本与关键价位')).toBeInTheDocument();
    // 场景建议徽章已于 2026-10-07 下线交易语义（见 ENABLE_SCENARIO_ADVICE_BADGE），
    // 且中性标注已收敛至标题栏一处（见 SHOW_INLINE_NON_TRADING_LABELS），此处不再渲染任何徽标
    expect(screen.queryByText(/偏多 · 逢低建仓/)).not.toBeInTheDocument();
    expect(screen.queryByTestId('scenario-non-trading-signal')).not.toBeInTheDocument();
    expect(screen.getByText('基准情景')).toBeInTheDocument();
    expect(screen.getByText('乐观情景')).toBeInTheDocument();
    expect(screen.getByText('注意大盘系统性风险')).toBeInTheDocument();
    expect(screen.getAllByText(/1800.00 ~ 1900.00/).length).toBeGreaterThan(0);
    expect(screen.getByText('模型在该股历史自评估')).toBeInTheDocument();
    expect(screen.getByText('78.5%')).toBeInTheDocument();
  });

  it('flags high dispersion with a caution hint', async () => {
    forecastMock.mockResolvedValue(
      makeResponse({ summary: { ...makeResponse().summary!, dispersionPct: 5.2 } }),
    );
    renderPanel();
    expect(await screen.findByText(/样本离散度 5.2%/)).toBeInTheDocument();
  });

  it('keeps the neutral non-trading signal even when the odds are poor', async () => {
    forecastMock.mockResolvedValue(
      makeResponse({ summary: { ...makeResponse().summary!, upRatio: 35, predChangePct: -3.1 } }),
    );
    renderPanel();
    // 原「逢高抛出」交易动作已下线（1 日回测显示方向相反）
    expect(screen.queryByText('逢高抛出')).not.toBeInTheDocument();
    expect((await screen.findAllByText('非交易信号')).length).toBeGreaterThan(0);
  });

  it('keeps the neutral decision signal without a summary', async () => {
    forecastMock.mockResolvedValue(makeResponse({ summary: undefined }));
    renderPanel();
    expect(await screen.findByTestId('kline-chart')).toBeInTheDocument();
    // 无摘要时仍保留中性决策声明；不再用宽松的 /下一交易日/ 文案断言——
    // 台账面板标题「下一交易日预测台账」会命中该正则，与「决策信号」无关。
    expect(screen.getByTestId('engine-non-trading-signal')).toBeInTheDocument();
    expect(screen.getByTestId('engine-non-trading-signal')).toHaveTextContent(/非交易信号/);
  });

  it('pushes the realtime quote price up to the parent immediately', async () => {
    const onPriceUpdate = vi.fn();
    realtimeQuoteValue = { stockCode: '600519', price: 1830, changePct: 1.8 };
    renderPanel({ onPriceUpdate });
    expect(onPriceUpdate).toHaveBeenCalledWith(1830, 1.8);
  });

  it('uses the realtime quote without adding a duplicate live-price summary', async () => {
    realtimeQuoteValue = {
      stockCode: '600519',
      price: 1830,
      changePct: 1.8,
      prevClose: 1797.64,
      updatedAt: '2026-05-28T14:00:00Z',
    };
    renderPanel();
    expect(await screen.findByTestId('kline-chart')).toBeInTheDocument();
    expect(screen.queryByText('当前收盘')).not.toBeInTheDocument();
    expect(screen.queryByText('(+1.80%)')).not.toBeInTheDocument();
  });

  it('opens and closes the fullscreen portal', async () => {
    renderPanel();
    expect(await screen.findByTestId('kline-chart')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '全屏显示' }));
    expect(await screen.findByRole('button', { name: '关闭全屏' })).toBeInTheDocument();
    expect(screen.getAllByTestId('kline-chart')).toHaveLength(1);
    expect(screen.getByRole('button', { name: '退出全屏' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '退出全屏' }));
    await waitFor(() => expect(screen.getAllByTestId('kline-chart')).toHaveLength(1));
  });

  it('does not fire a trading-signal notification while the page is hidden (push disabled)', async () => {
    // 交易类信号推送已于 2026-10-06 下线（见 PredictionPanel.tsx 的 ENABLE_BULLISH_SIGNAL_PUSH）。
    // 本用例固化现状：即使页面隐藏 + 通知开启 + AI 文案含「买入信号」，也不再推送交易通知。
    // 若未来把该开关置回 true，此用例应同步恢复为断言 sendNotificationMock 被调用。
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    notificationsValue = true;
    renderPanel({ initialAiJudgment: '主力资金流入，出现买入信号，建议关注。' });
    expect(await screen.findByTestId('kline-chart')).toBeInTheDocument();
    await waitFor(() => expect(sendNotificationMock).not.toHaveBeenCalled());
  });

  it('renders the jiayi composite score card next to the K-line projection', async () => {
    getStocksMock.mockResolvedValue({
      items: {
        '600519': {
          code: '600519',
          name: '贵州茅台',
          tradeDate: '2026-08-07',
          compositeScore: 68.2,
          rating: 'B',
          ratingLabel: '上涨潜力较强',
          // 故意与实时那份（开1828 高1885 低1815 收1880）取值不同，
          // 用于验证详情页四价确实改读了评分快照、而不是实时推理结果。
          prediction: {
            open: 1842,
            high: 1890,
            low: 1808,
            close: 1876,
            prevClose: 1824.5,
            confidence: 70,
            probUp: 65,
            changePct: 2.82,
            source: 'panel',
          },
          dimensions: {},
          weightsUsed: {},
          missingDimensions: [],
          missingLabels: [],
          reasons: [],
        },
      },
      missing: [],
      meta: {
        available: true,
        generatedAt: '2026-08-07T15:30:00+08:00',
        tradeDate: '2026-08-07',
        counts: {},
        ttlSeconds: 600,
        weights: {},
        ratingBands: [],
      },
    });

    // 用独立 SWR 缓存渲染，避免上一个用例的评分 key 缓存（dedupingInterval 内不重拉）干扰
    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <PredictionPanel
          stockCode="600519"
          heroSlot={<div data-testid="merged-score-hero">市场情绪 / 操作建议 / 趋势预测 / 核心洞察</div>}
        />
      </SWRConfig>,
    );

    const scoreCard = await screen.findByTestId('jiayi-score-card');
    expect(scoreCard).toBeInTheDocument();
    expect(within(scoreCard).getByTestId('merged-score-hero')).toBeInTheDocument();
    const consoleLayout = screen.getByTestId('jiayi-console-layout');
    expect(consoleLayout).toHaveAttribute('data-layout', 'left-wide-right-narrow');
    expect(consoleLayout).toHaveClass('xl:grid-cols-[minmax(0,1.45fr)_clamp(380px,36%,560px)]');
    expect(await screen.findByText('68.2')).toBeInTheDocument();
    expect(screen.getByText('B · 上涨潜力较强')).toBeInTheDocument();
    expect(getStocksMock).toHaveBeenCalledWith(['600519']);

    // 四价同源：面板改读评分快照，不再用实时那份（否则两处数字会打架）
    const strip = screen.getByTestId('kronos-next-day-strip');
    expect(within(scoreCard).queryByTestId('kronos-next-day-strip')).toBeNull();
    await waitFor(() => expect(within(strip).getByText('1842.00')).toBeInTheDocument());
    expect(within(strip).getByText('1876.00')).toBeInTheDocument();
    expect(within(strip).getByText('1890.00')).toBeInTheDocument();
    expect(within(strip).getByText('1808.00')).toBeInTheDocument();
    expect(within(strip).getByText('四价与列表页同源 · 评分快照')).toBeInTheDocument();
    // 实时那份的开盘价不应再出现在面板里
    expect(within(strip).queryByText('1828.00')).toBeNull();
  });

  it('keeps the Kronos four prices for an engine-fallback score snapshot and pairs them on the score card', async () => {
    // 未入选评分池的个股只拿到「全量四价」兜底档（本地确定性引擎）：K 线预测卡必须给
    // Kronos 四价，引擎那组改在「甲乙综合评分」卡里并排对照，收盘后才能三方核对。
    getStocksMock.mockResolvedValue({
      items: {
        '600519': {
          code: '600519',
          name: '贵州茅台',
          tradeDate: '2026-08-07',
          compositeScore: null,
          rating: null,
          ratingLabel: '全量四价 · 未评分',
          prediction: {
            open: 1835,
            high: 1860,
            low: 1810,
            close: 1845,
            prevClose: 1824.5,
            source: 'engine',
            note: '全量个股四价：确定性引擎（未入选评分池，仅供四价参考）',
          },
          dimensions: {},
          weightsUsed: {},
          missingDimensions: [],
          missingLabels: [],
          reasons: [],
        },
      },
      missing: [],
      meta: {
        available: true,
        generatedAt: '2026-08-07T15:30:00+08:00',
        tradeDate: '2026-08-07',
        counts: {},
        ttlSeconds: 600,
        weights: {},
        ratingBands: [],
      },
    });
    forecastMock.mockResolvedValue(makeResponse({ engineTier: 'kronos' }));

    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <PredictionPanel stockCode="600519" />
      </SWRConfig>,
    );

    // 面板保持实时 Kronos 四价（开 1828 / 高 1885 / 低 1815 / 收 1880），不被引擎兜底覆盖
    const strip = await screen.findByTestId('kronos-next-day-strip');
    await waitFor(() => expect(within(strip).getByText('1828.00')).toBeInTheDocument());
    expect(within(strip).getByText('1880.00')).toBeInTheDocument();
    expect(within(strip).getByText('1885.00')).toBeInTheDocument();
    expect(within(strip).getByText('1815.00')).toBeInTheDocument();
    expect(within(strip).queryByText('1835.00')).toBeNull();
    expect(within(strip).getByText('Kronos 模型')).toBeInTheDocument();

    // 评分卡：引擎那一行为主，Kronos 四价并排对照
    const scoreCard = await screen.findByTestId('jiayi-score-card');
    await waitFor(() => expect(within(scoreCard).getByText('本地引擎')).toBeInTheDocument());
    const compare = within(scoreCard).getByTestId('jiayi-kronos-compare');
    expect(within(compare).getByText('1828.00')).toBeInTheDocument();
    expect(within(compare).getByText('1880.00')).toBeInTheDocument();
    expect(within(compare).getByText('Kronos 面板')).toBeInTheDocument();
    // 引擎四价仍在本卡主行（1835 / 1845）
    expect(within(scoreCard).getByText('1835.00')).toBeInTheDocument();
    expect(within(scoreCard).getByText('1845.00')).toBeInTheDocument();
  });

  it('renders ledger four prices with the ledger badge when prediction carries ledgerSynced', async () => {
    // 入库台账覆盖（后端 prefer_ledger）：即使档位是 engine，也必须展示台账那组四价
    // （与四强榜同源），不再回退到本卡实时推理的 Kronos 四价。
    getStocksMock.mockResolvedValue({
      items: {
        '600519': {
          code: '600519',
          name: '贵州茅台',
          tradeDate: '2026-08-07',
          compositeScore: 68.2,
          rating: 'B',
          ratingLabel: '上涨潜力较强',
          // 故意与实时那份（开1828 高1885 低1815 收1880）取值不同，
          // 用于验证详情页四价改读了入库台账值。
          prediction: {
            open: 1835,
            high: 1860,
            low: 1810,
            close: 1845,
            prevClose: 1824.5,
            source: 'engine',
            ledgerSynced: true,
            note: '入库台账口径·与四强榜同源；确定性引擎',
          },
          dimensions: {},
          weightsUsed: {},
          missingDimensions: [],
          missingLabels: [],
          reasons: [],
        },
      },
      missing: [],
      meta: {
        available: true,
        generatedAt: '2026-08-07T15:30:00+08:00',
        tradeDate: '2026-08-07',
        counts: {},
        ttlSeconds: 600,
        weights: {},
        ratingBands: [],
      },
    });
    forecastMock.mockResolvedValue(makeResponse({ engineTier: 'kronos' }));

    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <PredictionPanel stockCode="600519" />
      </SWRConfig>,
    );

    const strip = await screen.findByTestId('kronos-next-day-strip');
    // 台账四价入主显示，badge 标注入库口径
    await waitFor(() => expect(within(strip).getByText('1835.00')).toBeInTheDocument());
    expect(within(strip).getByText('1845.00')).toBeInTheDocument();
    expect(within(strip).getByText('1860.00')).toBeInTheDocument();
    expect(within(strip).getByText('1810.00')).toBeInTheDocument();
    expect(within(strip).getByText('四价与四强榜同源 · 入库台账')).toBeInTheDocument();
    // 实时推理那份（Kronos 开1828/收1880）不再出现在面板里
    expect(within(strip).queryByText('1828.00')).toBeNull();
    expect(within(strip).queryByText('1880.00')).toBeNull();
  });

  it('hands the panel context to the hero slot without a collapse flag', async () => {
    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <PredictionPanel
          stockCode="600519"
          heroSlot={({ predLen }) => (
            <div data-testid="hero-context">{predLen}</div>
          )}
        />
      </SWRConfig>,
    );

    // 核心洞察固定展开，宿主插槽只拿预测天数与方向，不再接收收起标记
    await waitFor(() => expect(screen.getByTestId('hero-context')).toHaveTextContent(/^\d+$/));
    // 两栏改为 items-start 后各自按内容高度伸展，找平量到的才是真实内容差
    expect(screen.getByTestId('jiayi-console-layout')).toHaveClass('items-start');
  });
});

describe('decideConsoleBalanceStep', () => {
  const base = {
    leftHeight: 600,
    rightHeight: 700,
    secondDayHeight: null as number | null,
    secondMovedRight: false,
    compactSide: 'none' as 'none' | 'left' | 'right',
    tried: [] as const,
  };

  it('stops when the two columns are already within the threshold', () => {
    expect(decideConsoleBalanceStep({ ...base, rightHeight: 660 })).toBe('stop');
  });

  it('falls back to vertical compression when no block move can close the gap', () => {
    expect(decideConsoleBalanceStep({ ...base })).toBe('compact');
  });

  it('never compresses twice, nor while a column is already compressed', () => {
    expect(decideConsoleBalanceStep({ ...base, tried: ['compact'] })).toBe('stop');
    expect(decideConsoleBalanceStep({ ...base, compactSide: 'right' })).toBe('stop');
  });

  it('moves the second-day card right when the left column stays taller', () => {
    expect(
      decideConsoleBalanceStep({
        ...base,
        leftHeight: 700,
        rightHeight: 600,
        secondDayHeight: 60,
      }),
    ).toBe('second-right');
  });

  it('never repeats a step already tried for this layout', () => {
    // 下下交易日已经搬过：只能落到最后的压缩档
    expect(
      decideConsoleBalanceStep({
        ...base,
        leftHeight: 700,
        rightHeight: 600,
        secondDayHeight: 60,
        tried: ['second-right'],
      }),
    ).toBe('compact');
  });

  it('ignores steps that would make the imbalance worse', () => {
    // 左栏高 100px 时把下下交易日搬回右栏只会更糟，最终只剩压缩档可走
    expect(
      decideConsoleBalanceStep({
        ...base,
        leftHeight: 700,
        rightHeight: 600,
      }),
    ).toBe('compact');
  });
});

describe('nextCompactLevel', () => {
  it('keeps level 1 when spacing compression alone reaches the threshold', () => {
    expect(nextCompactLevel({ level: 1, diff: 60, baseDiff: 100 })).toBe(1);
  });

  it('escalates to level 2 (smaller type) when level 1 is not enough', () => {
    expect(nextCompactLevel({ level: 1, diff: 90, baseDiff: 100 })).toBe(2);
  });

  it('reverts when compression makes the imbalance worse', () => {
    expect(nextCompactLevel({ level: 1, diff: 120, baseDiff: 100 })).toBe(0);
    expect(nextCompactLevel({ level: 2, diff: 130, baseDiff: 100 })).toBe(0);
  });

  it('drops level 2 when it gains nothing', () => {
    // 只剩 5px 收益：不值得为这点差值牺牲字号
    expect(nextCompactLevel({ level: 2, diff: 95, baseDiff: 100 })).toBe(0);
    expect(nextCompactLevel({ level: 2, diff: 70, baseDiff: 100 })).toBe(2);
  });
});

describe('pickBalanceFoldTarget', () => {
  const build = (html: string) => {
    const column = document.createElement('div');
    column.innerHTML = html;
    return column;
  };

  it('prefers the lowest-value block first (explainer before comparison table)', () => {
    const column = build(`
      <div data-testid="jiayi-kronos-compare">四价口径对照</div>
      <div data-testid="kronos-intraday-range-explainer">盘中区间解释</div>
    `);

    const target = pickBalanceFoldTarget(column);
    expect(target).toHaveAttribute('data-testid', 'kronos-intraday-range-explainer');
  });

  it('skips blocks that are already folded and walks up in value', () => {
    const column = build(`
      <div data-testid="kronos-intraday-range-explainer" data-balance-hidden="true">已折叠</div>
      <div data-testid="kronos-amplitude-risk-hint">振幅风险</div>
    `);

    expect(pickBalanceFoldTarget(column)).toHaveAttribute('data-testid', 'kronos-amplitude-risk-hint');
  });

  it('returns null when the column has no foldable block left', () => {
    expect(pickBalanceFoldTarget(build('<div>只有决策类内容</div>'))).toBeNull();
    expect(pickBalanceFoldTarget(null)).toBeNull();
  });
});

