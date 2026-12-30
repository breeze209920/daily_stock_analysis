import { render, screen, waitFor } from '@testing-library/react';
import type { ReactElement } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SWRConfig } from 'swr';
import { MarketForceContextHeader } from '../MarketForceContextHeader';

const { getMock, getStocksMock, getValuationMock } = vi.hoisted(() => ({
  getMock: vi.fn(),
  getStocksMock: vi.fn(),
  getValuationMock: vi.fn(),
}));

vi.mock('../../../api/marketForceMap', () => ({
  marketForceMapApi: { get: getMock, getStocks: getStocksMock, getValuation: getValuationMock },
}));

// 快照 key 现在是全市场共享的（不随个股变化），测试之间必须各自新建缓存，
// 否则前一个用例的响应会被下一个用例直接命中。
const renderHeader = (ui: ReactElement) =>
  render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>{ui}</SWRConfig>);

const STOCK_METRICS = {
  code: '688655',
  name: '迅捷兴',
  industryCode: '270100',
  industryName: '元件',
  changePct: -2.35,
  hotMoneyNetBuyYi: -8.99,
  hotMoneyOnList: false,
  institutionNetBuyYi: 1.11,
  institutionHoldingRatioPct: 3,
  institutionCoverage: 22,
  executiveNetAmountYi: -0.02,
  executiveEventCount: 6,
  marginBalanceYi: 3.88,
  marginNetBuyYi: -0.1,
  blockTradeAmountYi: 0.63,
  blockTradePremiumPct: null,
};

describe('MarketForceContextHeader', () => {
  beforeEach(() => {
    getMock.mockReset();
    getStocksMock.mockReset();
    getValuationMock.mockReset();
    getStocksMock.mockResolvedValue({ '688655': STOCK_METRICS });
    getValuationMock.mockResolvedValue({ stockCode: '688655', peTtm: 18.26, isLoss: false });
    getMock.mockResolvedValue({
      success: true,
      data: {
        schemaVersion: 1,
        generatedAt: '2026-10-19T14:44:00+08:00',
        tradeDate: '2026-10-19',
        center: { id: 'market', label: '全市场' },
        categories: [],
        industries: [{
          code: '270100',
          name: '电子',
          level: 1,
          metrics: { changePct: -0.85 },
          children: [],
        }],
        edges: [],
        stocks: {},
        dataSources: {},
      },
    });
  });

  it('在页眉内直接加载并展示八类资金画像', async () => {
    renderHeader(
      <MarketForceContextHeader
        stockCode="688655"
        stockName="迅捷兴"
        currentPrice={44.46}
        changePct={-0.54}
      />,
    );

    const panel = await screen.findByTestId('market-force-context-panel');
    expect(screen.queryByTestId('market-force-context-trigger')).not.toBeInTheDocument();
    await waitFor(() =>
      expect(getMock).toHaveBeenCalledWith(undefined, { slimStocks: true }),
    );
    await waitFor(() => expect(getStocksMock).toHaveBeenCalledWith(['688655']));
    await waitFor(() => expect(panel).toHaveTextContent('游资热钱'));
    expect(panel).toHaveTextContent('接口模拟 · 资金画像');
    expect(panel).toHaveTextContent('迅捷兴');
    const price = screen.getByTestId('market-force-current-price');
    const quote = screen.getByTestId('market-force-quote');
    const code = screen.getByTestId('market-force-stock-code');
    expect(price).toHaveTextContent('44.46');
    expect(price).toHaveStyle('color: var(--home-price-down)');
    expect(code.compareDocumentPosition(quote) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByTestId('market-force-current-change')).toHaveTextContent('-0.54%');
    expect(screen.getByTestId('market-force-sparkline')).toBeInTheDocument();
    const peTtm = await screen.findByTestId('market-force-pe-ttm');
    expect(peTtm).toHaveTextContent('市盈(TTM)');
    expect(peTtm).toHaveTextContent('18.26');
    expect(panel).toHaveTextContent('-8.99 亿');
    expect(panel).toHaveTextContent('机构席位');
    expect(panel).toHaveTextContent('+1.11 亿');
    expect(panel).toHaveTextContent('公募/私募');
    expect(panel).toHaveTextContent('3.00%');
    expect(panel).toHaveTextContent('高管/股东');
    expect(panel).toHaveTextContent('6 条变动');
    expect(panel).toHaveTextContent('融资盘');
    expect(panel).toHaveTextContent('-0.10 亿');
    expect(panel).toHaveTextContent('大宗交易');
    expect(panel).toHaveTextContent('+0.63 亿');
    expect(panel).toHaveTextContent('电子');
    expect(panel).toHaveTextContent('-0.85%');
    expect(panel).toHaveTextContent('相对强弱');
    const meta = screen.getByTestId('market-force-context-meta');
    expect(meta).toHaveTextContent('连动');
    expect(meta).toHaveTextContent('个股直连');
    expect(meta).toHaveTextContent('行业代理');
  });

  it('上涨时股价、涨跌幅和波线使用红色', async () => {
    renderHeader(
      <MarketForceContextHeader
        stockCode="688655"
        stockName="迅捷兴"
        currentPrice={45.48}
        changePct={2.3}
      />,
    );

    const price = await screen.findByTestId('market-force-current-price');
    expect(price).toHaveTextContent('45.48');
    expect(price).toHaveStyle('color: var(--home-price-up)');
    expect(screen.getByTestId('market-force-current-change')).toHaveTextContent('+2.30%');
  });

  it('资金画像接口未返回时，当前价格仍立即显示', () => {
    getMock.mockImplementation(() => new Promise(() => {}));
    renderHeader(
      <MarketForceContextHeader
        stockCode="002076"
        stockName="星光股份"
        currentPrice={2.45}
        changePct={9.87}
      />,
    );

    expect(screen.getByTestId('market-force-current-price')).toHaveTextContent('2.45');
    expect(screen.getByTestId('market-force-current-change')).toHaveTextContent('+9.87%');
    expect(screen.getByText(/当前价格已同步/)).toBeInTheDocument();
  });

  it('八类资金画像全部缺失时收敛为单行提示，不渲染整排占位格', async () => {
    getStocksMock.mockResolvedValue({});
    getMock.mockResolvedValue({
      success: true,
      data: {
        schemaVersion: 1,
        generatedAt: '2026-10-19T14:44:00+08:00',
        tradeDate: '2026-10-19',
        center: { id: 'market', label: '全市场' },
        categories: [],
        industries: [],
        edges: [],
        stocks: {},
        dataSources: {},
      },
    });
    renderHeader(
      <MarketForceContextHeader stockCode="002076" stockName="星光股份" currentPrice={2.45} changePct={1.2} />,
    );

    const empty = await screen.findByTestId('market-force-context-empty');
    expect(empty).toHaveTextContent('资金画像 8 项指标暂无数据');
    expect(screen.queryByText('游资热钱')).not.toBeInTheDocument();
    expect(screen.queryByTestId('market-force-context-meta')).not.toBeInTheDocument();
  });

  it('TTM 为正时即便静态 PE 为负也不能显示亏损', async () => {
    // 科翔股份 300903 实测：静态 PE -133.38（上年报亏损），TTM 279.41（滚动已盈利）
    getValuationMock.mockResolvedValue({
      stockCode: '300903',
      peTtm: 279.41,
      peStatic: -133.38,
      isLoss: false,
    });
    renderHeader(
      <MarketForceContextHeader
        stockCode="300903"
        stockName="科翔股份"
        currentPrice={75.46}
        changePct={-3.26}
      />,
    );

    const peTtm = await screen.findByTestId('market-force-pe-ttm');
    expect(peTtm).toHaveTextContent('279.41');
    expect(peTtm).not.toHaveTextContent('亏损');
  });

  it('市盈率(TTM)为负时显示亏损而不是负数', async () => {
    getValuationMock.mockResolvedValue({ stockCode: '002238', peTtm: -24.43, isLoss: true });
    renderHeader(
      <MarketForceContextHeader
        stockCode="002238"
        stockName="天威视讯"
        currentPrice={6.9}
        changePct={3.76}
      />,
    );

    const peTtm = await screen.findByTestId('market-force-pe-ttm');
    expect(peTtm).toHaveTextContent('市盈(TTM)');
    expect(peTtm).toHaveTextContent('亏损');
    expect(peTtm).not.toHaveTextContent('-24.43');
    await waitFor(() => expect(getValuationMock).toHaveBeenCalledWith('002238'));
  });

  it('融资盘净买为空时降级显示买入额而非 --', async () => {
    getStocksMock.mockResolvedValue({
      '688655': {
        ...STOCK_METRICS,
        marginNetBuyYi: null,
        marginBuyYi: 0.23,
        marginRepayYi: null,
      },
    });
    renderHeader(
      <MarketForceContextHeader
        stockCode="688655"
        stockName="迅捷兴"
        currentPrice={44.46}
        changePct={-0.54}
      />,
    );
    const panel = await screen.findByTestId('market-force-context-panel');
    await waitFor(() => expect(panel).toHaveTextContent('融资盘'));
    expect(panel).toHaveTextContent('买入 +0.23 亿');
    expect(panel).not.toHaveTextContent('净买 --');
  });

  it('无当前标的时不渲染页眉入口', () => {
    const { container } = render(<MarketForceContextHeader stockCode={null} />);
    expect(container).toBeEmptyDOMElement();
    expect(getMock).not.toHaveBeenCalled();
    expect(getValuationMock).not.toHaveBeenCalled();
  });
});
