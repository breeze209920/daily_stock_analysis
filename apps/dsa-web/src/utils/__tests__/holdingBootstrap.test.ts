import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  AUTO_TAKE_RATIO,
  AUTO_STOP_RATIO,
  AUTO_TRADE_NOTE_TAG,
  HOLDING_STOP_PREFIX,
  HOLDING_TAKE_PREFIX,
  bootstrapHoldingWatch,
  ensureHoldingRule,
} from '../holdingBootstrap';

const { listRulesMock, createRuleMock, getAccountsMock, listTradesMock, createTradeMock } = vi.hoisted(() => ({
  listRulesMock: vi.fn(),
  createRuleMock: vi.fn(),
  getAccountsMock: vi.fn(),
  listTradesMock: vi.fn(),
  createTradeMock: vi.fn(),
}));

vi.mock('../../api/alerts', () => ({
  alertsApi: { listRules: listRulesMock, createRule: createRuleMock },
}));

vi.mock('../../api/portfolio', () => ({
  portfolioApi: {
    getAccounts: getAccountsMock,
    listTrades: listTradesMock,
    createTrade: createTradeMock,
  },
}));

const PARAMS = { code: '688112', name: '黑鸭科技', buyPrice: 50, volume: 200 };

describe('holdingBootstrap', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listRulesMock.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 100 });
    createRuleMock.mockResolvedValue({ id: 1 });
    getAccountsMock.mockResolvedValue({
      accounts: [{ id: 7, name: '真实持仓账户', market: 'cn', isActive: true }],
    });
    listTradesMock.mockResolvedValue({ items: [], total: 0, page: 1, pageSize: 50 });
    createTradeMock.mockResolvedValue({ id: 99 });
  });

  it('新建默认止损 -5% / 止盈 +10% 规则，并同步真实账户记账', async () => {
    const result = await bootstrapHoldingWatch(PARAMS);

    expect(result.stopRuleCreated).toBe(true);
    expect(result.takeRuleCreated).toBe(true);
    expect(result.portfolioTraded).toBe(true);
    expect(result.warnings).toEqual([]);

    expect(createRuleMock).toHaveBeenCalledTimes(2);
    const stopPayload = createRuleMock.mock.calls[0][0];
    const takePayload = createRuleMock.mock.calls[1][0];
    expect(stopPayload).toMatchObject({
      name: `${HOLDING_STOP_PREFIX}${PARAMS.code}`,
      target: PARAMS.code,
      alertType: 'price_cross',
      parameters: { direction: 'below', price: 50 * (1 + AUTO_STOP_RATIO) },
    });
    expect(takePayload).toMatchObject({
      name: `${HOLDING_TAKE_PREFIX}${PARAMS.code}`,
      parameters: { direction: 'above', price: Number((50 * (1 + AUTO_TAKE_RATIO)).toFixed(2)) },
    });

    expect(createTradeMock).toHaveBeenCalledTimes(1);
    expect(createTradeMock).toHaveBeenCalledWith(expect.objectContaining({
      accountId: 7,
      symbol: PARAMS.code,
      side: 'buy',
      quantity: PARAMS.volume,
      price: PARAMS.buyPrice,
      note: expect.stringContaining(AUTO_TRADE_NOTE_TAG),
    }));
  });

  it('幂等：已有用户阈值规则时不覆盖，已有自动记账时不重复记账', async () => {
    listRulesMock.mockResolvedValue({
      items: [
        { id: 11, name: `${HOLDING_STOP_PREFIX}${PARAMS.code}`, target: PARAMS.code, enabled: true },
        { id: 12, name: `${HOLDING_TAKE_PREFIX}${PARAMS.code}`, target: PARAMS.code, enabled: true },
      ],
      total: 2,
      page: 1,
      pageSize: 100,
    });
    listTradesMock.mockResolvedValue({
      items: [{ id: 5, symbol: PARAMS.code, side: 'buy', note: `${AUTO_TRADE_NOTE_TAG} 黑鸭科技` }],
      total: 1,
      page: 1,
      pageSize: 50,
    });

    const result = await bootstrapHoldingWatch(PARAMS);

    expect(result.stopRuleCreated).toBe(false);
    expect(result.takeRuleCreated).toBe(false);
    expect(result.portfolioTraded).toBe(false);
    expect(createRuleMock).not.toHaveBeenCalled();
    expect(createTradeMock).not.toHaveBeenCalled();
    expect(result.warnings.some((w) => w.includes('跳过以免重复'))).toBe(true);
  });

  it('无 active 真实账户时保留待导入，不阻断初始化', async () => {
    getAccountsMock.mockResolvedValue({ accounts: [] });
    const result = await bootstrapHoldingWatch(PARAMS);

    expect(result.stopRuleCreated).toBe(true);
    expect(result.takeRuleCreated).toBe(true);
    expect(result.portfolioTraded).toBe(false);
    expect(result.warnings.some((w) => w.includes('待导入'))).toBe(true);
    expect(createTradeMock).not.toHaveBeenCalled();
  });

  it('规则/记账接口报错时全部降级为 warning，不抛出', async () => {
    listRulesMock.mockRejectedValue(new Error('network down'));
    getAccountsMock.mockRejectedValue(new Error('portfolio down'));
    const result = await bootstrapHoldingWatch(PARAMS);

    expect(result.stopRuleCreated).toBe(false);
    expect(result.portfolioTraded).toBe(false);
    expect(result.warnings.length).toBeGreaterThanOrEqual(2);
  });

  it('ensureHoldingRule：仅创建一次，第二次命中已有规则', async () => {
    // ensureHoldingRule 只按 name 判重，这里用最小桩即可（避免完整 AlertRuleItem 噪声）
    const existing = [{ id: 20, name: `${HOLDING_STOP_PREFIX}${PARAMS.code}`, target: PARAMS.code }] as Parameters<typeof ensureHoldingRule>[3];
    const created = await ensureHoldingRule(PARAMS.code, 47.5, 'below', existing);
    expect(created).toBe(false);
    expect(createRuleMock).not.toHaveBeenCalled();

    const created2 = await ensureHoldingRule(PARAMS.code, 47.5, 'below', []);
    expect(created2).toBe(true);
    expect(createRuleMock).toHaveBeenCalledTimes(1);
  });
});
