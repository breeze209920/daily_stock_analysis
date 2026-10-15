import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { NextDayMarketForecast } from '../NextDayMarketForecast';
import type { NextDayForecast } from '../../../api/weather';

const forecast = (over: Partial<NextDayForecast> = {}): NextDayForecast => ({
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
  index: {
    symbol: 'sh000001',
    name: '上证指数',
    close: 3767.23,
    change_pct: -0.88,
    trend_label: '震荡整理',
    signal_score: 46,
    as_of: '2026-10-15T08:21:23',
  },
  volatility: {
    status: 'ok',
    band_pct: 0.791,
    drift_pct: -0.138,
    range_pct: 1.581,
    anchor_close: 3767.23,
    points: { pred_low: 3732.24, pred_close: 3762.02, pred_high: 3791.81 },
    amplitude_pct20: 1.074,
    sigma_market_pct: 1.24,
    volatility_regime: '低',
    evidence: ['指数 20 日均振幅 1.07% → 次日区间半宽 0.79%'],
  },
  volume: {
    status: 'ok',
    regime: '缩量',
    ratio_3d_5d: 0.949,
    recent_amount_yi: 15500.3,
    previous_amount_yi: 16332.6,
    expected_change_pct: -3.06,
    evidence: ['近 3 日均额 15500 亿 / 前 5 日均额 16333 亿（0.95×，缩量）'],
  },
  capital_flow: { status: 'partial', label: '中性', evidence: ['北向资金净流入 -0.5 亿'] },
  sentiment: { status: 'ok', label: '情绪偏冷', evidence: ['赚钱效应 2/10', '炸板率 60.6%'] },
  dimensions: [
    {
      key: 'trend',
      label: '指数技术面',
      score: -0.12,
      weight: 0.24,
      contribution: -0.0288,
      status: 'ok',
      source: '大盘复盘（market_review_analyses）',
      as_of: '2026-10-15T08:21:23',
      evidence: ['上证指数 收 3767.23（-0.88%）', '技术面评分 46/100'],
    },
    {
      key: 'sentiment',
      label: '情绪指标',
      score: -0.79,
      weight: 0.16,
      contribution: -0.1264,
      status: 'ok',
      source: '短复盘（short_term_review）',
      as_of: '2026-10-15T11:47:59',
      evidence: ['赚钱效应 2/10（弱赚钱效应）'],
    },
    {
      key: 'global',
      label: '外围市场',
      score: null,
      weight: 0,
      contribution: 0,
      status: 'missing',
      source: '盘前研判（pre_market_analyses）',
      as_of: null,
      evidence: ['盘前全球综合评分缺失'],
    },
  ],
  data_support: {
    available_dimensions: 6,
    total_dimensions: 7,
    completeness: 0.8571,
    missing_dimensions: ['外围市场'],
    missing_keys: ['global'],
    dimension_sources: {},
    notes: ['预测口径：数据基准日之后的第一个交易日即为今日，属当日盘中口径'],
  },
  explain: {
    summary: '综合分 -0.39（偏空，置信高）：上涨 4% / 震荡 39% / 下跌 57%',
    reasons: ['情绪指标 -0.79（权重 0.16，贡献 -0.126）：赚钱效应 2/10（弱赚钱效应）'],
    risks: ['数据缺失维度：外围市场（已从权重中剔除）'],
  },
  disclaimer: '预测基于历史统计与规则模型，仅用于研究与复盘参考，不构成投资建议。',
  ...over,
});

describe('NextDayMarketForecast', () => {
  it('renders direction, probabilities, range and the five evidence chips', () => {
    render(<NextDayMarketForecast forecast={forecast()} />);

    expect(screen.getByText('次日预报 2026-10-15')).toBeInTheDocument();
    expect(screen.getByText('方向 偏空')).toBeInTheDocument();
    // 综合分直接可见（原先只在 hover title 里），带符号两位小数
    expect(screen.getByTestId('composite-score')).toHaveTextContent('综合分 -0.39');
    // 概率保留 1 位小数：整数会把 4.25/38.76/56.99 压成不可比的粗粒度
    expect(screen.getByText('4.3% / 38.8% / 57.0%')).toBeInTheDocument();
    expect(screen.getByLabelText('上涨 4.3% / 横盘 38.8% / 下跌 57.0%')).toBeInTheDocument();
    expect(screen.getByText('3732.24 ~ 3791.81')).toBeInTheDocument();
    expect(screen.getByText('量能 缩量 -3.1%')).toBeInTheDocument();
    expect(screen.getByText('资金 中性')).toBeInTheDocument();
    expect(screen.getByText('情绪 偏冷')).toBeInTheDocument();
    expect(screen.getByText('6/7')).toBeInTheDocument();
  });

  it('依据区默认展开，可手动收起再展开', () => {
    render(<NextDayMarketForecast forecast={forecast()} />);

    // 默认就是展开的：各维度依据是这张卡片的主要信息
    const panel = screen.getByTestId('next-day-forecast-evidence');
    expect(panel).toHaveTextContent('综合分 -0.39');
    expect(panel).toHaveTextContent('指数技术面');
    expect(panel).toHaveTextContent('上证指数 收 3767.23（-0.88%）');
    expect(panel).toHaveTextContent('数据缺失维度：外围市场（已从权重中剔除）');
    expect(panel).toHaveTextContent('数据基准日 2026-10-14');
    expect(panel).not.toHaveTextContent('盘前全球综合评分缺失');

    fireEvent.click(screen.getByLabelText('收起预报依据'));
    expect(screen.queryByTestId('next-day-forecast-evidence')).toBeNull();

    fireEvent.click(screen.getByLabelText('展开预报依据'));
    expect(screen.getByTestId('next-day-forecast-evidence')).toBeInTheDocument();
  });

  it('renders an explicit degraded state without a probability bar', () => {
    render(
      <NextDayMarketForecast
        forecast={forecast({
          status: 'insufficient_data',
          direction: {
            label: 'unknown',
            label_cn: '数据不足',
            composite_score: null,
            confidence: '低',
            confidence_score: 0,
            probabilities: { up: null, flat: null, down: null },
          },
          volatility: { status: 'missing', evidence: [] },
          data_support: {
            available_dimensions: 0,
            total_dimensions: 7,
            completeness: 0,
            missing_dimensions: ['指数技术面', '市场宽度', '资金流向'],
            missing_keys: ['trend', 'breadth', 'capital'],
            dimension_sources: {},
            notes: [],
          },
        })}
      />,
    );

    expect(screen.getByTestId('next-day-forecast')).toHaveAttribute('data-status', 'insufficient_data');
    expect(screen.getByText('数据不足：缺少 指数技术面、市场宽度、资金流向')).toBeInTheDocument();
    expect(screen.queryByText('方向 待定')).toBeNull();
    expect(screen.getByText('0/7')).toBeInTheDocument();
  });

  it('falls back to a placeholder when the forecast is unavailable', () => {
    render(<NextDayMarketForecast forecast={null} />);
    expect(screen.getByText('次日预报暂不可用')).toBeInTheDocument();
  });
});
