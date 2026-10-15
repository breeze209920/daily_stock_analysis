import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { simApi } from '../../../api/sim';
import type { SimAccount, SimLedgerEntry } from '../../../types/sim';
import { SimCapitalPanel, groupSimLedgerEntries } from '../SimCapitalPanel';

// 当前登录用户角色：由测试用例按需切换（null 表示角色取不到，按非管理员处理）。
const authState = vi.hoisted(() => ({
  platformUser: null as null | { role: string },
}));

vi.mock('../../../contexts/AuthContext', () => ({
  useOptionalAuth: () => (authState.platformUser ? { platformUser: authState.platformUser } : null),
}));

vi.mock('../../../api/sim', () => ({
  simApi: {
    listLedger: vi.fn().mockResolvedValue([]),
    deposit: vi.fn(),
    withdraw: vi.fn(),
    updateAccount: vi.fn(),
    initAccount: vi.fn(),
    initAllAccounts: vi.fn(),
    setAllAutoEnabled: vi.fn(),
  },
}));

const entry = (overrides: Partial<SimLedgerEntry>): SimLedgerEntry => ({
  id: 1,
  eventType: 'buy',
  amount: 0,
  cashAfter: 100000,
  frozenAfter: 0,
  refType: 'order',
  refId: 1,
  orderId: 1,
  symbol: '600519',
  name: '贵州茅台',
  market: 'cn',
  side: 'buy',
  orderType: 'market',
  quantity: 100,
  quantityFilled: 100,
  referencePrice: 1500,
  avgFillPrice: 1500,
  orderStatus: 'filled',
  source: 'auto',
  reason: '入选标的',
  note: '',
  createdAt: '2026-09-26T10:00:00Z',
  ...overrides,
});

describe('groupSimLedgerEntries', () => {
  it('merges an order freeze and settlement into one row', () => {
    const groups = groupSimLedgerEntries([
      entry({ id: 2, eventType: 'buy', amount: 95.29, cashAfter: 67980.44, frozenAfter: 0, note: '买入成交 8800@8.46' }),
      entry({ id: 1, eventType: 'freeze', amount: -73417.28, cashAfter: 67885.15, frozenAfter: 73417.28, note: '下单冻结资金' }),
    ]);

    expect(groups).toHaveLength(1);
    expect(groups[0].typeLabel).toBe('买入 / 买入冻结');
    expect(groups[0].entries).toHaveLength(2);
    expect(groups[0].entries[0].eventType).toBe('freeze');
    expect(groups[0].cashDelta).toBeCloseTo(-73321.99, 2);
    expect(groups[0].cashAfter).toBe(67980.44);
    expect(groups[0].frozenAfter).toBe(0);
  });

  it('keeps deposits as separate ledger branches', () => {
    const groups = groupSimLedgerEntries([
      entry({
        id: 3,
        eventType: 'deposit',
        amount: 50000,
        cashAfter: 150000,
        orderId: null,
        refType: 'account',
        refId: null,
        symbol: '',
        name: '',
        side: '',
        quantity: 0,
        quantityFilled: 0,
        referencePrice: 0,
        avgFillPrice: 0,
        source: '',
        reason: '',
        note: '模拟资金入金',
      }),
    ]);

    expect(groups).toHaveLength(1);
    expect(groups[0].typeLabel).toBe('入金');
    expect(groups[0].cashDelta).toBe(50000);
  });

  it('places deposits above buy orders', () => {
    const groups = groupSimLedgerEntries([
      entry({ id: 5, eventType: 'freeze', amount: -1000, orderId: 1 }),
      entry({
        id: 4,
        eventType: 'deposit',
        amount: 100000,
        cashAfter: 100000,
        orderId: null,
        refType: 'account',
        refId: null,
        symbol: '',
        name: '',
        side: '',
        quantity: 0,
        quantityFilled: 0,
        referencePrice: 0,
        avgFillPrice: 0,
        source: '',
        reason: '',
        note: '初始模拟资金入账',
      }),
    ]);

    expect(groups[0].typeLabel).toBe('入金');
    expect(groups[1].typeLabel).toBe('买入冻结');
  });
});

const account: SimAccount = {
  id: 7,
  userId: 1,
  name: '主账户',
  mode: 'manual',
  status: 'active',
  note: '',
  initialCapital: 100000,
  cashAvailable: 100000,
  cashFrozen: 0,
  realizedPnl: 0,
  equity: null,
};

const renderPanel = () =>
  render(
    <MemoryRouter>
      <SimCapitalPanel account={account} onRefresh={() => undefined} />
    </MemoryRouter>,
  );

describe('SimCapitalPanel 全局入口的角色可见性', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authState.platformUser = null;
  });

  it('管理员可见「全局自动交易」与「全部账户初始化」入口', () => {
    authState.platformUser = { role: 'admin' };
    renderPanel();

    expect(screen.getByText('全局自动交易')).toBeInTheDocument();
    expect(screen.getAllByText('全部账户初始化').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: '全部启动' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '全部暂停' })).toBeInTheDocument();
    // 每账户自助能力对所有登录用户可见
    expect(screen.getByText('初始化本账户')).toBeInTheDocument();
  });

  it('非管理员（viewer）完全不显示全局入口，仅保留本账户自助能力', () => {
    authState.platformUser = { role: 'viewer' };
    renderPanel();

    expect(screen.queryByText('全局自动交易')).toBeNull();
    expect(screen.queryByText('全部账户初始化')).toBeNull();
    expect(screen.queryByRole('button', { name: '全部启动' })).toBeNull();
    expect(screen.queryByRole('button', { name: '全部暂停' })).toBeNull();
    expect(screen.getByText('初始化本账户')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '初始化账户' })).toBeInTheDocument();
  });

  it('角色取不到（未登录态）时按非管理员处理，不显示全局入口', () => {
    authState.platformUser = null;
    renderPanel();

    expect(screen.queryByText('全局自动交易')).toBeNull();
    expect(screen.queryByText('全部账户初始化')).toBeNull();
    expect(screen.getByText('初始化本账户')).toBeInTheDocument();
  });
});

/** 带完整净值快照的账户：用于验证概览条取数口径 */
const accountWithEquity: SimAccount = {
  ...account,
  equity: {
    cashAvailable: 120000,
    cashFrozen: 3000,
    cashTotal: 123000,
    marketValue: 50000,
    costValue: 48000,
    equity: 173000,
    initialCapital: 100000,
    netDeposit: 120000,
    realizedPnl: 1500,
    unrealizedPnl: 2000,
    totalPnl: 3500,
    totalReturnPct: 2.9,
  },
};

const renderWithEquity = () =>
  render(
    <MemoryRouter>
      <SimCapitalPanel account={accountWithEquity} onRefresh={() => undefined} />
    </MemoryRouter>,
  );

describe('SimCapitalPanel 概览与出入金交互', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authState.platformUser = null;
    vi.mocked(simApi.listLedger).mockResolvedValue([]);
  });

  it('概览条把总资产 / 可用 / 冻结 / 持仓市值 / 净入金 / 累计收益提到首屏', () => {
    renderWithEquity();

    for (const label of ['总资产', '可用资金', '冻结资金', '持仓市值', '净入金', '累计收益']) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    expect(screen.getByText('173000.00')).toBeInTheDocument();
    expect(screen.getByText('2.9%')).toBeInTheDocument();
  });

  it('出金超过可用资金 → 表单内联报错且不发起请求（给出「全部可用」提示）', async () => {
    renderWithEquity();

    fireEvent.click(screen.getByRole('button', { name: '出金' }));
    expect(screen.getByRole('button', { name: '出金' })).toHaveAttribute('aria-pressed', 'true');

    fireEvent.change(screen.getByLabelText(/出金金额/), { target: { value: '999999' } });
    fireEvent.click(screen.getByRole('button', { name: /确认出金/ }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('超出可用资金');
    expect(alert).toHaveTextContent('全部可用');
    expect(vi.mocked(simApi.withdraw)).not.toHaveBeenCalled();
  });

  it('金额输入按 Enter 直接进入确认弹窗', async () => {
    renderWithEquity();

    const amount = screen.getByLabelText(/入金金额/);
    fireEvent.change(amount, { target: { value: '20000' } });
    fireEvent.keyDown(amount, { key: 'Enter' });

    expect(await screen.findByText('确认入金金额')).toBeInTheDocument();
  });

  it('账户维护区默认收起，点击后可展开（aria-expanded 同步）', () => {
    renderWithEquity();

    const toggle = screen.getByRole('button', { name: /展开/ });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');

    fireEvent.click(toggle);
    expect(screen.getByRole('button', { name: /收起/ })).toHaveAttribute('aria-expanded', 'true');
  });
});
