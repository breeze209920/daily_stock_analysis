import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MarketWeatherRadar } from '../MarketWeatherRadar';
import type { MarketWeather } from '../../../api/weather';

const { getWeatherMock, getNextDayForecastMock, forecastMock, clearCacheMock } = vi.hoisted(() => ({
  getWeatherMock: vi.fn(),
  getNextDayForecastMock: vi.fn(),
  forecastMock: vi.fn(),
  clearCacheMock: vi.fn(),
}));

vi.mock('../../../api/weather', () => ({
  weatherApi: { getCurrentWeather: getWeatherMock, getNextDayForecast: getNextDayForecastMock },
}));

vi.mock('../../../api/analysis', () => ({
  analysisApi: { forecast: forecastMock },
}));

vi.mock('../../../api/system', () => ({
  systemApi: { clearCache: clearCacheMock },
}));

vi.mock('../../i18n/UiLanguageToggle', () => ({
  UiLanguageToggle: () => null,
}));

vi.mock('../../theme/ThemeToggle', () => ({
  ThemeToggle: () => null,
}));

const weather = (over: Partial<MarketWeather> = {}): MarketWeather => ({
  status: 'sunny',
  description: '今日市场情绪偏暖',
  temperature: 25,
  factors: { up_down_ratio: 2.1, net_inflow: '+120亿' },
  selected_stocks: [
    { code: '600519', name: '贵州茅台', price: 1800, change_pct: 2.5, change_amount: 44.0, type: 'top' },
    { code: '000001', name: '平安银行', price: 12.3, change_pct: -1.0, change_amount: -0.12, type: 'favorite' },
  ],
  ...over,
});

describe('MarketWeatherRadar', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.useFakeTimers();
    clearCacheMock.mockResolvedValue(undefined);
    getWeatherMock.mockResolvedValue(weather());
    getNextDayForecastMock.mockResolvedValue({
      schema_version: 'market-weather-forecast-v1',
      status: 'ok',
      as_of: '2026-10-15T12:00:00',
      anchor_trade_date: '2026-10-14',
      target_trade_date: '2026-10-15',
      target_status: 'in_progress',
      target_note: '数据基准日 2026-10-14（已收盘）→ 预测 2026-10-15',
      direction: {
        label: 'down',
        label_cn: '偏空',
        composite_score: -0.3882,
        confidence: '高',
        confidence_score: 1,
        probabilities: { up: 0.0425, flat: 0.3876, down: 0.5699 },
      },
      index: { symbol: 'sh000001', name: '上证指数', close: 3767.23, change_pct: -0.88, trend_label: '震荡整理', signal_score: 46, as_of: '2026-10-15T08:21:23' },
      volatility: {
        status: 'ok',
        range_pct: 1.581,
        points: { pred_low: 3732.24, pred_close: 3762.02, pred_high: 3791.81 },
        amplitude_pct20: 1.074,
        evidence: ['指数 20 日均振幅 1.07%'],
      },
      volume: { status: 'ok', regime: '缩量', ratio_3d_5d: 0.949, recent_amount_yi: 15500.3, previous_amount_yi: 16332.6, expected_change_pct: -3.06, evidence: ['近 3 日均额 15500 亿'] },
      capital_flow: { status: 'partial', label: '中性', evidence: ['北向资金净流入 -0.5 亿'] },
      sentiment: { status: 'ok', label: '情绪偏冷', evidence: ['赚钱效应 2/10'] },
      dimensions: [],
      data_support: { available_dimensions: 7, total_dimensions: 7, completeness: 1, missing_dimensions: [], missing_keys: [], dimension_sources: {}, notes: [] },
      explain: { summary: '综合分 -0.39（偏空，置信高）', reasons: [], risks: [] },
      disclaimer: '预测基于历史统计与规则模型，仅用于研究与复盘参考，不构成投资建议。',
    });
    forecastMock.mockResolvedValue({
      success: true,
      summary: { lastClose: 3500, predFinalClose: 3560, predChangePct: 1.71, predMaxClose: 3580, predMinClose: 3520, upDays: 2, downDays: 1, upRatio: 0.66 },
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('renders sentiment labels and text by score band', async () => {
    getWeatherMock.mockRejectedValue(new Error('no weather'));
    const { rerender } = render(<MarketWeatherRadar score={70} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByText('乐观')).toBeInTheDocument();
    expect(screen.getByText('市场情绪偏向乐观，适合持股或寻找机会')).toBeInTheDocument();

    rerender(<MarketWeatherRadar score={85} />);
    expect(screen.getByText('市场极度乐观，注意高位风险')).toBeInTheDocument();

    rerender(<MarketWeatherRadar score={20} />);
    expect(screen.getByText('悲观')).toBeInTheDocument();
    expect(screen.getByText('市场极度悲观，可关注超跌反弹')).toBeInTheDocument();

    rerender(<MarketWeatherRadar score={30} />);
    expect(screen.getByText('市场情绪低迷，建议防守为主')).toBeInTheDocument();

    rerender(<MarketWeatherRadar score={50} />);
    expect(screen.getAllByText('中性').length).toBeGreaterThan(0);
    expect(screen.getByText('市场震荡，观望情绪浓厚')).toBeInTheDocument();
  });

  it('renders trend direction labels', async () => {
    getWeatherMock.mockRejectedValue(new Error('no weather'));
    const { rerender } = render(<MarketWeatherRadar score={75} trend="down" />);
    expect(screen.getByText('情绪降温')).toBeInTheDocument();

    rerender(<MarketWeatherRadar score={75} trend="up" />);
    expect(screen.getByText('情绪回暖')).toBeInTheDocument();
  });

  it('renders the unknown state without a score', () => {
    render(<MarketWeatherRadar />);
    expect(screen.getByText('待分析')).toBeInTheDocument();
    expect(screen.getByText('暂无数据，请运行复盘')).toBeInTheDocument();
  });

  it('fetches weather and forecast on mount', async () => {
    render(<MarketWeatherRadar score={75} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(8000);
    });

    expect(getWeatherMock).toHaveBeenCalled();
    expect(forecastMock).toHaveBeenCalledWith(expect.objectContaining({ stockCode: 'sh000001', modelType: 'kronos-mini' }));
    expect(screen.getByText('☀️ 晴')).toBeInTheDocument();
    expect(screen.getByText('今日市场情绪偏暖')).toBeInTheDocument();
  });

  it('renders the next-day forecast strip from the weather API', async () => {
    render(<MarketWeatherRadar score={75} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(900);
    });

    expect(getNextDayForecastMock).toHaveBeenCalled();
    expect(screen.getByText('方向 偏空')).toBeInTheDocument();
    expect(screen.getByText('3732.24 ~ 3791.81')).toBeInTheDocument();
    expect(screen.getByText('情绪 偏冷')).toBeInTheDocument();
    expect(screen.getByText('7/7')).toBeInTheDocument();
  });

  it('keeps the strip in a degraded state when the forecast request fails', async () => {
    getNextDayForecastMock.mockRejectedValue(new Error('401'));
    render(<MarketWeatherRadar score={75} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    expect(screen.getByText('次日预报暂不可用')).toBeInTheDocument();
    expect(screen.getByText('☀️ 晴')).toBeInTheDocument();
  });

  it('renders the weather status variants', async () => {
    getWeatherMock.mockResolvedValue(weather({ status: 'storm', description: '暴风雨' }));
    render(<MarketWeatherRadar score={75} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByText('⛈️ 暴风雨')).toBeInTheDocument();
  });

  it('renders the AI prediction summary', async () => {
    render(<MarketWeatherRadar score={75} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(8000);
    });
    expect(screen.getByText('AI 大盘 3个交易日走势预测')).toBeInTheDocument();
    expect(screen.getByText(/预期变动: \+1\.71%/)).toBeInTheDocument();
    expect(screen.getByText(/目标: 3560\.00/)).toBeInTheDocument();
  });

  it('refreshes weather and forecast from the refresh button', async () => {
    render(<MarketWeatherRadar score={75} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    getWeatherMock.mockClear();
    forecastMock.mockClear();

    fireEvent.click(screen.getByLabelText('刷新大盘天气'));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(getWeatherMock).toHaveBeenCalled();
    expect(forecastMock).toHaveBeenCalled();
  });

it('shows the visibility toggle with mode labels', () => {
    const onToggle = vi.fn();
    render(<MarketWeatherRadar score={75} visibilityMode="pinned-open" onToggleVisibility={onToggle} />);
    fireEvent.click(screen.getByLabelText('已固定显示（点击恢复智能跟随）'));
    expect(onToggle).toHaveBeenCalled();
  });

  it('handles weather fetch failures gracefully', async () => {
    getWeatherMock.mockRejectedValue(new Error('net'));
    render(<MarketWeatherRadar score={70} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByText('市场情绪偏向乐观，适合持股或寻找机会')).toBeInTheDocument();
  });

  it('clears system cache before refreshing weather', async () => {
    render(<MarketWeatherRadar score={75} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    clearCacheMock.mockClear();
    getWeatherMock.mockClear();

    fireEvent.click(screen.getByLabelText('刷新大盘天气'));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(600);
    });

    expect(clearCacheMock).toHaveBeenCalled();
    expect(getWeatherMock).toHaveBeenCalled();
  });

  it('triggers cache-clearing refresh when refreshKey changes', async () => {
    const { rerender } = render(<MarketWeatherRadar score={75} refreshKey={0} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    clearCacheMock.mockClear();
    getWeatherMock.mockClear();

    rerender(<MarketWeatherRadar score={75} refreshKey={1} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(600);
    });

    expect(clearCacheMock).toHaveBeenCalled();
    expect(getWeatherMock).toHaveBeenCalled();
  });

  it('renders weather modules with accurate values and expandable details', async () => {
    getWeatherMock.mockResolvedValue(weather({
      status: 'storm',
      description: '国内外共振承压，恐慌情绪蔓延建议防守',
      temperature: 56,
      factors: { up_down_ratio: 2.1, net_inflow: '-32亿' },
      global_context: {
        global_score: -1.2,
        risk_posture: 'risk_off',
        posture_label: '外围偏空',
        drivers: [{ name: '纳斯达克', code: 'IXIC', change_pct: -1.5 }],
        transmission_summary: '纳指走弱压制科技成长',
      },
      pool: {
        hit: 'fresh',
        ttl_seconds: 60,
        age_seconds: 12,
        data_ts: '2026-10-29T10:05:00',
        updated_at: '2026-10-29T10:05:00',
        source: 'scheduler',
        refreshed: false,
      },
    }));

    render(<MarketWeatherRadar score={75} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(900);
    });

    // 温度 / 湿度 / 风力 / 预警：数值与后端字段一一对应，不做二次换算
    expect(screen.getByText('56°')).toBeInTheDocument();
    expect(screen.getByText('2.10')).toBeInTheDocument();
    expect(screen.getByText('-32亿')).toBeInTheDocument();
    expect(screen.getByText('2 条')).toBeInTheDocument();
    expect(screen.getByText(/更新 10:05/)).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText('展开天气详情'));
    const details = screen.getByTestId('market-weather-details');
    expect(details).toHaveTextContent('每 10 分钟自动刷新');
    expect(details).toHaveTextContent('纳斯达克 -1.50%');
    expect(details).toHaveTextContent('纳指走弱压制科技成长');
    expect(details).toHaveTextContent('天气：暴风雨');

    fireEvent.click(screen.getByLabelText('收起天气详情'));
    expect(screen.queryByTestId('market-weather-details')).toBeNull();
  });

  it('auto refreshes the weather bulletin every 10 minutes', async () => {
    render(<MarketWeatherRadar score={75} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    getWeatherMock.mockClear();
    getNextDayForecastMock.mockClear();
    forecastMock.mockClear();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10 * 60 * 1000);
    });

    expect(getWeatherMock).toHaveBeenCalled();
    expect(getNextDayForecastMock).toHaveBeenCalled();
    expect(forecastMock).toHaveBeenCalled();
  });
});
