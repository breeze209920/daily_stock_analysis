import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { SimFollowPanel } from '../SimFollowPanel';

const { listFollowPlansMock, followPlanMock, cancelFollowPlanMock, deleteFollowPlanMock, clearFollowPlansMock } =
  vi.hoisted(() => ({
    listFollowPlansMock: vi.fn(),
    followPlanMock: vi.fn(),
    cancelFollowPlanMock: vi.fn(),
    deleteFollowPlanMock: vi.fn(),
    clearFollowPlansMock: vi.fn(),
  }));

vi.mock('../../../api/sim', () => ({
  simApi: {
    listFollowPlans: listFollowPlansMock,
    followPlan: followPlanMock,
    cancelFollowPlan: cancelFollowPlanMock,
    deleteFollowPlan: deleteFollowPlanMock,
    clearFollowPlans: clearFollowPlansMock,
  },
}));

// 走势图抽屉与本组件无关，mock 掉避免真实行情请求
vi.mock('../../charts/StockKLineDrawer', () => ({
  StockKLineDrawer: () => null,
}));

// 代码链接依赖 Router（真实页面里由路由提供）：替身只渲染代码，
// 这样「名称」必须由清单单元格自己写出来，测试才能真正验证代码+名称同屏。
vi.mock('../SymbolLink', () => ({
  SymbolLink: ({ code }: { code: string }) => <span>{code}</span>,
}));

const PRESET = {
  symbol: '600623',
  name: '华谊集团',
  close: 9.0,
  buyPrice: 8.88,
  buyQuantity: 3300,
  buyAmount: 29304.0,
  sellPrice: 9.37,
  sellAmount: 30921.0,
  expectedProfitAmount: 1617.0,
  expectedProfitPct: 5.52,
  stopPrice: 8.7,
  predLow: 8.85,
  predHigh: 9.4,
  predSource: 'panel',
  predSourceLabel: 'Kronos 面板',
  score: 88.5,
  entryScore: 72,
  entryLabel: '低位承接',
  entryReasons: ['回踩 MA5 不破'],
  probabilityPct: 61,
  riskRewardRatio: 2.4,
  trendScore: 70,
  amplitudePct: 4.2,
  turnoverRate: 5.1,
  changePct: -1.2,
  grade: 'A',
  logic: '候选依据：严格机会 + 主力净流入；买点时机 低位承接（72 分）。',
  risk: '振幅 4.2%、换手 5.1%，属短线高波动标的；价格始终不触及 8.88 则当日收盘后自动失效。',
  lotSize: 100,
  budget: 30000,
  budgetPct: 12,
  generatedAt: '2026-10-12T22:00:00',
  followed: null,
  followedStatus: null,
  followedStatusLabel: null,
};

const FOLLOWED = {
  id: 11,
  accountId: 1,
  symbol: '600623',
  name: '华谊集团',
  status: 'holding',
  statusLabel: '已买入 · 待次日卖出',
  buyPrice: 8.88,
  buyQuantity: 3300,
  sellPrice: 9.37,
  stopPrice: 8.7,
  buyTargetDate: '2026-10-13',
  sellTargetDate: '2026-10-14',
  source: 'panel',
  sourceLabel: 'Kronos 面板',
  buyOrderId: 5,
  sellOrderId: null,
  filledBuyPrice: 8.8,
  filledSellPrice: 0,
  realizedPnl: 0,
  closedAt: null,
  note: '买入已成交 8.80，等待次日卖出',
  createdAt: '2026-10-13T09:31:00',
  updatedAt: '2026-10-13T09:35:00',
  preset: PRESET,
};

beforeEach(() => {
  vi.clearAllMocks();
  listFollowPlansMock.mockResolvedValue({
    accountId: 1,
    generatedAt: '2026-10-12T22:00:00',
    tradeDate: '2026-10-12',
    dataSource: 'market_quant',
    budgetPerPlan: 30000,
    budgetPct: 12,
    lotSize: 100,
    stopLossPct: 2,
    tolerancePct: 0.3,
    equity: { cash_available: 250000, equity: 250000 },
    plans: [{ ...PRESET, followed: FOLLOWED, followedStatus: 'holding', followedStatusLabel: '已买入 · 待次日卖出' }],
    followed: [FOLLOWED],
  });
  followPlanMock.mockResolvedValue({
    plan: FOLLOWED,
    order: { id: 5, symbol: '600623', side: 'buy', orderType: 'limit', limitPrice: 8.88, quantity: 3300, status: 'pending', source: 'follow' },
  });
  cancelFollowPlanMock.mockResolvedValue({ ...FOLLOWED, status: 'cancelled', statusLabel: '已取消' });
  deleteFollowPlanMock.mockResolvedValue({ deleted: 1 });
  clearFollowPlansMock.mockResolvedValue({ deleted: 1 });
});

describe('SimFollowPanel 跟随交易清单', () => {
  it('清单展示标的与买卖计划，点「跟随」弹出完整明细后一键确认下单', async () => {
    followPlanMock.mockResolvedValueOnce({
      plan: { ...FOLLOWED, status: 'following', statusLabel: '等待买入成交' },
      order: {
        id: 5, symbol: '600623', side: 'buy', orderType: 'limit',
        limitPrice: 8.88, quantity: 3300, status: 'pending', source: 'follow',
      },
    });
    listFollowPlansMock.mockResolvedValue({
      accountId: 1,
      generatedAt: '2026-10-12T22:00:00',
      tradeDate: '2026-10-12',
      dataSource: 'market_quant',
      budgetPerPlan: 30000,
      budgetPct: 12,
      lotSize: 100,
      stopLossPct: 2,
      tolerancePct: 0.3,
      equity: { cash_available: 250000, equity: 250000 },
      plans: [PRESET],
      followed: [],
    });
    const onChanged = vi.fn();

    render(<SimFollowPanel accountId={1} onChanged={onChanged} />);

    // 清单：代码 + 中文名一眼可识别，计划买入/卖出价齐全
    expect(await screen.findByText('600623')).toBeInTheDocument();
    expect(screen.getByText('华谊集团')).toBeInTheDocument();
    expect(screen.getByText('8.88')).toBeInTheDocument();
    expect(screen.getByText('9.37')).toBeInTheDocument();
    expect(screen.getByText('Kronos 面板')).toBeInTheDocument();

    // 确认弹窗必须把六项关键信息摆全：名称代码/买入价/数量/卖出价/逻辑/风险
    fireEvent.click(screen.getByRole('button', { name: '跟随' }));
    expect(await screen.findByText('跟随确认 · 600623 华谊集团')).toBeInTheDocument();
    expect(screen.getByText('计划买入价（低位）')).toBeInTheDocument();
    expect(screen.getByText('计划卖出价（次日抛出）')).toBeInTheDocument();
    expect(screen.getByText('计划买入数量')).toBeInTheDocument();
    expect(screen.getByText('交易逻辑')).toBeInTheDocument();
    expect(screen.getByText('风险提示')).toBeInTheDocument();
    expect(screen.getByText(/价格始终不触及 8.88/)).toBeInTheDocument();

    // 一键确认：按预设参数（价格由服务端给、数量=手数×100）下单
    fireEvent.click(screen.getByRole('button', { name: '确认跟随并下单' }));
    await waitFor(() => expect(followPlanMock).toHaveBeenCalledWith(1, '600623', 3300));
    expect(onChanged).toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByText('跟随确认 · 600623 华谊集团')).toBeNull());
  });

  it('调整手数后按手数×每手股数下单', async () => {
    listFollowPlansMock.mockResolvedValue({
      accountId: 1,
      generatedAt: '2026-10-12T22:00:00',
      tradeDate: '2026-10-12',
      dataSource: 'market_quant',
      budgetPerPlan: 30000,
      budgetPct: 12,
      lotSize: 100,
      stopLossPct: 2,
      tolerancePct: 0.3,
      equity: { cash_available: 250000, equity: 250000 },
      plans: [PRESET],
      followed: [],
    });

    render(<SimFollowPanel accountId={1} onChanged={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: '跟随' }));
    const lotsInput = screen.getByLabelText(/跟随手数/) as HTMLInputElement;
    fireEvent.change(lotsInput, { target: { value: '5' } });
    fireEvent.click(screen.getByRole('button', { name: '确认跟随并下单' }));

    await waitFor(() => expect(followPlanMock).toHaveBeenCalledWith(1, '600623', 500));
  });

  it('我的跟随里能看到冻结参数与次日卖出进度，并可取消进行中的计划', async () => {
    render(<SimFollowPanel accountId={1} onChanged={vi.fn()} />);

    // 清单里的已跟随状态 + 「我的跟随」表各一处
    expect((await screen.findAllByText('已买入 · 待次日卖出')).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('买入已成交 8.80，等待次日卖出')).toBeInTheDocument();
    expect(screen.getByText(/2026-10-13\s*\/\s*2026-10-14/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '取消' }));
    await waitFor(() => expect(cancelFollowPlanMock).toHaveBeenCalledWith(1, 11));
  });

  it('已结束的跟随记录可单条删除，也可一键清除已结束记录', async () => {
    listFollowPlansMock.mockResolvedValue({
      accountId: 1,
      generatedAt: '2026-10-12T22:00:00',
      tradeDate: '2026-10-12',
      dataSource: 'market_quant',
      budgetPerPlan: 30000,
      budgetPct: 12,
      lotSize: 100,
      stopLossPct: 2,
      tolerancePct: 0.3,
      equity: { cash_available: 250000, equity: 250000 },
      plans: [],
      followed: [{ ...FOLLOWED, status: 'closed', statusLabel: '已完成', realizedPnl: 235.4 }],
    });
    render(<SimFollowPanel accountId={1} onChanged={vi.fn()} />);

    fireEvent.click(await screen.findByRole('button', { name: '删除 600623 跟随记录' }));
    fireEvent.click(await screen.findByRole('button', { name: '删除' }));
    await waitFor(() => expect(deleteFollowPlanMock).toHaveBeenCalledWith(1, 11));

    fireEvent.click(await screen.findByRole('button', { name: /清除已结束/ }));
    fireEvent.click(await screen.findByRole('button', { name: '清除' }));
    await waitFor(() => expect(clearFollowPlansMock).toHaveBeenCalledWith(1));
  });

  it('账户未就绪时不发请求', () => {
    render(<SimFollowPanel accountId={null} onChanged={vi.fn()} />);
    expect(listFollowPlansMock).not.toHaveBeenCalled();
    expect(screen.getByText('模拟账户尚未就绪，请稍后重试。')).toBeInTheDocument();
  });
});
