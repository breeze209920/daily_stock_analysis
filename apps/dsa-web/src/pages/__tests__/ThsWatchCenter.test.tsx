import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { UiLanguageProvider } from '../../contexts/UiLanguageContext';
import { ThsWatchCenter } from '../ThsWatchCenter';

const { get, post } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));

vi.mock('../../api/index', () => ({
  default: { get, post },
}));

const account = {
  total_asset: 150000,
  available_cash: 25000,
  market_value: 125000,
  total_profit: 1500,
};
const positions = [
  {
    symbol: '600519',
    name: '贵州茅台',
    amount: 100,
    available_amount: 50,
    cost_price: 1000,
    current_price: 1200,
    market_value: 120000,
    floating_profit: 20000,
    floating_profit_rate: 20,
  },
];
const buyTQuote = {
  stockCode: '600519',
  price: 9.6,
  prevClose: 10,
  open: 10,
  high: 10.2,
  low: 9.8,
  isTrading: true,
  marketPhase: 'intraday',
  volumeRatio: 1.2,
};

const orders = [
  {
    symbol: '600519',
    name: '贵州茅台',
    entrust_no: 'E1001',
    entrust_time: '09:30:00',
    operation: '买入',
    price: 1000,
    amount: 100,
    deal_amount: 0,
    status: '已报',
  },
];

const mockGet = (trades: Array<Record<string, unknown>> = []) => {
  get.mockImplementation((url: string) => {
    if (url.includes('/account')) return Promise.resolve({ data: account });
    if (url.includes('/positions')) return Promise.resolve({ data: positions });
    if (url.includes('/orders')) return Promise.resolve({ data: orders });
    if (url.includes('/trades')) return Promise.resolve({ data: trades });
    if (url.includes('/risk'))
      return Promise.resolve({
        data: {
          date: '2026-08-04',
          order_count: 0,
          total_amount: 0,
          daily_order_limit: 10,
          daily_amount_limit: 100000,
          max_amount_per_order: 20000,
          cooldown_sec: 300,
          allowed_stocks: null,
        },
      });
    return Promise.resolve({ data: null });
  });
};

async function connectFlow(
  quotes: Array<Record<string, unknown>> = [],
  trades: Array<Record<string, unknown>> = []
) {
  post.mockImplementation((url: string) => {
    if (url.includes('/realtime/quotes')) {
      return Promise.resolve({ data: { items: quotes, total: quotes.length } });
    }
    return Promise.resolve({ data: { success: true, message: 'Connected' } });
  });
  mockGet(trades);
  render(
    <UiLanguageProvider>
      <ThsWatchCenter />
    </UiLanguageProvider>
  );
  fireEvent.click(screen.getByRole('button', { name: '绑定同花顺' }));
  fireEvent.click(await screen.findByRole('button', { name: '测试连接并授权' }));
  await screen.findByText('总资产 (元)');
}

describe('ThsWatchCenter', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
  });


  it('T+0 低吸信号可一键填入买入委托单', async () => {
    await connectFlow([buyTQuote]);
    await screen.findByText('实时盯盘信号（T+0）');
    expect(screen.getByText('低吸')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '填入委托单' }));
    await waitFor(() => {
      expect((screen.getByLabelText('证券代码') as HTMLInputElement).value).toBe('600519');
      expect((screen.getByLabelText('委托价格') as HTMLInputElement).value).toBe('9.60');
      expect((screen.getByLabelText('委托数量（股）') as HTMLInputElement).value).toBe('100');
    });
  });

  it('连接后展示账户、持仓、当日委托与当日成交', async () => {
    await connectFlow();
    expect(screen.getByText('节点在线')).toBeTruthy();
    expect(screen.getByText('交易操作区')).toBeTruthy();
    expect(screen.getByText('当日委托')).toBeTruthy();
    expect(screen.getByText('当日成交')).toBeTruthy();
    expect(screen.getByText('自动交易设置')).toBeTruthy();
    expect(screen.getByText(/服务端风控：今日自动委托 0 \/ 10/)).toBeTruthy();
    expect(screen.getByRole('button', { name: '浏览器通知' })).toBeTruthy();
    expect(screen.getAllByText('贵州茅台').length).toBeGreaterThan(0);
  });

  it('点击持仓行卖出可快速填单', async () => {
    await connectFlow();
    const sellButtons = screen.getAllByRole('button', { name: '卖出' });
    fireEvent.click(sellButtons[sellButtons.length - 1]);
    await waitFor(() => {
      expect((screen.getByLabelText('证券代码') as HTMLInputElement).value).toBe('600519');
      expect((screen.getByLabelText('委托价格') as HTMLInputElement).value).toBe('1200.00');
      expect((screen.getByLabelText('委托数量（股）') as HTMLInputElement).value).toBe('50');
    });
  });

  it('提交买入委托需要确认并调用 buy 接口', async () => {
    await connectFlow();
    fireEvent.change(screen.getByLabelText('证券代码'), { target: { value: '600519' } });
    fireEvent.change(screen.getByLabelText('委托价格'), { target: { value: '1200' } });
    fireEvent.change(screen.getByLabelText('委托数量（股）'), { target: { value: '100' } });
    fireEvent.click(screen.getByRole('button', { name: '提交买入委托' }));

    expect(screen.getByText(/确认买入委托/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '确认提交' }));

    await waitFor(() => {
      expect(post).toHaveBeenCalledWith(
        '/api/v1/broker/ths/buy',
        { security: '600519', price: 1200, amount: 100, auto_trade: false }
      );
    });
    await screen.findByText(/买入委托已提交/);
  });

  it('非法证券代码被拦截，不弹确认框', async () => {
    await connectFlow();
    fireEvent.change(screen.getByLabelText('证券代码'), { target: { value: 'abc' } });
    fireEvent.change(screen.getByLabelText('委托价格'), { target: { value: '10' } });
    fireEvent.change(screen.getByLabelText('委托数量（股）'), { target: { value: '100' } });
    fireEvent.click(screen.getByRole('button', { name: '提交买入委托' }));
    await screen.findByText('证券代码需为 6 位数字');
    expect(screen.queryByText(/确认买入委托/)).toBeNull();
  });

  it('当日委托行可确认撤单', async () => {
    await connectFlow();
    fireEvent.click(screen.getByRole('button', { name: '撤单' }));
    expect(screen.getByText(/确定撤销委托号 E1001/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '确认撤单' }));
    await waitFor(() => {
      expect(post).toHaveBeenCalledWith(
        '/api/v1/broker/ths/cancel',
        { entrust_no: 'E1001' }
      );
    });
    await screen.findByText(/撤单请求已提交/);
  });


  it('当日成交生成做T复盘统计并可展开轮次明细', async () => {
    await connectFlow([], [
      { symbol: '600519', name: '贵州茅台', operation: '买入', price: 10, amount: 100, amount_money: 1000, deal_time: '09:30:00', deal_no: 'D1' },
      { symbol: '600519', name: '贵州茅台', operation: '卖出', price: 12, amount: 100, amount_money: 1200, deal_time: '10:00:00', deal_no: 'D2' },
    ]);
    await screen.findByText('做T复盘统计（当日）');
    expect(screen.getAllByText('+200.00').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('100.0%').length).toBeGreaterThanOrEqual(1);
    fireEvent.click(screen.getByRole('button', { name: '查看' }));
    expect(screen.getByText(/买 09:30:00 @ 10.00/)).toBeTruthy();
    expect(screen.getByText(/卖 10:00:00 @ 12.00/)).toBeTruthy();
  });

  it('开启到价自动提交并确认后，低吸信号自动下单', async () => {
    await connectFlow([buyTQuote]);
    await screen.findByText('实时盯盘信号（T+0）');

    // 限制每单最大金额 500 元 → 价格 9.6 时按 100 股
    fireEvent.change(screen.getByLabelText('每单最大金额（元）'), { target: { value: '500' } });
    fireEvent.click(screen.getByRole('button', { name: '自动交易总开关' }));
    fireEvent.click(screen.getByRole('button', { name: '自动提交' }));

    expect(screen.getByText('自动交易风险确认')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '我已了解风险，开启' }));

    await screen.findByText(/自动委托已提交/);
    await waitFor(() => {
      expect(post).toHaveBeenCalledWith('/api/v1/broker/ths/buy', {
        security: '600519',
        price: 9.6,
        amount: 100,
        auto_trade: true,
      });
    });
    expect(screen.getByText('自动委托日志')).toBeTruthy();
  });

  it('全部撤单需二次确认并调用 cancel-all 接口', async () => {
    await connectFlow();
    fireEvent.click(screen.getByRole('button', { name: '全部撤单' }));
    expect(screen.getByText(/确定撤销全部 1 笔当日委托/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '确认全部撤单' }));
    await waitFor(() => {
      expect(post).toHaveBeenCalledWith('/api/v1/broker/ths/cancel-all');
    });
  });
});
