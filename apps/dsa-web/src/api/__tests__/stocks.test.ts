import { beforeEach, describe, expect, it, vi } from 'vitest';
import { stocksApi } from '../stocks';

const { get, post } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
}));

vi.mock('../index', () => ({
  default: { get, post },
}));

describe('stocksApi', () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
  });

  it('fetches a quote with optional abort signal', async () => {
    get.mockResolvedValueOnce({
      data: {
        stock_code: '600519',
        stock_name: '贵州茅台',
        current_price: 1800,
        change_percent: 1.5,
      },
    });
    const controller = new AbortController();

    const result = await stocksApi.getQuote('600519', { signal: controller.signal });

    expect(get).toHaveBeenCalledWith('/api/v1/stocks/600519/quote', { signal: controller.signal });
    expect(result.stock_code).toBe('600519');
    expect(result.change_percent).toBe(1.5);
  });

  it('fetches a quote without options', async () => {
    get.mockResolvedValueOnce({ data: { stock_code: '000001' } });

    await stocksApi.getQuote('000001');

    expect(get).toHaveBeenCalledWith('/api/v1/stocks/000001/quote', { signal: undefined });
  });

  it('fetches engine signals for a batch of codes', async () => {
    get.mockResolvedValueOnce({
      data: {
        items: [{ stock_code: '600519', available: true, score: 72, bias: '看多' }],
        cached: false,
        generated_at: '2026-08-06T09:00:00',
      },
    });

    const result = await stocksApi.getEngineSignals(['600519', '000001']);

    expect(get).toHaveBeenCalledWith('/api/v1/stocks/engine-signals', {
      params: { codes: '600519,000001' },
      timeout: 60_000,
      silent: true,
    });
    expect(result.items?.[0].score).toBe(72);
    expect(result.items?.[0].bias).toBe('看多');
  });

  it('extracts stock codes from image with form data and 60s timeout', async () => {
    post.mockResolvedValueOnce({
      data: {
        codes: ['600519', '000001'],
        items: [{ code: '600519', name: '贵州茅台', confidence: 'high' }],
        raw_text: '截图内容',
      },
    });
    const file = new File(['x'], 'screenshot.png', { type: 'image/png' });

    const result = await stocksApi.extractFromImage(file);

    expect(post).toHaveBeenCalledTimes(1);
    expect(post.mock.calls[0][0]).toBe('/api/v1/stocks/extract-from-image');
    expect(post.mock.calls[0][1]).toBeInstanceOf(FormData);
    expect(post.mock.calls[0][2]).toEqual({ headers: { 'Content-Type': undefined }, timeout: 60000 });
    expect(result.codes).toEqual(['600519', '000001']);
    expect(result.items?.[0].name).toBe('贵州茅台');
    expect(result.rawText).toBe('截图内容');
  });

  it('extract from image defaults missing fields', async () => {
    post.mockResolvedValueOnce({ data: {} });

    const result = await stocksApi.extractFromImage(new File(['x'], 'a.png'));

    expect(result.codes).toEqual([]);
    expect(result.items).toBeUndefined();
    expect(result.rawText).toBeUndefined();
  });

  it('parses import from file', async () => {
    post.mockResolvedValueOnce({ data: { codes: ['600519'] } });

    const result = await stocksApi.parseImport(new File(['x'], 'a.txt'));

    expect(post).toHaveBeenCalledWith(
      '/api/v1/stocks/parse-import',
      expect.any(FormData),
      { headers: { 'Content-Type': undefined } },
    );
    expect(result.codes).toEqual(['600519']);
  });

  it('parses import from pasted text', async () => {
    post.mockResolvedValueOnce({ data: { codes: ['000001'], items: [] } });

    const result = await stocksApi.parseImport(undefined, '平安银行 000001');

    expect(post).toHaveBeenCalledWith('/api/v1/stocks/parse-import', { text: '平安银行 000001' });
    expect(result.codes).toEqual(['000001']);
  });

  it('rejects parse import without file or text', async () => {
    await expect(stocksApi.parseImport()).rejects.toThrow('请提供文件或粘贴文本');
  });
});
