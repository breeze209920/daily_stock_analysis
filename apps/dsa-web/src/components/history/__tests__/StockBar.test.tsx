import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SWRConfig } from 'swr';
import { notification } from '../../common/Message';
import { StockBar } from '../StockBar';
import type { StockBarItem as StockBarItemType } from '../../../types/analysis';
import { valueAssessmentApi } from '../../../api/valueAssessment';
import { newsLinkApi } from '../../../api/newsLink';
import { screeningApi } from '../../../api/screening';

vi.mock('../../../api/valueAssessment', () => ({
  valueAssessmentApi: {
    getValueAssessments: vi.fn(),
    refreshValueAssessments: vi.fn(),
    getValueAssessmentHistory: vi.fn(),
  },
}));

vi.mock('../../../api/screening', () => ({
  screeningApi: { getLatestTask: vi.fn() },
}));

vi.mock('../../../api/newsLink', () => ({
  newsLinkApi: {
    getLinkedStocks: vi.fn(),
    getStockSignal: vi.fn(),
  },
}));

const { getEngineSignalsMock } = vi.hoisted(() => ({ getEngineSignalsMock: vi.fn() }));
vi.mock('../../../api/stocks', () => ({
  stocksApi: { getEngineSignals: getEngineSignalsMock },
}));

const { youziOverviewMock } = vi.hoisted(() => ({ youziOverviewMock: vi.fn() }));
vi.mock('../../../api/youzi', () => ({
  youziApi: { overview: youziOverviewMock },
}));

let mockQuotes: Map<string, unknown> = new Map();
let mockLockedStocks: unknown[] = [];
const { technicalDataRef } = vi.hoisted(() => ({
  technicalDataRef: {
    value: {
      strategyByCode: new Map(),
      chipByCode: new Map(),
      indicatorsByCode: new Map(),
    },
  },
}));

vi.mock('../../../hooks', async () => {
  const actual = await vi.importActual<typeof import('../../../hooks')>('../../../hooks');
  return {
    ...actual,
    useRealtimeQuotesBatch: () => ({ quotes: mockQuotes, isLoading: false }),
    useStockBarTechnicalData: () => technicalDataRef.value,
  };
});

vi.mock('../../../api/lockedStocks', () => ({
  lockedStocksApi: {
    getLockedStocks: vi.fn().mockImplementation(() =>
      Promise.resolve({ success: true, data: mockLockedStocks }),
    ),
  },
}));

vi.mock('../../../stores/t0Store', () => ({
  useT0Store: { getState: () => ({ ensureT0: vi.fn() }) },
}));

// 做T信号尾盘纪律（北京时间 14:40 后强制平仓）会让全天任意时段跑测试产生时间依赖，
// 固定为非尾盘时段，保证用例在任何运行时间稳定通过
vi.mock('../../../utils/t0Shared', async () => {
  const actual = await vi.importActual<typeof import('../../../utils/t0Shared')>('../../../utils/t0Shared');
  return { ...actual, isSettlementPhaseNow: () => false };
});

const baseItem = (id: number, code: string, name: string): StockBarItemType => ({
  id,
  stockCode: code,
  stockName: name,
  sentimentScore: 60,
  operationAdvice: '观望',
  analysisCount: 1,
  lastAnalysisTime: '2026-08-04T02:00:00Z',
});

const items: StockBarItemType[] = [
  baseItem(1, '600519', '贵州茅台'),
  baseItem(2, '000001', '平安银行'),
  baseItem(3, '300750', '宁德时代'),
  baseItem(4, '002594', '比亚迪'),
];

const mockedGetAssessments = vi.mocked(valueAssessmentApi.getValueAssessments);
const mockedGetLinkedStocks = vi.mocked(newsLinkApi.getLinkedStocks);

describe('StockBar 分段式价值展示（卡片无评级标签）', () => {
  beforeEach(() => {
    mockQuotes = new Map();
    mockLockedStocks = [];
    technicalDataRef.value = {
      strategyByCode: new Map(),
      chipByCode: new Map(),
      indicatorsByCode: new Map(),
    };
    vi.mocked(screeningApi.getLatestTask).mockReset();
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({ status: 'pending', model_type: 'auto' } as never);
    mockedGetAssessments.mockReset();
    getEngineSignalsMock.mockReset();
    getEngineSignalsMock.mockResolvedValue({ items: [], cached: false });
    youziOverviewMock.mockReset();
    youziOverviewMock.mockResolvedValue({
      success: true,
      updateDate: '',
      updateTime: '',
      dataRange: '',
      totalLhbStocks: 0,
      activeYouziCount: 0,
      counts: { all: 0, hotMoney: 0, marketForce: 0, veteran: 0, privateFund: 0, consensus: 0, divergence: 0 },
      items: { all: [], hotMoney: [], marketForce: [], veteran: [], privateFund: [], consensus: [], divergence: [] },
      groups: [],
      simuInvestors: [],
    });
    mockedGetAssessments.mockResolvedValue({
      items: [
        {
          code: '600519',
          name: '贵州茅台',
          rating: 'high',
          rating_label: '高价值',
          decision: 'buy',
          decision_label: '值得入手',
          score: 78,
          stale: false,
          hold_signal: '多头排列，可继续持有',
          sell_signal: '跌破止损价再离场',
          assessed_at: '2026-08-04T03:10:00+08:00',
        },
        {
          code: '000001',
          name: '平安银行',
          rating: 'medium',
          rating_label: '中等价值',
          decision: 'hold',
          decision_label: '不建议入手',
          score: 55,
          stale: false,
          hold_signal: '支撑上方可持有',
          sell_signal: '跌破支撑即离场',
          assessed_at: '2026-08-04T03:10:00+08:00',
        },
        {
          code: '300750',
          name: '宁德时代',
          rating: 'low',
          rating_label: '低价值',
          decision: 'avoid',
          decision_label: '完全远离',
          score: 32,
          stale: false,
          hold_signal: '跌破止损位不宜持有',
          sell_signal: '破位建议离场',
          assessed_at: '2026-08-04T03:10:00+08:00',
        },
      ],
      last_updated_at: '2026-08-04T03:10:00+08:00',
      session: 'close',
    });
    mockedGetLinkedStocks.mockReset();
    mockedGetLinkedStocks.mockResolvedValue({
      success: true,
      data: {
        stocks: [
          {
            code: '600519',
            name: '贵州茅台',
            impact: 60,
            news_count: 2,
            fused_score: 56.4,
            stance: '偏多关注',
            explanation: '融合评估：资讯面偏多（权重 70%）+ 外围姿态偏多（权重 30%）',
            top_news: [{ title: '贵州茅台业绩预增超预期', source: '财联社', sentiment: 'positive' }],
            factors: [{ category: 'industry', category_label: '行业动态', keyword: '白酒' }],
          },
          {
            code: '000001',
            name: '平安银行',
            impact: -42,
            news_count: 3,
            fused_score: -38.5,
            stance: '偏空警惕',
            explanation: '融合评估：资讯面偏空（权重 70%）+ 外围姿态偏空（权重 30%）',
            top_news: [{ title: '平安银行处罚立案', source: '财联社', sentiment: 'negative' }],
            factors: [{ category: 'policy', category_label: '政策变动', keyword: '处罚' }],
          },
        ],
        meta: { lookback_hours: 24, event_count: 128, global_posture: 'risk_on', global_score: 1.2 },
      },
    });
  });

  const renderBar = () =>
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={items}
          isLoading={false}
          onItemClick={vi.fn()}
        />
      </SWRConfig>,
    );

  it('控制区按「评估 → 视图（页签+排序）→ 筛选」顺序排布，且页签收成 5 列 2 行', async () => {
    renderBar();

    const tabs = await screen.findByTestId('stock-bar-tabs');
    // 10 个页签：5 列 × 2 行（原先 4 列要占 3 行，是侧栏最大的纵向开销）
    expect(tabs.className).toContain('grid-cols-5');
    expect(tabs.querySelectorAll('[role="tab"]')).toHaveLength(10);

    // 排序并入同一张视图卡，不再单独占一行浮条
    const sortGroup = screen.getByRole('group', { name: '个股排序方式' });
    expect(tabs.parentElement?.contains(sortGroup)).toBe(true);

    // 视图卡整体排在「实时盯盘」筛选行之前
    const liveRow = screen.getByText('实时盯盘');
    const following = Node.DOCUMENT_POSITION_FOLLOWING;
    expect(sortGroup.compareDocumentPosition(liveRow) & following).toBeTruthy();

    // 智能评估状态条仍在视图卡之前（状态 → 视图 → 筛选 → 列表）
    const assessButton = screen.getByRole('button', { name: '启动全方位个股智能评估' });
    expect(assessButton.compareDocumentPosition(tabs) & following).toBeTruthy();
  });

  it('今日推荐选项卡展示最新精选池并默认置顶', async () => {
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({
      _id: 't1',
      status: 'completed',
      model_type: 'auto',
      completed_at: '2026-08-08T02:30:00Z',
      final_stocks: [
        { code: '300502', name: '新易盛', score: 88, stars: 4, reason: '光模块龙头，业绩超预期', short_term: '看多', mid_term: '看多', long_term: '看多', risk: 'r', advice: 'a', price: 421.87, change_pct: 2.1 },
        { code: '603338', name: '浙江鼎力', score: 86, stars: 4, reason: '工程机械景气回升', short_term: '看多', mid_term: '看多', long_term: '看多', risk: 'r', advice: 'a', price: 56.66, change_pct: -0.5 },
      ],
    } as never);

    renderBar();
    // 默认回落顺序：今日推荐优先 → 精选池直接展示
    await waitFor(() => {
      expect(screen.getByText(/今日精选（2 只）/)).toBeInTheDocument();
    });
    expect(screen.getByRole('tab', { name: /今日推荐/ })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('新易盛')).toBeInTheDocument();
    expect(screen.getByText('浙江鼎力')).toBeInTheDocument();
    expect(screen.getByText('421.87')).toBeInTheDocument();
  });

  it('今日推荐精选池展示股票信息、短期观点与推荐理由', async () => {
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({
      _id: 't3',
      status: 'completed',
      model_type: 'auto',
      completed_at: '2026-08-08T02:30:00Z',
      direction: 'sparrow',
      strategy: 'sparrow_playbook',
      strategy_name: '麻雀战法',
      market_regime: { regime: 'weak', label: '震荡偏弱', position: '轻仓操作', take_profit_pct: 2.0 },
      final_stocks: [
        {
          code: '600000', name: '测试股', score: 95, stars: 5, reason: '买入区间 10.99~11.11；止盈 11.31（+2.0%）；止损 11.05（破成本离场）。多头排列', short_term: '次日冲高+2%~3%止盈', mid_term: '小利即走', long_term: '复利制胜', risk: 'r', advice: 'a', price: 11.05, change_pct: 1.5,
          sparrow: {
            signal: 'buy', score: 55, regime: '震荡偏弱',
            trade_card: { buy_price_low: 10.99, buy_price_high: 11.11, take_profit_price: 11.31, take_profit_pct: 2.0, stop_loss_price: 11.05 },
            vetoes: [],
          },
        },
      ],
    } as never);

    renderBar();
    await waitFor(() => {
      expect(screen.getByText(/今日精选（1 只）/)).toBeInTheDocument();
    });
    // 精选池卡片：评分徽章 + 现价 + 涨跌幅 + 短期观点 + 推荐理由
    expect(screen.getByText('测试股')).toBeInTheDocument();
    expect(screen.getByText(/95分/)).toBeInTheDocument();
    expect(screen.getByText('11.05')).toBeInTheDocument();
    expect(screen.getByText('+1.50%')).toBeInTheDocument();
    expect(screen.getByText(/短期 次日冲高\+2%~3%止盈/)).toBeInTheDocument();
    expect(screen.getByText(/买入区间 10.99~11.11；止盈 11.31/)).toBeInTheDocument();
  });

  it('今日推荐点击：未跟踪标的提交深度分析，已跟踪打开报告', async () => {
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({
      _id: 't2',
      status: 'completed',
      model_type: 'auto',
      completed_at: '2026-08-08T02:30:00Z',
      final_stocks: [
        { code: '300502', name: '新易盛', score: 88, stars: 4, reason: '光模块龙头', short_term: '看多', mid_term: '看多', long_term: '看多', risk: 'r', advice: 'a', price: 421.87, change_pct: 2.1 },
        { code: '600519', name: '贵州茅台', score: 80, stars: 4, reason: '白酒龙头', short_term: '看多', mid_term: '看多', long_term: '看多', risk: 'r', advice: 'a', price: 1800, change_pct: 1.0 },
      ],
    } as never);
    const onAddStock = vi.fn();
    const onItemClick = vi.fn();
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={items}
          isLoading={false}
          onItemClick={onItemClick}
          onAddStock={onAddStock}
        />
      </SWRConfig>,
    );
    await waitFor(() => {
      expect(screen.getByText(/今日精选（2 只）/)).toBeInTheDocument();
    });

    // 未跟踪：提交深度分析（带名称）
    fireEvent.click(screen.getByText('新易盛'));
    await waitFor(() => {
      expect(onAddStock).toHaveBeenCalledWith('300502', '新易盛', 'manual');
    });

    // 已跟踪（贵州茅台在个股栏）：打开历史报告
    fireEvent.click(screen.getByText('贵州茅台'));
    await waitFor(() => {
      expect(onItemClick).toHaveBeenCalled();
    });
  });

  it('renders value tabs with counts and defaults to the high-value tab', async () => {
    renderBar();
    await waitFor(() => expect(mockedGetAssessments).toHaveBeenCalled());
    // 选项卡：持仓 / 高价值 / 中等价值 / 低价值 / 待评估
    expect(await screen.findByRole('tab', { name: /高价值/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /中等价值/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /低价值/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /待评估/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /💼 持仓/ })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: /资讯信号/ })).toBeInTheDocument();
    // 默认激活「高价值」：分段标题带各档数量
    expect(await screen.findByText(/值得入手 \(1\)/)).toBeInTheDocument();
  });

  it('大佬动向页展示游资席位与牛散私募持有线索', async () => {
    youziOverviewMock.mockResolvedValue({
      success: true,
      updateDate: '2026-09-18',
      updateTime: '2026-09-18 18:00:15',
      dataRange: '5个交易日',
      totalLhbStocks: 280,
      activeYouziCount: 2,
      counts: { all: 1, hotMoney: 1, marketForce: 0, veteran: 1, privateFund: 1, consensus: 1, divergence: 0 },
      items: {
        all: [{
          code: '600519',
          name: '贵州茅台',
          youzis: ['赵老哥', '牛散葛卫东'],
          youziCount: 2,
          latestDate: '2026-09-18',
          firstDate: '2026-09-16',
          changeRate: 4.2,
          holdings: [{
            investor: '牛散葛卫东',
            period: '2026-06-30',
            style: '低价长线',
            change: '增',
            sharesTenThousand: 100.5,
            name: '贵州茅台',
          }],
          categories: ['hot_money', 'veteran', 'private_fund'],
          system: {
            available: true,
            direction: '偏多',
            score: 72,
            probability: 68,
            valueScore: 76,
            action: '关注',
            reason: '资金与系统形成共识',
          },
          score: 82,
          direction: '偏多',
          capitalDirection: '资金偏多',
          consensus: true,
          divergence: false,
          reason: '游资/席位共同参与 2 家 · 牛散/私募披露 1 条',
          tags: ['赵老哥', '牛散葛卫东'],
        }],
        hotMoney: [],
        marketForce: [],
        veteran: [],
        privateFund: [],
        consensus: [],
        divergence: [],
      },
      groups: [],
      simuInvestors: [],
    } as never);

    renderBar();
    const tab = await screen.findByRole('tab', { name: /大佬动向/ });
    await waitFor(() => expect(within(tab).getByText('1')).toBeInTheDocument());
    fireEvent.click(tab);

    expect(await screen.findByText('大佬持仓与入场线索')).toBeVisible();
    expect(screen.getByText(/数据 2026-09-18 18:00:15/)).toBeVisible();
    expect(screen.getAllByText('贵州茅台').length).toBeGreaterThan(0);
    expect(screen.getAllByText('牛散葛卫东').length).toBeGreaterThan(0);
    expect(screen.getAllByText('增持').length).toBeGreaterThan(0);
  });

  it('顶部买入时机与卡片使用同一套技术指标口径', async () => {
    technicalDataRef.value = {
      strategyByCode: new Map(),
      chipByCode: new Map(),
      indicatorsByCode: new Map([
        ['600519', { macdDIF: 1.2, macdDEA: 0.8, rsi: 55, kdjK: 32, kdjD: 24, kdjJ: 48 }],
      ]),
    };
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519',
        price: 100,
        prevClose: 98,
        changePct: 2.04,
        volumeRatio: 1.2,
        high: 101,
        low: 98.2,
        open: 99,
        isTrading: true,
        marketPhase: 'intraday',
      }],
    ]);

    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={[{
            ...baseItem(1, '600519', '贵州茅台'),
            action: 'hold',
            lastAnalysisTime: new Date().toISOString(),
          }]}
          isLoading={false}
          onItemClick={vi.fn()}
        />
      </SWRConfig>,
    );

    expect(await screen.findByText(/1 入场机会/)).toBeInTheDocument();
  });

  it('资讯信号选项卡展示全球资讯关联信号与融合姿态', async () => {
    renderBar();
    fireEvent.click(screen.getByRole('tab', { name: /资讯信号/ }));
    expect(await screen.findByText(/全球资讯 → 个股影响信号/)).toBeInTheDocument();
    // 资讯面 × 外围姿态融合：偏多关注 / 偏空警惕
    expect(await screen.findByText(/偏多关注/)).toBeInTheDocument();
    expect(screen.getByText(/偏空警惕/)).toBeInTheDocument();
    expect(screen.getAllByText(/贵州茅台/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/平安银行/).length).toBeGreaterThan(0);
    expect(screen.getByText(/外围偏多/)).toBeInTheDocument();
    expect(screen.getByText(/128 条资讯/)).toBeInTheDocument();
    // 关键影响因素标签
    expect(screen.getByText('白酒')).toBeInTheDocument();
  });

  it('资讯信号个股点击直达个股控制台详情', async () => {
    const onOpenStockConsole = vi.fn();
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={items}
          isLoading={false}
          onItemClick={vi.fn()}
          onOpenStockConsole={onOpenStockConsole}
        />
      </SWRConfig>,
    );
    fireEvent.click(screen.getByRole('tab', { name: /资讯信号/ }));
    await screen.findByText(/全球资讯 → 个股影响信号/);
    const newsPanel = screen.getByRole('tabpanel', { name: /资讯信号/ });
    const card = within(newsPanel).getByRole('button', { name: /贵州茅台/ });
    fireEvent.click(card);
    await waitFor(() => expect(onOpenStockConsole).toHaveBeenCalledWith('600519'));
  });

  it('groups stocks into their value tabs', async () => {
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    expect(screen.getByRole('button', { name: /^贵州茅台 600519 历史记录$/ })).toBeInTheDocument();
    // 切到「低价值」：宁德时代归入该档
    fireEvent.click(screen.getByRole('tab', { name: /低价值/ }));
    expect(await screen.findByText(/完全远离 \(1\)/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^宁德时代 300750 历史记录$/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^贵州茅台 600519 历史记录$/ })).not.toBeInTheDocument();
    // 切到「中等价值」：平安银行归入该档
    fireEvent.click(screen.getByRole('tab', { name: /中等价值/ }));
    expect(await screen.findByText(/不建议入手 \(1\)/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^平安银行 000001 历史记录$/ })).toBeInTheDocument();
  });

  it('shows last update time and keeps cards free of rating badges', async () => {
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    expect(screen.getByText(/更新 \d{2}:\d{2}/)).toBeInTheDocument();
    expect(screen.getByText(/收盘后/)).toBeInTheDocument();
    // 评级文字只出现在选项卡与当前档位标题，卡片上不再单独贴评级标签
    expect(screen.getAllByText(/高价值/)).toHaveLength(2);
    expect(screen.getAllByText(/中等价值/)).toHaveLength(1);
    expect(screen.getAllByText(/低价值/)).toHaveLength(1);
  });

  it('keeps unassessed stocks visible in the pending tab', async () => {
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    // 比亚迪未评估 → 切到「待评估」选项卡查看
    fireEvent.click(screen.getByRole('tab', { name: /待评估/ }));
    expect(await screen.findByText(/待评估标的/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^比亚迪 002594 历史记录$/ })).toBeInTheDocument();
  });

  it('持仓与价值选项卡分离：持仓状态不再影响价值评级视图', async () => {
    mockLockedStocks = [{
      id: 1, code: '600519', name: '贵州茅台',
      buy_price: 100, lock_price: 100, volume: 100,
      status: 'active', priority: 'high', locked_at: '2026-08-01T00:00:00+08:00',
      total_realized_pnl: 0, total_fee: 0, created_at: '', updated_at: '',
    }];
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 150, open: 149, high: 152, low: 148,
        prevClose: 149, changePct: 0.67, volumeRatio: 1.2,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    // 价值选项卡中不出现「持仓盯盘」总览（持仓不再置顶混排）
    expect(screen.queryByText(/💼 持仓盯盘/)).not.toBeInTheDocument();
    // 切到「持仓」选项卡：出现持仓总览与持仓个股卡片
    fireEvent.click(within(screen.getByTestId('stock-bar-tabs')).getByRole('tab', { name: /持仓/ }));
    expect(await screen.findByText(/💼 持仓盯盘/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^贵州茅台 600519 历史记录$/ })).toBeInTheDocument();
  });

  it('空档位展示空态文案而非静默跳走（交互可预期）', async () => {
    // 低价值档为空：仅 600519(high) / 000001(medium) / 002594(pending)
    mockedGetAssessments.mockResolvedValue({
      items: [
        {
          code: '600519', name: '贵州茅台', rating: 'high', rating_label: '高价值',
          decision: 'buy', decision_label: '值得入手', score: 78, stale: false,
        },
        {
          code: '000001', name: '平安银行', rating: 'medium', rating_label: '中等价值',
          decision: 'hold', decision_label: '不建议入手', score: 55, stale: false,
        },
      ],
      last_updated_at: '2026-08-04T03:10:00+08:00',
      session: 'close',
    });
    // 仅两只股票（高价值 + 中等价值），低价值档为空；
    // 使用独立 items（SWR key 与其它用例不同），避免全局缓存复用旧 mock
    render(
      <StockBar
        items={[baseItem(1, '600519', '贵州茅台'), baseItem(2, '000001', '平安银行')]}
        isLoading={false}
        onItemClick={vi.fn()}
      />,
    );
    await screen.findByText(/值得入手 \(1\)/);
    // 点击空档位「低价值」：展示空态文案
    fireEvent.click(screen.getByRole('tab', { name: /低价值/ }));
    expect(await screen.findByText(/暂无低价值个股/)).toBeInTheDocument();
    // 点击空档位「持仓」：展示空态文案
    fireEvent.click(within(screen.getByTestId('stock-bar-tabs')).getByRole('tab', { name: /持仓/ }));
    expect(await screen.findByText(/暂无持仓个股/)).toBeInTheDocument();
  });

  it('持仓选项卡提示未加入个股栏的额外持仓', async () => {
    mockLockedStocks = [
      {
        id: 1, code: '600519', name: '贵州茅台',
        buy_price: 100, lock_price: 100, volume: 100,
        status: 'active', priority: 'high', locked_at: '2026-08-01T00:00:00+08:00',
        total_realized_pnl: 0, total_fee: 0, created_at: '', updated_at: '',
      },
      {
        id: 2, code: '601318', name: '中国平安',
        buy_price: 50, lock_price: 50, volume: 200,
        status: 'active', priority: 'high', locked_at: '2026-08-01T00:00:00+08:00',
        total_realized_pnl: 0, total_fee: 0, created_at: '', updated_at: '',
      },
    ];
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 150, prevClose: 149, changePct: 0.67, volumeRatio: 1.2,
        isTrading: false, marketPhase: 'postmarket', tradeDate: '2026-08-05',
      }],
      ['601318', {
        stockCode: '601318', price: 60, prevClose: 59, changePct: 1.69, volumeRatio: 1.1,
        isTrading: false, marketPhase: 'postmarket', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    fireEvent.click(within(screen.getByTestId('stock-bar-tabs')).getByRole('tab', { name: /持仓/ }));
    expect(await screen.findByText(/另有 1 只持仓未加入个股栏/)).toBeInTheDocument();
  });

  it('选项卡使用 tablist/tab 语义并标注当前选中项', async () => {
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    const tablist = screen.getByRole('tablist', { name: /个股栏视图切换/ });
    const highTab = within(tablist).getByRole('tab', { name: /高价值/ });
    expect(highTab).toHaveAttribute('aria-selected', 'true');
    const holdingsTab = within(tablist).getByRole('tab', { name: /持仓/ });
    expect(holdingsTab).toHaveAttribute('aria-selected', 'false');
  });

  it('添加股票：未跟踪时提交深度分析任务', async () => {
    const onAddStock = vi.fn();
    render(
      <StockBar
        items={items}
        isLoading={false}
        onItemClick={vi.fn()}
        onAddStock={onAddStock}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: '添加' }));
    const input = screen.getByPlaceholderText(/输入代码/);
    fireEvent.change(input, { target: { value: '601318' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(onAddStock).toHaveBeenCalled());
    expect(onAddStock).toHaveBeenCalledWith('601318', undefined, 'manual');
  });

  it('添加股票：已在个股栏时提示且不重复提交', async () => {
    const onAddStock = vi.fn();
    render(
      <StockBar
        items={items}
        isLoading={false}
        onItemClick={vi.fn()}
        onAddStock={onAddStock}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: '添加' }));
    const input = screen.getByPlaceholderText(/输入代码/);
    fireEvent.change(input, { target: { value: '600519' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(await screen.findByText('已在个股栏')).toBeInTheDocument();
    expect(onAddStock).not.toHaveBeenCalled();
  });

  it('开市状态展示交易日与开盘信息（实时评估时效性）', async () => {
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 1500, open: 1490, high: 1520, low: 1480,
        prevClose: 1495, changePct: 0.33, volumeRatio: 1.2,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    expect(await screen.findByText('开市中')).toBeInTheDocument();
    expect(screen.getByText('08-05')).toBeInTheDocument();
    expect(screen.getByText(/开盘 1490\.00/)).toBeInTheDocument();
  });

  it('非开市状态弱化展示休市信息', async () => {
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 1500, prevClose: 1495, changePct: 0.33,
        isTrading: false, marketPhase: 'postmarket', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    expect(await screen.findByText('已收盘')).toBeInTheDocument();
    // 已收盘时不展示「开盘」信息
    expect(screen.queryByText(/开盘/)).not.toBeInTheDocument();
  });

  it('开市且满足做T条件时展示做T信号徽标', async () => {
    // 价格显著低于日内均价（下偏超过 5 格）→ 低吸信号
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 9.0, open: 10.0, high: 10.0, low: 9.0,
        prevClose: 10.0, changePct: -10, volumeRatio: 2.0,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    expect(await screen.findByText(/做T低吸/)).toBeInTheDocument();
  });

  it('锁定个股展示止损位并在破位时给出离场信号', async () => {
    mockLockedStocks = [{
      id: 1, code: '600519', name: '贵州茅台',
      buy_price: 100, lock_price: 100, volume: 100,
      status: 'active', priority: 'high', locked_at: '2026-08-01T00:00:00+08:00',
      total_realized_pnl: 0, total_fee: 0, created_at: '', updated_at: '',
    }];
    // 当日最低 91 已击穿止损位 92（买入价 -8%）
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 95, open: 96, high: 97, low: 91,
        prevClose: 100, changePct: -5, volumeRatio: 1.1,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    expect(await screen.findByText(/止损 92\.00/)).toBeInTheDocument();
    expect(screen.getByText(/⚠ 离场/)).toBeInTheDocument();
    // 卡片建议与 antd 离场通知可能同时命中，容忍多匹配
    expect((await screen.findAllByText(/减仓 50%/)).length).toBeGreaterThan(0);
  });

  it('开市做T信号展示买/卖/损提示价', async () => {
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 9.0, open: 10.0, high: 10.0, low: 9.0,
        prevClose: 10.0, changePct: -10, volumeRatio: 2.0,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    await screen.findByText(/值得入手 \(1\)/);
    // 做T提示行存在（买/卖/损 前缀之一）
    expect(await screen.findByText('买')).toBeInTheDocument();
  });

  it('逼近止损位（距 2% 内）时展示黄色预警与距离', async () => {
    mockLockedStocks = [{
      id: 1, code: '600519', name: '贵州茅台',
      buy_price: 100, lock_price: 100, volume: 100,
      status: 'active', priority: 'high', locked_at: '2026-08-01T00:00:00+08:00',
      total_realized_pnl: 0, total_fee: 0, created_at: '', updated_at: '',
    }];
    // 当前价 93，止损位 92 → 距 1.1%，未击穿
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 93, open: 96, high: 97, low: 92.5,
        prevClose: 100, changePct: -7, volumeRatio: 1.1,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    renderBar();
    expect(await screen.findByText(/距 1\.1%/)).toBeInTheDocument();
    expect(screen.queryByText(/⚠ 已破止损/)).not.toBeInTheDocument();
  });

  it('添加未跟踪股票时给出提交反馈提示', async () => {
    render(
      <StockBar
        items={items}
        isLoading={false}
        onItemClick={vi.fn()}
        onAddStock={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: '添加' }));
    const input = screen.getByPlaceholderText(/输入代码/);
    fireEvent.change(input, { target: { value: '601318' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(screen.getAllByText('已提交深度分析').length).toBeGreaterThan(0));
  });

  it('不再渲染重复的直达中控台搜索框', () => {
    render(
      <StockBar
        items={items}
        isLoading={false}
        onItemClick={vi.fn()}
        onAddStock={vi.fn()}
      />,
    );

    expect(screen.queryByPlaceholderText('搜索个股，直达中控台')).not.toBeInTheDocument();
    expect(screen.queryByText(/选中即进入该股中控台/)).not.toBeInTheDocument();
  });
});

describe('StockBar 引擎评分排序', () => {
  beforeEach(() => {
    mockQuotes = new Map();
    mockLockedStocks = [];
    vi.mocked(screeningApi.getLatestTask).mockReset();
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({ status: 'pending', model_type: 'auto' } as never);
    getEngineSignalsMock.mockReset();
    getEngineSignalsMock.mockResolvedValue({ items: [], cached: false });
  });

  // 引擎信号接口带 SWR 全局缓存去重：每用例给独立缓存，确保 fetcher 必被调用
  const renderBar = () =>
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={items}
          isLoading={false}
          onItemClick={vi.fn()}
        />
      </SWRConfig>,
    );

  it('切换「引擎」排序后全部页按评分降序展示', async () => {
    // 引擎评分：平安银行 85 > 宁德时代 55 > 贵州茅台 32，比亚迪无信号（沉底）
    getEngineSignalsMock.mockResolvedValue({
      items: [
        { stock_code: '600519', available: true, score: 32, action_label: '看空' },
        { stock_code: '000001', available: true, score: 85, action_label: '强买' },
        { stock_code: '300750', available: true, score: 55, action_label: '中性' },
      ],
      cached: false,
    });
    renderBar();
    // 进入「全部」页，再切换引擎排序（tab 面板经 AnimatePresence 延迟挂载，需异步等待）
    fireEvent.click(await screen.findByRole('tab', { name: /全部/ }));
    fireEvent.click(screen.getByRole('button', { name: /按引擎评分降序/ }));
    expect(await screen.findByText(/⚙ 智能引擎评分视图/)).toBeInTheDocument();
    // 轮询等待：SWR 异步触发引擎信号接口 → 旧面板退场 → 引擎数据到达后排序生效。
    // 期望顺序：平安银行(85) → 宁德时代(55) → 贵州茅台(32) → 比亚迪(无信号沉底)
    await waitFor(
      () => {
        expect(getEngineSignalsMock).toHaveBeenCalled();
        expect(screen.queryByText(/待评估标的/)).not.toBeInTheDocument();
        const buttons = screen.getAllByRole('button', { name: /历史记录$/ });
        const names = buttons.map((b) => b.getAttribute('aria-label') || '');
        const idx = (code: string) => names.findIndex((n) => n.includes(code));
        expect(idx('000001')).toBeGreaterThanOrEqual(0);
        expect(idx('000001')).toBeLessThan(idx('300750'));
        expect(idx('300750')).toBeLessThan(idx('600519'));
        expect(idx('600519')).toBeLessThan(idx('002594'));
      },
      { timeout: 4000 },
    );
  });

  it('默认价值排序不展示引擎评分视图', async () => {
    getEngineSignalsMock.mockResolvedValue({
      items: [{ stock_code: '600519', available: true, score: 85, action_label: '强买' }],
      cached: false,
    });
    renderBar();
    fireEvent.click(await screen.findByRole('tab', { name: /全部/ }));
    expect(await screen.findByText(/高价值 \(1\)/)).toBeInTheDocument();
    expect(screen.queryByText(/⚙ 引擎评分视图/)).not.toBeInTheDocument();
  });
});

describe('StockBar 预警浮窗直达个股控制台', () => {
  beforeEach(() => {
    mockQuotes = new Map();
    mockLockedStocks = [];
    vi.mocked(screeningApi.getLatestTask).mockReset();
    vi.mocked(screeningApi.getLatestTask).mockResolvedValue({ status: 'pending', model_type: 'auto' } as never);
    mockedGetAssessments.mockReset();
    getEngineSignalsMock.mockReset();
    getEngineSignalsMock.mockResolvedValue({ items: [], cached: false });
    mockedGetAssessments.mockResolvedValue({ items: [], last_updated_at: null, session: 'close' });
  });

  it('「最佳击球点」预警浮窗点击直达个股控制台详情', async () => {
    // 清掉此前测试遗留的 antd 通知（15s 未消失，避免文本多匹配）
    notification.destroy();
    const onOpenStockConsole = vi.fn();
    // 构造与真实预警一致的入场场景：AI建议买入(40) + 无技术数据(15) + 强势上涨量比1.7(20) + 筹码暂缺(5) = 80 → prime_entry
    const entryItems: StockBarItemType[] = items.map((i) =>
      i.stockCode === '600519' ? { ...i, action: 'buy' as const, lastAnalysisTime: new Date().toISOString() } : i,
    );
    mockQuotes = new Map([
      ['600519', {
        stockCode: '600519', price: 34.75, open: 33.5, high: 35.0, low: 33.4,
        prevClose: 33.51, changePct: 3.7, volumeRatio: 1.7,
        isTrading: true, marketPhase: 'intraday', tradeDate: '2026-08-05',
      }],
    ]);
    render(
      <SWRConfig value={{ provider: () => new Map() }}>
        <StockBar
          items={entryItems}
          isLoading={false}
          onItemClick={vi.fn()}
          onOpenStockConsole={onOpenStockConsole}
        />
      </SWRConfig>,
    );

    // 同类提醒按 groupKey 聚合为一张卡片：标题为分组名「🚀 入场机会」+ 数量
    expect(await screen.findByText('🚀 入场机会')).toBeInTheDocument();
    expect(screen.getByText(/^1\s*只$/)).toBeInTheDocument();

    // 点击分组卡片内的个股条目 → 触发 onOpenStockConsole(code)
    fireEvent.click(screen.getByRole('button', { name: '直达「贵州茅台 (600519)」控制台详情' }));
    await waitFor(() => expect(onOpenStockConsole).toHaveBeenCalledWith('600519'));
  });
});
