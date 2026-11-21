import { beforeEach, describe, expect, it, vi } from 'vitest';
import { historyApi } from '../history';

const { get, deleteRequest } = vi.hoisted(() => ({
  get: vi.fn(),
  deleteRequest: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, delete: deleteRequest },
}));

describe('historyApi', () => {
  beforeEach(() => {
    get.mockReset();
    deleteRequest.mockReset();
  });

  it('lists history mapping filters to snake_case query params', async () => {
    get.mockResolvedValueOnce({
      data: {
        total: 2,
        page: 1,
        limit: 20,
        items: [
          {
            id: 1,
            query_id: 'q-1',
            stock_code: '600519',
            report_type: 'detailed',
            created_at: '2026-08-01T09:00:00',
          },
        ],
      },
    });

    const result = await historyApi.getList({
      stockCode: '600519',
      reportType: 'detailed',
      startDate: '2026-08-01',
      endDate: '2026-08-04',
      page: 2,
      limit: 10,
    });

    expect(get).toHaveBeenCalledWith('/api/v1/history', {
      params: {
        page: 2,
        limit: 10,
        stock_code: '600519',
        report_type: 'detailed',
        start_date: '2026-08-01',
        end_date: '2026-08-04',
      },
    });
    expect(result.total).toBe(2);
    expect(result.items[0].queryId).toBe('q-1');
    expect(result.items[0].stockCode).toBe('600519');
    expect(result.items[0].reportType).toBe('detailed');
  });

  it('defaults history list params to page 1 limit 20', async () => {
    get.mockResolvedValueOnce({ data: { total: 0, page: 1, limit: 20, items: [] } });

    await historyApi.getList();

    expect(get).toHaveBeenCalledWith('/api/v1/history', { params: { page: 1, limit: 20 } });
  });

  it('gets report detail with camelCase conversion', async () => {
    get.mockResolvedValueOnce({
      data: {
        meta: {
          id: 42,
          query_id: 'q-1',
          stock_code: '600519',
          stock_name: '贵州茅台',
          report_type: 'detailed',
          created_at: '2026-08-04T09:00:00',
        },
        summary: { analysis_summary: 's', operation_advice: 'o', trend_prediction: 't', sentiment_score: 0.8 },
      },
    });

    const result = await historyApi.getDetail(42);

    expect(get).toHaveBeenCalledWith('/api/v1/history/42');
    expect(result.meta.queryId).toBe('q-1');
    expect(result.meta.stockCode).toBe('600519');
    expect(result.meta.reportType).toBe('detailed');
  });

  it('gets report news with limit param', async () => {
    get.mockResolvedValueOnce({
      data: { total: 1, items: [{ title: '利好', snippet: '摘要', url: 'https://example.com' }] },
    });

    const result = await historyApi.getNews(42, 5);

    expect(get).toHaveBeenCalledWith('/api/v1/history/42/news', { params: { limit: 5 } });
    expect(result.items[0].title).toBe('利好');
    expect(result.items[0].url).toBe('https://example.com');
  });

  it('gets markdown content', async () => {
    get.mockResolvedValueOnce({ data: { content: '# 复盘报告\n正文' } });

    const content = await historyApi.getMarkdown(42);

    expect(get).toHaveBeenCalledWith('/api/v1/history/42/markdown');
    expect(content).toBe('# 复盘报告\n正文');
  });

  it('gets diagnostics and flow snapshots', async () => {
    get
      .mockResolvedValueOnce({
        data: {
          status: 'normal',
          status_label: '正常',
          reason: 'ok',
          components: {},
          copy_text: '复制文本',
        },
      })
      .mockResolvedValueOnce({
        data: {
          task_id: 't-1',
          stock_code: '600519',
          status: 'success',
          summary: { failed_attempts: 0, fallback_count: 0, data_source_count: 4, event_count: 1 },
          lanes: [],
          nodes: [],
          edges: [],
          events: [],
          generated_at: '2026-08-04T09:00:00',
        },
      });

    const diagnostics = await historyApi.getDiagnostics(42);
    const flow = await historyApi.getRecordFlow(42);

    expect(get).toHaveBeenNthCalledWith(1, '/api/v1/history/42/diagnostics');
    expect(get).toHaveBeenNthCalledWith(2, '/api/v1/history/42/flow');
    expect(diagnostics.status).toBe('normal');
    expect(diagnostics.statusLabel).toBe('正常');
    expect(flow.summary.dataSourceCount).toBe(4);
  });

  it('deletes multiple records by ids', async () => {
    deleteRequest.mockResolvedValueOnce({ data: { deleted: 2 } });

    const result = await historyApi.deleteRecords([1, 2]);

    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/history', {
      data: { record_ids: [1, 2] },
    });
    expect(result.deleted).toBe(2);
  });

  it('deletes all records by stock code', async () => {
    deleteRequest.mockResolvedValueOnce({ data: { deleted: 3 } });

    const result = await historyApi.deleteByCode('600519');

    expect(deleteRequest).toHaveBeenCalledWith('/api/v1/history/by-code/600519');
    expect(result.deleted).toBe(3);
  });

  it('gets stock bar list with optional date range params', async () => {
    get.mockResolvedValueOnce({
      data: {
        total: 1,
        items: [
          {
            stock_code: '600519',
            stock_name: '贵州茅台',
            latest_analysis_date: '2026-08-03',
          },
        ],
      },
    });

    const result = await historyApi.getStockBarList({ startDate: '2026-08-01', endDate: '2026-08-03', limit: 5 });

    expect(get).toHaveBeenCalledWith('/api/v1/history/stocks', {
      params: { start_date: '2026-08-01', end_date: '2026-08-03', limit: 5 },
    });
    expect(result.items[0].stockCode).toBe('600519');
  });

  it('gets stock bar list without params when none provided', async () => {
    get.mockResolvedValueOnce({ data: { total: 0, items: [] } });

    await historyApi.getStockBarList();

    expect(get).toHaveBeenCalledWith('/api/v1/history/stocks', { params: {} });
  });
});
