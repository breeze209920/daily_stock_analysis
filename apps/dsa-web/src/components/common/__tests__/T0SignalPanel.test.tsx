import { render, screen, fireEvent } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { T0SignalPanel } from '../T0SignalPanel';
import {
  DEFAULT_T0_SIGNAL_PARAMS,
  type T0TradeSignal,
  type T0BacktestResult,
  type T0LiveStatus,
} from '../../../utils/intradayT0Signals';

const BUY_SIG: T0TradeSignal = {
  time: 1784283900,
  dateKey: '2026-08-14',
  type: 'BUY',
  score: 8,
  price: 10.25,
  vwap: 10.3,
  indicators: { rsi: 25, macdHist: -0.1, macdHistPrev: -0.2, vwap: 10.3, dayPosPct: 20, volRatio: 1.6, changePct: 0.4 },
  reasons: ['RSI6 25.0 超卖回升', '低点不再创新低', '放量 量比1.6'],
};

const SELL_SIG: T0TradeSignal = {
  time: 1784284320,
  dateKey: '2026-08-14',
  type: 'SELL',
  score: 7,
  price: 10.8,
  vwap: 10.7,
  indicators: { rsi: 75, macdHist: 0.15, macdHistPrev: 0.2, vwap: 10.7, dayPosPct: 80, volRatio: 1.9, changePct: -0.3 },
  reasons: ['RSI6 75.0 超买回落', '高点不创新高', '放量滞涨 量比1.9'],
};

const BACKTEST: T0BacktestResult = {
  buy: { count: 12, winRate: 75, avgReturnPct: 0.42, bestPct: 1.2, worstPct: -0.6 },
  sell: { count: 9, winRate: 66.7, avgReturnPct: 0.31, bestPct: 1.0, worstPct: -0.5 },
  total: { count: 21, winRate: 71.4, avgReturnPct: 0.37, bestPct: 1.2, worstPct: -0.6 },
  forwardBars: 5,
  days: 2,
  dayKeys: ['2026-08-13', '2026-08-14'],
};

describe('T0SignalPanel', () => {
  it('渲染最新信号、依据、回测与历史信号', () => {
    render(
      <T0SignalPanel
        signals={[BUY_SIG, SELL_SIG]}
        backtest={BACKTEST}
        params={DEFAULT_T0_SIGNAL_PARAMS}
        onParamsChange={vi.fn()}
      />,
    );
    expect(screen.getByText('分时做T信号')).toBeInTheDocument();
    // 最新信号为 SELL（S卖）
    expect(screen.getByText('S卖')).toBeInTheDocument();
    // 历史列表包含 BUY 信号（B 8分）
    expect(screen.getByText(/B 8分/)).toBeInTheDocument();
    // BUY 信号依据在历史条目 tooltip（aria-label）中
    expect(screen.getByLabelText(/RSI6 25.0 超卖回升/)).toBeInTheDocument();
    expect(screen.getByText(/胜率75%/)).toBeInTheDocument();
    expect(screen.getByText(/近2日/)).toBeInTheDocument();
  });

  it('参数面板可展开并提交修改', () => {
    const onParamsChange = vi.fn();
    render(
      <T0SignalPanel
        signals={[]}
        backtest={null}
        params={DEFAULT_T0_SIGNAL_PARAMS}
        onParamsChange={onParamsChange}
      />,
    );
    fireEvent.click(screen.getByText('参数'));
    expect(screen.getByText('RSI周期')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('RSI周期'), { target: { value: '8' } });
    expect(onParamsChange).toHaveBeenCalledWith(expect.objectContaining({ rsiPeriod: 8 }));
  });

  it('渲染实时动态状态（可低吸 B）与依据', () => {
    const live: T0LiveStatus = {
      action: 'B',
      score: 8,
      price: 10.25,
      reasons: ['日内低位区间 20%', 'RSI6 25.0 超卖回升'],
      refPrice: 10.1,
      refLabel: '日内支撑',
      dayPosPct: 20,
      dayLow: 9.9,
      dayHigh: 10.4,
      vwap: 10.2,
    };
    render(
      <T0SignalPanel
        signals={[]}
        backtest={null}
        params={DEFAULT_T0_SIGNAL_PARAMS}
        onParamsChange={vi.fn()}
        liveStatus={live}
      />,
    );
    expect(screen.getByText(/可低吸 B 8分/)).toBeInTheDocument();
    expect(screen.getByText('当前可操作：低吸（B）')).toBeInTheDocument();
    expect(screen.getByText(/日内支撑 10.10/)).toBeInTheDocument();
    expect(screen.getByText('日内低位区间 20%')).toBeInTheDocument();
  });

  it('渲染预测K线点位（预B）与距现价百分比', () => {
    const predSig: T0TradeSignal = {
      ...BUY_SIG,
      time: '2026-08-17',
      dateKey: '2026-08-17',
      price: 10.5,
      isPredicted: true,
    };
    render(
      <T0SignalPanel
        signals={[]}
        backtest={null}
        params={DEFAULT_T0_SIGNAL_PARAMS}
        onParamsChange={vi.fn()}
        predictedSignals={[predSig]}
        quotePrice={10.0}
        alertEnabled={false}
        onToggleAlert={vi.fn()}
      />,
    );
    expect(screen.getByText('预测点位')).toBeInTheDocument();
    expect(screen.getByText(/预B 2026-08-17 10.50元 8分/)).toBeInTheDocument();
    expect(screen.getByText(/↑5.00%/)).toBeInTheDocument();
  });

  it('到价提醒开关可切换', () => {
    const onToggle = vi.fn();
    render(
      <T0SignalPanel
        signals={[]}
        backtest={null}
        params={DEFAULT_T0_SIGNAL_PARAMS}
        onParamsChange={vi.fn()}
        alertEnabled={false}
        onToggleAlert={onToggle}
      />,
    );
    fireEvent.click(screen.getByText('到价提醒'));
    expect(onToggle).toHaveBeenCalledWith(true);
  });
});
