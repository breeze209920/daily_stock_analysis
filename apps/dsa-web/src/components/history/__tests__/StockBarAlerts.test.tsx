import { act, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { notification } from '../../common/Message';
import { useAlertLogStore } from '../../../stores/alertLogStore';
import { LH_ALERT_POPUP_KEY } from '../../../utils/persistedFlag';
import { StockBar } from '../StockBar';
import type { StockBarItem as StockBarItemType } from '../../../types/analysis';

const { quotesRef, getLockedStocksMock, getStockPriceAlertsMock, removePriceAlertMock, sendNotificationMock, predictionItemsRef, getStocksMock } = vi.hoisted(() => ({
  quotesRef: { value: new Map<string, any>() },
  getLockedStocksMock: vi.fn(),
  getStockPriceAlertsMock: vi.fn<() => any[]>(() => []),
  removePriceAlertMock: vi.fn(),
  sendNotificationMock: vi.fn(),
  predictionItemsRef: { value: {} as Record<string, any> },
  getStocksMock: vi.fn(),
}));

vi.mock('../../../api/jiayiScore', () => ({
  jiayiScoreApi: {
    getStocks: getStocksMock,
    getMeta: vi.fn().mockResolvedValue(null),
  },
}));

vi.mock('../../../api/valueAssessment', () => ({
  valueAssessmentApi: {
    getValueAssessments: vi.fn().mockResolvedValue({ items: [], last_updated_at: null }),
    refreshValueAssessments: vi.fn(),
    getValueAssessmentHistory: vi.fn(),
  },
}));

vi.mock('../../../hooks', async () => {
  const actual = await vi.importActual<typeof import('../../../hooks')>('../../../hooks');
  return {
    ...actual,
    useRealtimeQuotesBatch: () => ({ quotes: quotesRef.value, isLoading: false }),
  };
});

vi.mock('../../../api/lockedStocks', () => ({
  lockedStocksApi: { getLockedStocks: getLockedStocksMock },
}));

vi.mock('../../../stores/t0Store', () => {
  const state = { t0Watchlist: [] as string[], toggleT0: vi.fn(), ensureT0: vi.fn() };
  const useT0Store = Object.assign(
    (selector: (snapshot: typeof state) => unknown) => selector(state),
    { getState: () => state },
  );
  return {
    useT0Store,
    normalizeT0Code: (code: string) =>
      code.toUpperCase().replace(/^(SH|SZ|HK|BJ)(?=\d)/, '').replace(/\.(SH|SZ|HK|BJ)$/, ''),
  };
});

vi.mock('../../../hooks/usePriceAlert', () => ({
  getStockPriceAlerts: getStockPriceAlertsMock,
  removePriceAlert: removePriceAlertMock,
}));

vi.mock('../../../utils/notificationUtils', () => ({
  sendNotification: sendNotificationMock,
}));

vi.mock('framer-motion', async () => {
  const React = await import('react');
  const cache = new Map<string, any>();
  const make = (tag: string) => (props: any) => React.createElement(tag, props);
  return {
    motion: new Proxy({}, {
      get: (_t, tag: string) => {
        if (!cache.has(tag)) cache.set(tag, make(tag));
        return cache.get(tag);
      },
    }),
    LayoutGroup: ({ children }: any) => React.createElement(React.Fragment, null, children),
    AnimatePresence: ({ children }: any) => React.createElement(React.Fragment, null, children),
  };
});

vi.mock('../../common', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../common')>();
  return {
    ...actual,
    ScrollArea: ({ children }: any) => <div>{children}</div>,
  };
});

vi.mock('../../dashboard', () => ({
  DashboardStateBlock: (props: any) => <div>{props.title}</div>,
}));

vi.mock('../StockBarItem', () => ({
  StockBarItemComponent: (props: any) => (
    <div>{props.item.stockName} ({props.item.stockCode})</div>
  ),
}));

vi.mock('../../lockedStocks/TransactionLedgerModal', () => ({ TransactionLedgerModal: () => null }));

const LOCKED = {
  id: 1, code: '600519', name: '贵州茅台', locked_at: '', lock_price: 105, buy_price: 100,
  volume: 100, status: 'active', priority: 'N1', total_realized_pnl: 0, total_fee: 0,
  created_at: '', updated_at: '',
};

function baseItem(code: string, name: string, extra: Record<string, unknown> = {}): StockBarItemType {
  return {
    id: 1,
    stockCode: code,
    stockName: name,
    sentimentScore: 60,
    operationAdvice: '观望',
    analysisCount: 1,
    lastAnalysisTime: new Date().toISOString(),
    ...extra,
  } as StockBarItemType;
}

const renderBar = (items: StockBarItemType[], extraProps: Record<string, unknown> = {}) =>
  render(<StockBar items={items} isLoading={false} onItemClick={vi.fn()} {...extraProps} />);

describe('StockBar 实时风控预警', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // 「今日风控预警日志」已提升为全局 zustand store，跨用例共享，需显式重置
    useAlertLogStore.setState({ logs: [] });
    window.localStorage.removeItem(LH_ALERT_POPUP_KEY);
    quotesRef.value = new Map();
    predictionItemsRef.value = {};
    getStocksMock.mockImplementation(async () => ({
      items: predictionItemsRef.value,
      missing: [],
      meta: null,
    }));
    getLockedStocksMock.mockResolvedValue({ success: true, data: [LOCKED] });
    vi.spyOn(notification, 'info').mockImplementation(() => () => {});
    vi.spyOn(notification, 'warning').mockImplementation(() => () => {});
    vi.spyOn(notification, 'error').mockImplementation(() => () => {});
    vi.spyOn(notification, 'success').mockImplementation(() => () => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('持仓浮盈 +15% 触发强力止盈提醒与预警日志', async () => {
    quotesRef.value = new Map([['600519', { price: 115, changePct: 2, volumeRatio: 1.2 }]]);
    renderBar([baseItem('600519', '贵州茅台')]);

    await waitFor(() => {
      expect(notification.info).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('强力止盈'),
      }));
    });
    // 日志展示已迁至主页页眉；个股栏只负责写入全局 store
    await waitFor(() => {
      expect(useAlertLogStore.getState().logs).toEqual([
        expect.objectContaining({ code: '600519', type: 'profit' }),
      ]);
    });
  });

  it('浮盈 +8%~15% 触发第一止盈线', async () => {
    quotesRef.value = new Map([['600519', { price: 109, changePct: 1, volumeRatio: 1 }]]);
    renderBar([baseItem('600519', '贵州茅台')]);
    await waitFor(() => {
      expect(notification.info).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('触及止盈线'),
      }));
    });
  });

  it('浮亏 ≤-8% 触发铁律止损', async () => {
    quotesRef.value = new Map([['600519', { price: 88, changePct: -3, volumeRatio: 1 }]]);
    renderBar([baseItem('600519', '贵州茅台')]);
    await waitFor(() => {
      expect(notification.error).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('铁律止损'),
      }));
    });
  });

  it('浮亏 -5%~-8% 触发止损预警', async () => {
    quotesRef.value = new Map([['600519', { price: 93, changePct: -3, volumeRatio: 1 }]]);
    renderBar([baseItem('600519', '贵州茅台')]);
    await waitFor(() => {
      expect(notification.error).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('触及止损预警'),
      }));
    });
  });

  it('持仓放量急拉触发做T窗口提醒', async () => {
    quotesRef.value = new Map([['600519', { price: 103, changePct: 4, volumeRatio: 4 }]]);
    renderBar([baseItem('600519', '贵州茅台')]);
    await waitFor(() => {
      expect(notification.warning).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('放量急拉'),
      }));
    });
  });

  it('持仓放量急杀触发风险预警', async () => {
    quotesRef.value = new Map([['600519', { price: 97, changePct: -4, volumeRatio: 4 }]]);
    renderBar([baseItem('600519', '贵州茅台')]);
    await waitFor(() => {
      expect(notification.warning).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('放量急杀'),
      }));
    });
  });

  it('日内大跌 ≤-6% 触发闪崩警报', async () => {
    quotesRef.value = new Map([['600519', { price: 93, changePct: -7, volumeRatio: 1.2 }]]);
    renderBar([baseItem('600519', '贵州茅台')]);
    await waitFor(() => {
      expect(notification.warning).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('盘中闪崩'),
      }));
    });
  });

  it('大盘指数跌超 2% 触发系统性暴跌警报', async () => {
    quotesRef.value = new Map([['MARKET', { price: 3000, changePct: -3, volumeRatio: 1 }]]);
    renderBar([baseItem('MARKET', '大盘复盘')]);
    await waitFor(() => {
      expect(notification.warning).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('大盘系统性暴跌警报'),
      }));
    });
  });

  it('AI 评分 prime_entry 触发最佳入场提醒', async () => {
    quotesRef.value = new Map([['600519', { price: 11, changePct: 10, volumeRatio: 1.5, high: 11.2, low: 9.8, open: 10 }]]);
    renderBar([baseItem('600519', '贵州茅台', { action: 'buy' })]);
    await waitFor(() => {
      expect(notification.success).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('最佳击球点'),
      }));
    });
  });

  it('目标价上穿触发提醒并自动移除', async () => {
    getStockPriceAlertsMock.mockReturnValue([
      { id: 'a1', stockCode: '600519', targetPrice: 105, direction: 'above', createdAt: 1 },
    ]);
    quotesRef.value = new Map([['600519', { price: 100, changePct: 1 }]]);
    const { rerender } = renderBar([baseItem('600519', '贵州茅台')]);
    await waitFor(() => expect(screen.getAllByText('贵州茅台 (600519)').length).toBeGreaterThan(0));

    quotesRef.value = new Map([['600519', { price: 106, changePct: 2 }]]);
    rerender(<StockBar items={[baseItem('600519', '贵州茅台')]} isLoading={false} onItemClick={vi.fn()} />);

    await waitFor(() => {
      expect(removePriceAlertMock).toHaveBeenCalledWith('a1');
    });
    expect(sendNotificationMock).toHaveBeenCalled();
    expect(notification.info).toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining('目标价提醒'),
    }));
  });

  it('新增目标价提醒不会把已经在上方的现价误判为「上穿」', async () => {
    // 无持仓：只验证目标价链路，避免止盈/止损提醒干扰断言
    getLockedStocksMock.mockResolvedValue({ success: true, data: [] });

    // 阶段 1：存在一个远离现价的提醒，基准价记录在 90
    getStockPriceAlertsMock.mockReturnValue([
      { id: 'a1', stockCode: '600519', targetPrice: 200, direction: 'above', createdAt: 1 },
    ]);
    quotesRef.value = new Map([['600519', { price: 90, changePct: 0 }]]);
    const { rerender } = renderBar([baseItem('600519', '贵州茅台')]);
    await waitFor(() => expect(screen.getAllByText('贵州茅台 (600519)').length).toBeGreaterThan(0));

    // 阶段 2：提醒被移除，价格一路上行到 120 —— 基准价必须继续随行情刷新
    getStockPriceAlertsMock.mockReturnValue([]);
    quotesRef.value = new Map([['600519', { price: 120, changePct: 0 }]]);
    rerender(<StockBar items={[baseItem('600519', '贵州茅台')]} isLoading={false} onItemClick={vi.fn()} />);
    await waitFor(() => expect(removePriceAlertMock).not.toHaveBeenCalled());

    // 阶段 3：用户新增目标价 100，现价 120 早已在上方 → 不能算作上穿
    getStockPriceAlertsMock.mockReturnValue([
      { id: 'a2', stockCode: '600519', targetPrice: 100, direction: 'above', createdAt: 2 },
    ]);
    quotesRef.value = new Map([['600519', { price: 120.5, changePct: 0 }]]);
    rerender(<StockBar items={[baseItem('600519', '贵州茅台')]} isLoading={false} onItemClick={vi.fn()} />);

    await waitFor(() => expect(removePriceAlertMock).not.toHaveBeenCalled());
    expect(notification.info).not.toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining('目标价提醒'),
    }));
    expect(sendNotificationMock).not.toHaveBeenCalled();
  });

  // 预警日志的展示 / 清空 / 点击打开个股，已迁至主页页眉 HeaderAlertTicker（见其独立测试）。
  // 个股栏仍负责把风控事件写入全局 store；这里只验证写入结果。

  // ── 预测四价高低点（LH）分级预警 ──────────────────────────────────────
  const PREDICTION = (extra: Record<string, unknown> = {}) => ({
    open: 10, high: 11, low: 9, close: 10.2, prevClose: 10,
    confidence: 0.6, probUp: 60, changePct: 2, source: 'engine',
    rawOpen: 10, rawHigh: 11, rawLow: 9, rawClose: 10.2, note: '',
    ...extra,
  });
  const setPrediction = (code: string, pred: Record<string, unknown>) => {
    predictionItemsRef.value = { [code]: { prediction: pred } };
  };
  const noLockedStocks = () => getLockedStocksMock.mockResolvedValue({ success: true, data: [] });

  it('现价接近预测最高 H（1% 内）触发 LH 接近预警并写入日志', async () => {
    noLockedStocks();
    setPrediction('600030', PREDICTION());
    quotesRef.value = new Map([['600030', { price: 10.95, changePct: 0 }]]);
    renderBar([baseItem('600030', '中信证券')]);

    await waitFor(() => {
      expect(notification.warning).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('接近LH上沿'),
      }));
    });
    await waitFor(() => {
      expect(useAlertLogStore.getState().logs.some((log) => log.type === 'lh_near')).toBe(true);
    });
  });

  it('现价即将到达预测最高 H（0.3% 内）触发更紧迫的 LH 预警', async () => {
    noLockedStocks();
    setPrediction('600000', PREDICTION());
    quotesRef.value = new Map([['600000', { price: 10.98, changePct: 0 }]]);
    renderBar([baseItem('600000', '浦发银行')]);

    await waitFor(() => {
      expect(notification.error).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('即将到达LH上沿'),
      }));
    });
    await waitFor(() => {
      expect(useAlertLogStore.getState().logs.some((log) => log.type === 'lh_imminent')).toBe(true);
    });
  });

  it('现价接近预测最低 L（1% 内）触发下沿接近预警', async () => {
    noLockedStocks();
    setPrediction('000001', PREDICTION());
    quotesRef.value = new Map([['000001', { price: 9.05, changePct: 0 }]]);
    renderBar([baseItem('000001', '平安银行')]);

    await waitFor(() => {
      expect(notification.warning).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('接近LH下沿'),
      }));
    });
  });

  it('现价即将到达预测最低 L（0.3% 内）触发破位紧迫预警', async () => {
    noLockedStocks();
    setPrediction('300750', PREDICTION());
    quotesRef.value = new Map([['300750', { price: 9.02, changePct: 0 }]]);
    renderBar([baseItem('300750', '宁德时代')]);

    await waitFor(() => {
      expect(notification.error).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('即将到达LH下沿'),
      }));
    });
  });

  it('现价已突破预测最高 H 时不降级误报 LH 接近预警', async () => {
    noLockedStocks();
    setPrediction('002594', PREDICTION());
    quotesRef.value = new Map([['002594', { price: 11.2, changePct: 0 }]]);
    renderBar([baseItem('002594', '比亚迪')]);

    await waitFor(() => expect(getStocksMock).toHaveBeenCalled());
    // 等 SWR 数据落地后的预警扫描完成，确认没有产生 LH 提示
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    expect(notification.warning).not.toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining('LH'),
    }));
    expect(notification.error).not.toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining('LH'),
    }));
  });

  it('降级预测（degraded）不参与 LH 预警', async () => {
    noLockedStocks();
    setPrediction('002415', PREDICTION({ degraded: true }));
    quotesRef.value = new Map([['002415', { price: 10.98, changePct: 0 }]]);
    renderBar([baseItem('002415', '海康威视')]);

    await waitFor(() => expect(getStocksMock).toHaveBeenCalled());
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    expect(notification.warning).not.toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining('LH'),
    }));
    expect(notification.error).not.toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining('LH'),
    }));
  });

  it('预测目标日与行情交易日不一致时不做 LH 对照', async () => {
    noLockedStocks();
    setPrediction('601318', PREDICTION({ targetDate: '2026-11-04' }));
    quotesRef.value = new Map([['601318', { price: 10.98, changePct: 0, tradeDate: '2026-11-05' }]]);
    renderBar([baseItem('601318', '中国平安')]);

    await waitFor(() => expect(getStocksMock).toHaveBeenCalled());
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    expect(notification.warning).not.toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining('LH'),
    }));
    expect(notification.error).not.toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining('LH'),
    }));
  });

  it('同一档 LH 预警在冷却期内不重复提醒', async () => {
    noLockedStocks();
    setPrediction('600036', PREDICTION());
    quotesRef.value = new Map([['600036', { price: 10.95, changePct: 0 }]]);
    const { rerender } = renderBar([baseItem('600036', '招商银行')]);

    await waitFor(() => {
      expect(notification.warning).toHaveBeenCalledWith(expect.objectContaining({
        message: expect.stringContaining('接近LH上沿'),
      }));
    });
    const countLhWarnings = () => vi.mocked(notification.warning).mock.calls
      .filter(([args]) => String((args as { message?: string }).message ?? '').includes('接近LH上沿'))
      .length;
    expect(countLhWarnings()).toBe(1);

    rerender(<StockBar items={[baseItem('600036', '招商银行')]} isLoading={false} onItemClick={vi.fn()} />);
    await waitFor(() => expect(countLhWarnings()).toBe(1));
  });

  it('关闭浮窗开关后 LH 预警仍写入日志但不弹浮窗', async () => {
    window.localStorage.setItem(LH_ALERT_POPUP_KEY, 'false');
    noLockedStocks();
    setPrediction('600030', PREDICTION());
    quotesRef.value = new Map([['600030', { price: 10.95, changePct: 0 }]]);
    renderBar([baseItem('600030', '中信证券')]);

    // 日志仍写入：页眉预警条照常展示
    await waitFor(() => {
      expect(useAlertLogStore.getState().logs.some((log) => log.type === 'lh_near')).toBe(true);
    });
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    // 浮窗不弹
    expect(notification.warning).not.toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining('LH'),
    }));
    expect(notification.error).not.toHaveBeenCalledWith(expect.objectContaining({
      message: expect.stringContaining('LH'),
    }));
  });
});
