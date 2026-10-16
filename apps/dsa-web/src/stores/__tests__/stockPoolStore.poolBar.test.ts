import { beforeEach, describe, expect, it, vi } from 'vitest';
import { historyApi } from '../../api/history';
import { poolAnalysisApi } from '../../api/poolAnalysis';
import type { AnalysisReport, StockBarItem } from '../../types/analysis';
import { useStockPoolStore } from '../stockPoolStore';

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
const poolItem = {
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
    expect(items[1]).toMatchObject({ id: -171, poolOnly: true, poolSource: 'backfill' });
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

  it('池列表取不到时不影响本账户历史（列表照旧）', async () => {
    vi.mocked(poolAnalysisApi.list).mockRejectedValue(new Error('pool down'));

    await useStockPoolStore.getState().loadStockBar();

    expect(useStockPoolStore.getState().stockBarItems.map((i) => i.stockCode)).toEqual(['600519']);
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
});
