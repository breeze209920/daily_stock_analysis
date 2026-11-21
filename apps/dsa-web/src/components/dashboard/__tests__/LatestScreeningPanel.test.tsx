import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { SWRConfig } from 'swr';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LatestScreeningPanel } from '../LatestScreeningPanel';

const { latestTaskMock, trackedMock, addTrackedMock, analyzeMock, getEngineSignalsMock } = vi.hoisted(() => ({
  latestTaskMock: vi.fn(),
  trackedMock: vi.fn(),
  addTrackedMock: vi.fn(),
  analyzeMock: vi.fn(),
  getEngineSignalsMock: vi.fn(),
}));

vi.mock('../../../api/screening', async () => {
  const actual = await vi.importActual<typeof import('../../../api/screening')>('../../../api/screening');
  return {
    ...actual,
    screeningApi: {
      ...actual.screeningApi,
      getLatestTask: latestTaskMock,
    },
  };
});

vi.mock('../../../api/trackedPredictions', () => ({
  trackedPredictionsApi: {
    getTrackedPredictions: trackedMock,
    addTrackedPrediction: addTrackedMock,
  },
}));

vi.mock('../../../api/analysis', async () => {
  const actual = await vi.importActual<typeof import('../../../api/analysis')>('../../../api/analysis');
  return {
    ...actual,
    analysisApi: {
      ...actual.analysisApi,
      analyzeAsync: analyzeMock,
    },
  };
});

vi.mock('../../../api/stocks', () => ({
  stocksApi: { getEngineSignals: getEngineSignalsMock },
}));

const completedTask = {
  _id: 'task-1',
  status: 'completed' as const,
  created_at: '2026-08-04T10:00:00Z',
  model_type: 'gpt-4o',
  weather: { status: 'sunny', description: '晴天' },
  price_min: 5,
  price_max: 50,
  final_stocks: [
    {
      code: '600519',
      name: '贵州茅台',
      score: 92.5,
      stars: 5,
      reason: '核心优选',
      short_term: '偏强',
      mid_term: '强势',
      long_term: '稳健',
      risk: '低',
      advice: '重点关注',
      price: 1520.5,
      change_pct: 1.23,
    },
    {
      code: '000858',
      name: '五粮液',
      score: 88,
      stars: 4,
      reason: '基本面稳健',
      short_term: '震荡',
      mid_term: '偏强',
      long_term: '稳健',
      risk: '中',
      advice: '逢低关注',
      price: 135.2,
      change_pct: -0.5,
    },
    {
      code: '300750',
      name: '宁德时代',
      score: 85,
      stars: 4,
      reason: '景气赛道',
      short_term: '偏强',
      mid_term: '强势',
      long_term: '高成长',
      risk: '中',
      advice: '持有',
      price: 210.0,
      change_pct: 2.1,
    },
  ],
};

const renderPanel = (props: Partial<React.ComponentProps<typeof LatestScreeningPanel>> = {}) =>
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter>
        <LatestScreeningPanel onSelectStock={vi.fn()} {...props} />
      </MemoryRouter>
    </SWRConfig>,
  );

describe('LatestScreeningPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    latestTaskMock.mockResolvedValue(completedTask);
    trackedMock.mockResolvedValue([]);
    addTrackedMock.mockResolvedValue({});
    analyzeMock.mockResolvedValue({ taskId: 'batch-1', status: 'pending' });
    getEngineSignalsMock.mockResolvedValue({
      items: [
        { stock_code: '600519', available: true, score: 72, bias: '看多', action_label: '强买' },
        { stock_code: '000858', available: true, score: 34, bias: '看空', action_label: '卖出' },
      ],
    });
  });

  it('renders real stock names, scores and price conditions from the latest completed task', async () => {
    renderPanel();

    expect(await screen.findByTestId('latest-screening-panel')).toBeInTheDocument();
    expect(screen.getByText('最新选股成果')).toBeInTheDocument();
    expect(screen.getByText('贵州茅台')).toBeInTheDocument();
    expect(screen.getByText('五粮液')).toBeInTheDocument();
    expect(screen.getByText('宁德时代')).toBeInTheDocument();
    expect(screen.getByText('92.5')).toBeInTheDocument();
    expect(screen.getByText('💰 5.00 - 50.00 元')).toBeInTheDocument();
    expect(screen.getByText(/晴天/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '一键留存 3 只' })).toBeInTheDocument();
    // K线引擎评分列：贵州茅台 72（看多） / 五粮液 34（看空）
    expect(await screen.findByText('72')).toBeInTheDocument();
    expect(screen.getByText('34')).toBeInTheDocument();
  });

  it('「引擎优先」开关按引擎评分降序排列股票', async () => {
    // 引擎评分：五粮液 95 > 贵州茅台 60 > 宁德时代 40（与选股原始顺序 茅台→五粮液→宁德 不同）
    getEngineSignalsMock.mockResolvedValue({
      items: [
        { stock_code: '000858', available: true, score: 95, bias: '看多', action_label: '强买' },
        { stock_code: '600519', available: true, score: 60, bias: '中性', action_label: '中性' },
        { stock_code: '300750', available: true, score: 40, bias: '看空', action_label: '减仓' },
      ],
    });
    renderPanel();
    await screen.findByTestId('latest-screening-panel');
    // 等引擎信号加载（评分徽标 95 出现），再点「引擎优先」
    expect(await screen.findByText('95')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /引擎优先/ }));
    const idx = (name: string) =>
      screen.getAllByRole('button').findIndex((b) => (b.textContent || '').includes(name));
    await waitFor(() => {
      // 排序后：五粮液(95) → 贵州茅台(60) → 宁德时代(40)
      expect(idx('五粮液')).toBeGreaterThanOrEqual(0);
      expect(idx('五粮液')).toBeLessThan(idx('贵州茅台'));
      expect(idx('贵州茅台')).toBeLessThan(idx('宁德时代'));
    });
  });

  it('最新任务没有产出时给出空态说明，而不是静默空白', async () => {
    latestTaskMock.mockResolvedValue({ _id: 'task-2', status: 'processing' });
    renderPanel();

    await waitFor(() => expect(latestTaskMock).toHaveBeenCalled());
    await waitFor(() => {
      expect(screen.getByTestId('latest-screening-empty')).toBeInTheDocument();
    });
    // 空态要写清原因与出口：状态标签 + 进入选股页
    expect(screen.getByTestId('latest-screening-empty').textContent).toContain('执行中');
    expect(screen.getByTestId('latest-screening-empty').textContent).toContain('还在执行中');
    expect(screen.getByRole('button', { name: /进入选股页/ })).toBeInTheDocument();
    expect(screen.queryByTestId('latest-screening-panel')).not.toBeInTheDocument();
  });

  it('失败任务在空态里带出报错原文（可诊断）', async () => {
    latestTaskMock.mockResolvedValue({
      _id: 'task-3',
      status: 'failed',
      updated_at: '2026-09-29T01:46:02Z',
      error: '服务（dsa-api）在筛选执行期间重启，任务已中断，请重新发起筛选。',
    });
    renderPanel();

    await waitFor(() => expect(latestTaskMock).toHaveBeenCalled());
    const empty = await screen.findByTestId('latest-screening-empty');
    expect(empty.textContent).toContain('执行失败');
    expect(empty.textContent).toContain('在筛选执行期间重启');
  });

  it('不在「选股成果」TAB 上时不占任何空间（visible=false）', async () => {
    latestTaskMock.mockResolvedValue({ _id: 'task-4', status: 'failed' });
    renderPanel({ visible: false });

    await waitFor(() => expect(latestTaskMock).toHaveBeenCalled());
    await waitFor(() => {
      expect(screen.queryByTestId('latest-screening-empty')).not.toBeInTheDocument();
      expect(screen.queryByTestId('latest-screening-panel')).not.toBeInTheDocument();
    });
  });

  it('tracks only untracked stocks and reports the count', async () => {
    trackedMock.mockResolvedValue([
      { id: 1, code: '600519', name: '贵州茅台' },
    ]);
    renderPanel();

    await screen.findByTestId('latest-screening-panel');
    const trackButton = screen.getByRole('button', { name: '一键留存 2 只' });
    fireEvent.click(trackButton);

    await waitFor(() => {
      expect(addTrackedMock).toHaveBeenCalledTimes(2);
    });
    expect(addTrackedMock).toHaveBeenCalledWith(
      expect.objectContaining({ code: '000858', name: '五粮液' }),
    );
    expect(await screen.findByText('已留存 2 只标的到个股栏')).toBeInTheDocument();
  });

  it('renders direction tag and passes it when tracking', async () => {
    latestTaskMock.mockResolvedValue({
      ...completedTask,
      direction: 'yaogu',
      final_stocks: [completedTask.final_stocks[0]],
    });
    trackedMock.mockResolvedValue([]);
    renderPanel();

    await screen.findByTestId('latest-screening-panel');
    expect(screen.getByText('妖股')).toBeInTheDocument();
    const trackButton = screen.getByRole('button', { name: '一键留存 1 只' });
    fireEvent.click(trackButton);
    await waitFor(() => {
      expect(addTrackedMock).toHaveBeenCalledWith(
        expect.objectContaining({ code: '600519', screeningTag: '妖股' }),
      );
    });
  });

  it('submits batch deep analysis for the top 10 stocks', async () => {
    renderPanel();

    await screen.findByTestId('latest-screening-panel');
    fireEvent.click(screen.getByRole('button', { name: '批量深度分析' }));

    await waitFor(() => {
      expect(analyzeMock).toHaveBeenCalledWith({
        stockCodes: ['600519', '000858', '300750'],
        analysisPhase: 'auto',
        notify: true,
      });
    });
  });

  it('forwards stock row clicks to the parent handler', async () => {
    const onSelectStock = vi.fn();
    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <MemoryRouter>
          <LatestScreeningPanel onSelectStock={onSelectStock} />
        </MemoryRouter>
      </SWRConfig>,
    );

    await screen.findByTestId('latest-screening-panel');
    fireEvent.click(screen.getByText('贵州茅台'));
    expect(onSelectStock).toHaveBeenCalledWith('600519');
  });

  it('renders a visibility toggle and calls back when clicked', async () => {
    const onToggleVisibility = vi.fn();
    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <MemoryRouter>
          <LatestScreeningPanel visibilityMode="pinned-open" onToggleVisibility={onToggleVisibility} />
        </MemoryRouter>
      </SWRConfig>,
    );

    await screen.findByTestId('latest-screening-panel');
    const toggle = screen.getByRole('button', { name: /已固定显示/ });
    expect(toggle).toBeInTheDocument();
    fireEvent.click(toggle);
    expect(onToggleVisibility).toHaveBeenCalledTimes(1);
  });
});
