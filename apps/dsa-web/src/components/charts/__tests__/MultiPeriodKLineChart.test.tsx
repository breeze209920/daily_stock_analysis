import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MultiPeriodKLineChart } from '../MultiPeriodKLineChart';
import { MA5_MARKER_COLORS } from '../../../utils/klineChartShared';
import type { KLineBar, KLinePeriodData } from '../../../api/kline';

const { createChartMock, createSeriesMarkersMock, isT0Mock, quoteRef, rangeRef, charts, seriesList, makeChart } = vi.hoisted(() => {
  const charts: any[] = [];
  const seriesList: any[] = [];
  const quoteRef: { value: any } = { value: null };
  const rangeRef: { value: any } = { value: null };
  const makeSeries = () => {
    const s = {
      setData: vi.fn(),
      update: vi.fn(),
      createPriceLine: vi.fn(() => ({ applyOptions: vi.fn() })),
      applyOptions: vi.fn(),
      remove: vi.fn(),
      priceScale: vi.fn(() => ({ applyOptions: vi.fn() })),
    };
    seriesList.push(s);
    return s;
  };
  const makeTimeScale = () => ({
    fitContent: vi.fn(),
    width: vi.fn(() => 400),
    setVisibleLogicalRange: vi.fn(),
    getVisibleLogicalRange: vi.fn(() => rangeRef.value),
    timeToCoordinate: vi.fn(() => 100),
    subscribeVisibleLogicalRangeChange: vi.fn(),
    unsubscribeVisibleLogicalRangeChange: vi.fn(),
    subscribeVisibleTimeRangeChange: vi.fn(),
    unsubscribeVisibleTimeRangeChange: vi.fn(),
    subscribeSizeChange: vi.fn(),
    unsubscribeSizeChange: vi.fn(),
  });
  const makeChart = () => {
    const ts = makeTimeScale();
    const c = {
      addSeries: vi.fn(() => makeSeries()),
      addLineSeries: vi.fn(() => makeSeries()),
      addHistogramSeries: vi.fn(() => makeSeries()),
      removeSeries: vi.fn(),
      remove: vi.fn(),
      resize: vi.fn(),
      applyOptions: vi.fn(),
      subscribeCrosshairMove: vi.fn(),
      timeScale: vi.fn(() => ts),
      priceScale: vi.fn(() => ({ applyOptions: vi.fn() })),
    };
    charts.push(c);
    return c;
  };
  return {
    createChartMock: vi.fn(() => makeChart()),
    createSeriesMarkersMock: vi.fn(),
    isT0Mock: vi.fn(() => false),
    quoteRef,
    rangeRef,
    charts,
    seriesList,
    makeChart,
  };
});

vi.mock('lightweight-charts', () => ({
  createChart: createChartMock,
  ColorType: { Solid: 'solid' },
  CandlestickSeries: { type: 'Candlestick' },
  HistogramSeries: { type: 'Histogram' },
  LineSeries: { type: 'Line' },
  AreaSeries: { type: 'Area' },
  CrosshairMode: { Normal: 0, Magnet: 1 },
  LineStyle: { Solid: 0, Dotted: 2, Dashed: 3, SparseDotted: 4 },
  createSeriesMarkers: createSeriesMarkersMock,
}));

vi.mock('../../../stores/t0Store', () => ({
  useT0Store: (selector: any) => selector({ isT0: isT0Mock }),
}));

vi.mock('../../../hooks', () => ({
  useRealtimeQuote: () => ({
    quote: quoteRef.value,
    isLoading: false,
    error: null,
    refresh: vi.fn(),
  }),
}));

function makeDayBars(): KLineBar[] {
  const bars: KLineBar[] = [];
  for (let i = 0; i < 27; i++) {
    const close = 10 + i * 0.1;
    bars.push({
      date: `2026-04-${String(i + 1).padStart(2, '0')}`,
      open: close - 0.1,
      high: close + 0.3,
      low: close - 0.4,
      close,
      volume: 10000 + i * 100,
      ma5: close - 0.05,
      ma10: close - 0.1,
      ma20: close - 0.15,
    });
  }
  // 大阳线（主力信号）
  bars.push({
    date: '2026-04-28',
    open: 12.4,
    high: 13.5,
    low: 12.3,
    close: 13.2,
    volume: 300000,
    ma5: 12.6,
    ma10: 12.4,
    ma20: 12.2,
    reportId: 101,
  });
  return bars;
}

function makeMinuteBars(): KLineBar[] {
  const bars: KLineBar[] = [];
  const times = ['09:30', '09:31', '09:32', '09:33', '09:34', '09:35', '09:36', '09:37', '09:38', '09:39', '09:40', '09:41',
    '09:42', '09:43', '09:44', '09:45', '09:46', '09:47', '09:48', '09:49', '09:50', '09:51', '09:52', '09:53'];
  const closes = [10, 10, 10, 10, 10, 10.1, 10.2, 10.35, 10.5, 10.5, 9.7, 9.75,
    9.7, 9.6, 9.55, 9.5, 9.45, 9.4, 9.35, 9.3, 9.25, 9.2, 9.15, 9.2];
  closes.forEach((close, i) => {
    bars.push({
      date: `2026-06-01 ${times[i]}`,
      open: close - 0.02,
      high: close + 0.05,
      low: close - 0.06,
      close,
      volume: i === 8 ? 50000 : 1000 + i * 100,
    });
  });
  return bars;
}

const DAY_PERIODS: KLinePeriodData[] = [
  { period: 'day', periodLabel: '日线', bars: makeDayBars(), isPartial: false },
  { period: 'week', periodLabel: '周线', bars: [], isPartial: false },
  { period: '1min', periodLabel: '分时', bars: makeMinuteBars(), isPartial: false },
];

async function flush() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(200);
  });
}

describe('MultiPeriodKLineChart', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers();
    localStorage.clear();
    charts.length = 0;
    seriesList.length = 0;
    quoteRef.value = null;
    rangeRef.value = null;
    isT0Mock.mockReturnValue(false);
    createChartMock.mockImplementation(() => makeChart());
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('渲染日线蜡烛图、MA均线并注入信号标记', async () => {
    render(<MultiPeriodKLineChart stockCode="600519" stockName="贵州茅台" periods={DAY_PERIODS} />);
    await flush();

    expect(createChartMock).toHaveBeenCalled();
    const mainChart = charts[0];
    expect(mainChart.addSeries).toHaveBeenCalled();
    // 蜡烛 + MA5/MA10/MA20 共 4 条 series
    const candleSeries = seriesList.find((s) => s.setData.mock.calls.some((c: any) => Array.isArray(c[0]) && typeof c[0][0]?.close === 'number'));
    expect(candleSeries).toBeDefined();
    expect(seriesList.filter((s) => s.setData.mock.calls.length > 0).length).toBeGreaterThanOrEqual(4);
    expect(screen.getByText('贵州茅台')).toBeInTheDocument();
    expect(screen.getByText('600519')).toBeInTheDocument();
    expect(createChartMock.mock.calls.every((call: any[]) => call[1].layout?.attributionLogo === false)).toBe(true);
    // 大阳线信号标记
    expect(createSeriesMarkersMock).toHaveBeenCalled();
    const markers = createSeriesMarkersMock.mock.calls[0][1];
    expect(Array.isArray(markers)).toBe(true);
    expect(markers.some((m: any) => Object.values(MA5_MARKER_COLORS).includes(m.color))).toBe(true);
    // 可见范围收尾
    expect(mainChart.timeScale().setVisibleLogicalRange).toHaveBeenCalled();
  });

  it('切换周期按钮更新选中周期并重建数据', async () => {
    render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} />);
    await flush();

    fireEvent.click(screen.getByRole('button', { name: /周线/ }));
    await flush();

    // 周线为空数据：不再创建新 series，但图表仍存在
    expect(charts.length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: /周线/ })).toHaveClass('bg-primary/15');
  });

  it('activePeriod 作为受控值时直接响应父级变更', async () => {
    const { rerender } = render(
      <MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} activePeriod="day" />,
    );
    await flush();

    fireEvent.click(screen.getByRole('button', { name: /周线/ }));
    expect(screen.getByRole('button', { name: /日线/ })).toHaveClass('bg-primary/15');
    expect(screen.getByRole('button', { name: /周线/ })).not.toHaveClass('bg-primary/15');

    rerender(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} activePeriod="1min" />);
    await flush();
    expect(screen.getByRole('button', { name: /分时/ })).toHaveClass('bg-primary/15');
  });

  it('预测数据异步到位后默认展示最近历史K线与完整N日预测', async () => {
    const historicalData = Array.from({ length: 60 }, (_, index) => {
      const date = new Date(Date.UTC(2026, 0, index + 1)).toISOString().slice(0, 10);
      const close = 10 + index * 0.1;
      return { time: date, date, open: close - 0.1, high: close + 0.2, low: close - 0.2, close, volume: 1000 + index };
    });
    const predictedData = Array.from({ length: 8 }, (_, index) => {
      const date = new Date(Date.UTC(2026, 2, 2 + index)).toISOString().slice(0, 10);
      const close = 16.2 + index * 0.1;
      return { time: date, date, open: close - 0.1, high: close + 0.2, low: close - 0.2, close, volume: 800 + index };
    });

    const { rerender } = render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={[]}
        historicalData={[]}
        predictedData={[]}
        predLen={8}
      />,
    );
    await flush();

    const mainChart = charts[0];
    mainChart.timeScale().setVisibleLogicalRange.mockClear();

    rerender(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={[]}
        historicalData={historicalData as any}
        predictedData={predictedData as any}
        predLen={8}
      />,
    );
    await flush();

    expect(mainChart.timeScale().setVisibleLogicalRange).toHaveBeenCalledWith({ from: 0, to: 68 });

    mainChart.timeScale().setVisibleLogicalRange.mockClear();
    rerender(
      <MultiPeriodKLineChart
        stockCode="000001"
        periods={[]}
        historicalData={historicalData as any}
        predictedData={predictedData as any}
        predLen={10}
      />,
    );
    await flush();

    expect(mainChart.timeScale().setVisibleLogicalRange).toHaveBeenCalledWith({ from: 0, to: 68 });
  });

  it('分时(1min)渲染面积图+均价线+基准线，T0开启时显示监控雷达', async () => {
    isT0Mock.mockReturnValue(true);
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={[{ ...DAY_PERIODS[2] }]}
        activePeriod="1min"
        costPrice={10}
      />,
    );
    await flush();

    // 主图 + 成交量图
    expect(charts.length).toBeGreaterThanOrEqual(2);
    // 面积图 series + VWAP line + 基准价格线 + 成本线
    const priceLineSeries = seriesList.find((s) => s.createPriceLine.mock.calls.length > 0);
    expect(priceLineSeries).toBeDefined();
    const titles = priceLineSeries!.createPriceLine.mock.calls.map((c: any) => c[0].title).filter(Boolean);
    expect(titles.join(',')).toContain('买入');
    // T0 监控雷达横幅
    expect(screen.getByText('T+0 监控雷达')).toBeInTheDocument();
    // T0 信号标记（至少一次 markers 注入）
    expect(createSeriesMarkersMock).toHaveBeenCalled();
  });

  it('风险状态条收紧为两行：风险徽标保留置信度 tooltip，四维评分不再污染正文', async () => {
    render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} latestAction="buy" />);
    await flush();

    const bar = screen.getByTestId('kline-compact-status');
    // 两行结构：结论行 + 依据行（不再有第三条 CES 明细行）
    expect(bar.children.length).toBe(2);
    // 置信度从常驻文案改为徽标 tooltip，hover 仍可读
    expect(bar.querySelector('[data-tooltip]')).not.toBeNull();
    // 四维评分 (x/y) 已移入 title，正文不再出现形如 (12/25) 的评分
    expect(bar.textContent).not.toMatch(/\(\d+\/\d+\)/);
  });

  it('分时T0观望态去重：均价与均价线同一价格只显示一次', async () => {
    isT0Mock.mockReturnValue(true);
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={[{ ...DAY_PERIODS[2] }]}
        activePeriod="1min"
      />,
    );
    await flush();

    const bar = screen.getByTestId('kline-compact-status');
    // WAIT 态 refPrice === vwap，只保留「均价」一个标签
    expect(bar.textContent).toContain('均价');
    // 若仍处于观望（当前夹具无买卖命中），不应再出现重复的「均价线」
    if (!/低吸|高抛/.test(bar.textContent ?? '')) {
      expect(bar.textContent).not.toContain('均价线');
    }
  });

  it('分时T0开启时展示做T实时提醒（日内高低位置+动作+参考价）并注入日内高低价线', async () => {
    isT0Mock.mockReturnValue(true);
    quoteRef.value = { price: 9.22, volume: 8000, isTrading: true };
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={[{ ...DAY_PERIODS[2] }]}
        activePeriod="1min"
      />,
    );
    await flush();

    // 实时提醒横幅：日内位置/日高/日低/均价/参考价
    expect(screen.getByText('做T实时提醒')).toBeInTheDocument();
    expect(screen.getByText(/日内位置/)).toBeInTheDocument();
    expect(screen.getByText(/日高/)).toBeInTheDocument();
    expect(screen.getByText(/日低/)).toBeInTheDocument();
    expect(screen.getByText(/均价/)).toBeInTheDocument();

    // 日内高低价线（title=日内高/日内低）已创建
    const lineTitles = seriesList.flatMap((s) => s.createPriceLine.mock.calls.map((c: any) => c[0].title).filter(Boolean));
    expect(lineTitles).toContain('日内高');
    expect(lineTitles).toContain('日内低');
  });

  it('分钟周期蜡烛与MA线统一使用 +08:00 秒时间戳（不偏移8小时、不折叠到同日）', async () => {
    const minuteBars: KLineBar[] = [
      { date: '2026-06-01 09:30', open: 9.98, high: 10.05, low: 9.94, close: 10.0, volume: 1000, ma5: 9.99, ma10: 9.98, ma20: 9.97 },
      { date: '2026-06-01 09:31', open: 10.0, high: 10.08, low: 9.98, close: 10.05, volume: 2000, ma5: 10.0, ma10: 9.99, ma20: 9.98 },
      { date: '2026-06-01 09:32', open: 10.05, high: 10.1, low: 10.02, close: 10.08, volume: 1500, ma5: 10.02, ma10: 10.0, ma20: 9.99 },
    ];
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={[{ period: '5min', periodLabel: '5分', bars: minuteBars, isPartial: false }]}
        activePeriod="5min"
      />,
    );
    await flush();

    // 蜡烛第一根 09:30 应映射为 +08:00 秒时间戳（而非 UTC，偏移 8 小时）
    const expectedFirst = new Date('2026-06-01T09:30:00+08:00').getTime() / 1000;
    const allSetData = seriesList.flatMap((s) => s.setData.mock.calls.map((c: any) => c[0]));
    const candleData = allSetData.find((d: any) => Array.isArray(d) && d.length > 0 && typeof d[0]?.close === 'number');
    expect(candleData).toBeDefined();
    expect(candleData[0].time).toBe(expectedFirst);
    expect(candleData[1].time).toBe(expectedFirst + 60);

    // MA 线与蜡烛共用时间坐标：分钟图同样为秒时间戳，而非被截断的日期字符串
    const maData = allSetData.filter((d: any) => Array.isArray(d) && d.length > 0 && typeof d[0]?.value === 'number');
    expect(maData.length).toBeGreaterThanOrEqual(3);
    for (const arr of maData) {
      expect(typeof arr[0].time).toBe('number');
      expect(arr[0].time).toBe(expectedFirst);
    }
  });

  it('乱序OHLC数据在进入图表前按时间升序排列，蜡烛与MA保持同一坐标', async () => {
    const minuteBars: KLineBar[] = [
      { date: '2026-06-01 09:32', open: 10.05, high: 10.1, low: 10.02, close: 10.08, volume: 1500, ma5: 10.02 },
      { date: '2026-06-01 09:30', open: 9.98, high: 10.05, low: 9.94, close: 10.0, volume: 1000, ma5: 9.99 },
      { date: '2026-06-01 09:31', open: 10.0, high: 10.08, low: 9.98, close: 10.05, volume: 2000, ma5: 10.0 },
    ];
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={[{ period: '5min', periodLabel: '5分', bars: minuteBars, isPartial: false }]}
        activePeriod="5min"
      />,
    );
    await flush();

    const allSetData = seriesList.flatMap((s) => s.setData.mock.calls.map((c: any) => c[0]));
    const candleData = allSetData.find(
      (data: any) => Array.isArray(data) && data.length === 3 && typeof data[0]?.close === 'number',
    );
    const firstMaData = allSetData.find(
      (data: any) => Array.isArray(data) && data.length === 3 && typeof data[0]?.value === 'number',
    );
    expect(candleData.map((bar: any) => bar.time)).toEqual([...candleData.map((bar: any) => bar.time)].sort((a: any, b: any) => a - b));
    expect(firstMaData.map((bar: any) => bar.time)).toEqual(candleData.map((bar: any) => bar.time));
  });

  it('成交量开关可隐藏/恢复副图', async () => {
    render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} />);
    await flush();
    const before = charts.length;
    expect(before).toBeGreaterThanOrEqual(2);

    fireEvent.click(screen.getByRole('button', { name: /成交量/ }));
    await flush();
    // 副图 div 被卸载
    expect(charts.length).toBeGreaterThanOrEqual(1);

    fireEvent.click(screen.getByRole('button', { name: /成交量/ }));
    await flush();
    expect(charts.length).toBeGreaterThanOrEqual(2);
  });

  it('展示 MA5/MA10/MA20 三条均线，但不在工具栏重复显示标签', async () => {
    render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} />);
    await flush();

    const maSeries = seriesList.filter((s) => s.setData.mock.calls.some((c: any) => Array.isArray(c[0]) && typeof c[0][0]?.value === 'number'));
    expect(maSeries.length).toBeGreaterThanOrEqual(3);
    expect(screen.queryByText('MA5')).not.toBeInTheDocument();
    expect(screen.queryByText('MA10')).not.toBeInTheDocument();
    expect(screen.queryByText('MA20')).not.toBeInTheDocument();
  });

  it('价格预警：添加、绘制价格线、删除', async () => {
    render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} />);
    await flush();

    fireEvent.click(screen.getByRole('button', { name: /预警/ }));
    const input = screen.getByPlaceholderText('目标价格');
    fireEvent.change(input, { target: { value: '12.5' } });
    fireEvent.click(screen.getByRole('button', { name: '添加' }));
    await flush();

    // 添加后预警按钮计数 +1，且蜡烛系列绘制预警价格线
    expect(screen.getByRole('button', { name: /预警\(1\)/ })).toBeInTheDocument();
    const candleSeries = seriesList.find((s) => s.createPriceLine.mock.calls.some((c: any) => String(c[0].title).includes('预警')));
    expect(candleSeries).toBeDefined();

    // 重新打开面板删除预警
    fireEvent.click(screen.getByRole('button', { name: /预警\(1\)/ }));
    fireEvent.click(screen.getByRole('button', { name: '删除价格预警 ¥12.50' }));
    await flush();
    expect(screen.getByRole('button', { name: /预警$/ })).toBeInTheDocument();
  });

  it('价格预警弹层可访问并支持 Escape 关闭', async () => {
    render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} />);
    await flush();

    const trigger = screen.getByRole('button', { name: '预警' });
    fireEvent.click(trigger);

    const dialog = screen.getByRole('dialog', { name: '设置价格预警' });
    const input = screen.getByRole('spinbutton', { name: '目标价格' });
    expect(dialog).toBeInTheDocument();
    expect(input).toHaveFocus();

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: '设置价格预警' })).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
  });

  it('无效预警价格不添加', async () => {
    render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} />);
    await flush();

    fireEvent.click(screen.getByRole('button', { name: /预警/ }));
    fireEvent.change(screen.getByPlaceholderText('目标价格'), { target: { value: '-5' } });
    fireEvent.click(screen.getByRole('button', { name: '添加' }));
    expect(screen.queryByText(/¥/)).not.toBeInTheDocument();
  });

  it('做T面板可展开与关闭', async () => {
    render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} />);
    await flush();

    expect(screen.queryByText('做T系统分析')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /做T/ }));
    await flush();
    expect(screen.getByText('做T系统分析')).toBeInTheDocument();
    expect(screen.queryByText('📋 五大操盘规则')).not.toBeInTheDocument();

    const closeBtn = screen.getAllByRole('button').find((b) => b.textContent?.trim() === '');
    expect(closeBtn).toBeDefined();
    fireEvent.click(closeBtn!);
    expect(screen.queryByText('做T系统分析')).not.toBeInTheDocument();
  });

  it('做T面板开关持久化：展开后重挂载保持展开', async () => {
    const { unmount } = render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} />);
    await flush();
    expect(screen.queryByText('做T系统分析')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /做T/ }));
    await flush();
    expect(screen.getByText('做T系统分析')).toBeInTheDocument();
    expect(localStorage.getItem('dsa-kline-show-t0-panel')).toBe('1');

    unmount();
    render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} />);
    await flush();
    expect(screen.getByText('做T系统分析')).toBeInTheDocument();
  });

  it('全屏切换', async () => {
    render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} />);
    await flush();

    fireEvent.click(screen.getByRole('button', { name: /全屏/ }));
    await flush();
    // 全屏态 portal 到 body，层级走 --z-drawer 令牌
    expect(document.body.querySelector('.fixed.inset-0')).toHaveClass('z-drawer', 'bg-background', 'p-4');

    fireEvent.click(screen.getByRole('button', { name: /退出/ }));
    await flush();
    expect(document.body.querySelector('.fixed.inset-0')).toBeNull();
  });

  it('预测警报横幅按级别渲染', async () => {
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={DAY_PERIODS}
        predictionAlert={{ message: '模型预测发生改变', level: 'critical' }}
      />,
    );
    await flush();
    expect(screen.getByText('模型预测发生改变')).toBeInTheDocument();
  });

  it('latestAction 触发 CES 综合评分横幅', async () => {
    render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} latestAction="buy" />);
    await flush();
    expect(screen.getByText(/\/100/)).toBeInTheDocument();
    expect(screen.getByText(/入场/)).toBeInTheDocument();
  });

  it('筹码分布生成 均成本/压力/支撑 价格线', async () => {
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={DAY_PERIODS}
        chip={{ avgCost: 11.2, cost90High: 12.0, cost90Low: 10.4 }}
      />,
    );
    await flush();

    const candleSeries = seriesList.find((s) => s.createPriceLine.mock.calls.length >= 3);
    expect(candleSeries).toBeDefined();
    const titles = candleSeries!.createPriceLine.mock.calls.map((c: any) => c[0].title).join(',');
    expect(titles).toContain('均成本 11.20');
    expect(titles).toContain('压力 12.00');
    expect(titles).toContain('支撑 10.40');
  });

  it('筹码面板展示本地估算徽标与样本量提示（样本偏少高亮）', async () => {
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={DAY_PERIODS}
        chip={{
          avgCost: 4.28,
          source: 'estimated_from_kline',
          mainForceDesc:
            '东方财富同款CYQ算法基于本地日线仓库估算（真实换手率衰减），未含主力资金明细，动向中性；仅 9 根日线，样本偏少、估算精度有限',
        }}
      />,
    );
    await flush();

    const note = screen.getByTestId('chip-data-note');
    expect(note.textContent).toContain('样本偏少、估算精度有限');
    expect(note.textContent).toContain('本地估算');
    // 样本偏少时整行转为琥珀色高亮，避免被当成精确筹码
    expect(note.className).toContain('text-amber-500');
  });

  it('筹码面板在样本充足时使用常规样式且不显示估算徽标', async () => {
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={DAY_PERIODS}
        chip={{
          avgCost: 11.2,
          source: 'akshare',
          mainForceDesc: '筹码成本与获利比例变化平稳，主力动向中性',
        }}
      />,
    );
    await flush();

    const note = screen.getByTestId('chip-data-note');
    expect(note.textContent).toContain('主力动向中性');
    expect(note.textContent).not.toContain('本地估算');
    expect(note.className).not.toContain('text-amber-500');
  });

  it('无筹码说明文案时渲染器不输出筹码提示行', async () => {
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={DAY_PERIODS}
        chip={{ avgCost: 11.2, cost90High: 12.0, cost90Low: 10.4 }}
      />,
    );
    await flush();

    expect(screen.queryByTestId('chip-data-note')).not.toBeInTheDocument();
  });

  it('仅命中「精度有限」时同样高亮提示', async () => {
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={DAY_PERIODS}
        chip={{ avgCost: 11.2, mainForceDesc: '本地日线估算精度有限，请结合更多周期判断' }}
      />,
    );
    await flush();

    const note = screen.getByTestId('chip-data-note');
    expect(note.textContent).toContain('精度有限');
    expect(note.className).toContain('text-amber-500');
  });

  it('本地估算来源即使样本充足也显示「本地估算」徽标（徽标与高亮相互独立）', async () => {
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={DAY_PERIODS}
        chip={{
          avgCost: 11.2,
          source: 'estimated_from_kline',
          mainForceDesc: '筹码成本与获利比例变化平稳，主力动向中性',
        }}
      />,
    );
    await flush();

    const note = screen.getByTestId('chip-data-note');
    expect(note.textContent).toContain('本地估算');
    expect(note.className).not.toContain('text-amber-500');
  });

  it('预测模式下不输出筹码提示行', async () => {
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={[]}
        historicalData={[]}
        predictedData={[]}
        chip={{
          avgCost: 11.2,
          source: 'estimated_from_kline',
          mainForceDesc: '仅 9 根日线，样本偏少、估算精度有限',
        }}
      />,
    );
    await flush();

    expect(screen.queryByTestId('chip-data-note')).not.toBeInTheDocument();
  });

  it('十字光标悬浮展示tooltip，点击触发注解跳转', async () => {
    const onAnnotationClick = vi.fn();
    render(
      <MultiPeriodKLineChart
        stockCode="600519"
        periods={DAY_PERIODS}
        onAnnotationClick={onAnnotationClick}
      />,
    );
    await flush();

    const mainChart = charts[0];
    const handler = mainChart.subscribeCrosshairMove.mock.calls[0][0];

    act(() => {
      handler({ point: { x: 1, y: 1 }, time: '2026-04-28', seriesData: new Map() });
    });
    // 大阳线 bar：close 13.20
    expect(screen.getByText('13.20')).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText('点击查看详情'));
    expect(onAnnotationClick).toHaveBeenCalledWith(101);

    act(() => {
      handler({ point: undefined, time: undefined, seriesData: new Map() });
    });
    expect(screen.queryByLabelText('点击查看详情')).not.toBeInTheDocument();
  });

  it('数值时间戳与对象时间戳的十字光标解析', async () => {
    render(<MultiPeriodKLineChart stockCode="600519" periods={[{ ...DAY_PERIODS[2] }]} activePeriod="1min" />);
    await flush();
    const mainChart = charts[0];
    const handler = mainChart.subscribeCrosshairMove.mock.calls[0][0];

    // 数值时间戳（UTC 对应 09:31）
    act(() => {
      handler({ point: { x: 1, y: 1 }, time: new Date('2026-06-01T09:31:00Z').getTime() / 1000 as any, seriesData: new Map() });
    });
    expect(screen.getByLabelText('点击查看详情')).toBeInTheDocument();

    // 对象时间戳（匹配 09:32 bar）
    act(() => {
      handler({ point: { x: 1, y: 1 }, time: { year: 2026, month: 6, day: 1 } as any, seriesData: new Map() });
    });
    expect(screen.getByLabelText('点击查看详情')).toBeInTheDocument();
  });

  it('实时行情合并到最后一根K线并更新成交量副图', async () => {
    const { rerender } = render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} />);
    await flush();

    // 首次渲染后切换行情对象 → 实时合并 effect 重新执行
    quoteRef.value = {
      price: 13.5,
      changePct: 2.1,
      volumeRatio: 1.8,
      volume: 320000,
      updatedAt: '2026-04-28T14:00:00',
    };
    rerender(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} />);
    await flush();

    const candleSeries = seriesList.find((s) => s.update.mock.calls.length > 0);
    expect(candleSeries).toBeDefined();
    // 成交量副图 series 也收到 update
    const volSeries = seriesList.find((s) => s.update.mock.calls.some((c: any) => c[0]?.value === 320000));
    expect(volSeries).toBeDefined();
  });

  it('成交量时间轴同步订阅', async () => {
    render(<MultiPeriodKLineChart stockCode="600519" periods={DAY_PERIODS} />);
    await flush();

    const mainChart = charts[0];
    const volChart = charts[1];
    const handler = mainChart.timeScale().subscribeVisibleLogicalRangeChange.mock.calls.at(-1)?.[0];
    expect(handler).toBeDefined();
    act(() => {
      handler({ from: 0, to: 20 });
    });
    expect(volChart.timeScale().setVisibleLogicalRange).toHaveBeenCalledWith({ from: 0, to: 20 });
  });
});
