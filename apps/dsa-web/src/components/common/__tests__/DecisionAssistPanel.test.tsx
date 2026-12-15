/**
 * 交易决策辅助面板用例：长短线模式切换、诚实性降级（abstain/非 actionable
 * 不显示买入倾向）、概率展示、免责声明、开关关闭零请求。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { NextDayLiveMonitor } from '../NextDayLiveMonitor';
import type { DecisionAssist, JiayiLiveMonitorItem } from '../../../api/jiayiScore';

const { liveMock, klineMock, assistMock } = vi.hoisted(() => ({
  liveMock: vi.fn(), klineMock: vi.fn(), assistMock: vi.fn(),
}));

vi.mock('../../../api/jiayiScore', () => ({
  jiayiScoreApi: { getLiveMonitor: liveMock, getDecisionAssist: assistMock },
}));
vi.mock('../../../api/kline', () => ({
  klineApi: { getMultiPeriodKLine: klineMock },
}));

const baseAssist = (over: Partial<DecisionAssist> = {}): DecisionAssist => ({
  available: true,
  code: '600519',
  mode: 'short',
  horizonDays: 2,
  asOf: '2026-12-15',
  basePrice: 1500,
  target: { open: 1501, high: 1530, low: 1485, close: 1512, changePct: 0.8, dateHint: '2026-12-15' },
  t1: null,
  holding: null,
  upProbability: 0.53,
  directionLabel: '偏多',
  actionable: true,
  abstain: false,
  upsidePct: 2.0,
  downsidePct: -1.0,
  closeChangePct: 0.8,
  rewardRiskRatio: 2.0,
  feasibility: 'watch',
  feasibilityCn: '统计上略占优，可列入观察（非买入指令）',
  reasons: ['价格处于低位/超跌状态：该状态两段方向命中率稳定在 55% 左右'],
  confidence: { level: '中', score: 0.6 },
  method: 'iterative-two-step-t2',
  factors: null,
  disclaimer: '本结果为历史行情与技术因子的统计参考，非投资建议，不预测也不会保证收益。',
  ...over,
});

const liveItem: JiayiLiveMonitorItem = {
  stockCode: '600519',
  stockName: '贵州茅台',
  prediction: { open: 1500, high: 1520, low: 1480, close: 1510 },
  predictionTradeDate: '2026-12-12',
  monitor: {
    predictionStatus: 'ok',
    predictionTargetDate: '2026-12-15',
    liveAvailable: true,
    session: 'non_trading',
    isTrading: false,
    dynamic: {
      open: 1500, high: 1518, low: 1488, last: 1505, prevClose: 1495, changePct: 0.67,
      vwap: 1504, sessionProgress: 1, closeEstimate: 1505,
      closeEstimateMethod: 'closed', closeEstimateNote: null,
      tradeDate: '2026-12-15', updatedAt: '2026-12-15T15:00:00+08:00',
      staleSeconds: 0, dataSource: 'warehouse',
    },
    todayBias: undefined as never,
    compare: undefined as never,
    dynamicForecast: undefined as never,
    dynamicCompare: undefined as never,
    warnings: [],
  },
};

describe('DecisionAssistPanel', () => {
  beforeEach(() => {
    liveMock.mockReset();
    klineMock.mockReset();
    assistMock.mockReset();
    liveMock.mockResolvedValue({ items: [liveItem], missing: [], fetchedAt: null });
    klineMock.mockResolvedValue({ periods: [] });
    assistMock.mockResolvedValue(baseAssist());
  });

  it('默认展示短线 T+2 模式、上涨概率与免责声明', async () => {
    render(<NextDayLiveMonitor stockCode="600519" />);
    const panel = await screen.findByTestId('decision-assist-panel');
    expect(panel).toBeTruthy();
    expect(screen.getByTestId('decision-assist-probability').textContent).toContain('53%');
    expect(screen.getByTestId('decision-assist-feasibility').textContent).toContain('略占优');
    expect(screen.getByTestId('decision-assist-disclaimer').textContent).toContain('非投资建议');
    expect(assistMock).toHaveBeenCalledWith('600519', 'short', expect.anything());
  });

  it('切换到中长线模式触发按 long 重新取数', async () => {
    render(<NextDayLiveMonitor stockCode="600519" />);
    await screen.findByTestId('decision-assist-panel');
    fireEvent.click(screen.getByTestId('decision-assist-mode-long'));
    await waitFor(() => {
      const longCalls = assistMock.mock.calls.filter((c) => c[1] === 'long');
      expect(longCalls.length).toBeGreaterThan(0);
    });
  });

  it('abstain / 非 actionable 时如实降级，不显示买入倾向', async () => {
    assistMock.mockResolvedValue(baseAssist({
      actionable: false,
      abstain: true,
      feasibility: 'insufficient',
      feasibilityCn: '数据不足以支持明确决策',
      directionLabel: '观望',
    }));
    // 换 code 隔离 SWR 缓存（key 含 stockCode），避免命中前例缓存
    render(<NextDayLiveMonitor stockCode="600036" />);
    const badge = await screen.findByTestId('decision-assist-feasibility');
    expect(badge.textContent).toContain('数据不足');
    expect(badge.textContent).not.toContain('买入');
    expect(screen.getByTestId('decision-assist-probability').textContent).toContain('观望');
    // P11：数据不足以支持决策时，不得展示「参考空间 / 盈亏比」这类可被误读为可操作的结论
    const panel = screen.getByTestId('decision-assist-panel');
    expect(panel.textContent).not.toContain('参考空间');
    expect(panel.textContent).not.toContain('盈亏比');
  });

  it('后端不可用时给出降级文案而不是编造建议', async () => {
    assistMock.mockResolvedValue({ available: false, reason: '日线不足 2 根' });
    render(<NextDayLiveMonitor stockCode="601088" />);
    expect(await screen.findByText(/日线不足 2 根/)).toBeTruthy();
  });

  it('关闭开关时完全不请求决策辅助', async () => {
    render(<NextDayLiveMonitor stockCode="600519" enableDecisionAssist={false} />);
    await screen.findByTestId('next-day-live-monitor');
    expect(screen.queryByTestId('decision-assist-panel')).toBeNull();
    expect(assistMock).not.toHaveBeenCalled();
  });
});
