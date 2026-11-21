import { beforeEach, describe, expect, it, vi } from 'vitest';
import { historyApi } from '../../api/history';
import type { PoolBarItem } from '../../api/poolAnalysis';
import { poolAnalysisApi } from '../../api/poolAnalysis';
import type { AnalysisReport, StockBarItem } from '../../types/analysis';
import { useStockPoolStore } from '../stockPoolStore';
import { __resetPoolReportCache } from '../stockPoolStore';

vi.mock('../../api/history', () => ({
  historyApi: {
    getList: vi.fn(),
    getDetail: vi.fn(),
    deleteRecords: vi.fn(),
    getStockBarList: vi.fn(),
  },
}));

vi.mock('../../api/poolAnalysis', () => ({
  poolAnalysisApi: {
    get: vi.fn(),
    stats: vi.fn(),
    list: vi.fn(),
  },
}));

const localItem: StockBarItem = {
  id: 41,
  stockCode: '600519',
  stockName: '贵州茅台',
  reportType: 'detailed',
  sentimentScore: 78,
  operationAdvice: '持有',
  analysisCount: 2,
  lastAnalysisTime: '2026-10-16T10:00:00',
};

/** 池列表项：id 取负（= 池行 id 的相反数），与本账户历史主键分区 */
const poolItem: PoolBarItem = {
  id: -171,
  poolId: 171,
  stockCode: '301041',
  stockName: '金百泽',
  reportType: 'simple',
  sentimentScore: 55,
  operationAdvice: '观察',
  action: 'watch' as const,
  actionLabel: '观察',
  analysisCount: 1,
  lastAnalysisTime: '2026-10-17T00:13:52',
  modelUsed: 'deepseek/deepseek-v4-flash',
  marketPhaseSummary: { market: 'cn', phase: 'non_trading', isTradingDay: false, warnings: [] },
  poolSource: 'backfill',
};

const poolReport: AnalysisReport = {
  meta: {
    id: 0,
    queryId: 'pool-301041',
    stockCode: '301041',
    stockName: '金百泽',
    reportType: 'simple',
    createdAt: '2026-10-17T00:13:52',
    modelUsed: 'deepseek/deepseek-v4-flash',
  },
  summary: {
    analysisSummary: '缩量回踩',
    operationAdvice: '观察',
    trendPrediction: '震荡',
    sentimentScore: 55,
    action: 'watch',
    actionLabel: '观察',
  },
};

describe('个股栏并入公共池报告', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    useStockPoolStore.setState({
      stockBarItems: [],
      poolBarItems: [],
      isLoadingStockBar: false,
      selectedReport: null,
      poolReport: null,
      isHistoryTrendOpen: false,
    });
    vi.mocked(historyApi.getStockBarList).mockResolvedValue({ total: 1, items: [localItem] });
    vi.mocked(poolAnalysisApi.list).mockResolvedValue({ total: 1, items: [poolItem] });
  });

  it('把池报告并进个股栏：本账户记录在前、池条目带 poolOnly 与负 id', async () => {
    await useStockPoolStore.getState().loadStockBar();

    const items = useStockPoolStore.getState().stockBarItems;
    expect(items.map((item) => item.stockCode)).toEqual(['600519', '301041']);
    expect(items[0].poolOnly).toBeUndefined();
    expect(items[1]).toMatchObject({
      id: -171,
      poolOnly: true,
      poolSource: 'backfill',
      // 卡面一致：市场阶段角标要跟着池条目一起进来（本账户卡片的这个 chip 不能少）
      marketPhaseSummary: { market: 'cn', phase: 'non_trading' },
    });
  });

  it('同一只票本账户有记录时以本账户那份为准（能删、能看诊断）', async () => {
    vi.mocked(poolAnalysisApi.list).mockResolvedValue({
      total: 2,
      items: [poolItem, { ...poolItem, id: -9, poolId: 9, stockCode: '600519' }],
    });

    await useStockPoolStore.getState().loadStockBar();

    const items = useStockPoolStore.getState().stockBarItems;
    expect(items.filter((item) => item.stockCode === '600519')).toHaveLength(1);
    expect(items.find((item) => item.stockCode === '600519')?.id).toBe(41);
  });

  it('后到的空池响应不会替换首路个股数组引用', async () => {
    let resolvePool: (value: { total: number; items: PoolBarItem[] }) => void = () => {};
    vi.mocked(poolAnalysisApi.list).mockReturnValue(new Promise((resolve) => {
      resolvePool = resolve;
    }));

    const loading = useStockPoolStore.getState().loadStockBar();
    await vi.waitFor(() => {
      expect(useStockPoolStore.getState().stockBarItems.map((item) => item.stockCode))
        .toEqual(['600519']);
    });
    const before = useStockPoolStore.getState();

    resolvePool({ total: 0, items: [] });
    await loading;

    const after = useStockPoolStore.getState();
    expect(after.stockBarItems).toBe(before.stockBarItems);
    expect(after.poolBarItems).toBe(before.poolBarItems);
  });

  it('池列表取不到时不影响本账户历史（列表照旧）', async () => {
    vi.mocked(poolAnalysisApi.list).mockRejectedValue(new Error('pool down'));

    await useStockPoolStore.getState().loadStockBar();

    expect(useStockPoolStore.getState().stockBarItems.map((i) => i.stockCode)).toEqual(['600519']);
  });

  it('账户列表先返回时立即撤 loading，池列表稍后增量合并', async () => {
    let resolvePool: (value: { total: number; items: PoolBarItem[] }) => void = () => {};
    vi.mocked(poolAnalysisApi.list).mockReturnValue(new Promise((resolve) => {
      resolvePool = resolve;
    }));

    const loading = useStockPoolStore.getState().loadStockBar();

    await vi.waitFor(() => {
      expect(useStockPoolStore.getState().stockBarItems.map((item) => item.stockCode))
        .toEqual(['600519']);
    });
    expect(useStockPoolStore.getState().isLoadingStockBar).toBe(false);

    resolvePool({ total: 1, items: [poolItem] });
    await loading;

    expect(useStockPoolStore.getState().stockBarItems.map((item) => item.stockCode))
      .toEqual(['600519', '301041']);
  });

  it('点开的池报告立刻进个股栏并落到本地台账（榜单里点开的票，池列表再新也挤不掉）', () => {
    useStockPoolStore.setState({ stockBarItems: [localItem], poolBarItems: [] });

    useStockPoolStore.getState().showPoolReport(poolReport, {
      poolId: 171,
      generatedAt: '2026-10-17T00:13:52',
      stale: false,
      source: 'backfill',
    });

    const items = useStockPoolStore.getState().stockBarItems;
    expect(items.map((item) => item.stockCode)).toEqual(['301041', '600519']);
    expect(items[0]).toMatchObject({
      id: -171,
      poolOnly: true,
      stockName: '金百泽',
      actionLabel: '观察',
    });

    const persisted = JSON.parse(localStorage.getItem('dsa_pool_viewed_stocks') || '[]');
    expect(persisted.map((item: StockBarItem) => item.stockCode)).toEqual(['301041']);
  });

  it('刷新时池条目被重新合并：本地台账里的看过的票不会丢', async () => {
    useStockPoolStore.getState().showPoolReport(poolReport, { poolId: 171, stale: false });
    vi.mocked(poolAnalysisApi.list).mockResolvedValue({ total: 0, items: [] });

    await useStockPoolStore.getState().refreshStockBar();

    expect(useStockPoolStore.getState().stockBarItems.map((i) => i.stockCode)).toEqual(['600519', '301041']);
  });

  /**
   * 「空响应保底」：池接口失败与「池真的空了」在响应层面无法区分，
   * 因此空响应一律保留现有快照。代价是池被真正清空时旧卡片会留到下次整页刷新。
   */
  const stalePoolCard: StockBarItem = {
    id: -171,
    stockCode: '301041',
    stockName: '金百泽',
    analysisCount: 1,
    lastAnalysisTime: '2026-10-17T00:13:52',
    poolOnly: true,
  };

  it('loadStockBar 遇到空池响应：保留已有池快照，不把池卡片清空', async () => {
    useStockPoolStore.setState({
      stockBarItems: [localItem, stalePoolCard],
      poolBarItems: [stalePoolCard],
    });
    vi.mocked(poolAnalysisApi.list).mockResolvedValue({ total: 0, items: [] });
    const before = useStockPoolStore.getState();

    await useStockPoolStore.getState().loadStockBar();

    expect(useStockPoolStore.getState().poolBarItems).toBe(before.poolBarItems);
    expect(useStockPoolStore.getState().stockBarItems.map((i) => i.stockCode))
      .toEqual(['600519', '301041']);
  });

  it('refreshStockBar 遇到空池响应：保留已有池快照（接口异常与池为空不可区分）', async () => {
    useStockPoolStore.setState({
      stockBarItems: [localItem, stalePoolCard],
      poolBarItems: [stalePoolCard],
    });
    vi.mocked(poolAnalysisApi.list).mockResolvedValue({ total: 0, items: [] });
    const before = useStockPoolStore.getState();

    await useStockPoolStore.getState().refreshStockBar();

    expect(useStockPoolStore.getState().poolBarItems).toBe(before.poolBarItems);
    expect(useStockPoolStore.getState().stockBarItems.map((i) => i.stockCode))
      .toEqual(['600519', '301041']);
  });

  it('refreshStockBar 遇到池接口失败：保留池快照，账户列表照常更新', async () => {
    const secondLocal: StockBarItem = {
      ...localItem,
      id: 42,
      stockCode: '000001',
      stockName: '平安银行',
    };
    useStockPoolStore.setState({
      stockBarItems: [localItem, stalePoolCard],
      poolBarItems: [stalePoolCard],
    });
    vi.mocked(historyApi.getStockBarList).mockResolvedValue({ total: 2, items: [localItem, secondLocal] });
    vi.mocked(poolAnalysisApi.list).mockRejectedValue(new Error('pool down'));
    const before = useStockPoolStore.getState();

    await useStockPoolStore.getState().refreshStockBar();

    const codes = useStockPoolStore.getState().stockBarItems.map((i) => i.stockCode);
    expect(codes).toEqual(expect.arrayContaining(['600519', '000001', '301041']));
    expect(useStockPoolStore.getState().poolBarItems).toBe(before.poolBarItems);
  });

  it('刷新时按本次池响应重建：被挤出「最新 N 只」的旧池票会从个股栏移除', async () => {
    vi.mocked(poolAnalysisApi.list).mockResolvedValue({
      total: 1,
      items: [{ ...poolItem, id: -200, poolId: 200, stockCode: '600000', stockName: '浦发银行' }],
    });

    await useStockPoolStore.getState().refreshStockBar();

    expect(useStockPoolStore.getState().poolBarItems.map((i) => i.stockCode)).toEqual(['600000']);
    expect(useStockPoolStore.getState().stockBarItems.map((i) => i.stockCode))
      .toEqual(['600519', '600000']);
  });

  it('重建时保留本地台账里看过的池票（即使本次响应没返回它）', async () => {
    useStockPoolStore.getState().showPoolReport(poolReport, { poolId: 171, stale: false });
    const viewedCard = useStockPoolStore.getState().poolBarItems[0];
    vi.mocked(poolAnalysisApi.list).mockResolvedValue({
      total: 1,
      items: [{ ...poolItem, id: -200, poolId: 200, stockCode: '600000', stockName: '浦发银行' }],
    });

    await useStockPoolStore.getState().refreshStockBar();

    const codes = useStockPoolStore.getState().poolBarItems.map((i) => i.stockCode);
    expect(codes).toContain('600000');
    // 看过的票由 poolRequestCodes 一并请求；即便响应里暂时缺失也要补回
    expect(codes).toContain(viewedCard.stockCode);
  });

  it('取池列表时把"本账户看过的池报告"作为第二路来源一起带上', async () => {
    useStockPoolStore.getState().showPoolReport(poolReport, { poolId: 171, stale: false });
    vi.mocked(poolAnalysisApi.list).mockResolvedValue({ total: 0, items: [] });

    await useStockPoolStore.getState().loadStockBar();

    // 池子长大后会把这些看过的挤出新条窗口，所以请求里必须带上代码
    expect(vi.mocked(poolAnalysisApi.list)).toHaveBeenCalledWith(30, expect.arrayContaining(['301041']));
  });

  it('三路来源：本账户有记录的代码也要带上，并在"池里那份更新"时打标记', async () => {
    // 本账户有 600519 的记录（本地那份是 10-16 10:00），池里那份是 10-17 01:00 → 更新
    const newerPoolItem = {
      ...poolItem,
      id: -9,
      poolId: 9,
      stockCode: '600519',
      stockName: '贵州茅台',
      lastAnalysisTime: '2026-10-17T01:00:00',
    };
    vi.mocked(poolAnalysisApi.list).mockResolvedValue({ total: 1, items: [newerPoolItem] });

    await useStockPoolStore.getState().loadStockBar();

    // ① 请求带上"本账户有记录的代码"
    expect(vi.mocked(poolAnalysisApi.list)).toHaveBeenCalledWith(
      30,
      expect.arrayContaining(['600519']),
    );
    // ② 本账户那张卡仍在（不重复），但带上"池里更新"标记
    const items = useStockPoolStore.getState().stockBarItems;
    const owned = items.find((item) => item.stockCode === '600519');
    expect(owned?.id).toBe(41);
    expect(owned?.poolNewerAt).toBe('2026-10-17T01:00:00');
    expect(items.filter((item) => item.stockCode === '600519')).toHaveLength(1);
  });
});

/**
 * 公共池报告缓存与预取（2026-10-17）
 *
 * 用户反馈"点开公共池里已有的个股慢"：真正的瓶颈是这台服务器到客户端的链路
 * （约 200ms RTT），每次点开都要等一次往返。悬停/首屏预热把这次往返提前打掉，
 * 点开就命中缓存直接上屏。
 */
describe('公共池报告：预取与缓存', () => {
  const pooled = {
    available: true,
    code: '301041',
    name: '金百泽',
    poolId: 171,
    generatedAt: '2026-10-17T00:13:52',
    stale: false,
    source: 'backfill',
    report: poolReport,
  };

  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    __resetPoolReportCache();
  });

  it('悬停预取后再点开：只打一次接口，第二次直接命中缓存', async () => {
    vi.mocked(poolAnalysisApi.get).mockResolvedValue(pooled);

    useStockPoolStore.getState().prefetchPoolReport('301041');
    const first = await useStockPoolStore.getState().loadPoolReport('301041');
    const second = await useStockPoolStore.getState().loadPoolReport('301041');

    expect(first?.available).toBe(true);
    expect(second?.report?.meta.stockCode).toBe('301041');
    expect(vi.mocked(poolAnalysisApi.get)).toHaveBeenCalledTimes(1);
  });

  it('点开时预取还在飞：接上那一次请求，不再多发一份', async () => {
    let resolveGet: (value: typeof pooled) => void = () => {};
    vi.mocked(poolAnalysisApi.get).mockReturnValue(
      new Promise((resolve) => {
        resolveGet = resolve as (value: typeof pooled) => void;
      }),
    );

    useStockPoolStore.getState().prefetchPoolReport('301041');
    const pending = useStockPoolStore.getState().loadPoolReport('301041');
    resolveGet(pooled);

    expect((await pending)?.available).toBe(true);
    expect(vi.mocked(poolAnalysisApi.get)).toHaveBeenCalledTimes(1);
  });

  it('池里没有这只票也缓存一小会儿：悬停一排票不会反复打接口', async () => {
    vi.mocked(poolAnalysisApi.get).mockResolvedValue({ available: false, code: '600000' });

    useStockPoolStore.getState().prefetchPoolReport('600000');
    await useStockPoolStore.getState().loadPoolReport('600000');
    const again = await useStockPoolStore.getState().loadPoolReport('600000');

    expect(again?.available).toBe(false);
    expect(vi.mocked(poolAnalysisApi.get)).toHaveBeenCalledTimes(1);
  });

  it('缓存键按代码归一大写：600519 与 600519 只算一份', async () => {
    vi.mocked(poolAnalysisApi.get).mockResolvedValue({ ...pooled, code: '600519' });

    useStockPoolStore.getState().prefetchPoolReport('600519');
    await useStockPoolStore.getState().loadPoolReport('600519');
    await useStockPoolStore.getState().loadPoolReport('600519');

    expect(vi.mocked(poolAnalysisApi.get)).toHaveBeenCalledTimes(1);
  });
});
