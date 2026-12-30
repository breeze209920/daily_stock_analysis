import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { StockBarItemComponent } from '../StockBarItem';
import type { StockBarItem } from '../../../types/analysis';
import type { RealtimeQuote } from '../../../api/kline';
import type { YouziOverviewItem } from '../../../api/youzi';
import { useT0Store } from '../../../stores/t0Store';
import { useStockPoolStore } from '../../../stores/stockPoolStore';

vi.mock('../../charts/IntradayMiniChart', () => ({
  IntradayMiniChart: () => <div data-testid="intraday-mini" />,
}));

const tradingQuote: RealtimeQuote = {
  stockCode: '600519',
  stockName: '贵州茅台',
  price: 1500.5,
  open: 1490,
  high: 1510,
  low: 1480,
  prevClose: 1490,
  change: 10.5,
  changePct: 0.7,
  volume: 1000,
  amount: 1500000,
  turnoverRate: 0.5,
  volumeRatio: 1.2,
  marketPhase: 'intraday',
  tradeDate: '2026-08-09',
  isTrading: true,
  updatedAt: '2026-08-09T10:00:00+08:00',
  dataSource: 'test',
};

const issue1600Item: StockBarItem = {
  id: 1,
  stockCode: '600519',
  stockName: '贵州茅台股票股份有限公司',
  sentimentScore: 62,
  operationAdvice: '观望',
  analysisCount: 2,
  lastAnalysisTime: '2026-05-31T04:52:00Z',
  marketPhaseSummary: {
    market: 'CN',
    phase: 'non_trading',
    warnings: [],
  },
};

const peopleSignal: YouziOverviewItem = {
  code: '600519',
  name: '贵州茅台',
  youzis: ['赵老哥', '牛散葛卫东'],
  youziCount: 2,
  latestDate: '2026-09-18',
  firstDate: '2026-09-16',
  changeRate: 4.2,
  holdings: [
    {
      investor: '牛散葛卫东',
      period: '2026-06-30',
      style: '低价长线',
      change: '增',
      sharesTenThousand: 100.5,
      name: '贵州茅台',
    },
    {
      investor: '徐开东',
      period: '2026-06-30',
      style: '成长',
      change: '新',
      sharesTenThousand: 80,
      name: '贵州茅台',
    },
  ],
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
  reason: '游资/席位共同参与 2 家 · 牛散/私募披露 2 条',
  tags: ['赵老哥', '牛散葛卫东'],
};

describe('StockBarItemComponent', () => {
  it('shows the intraday mini chart when the market is trading', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        quote={tradingQuote}
      />,
    );
    expect(screen.getByText('分时')).toBeInTheDocument();
    expect(screen.getByTestId('intraday-mini')).toBeInTheDocument();
  });

  it('hides the intraday mini chart when the market is not trading', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
      />,
    );
    expect(screen.queryByText('分时')).not.toBeInTheDocument();
    expect(screen.queryByTestId('intraday-mini')).not.toBeInTheDocument();
  });

  it('keeps market phase in the meta row instead of the action badge', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    const badge = screen.getByTestId('history-card-badge');
    const meta = screen.getByTestId('history-card-meta');

    expect(within(badge).getByText('观望')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /删除 贵州茅台股票股份有限公司 历史记录/ })).toBeInTheDocument();
    expect(within(badge).queryByText('CN · 非交易日')).not.toBeInTheDocument();
    expect(within(meta).getByText('CN · 非交易日')).toBeVisible();

    expect(screen.getByText('贵州茅台股票股份有限公司')).toBeVisible();
    expect(
      screen.getByRole('button', {
        name: /^贵州茅台股票股份有限公司 600519 历史记录$/,
      }),
    ).toBeInTheDocument();
  });

  it('大盘卡片的「大盘」徽标跟随市场阶段放在 meta 行', () => {
    render(
      <StockBarItemComponent
        item={{ ...issue1600Item, stockCode: 'MARKET', stockName: '大盘复盘' }}
        isViewing={false}
        onClick={vi.fn()}
        isMarketReview={true}
      />,
    );

    const meta = screen.getByTestId('history-card-meta');
    const badge = screen.getByTestId('history-card-badge');

    // 标题行不再放徽标：徽标随市场阶段一起落在 meta 行，避免挤压「大盘复盘」与 MARKET 代码
    expect(within(meta).getByTestId('history-card-badge')).toBeInTheDocument();
    expect(within(badge).getByText('大盘')).toBeInTheDocument();
    expect(within(meta).getByText('CN · 非交易日')).toBeVisible();
  });

  it('「监」按钮把个股加入 T+0 监控矩阵，再次点击移出', () => {
    useT0Store.setState({ t0Watchlist: [] });
    useStockPoolStore.setState({ t0NavSeq: 0 });

    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
      />,
    );

    const button = screen.getByTestId('stock-bar-t0-toggle');
    expect(button).toHaveTextContent('监');
    expect(button).toHaveAttribute('aria-pressed', 'false');

    fireEvent.click(button);
    expect(useT0Store.getState().t0Watchlist).toContain('600519');
    // 加入后请求首页滚动定位到 T+0 监控矩阵
    expect(useStockPoolStore.getState().t0NavSeq).toBe(1);
    expect(button).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(button);
    expect(useT0Store.getState().t0Watchlist).not.toContain('600519');
    expect(button).toHaveAttribute('aria-pressed', 'false');
  });

  it('价格下方展示预测/实时 OHLC 与 LC（低→收）', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        quote={{
          stockCode: '600519',
          price: 10.9,
          open: 10.5,
          high: 11.0,
          low: 10.2,
          prevClose: 10.4,
          changePct: 4.81,
          isTrading: true,
          updatedAt: '',
        }}
        prediction={{
          open: 10.6,
          high: 11.2,
          low: 10.0,
          close: 11.0,
          prevClose: 10.4,
          confidence: 0.6,
          probUp: 0.7,
          changePct: 5.77,
          source: 'panel',
          targetDate: '2026-11-02',
          rawOpen: 10.6,
          rawHigh: 11.2,
          rawLow: 10.0,
          rawClose: 11.0,
          note: '',
        }}
      />,
    );

    const predRow = screen.getByTestId('stock-bar-pred-ohlc');
    expect(within(predRow).getByText('11.00')).toBeInTheDocument();
    // 预LC =（预测收 11.0 - 预测低 10.0）/ 10.0 = +10.00%（LC 独立换行）
    expect(screen.getByTestId('stock-bar-pred-lc')).toHaveTextContent(/LC\s*\+10\.00%/);

    // 双行展示：实时四价同样保留，与预测四价上下对照
    const dayRow = screen.getByTestId('stock-bar-day-ohlc');
    expect(within(dayRow).getByText('10.90')).toBeInTheDocument();
    // 今LC =（现价 10.9 - 今日低 10.2）/ 10.2 ≈ +6.86%
    expect(screen.getByTestId('stock-bar-day-lc')).toHaveTextContent(/LC\s*\+6\.86%/);
  });

  it('非交易时段把行情四价和价格标成收盘快照，不把 C 当现价', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        quote={{
          ...tradingQuote,
          isTrading: false,
          marketPhase: 'non_trading',
          tradeDate: '2026-12-18',
          price: 17.97,
          open: 18.64,
          high: 18.85,
          low: 17.87,
          prevClose: 18.44,
          changePct: -2.55,
        }}
        prediction={{
          open: 18.22,
          high: 18.54,
          low: 17.87,
          close: 17.87,
          prevClose: 17.97,
          confidence: 0.6,
          probUp: 0.312,
          changePct: -0.56,
          source: 'panel',
          targetDate: '2026-12-21',
          rawOpen: 18.22,
          rawHigh: 18.54,
          rawLow: 17.87,
          rawClose: 17.87,
          note: '',
        }}
      />,
    );

    expect(screen.getByTestId('stock-bar-quote-basis')).toHaveTextContent('收');
    const dayRow = screen.getByTestId('stock-bar-day-ohlc');
    expect(dayRow.getAttribute('data-quote-state')).toBe('snapshot');
    expect(screen.getByTestId('stock-bar-day-lc')).toHaveTextContent(/近\s*LC/);
    expect(within(dayRow).getByText('17.97')).toBeInTheDocument();
    const predRow = screen.getByTestId('stock-bar-pred-ohlc');
    expect(within(predRow).getAllByText('17.87').length).toBeGreaterThan(0);
  });

  it('行情或预测四价非法时降级为 --，不渲染 NaN / Infinity', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        quote={{
          ...tradingQuote,
          price: Number.NaN,
          open: Number.NaN,
          high: Number.POSITIVE_INFINITY,
          low: -1,
          changePct: Number.NaN,
        }}
        prediction={{
          open: 10.2,
          high: 9.9,
          low: 10.4,
          close: 10.1,
          prevClose: 10,
          confidence: 0.6,
          probUp: 0.7,
          changePct: 1,
          source: 'panel',
          targetDate: '2026-11-02',
          rawOpen: 10.2,
          rawHigh: 9.9,
          rawLow: 10.4,
          rawClose: 10.1,
          note: '',
        }}
      />,
    );

    expect(screen.getByTestId('stock-bar-quote-price')).toHaveTextContent('--');
    expect(screen.getByTestId('stock-bar-quote-change')).toHaveTextContent('(--)');
    expect(screen.getByTestId('stock-bar-quote-invalid')).toBeInTheDocument();
    const predRow = screen.getByTestId('stock-bar-pred-ohlc');
    expect(predRow.textContent).not.toMatch(/NaN|Infinity/);
    // 异常高低价被收紧到实体上下沿：high=10.20，low=10.10
    expect(within(predRow).getAllByText('10.20')).toHaveLength(2);
    expect(within(predRow).getAllByText('10.10')).toHaveLength(2);
    expect(screen.getByTestId('stock-bar-pred-ohlc-warning')).toBeInTheDocument();
  });

  it('shows timing score and five-factor breakdown as the assessment basis', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        assessment={{
          code: '600519',
          name: '贵州茅台',
          rating: 'high',
          rating_label: '高价值',
          score: 78.4,
          decision: 'buy',
          decision_label: '值得入手',
          factors: { trend: 82, momentum: 70, position: 75, volume: 80, market: 65 },
          hold_signal: '多头排列，可继续持有',
          sell_signal: '跌破止损价再离场',
          stale: false,
        }}
      />,
    );

    const factors = screen.getByTestId('stock-card-factors');
    expect(within(factors).getByText('时效')).toBeInTheDocument();
    expect(within(factors).getByText('78')).toBeInTheDocument();
    expect(within(factors).getByText('趋势')).toBeInTheDocument();
    expect(within(factors).getByText('82')).toBeInTheDocument();
    expect(within(factors).getByText('动量')).toBeInTheDocument();
    expect(within(factors).getByText('70')).toBeInTheDocument();
    expect(within(factors).getByText('位置')).toBeInTheDocument();
    expect(within(factors).getByText('75')).toBeInTheDocument();
    expect(within(factors).getByText('量能')).toBeInTheDocument();
    expect(within(factors).getByText('80')).toBeInTheDocument();
    expect(within(factors).getByText('市场')).toBeInTheDocument();
    expect(within(factors).getByText('65')).toBeInTheDocument();
  });

  it('shows public hot-money, veteran and private-fund holding clues with entry dates', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        youziSignal={peopleSignal}
      />,
    );

    const panel = screen.getByTestId('stock-bar-people-signal');
    expect(within(panel).getByText('大佬持仓')).toBeVisible();
    expect(within(panel).getByText('4 条')).toBeVisible();
    expect(within(panel).getByText('资金偏多')).toBeVisible();
    expect(within(panel).getByText('牛散葛卫东')).toBeVisible();
    expect(within(panel).getByText('增持')).toBeVisible();
    expect(within(panel).getByText('保有 100.5 万股')).toBeVisible();
    expect(within(panel).getByText('徐开东')).toBeVisible();
    expect(within(panel).getByText('新进')).toBeVisible();
    expect(within(panel).getByText(/入场 09\/16 → 09\/18/)).toBeVisible();
    expect(within(panel).getByText(/赵老哥/)).toBeVisible();
  });

  it('hides the public holding panel when no disclosure is available', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
      />,
    );

    expect(screen.queryByTestId('stock-bar-people-signal')).not.toBeInTheDocument();
  });

  it('omits the factor breakdown when the assessment has no factors', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        assessment={{
          code: '600519',
          name: '贵州茅台',
          rating: 'medium',
          rating_label: '中等价值',
          score: 55,
          decision: 'hold',
          decision_label: '不建议入手',
          hold_signal: '支撑上方可持有',
          sell_signal: '跌破支撑即离场',
          stale: false,
        }}
      />,
    );
    expect(screen.queryByTestId('stock-card-factors')).not.toBeInTheDocument();
  });

  it('uses structured action before legacy operation advice', () => {
    render(
      <StockBarItemComponent
        item={{
          ...issue1600Item,
          action: 'avoid',
          actionLabel: '回避',
          operationAdvice: '买入',
          sentimentScore: 35,
        }}
        isViewing={false}
        onClick={vi.fn()}
      />,
    );

    const badge = screen.getByTestId('history-card-badge');
    expect(within(badge).getByText(/回避/)).toBeInTheDocument();
    expect(within(badge).queryByText(/买入/)).not.toBeInTheDocument();
  });

  it('uses the unified legacy fallback for negated buy advice without structured action', () => {
    render(
      <StockBarItemComponent
        item={{
          ...issue1600Item,
          action: null,
          actionLabel: null,
          operationAdvice: '不建议买入，等待确认',
          sentimentScore: 28,
        }}
        isViewing={false}
        onClick={vi.fn()}
      />,
    );

    const badge = screen.getByTestId('history-card-badge');
    expect(within(badge).getByText(/回避/)).toBeInTheDocument();
    expect(within(badge).queryByText(/买入/)).not.toBeInTheDocument();
  });

  it('uses the unified legacy fallback for backend-aligned hold advice without structured action', () => {
    render(
      <StockBarItemComponent
        item={{
          ...issue1600Item,
          action: null,
          actionLabel: null,
          operationAdvice: '洗盘观察',
          sentimentScore: 48,
        }}
        isViewing={false}
        onClick={vi.fn()}
      />,
    );

    const badge = screen.getByTestId('history-card-badge');
    expect(within(badge).getByText(/持有/)).toBeInTheDocument();
  });

  it('does not render ambiguous English legacy advice as a buy action', () => {
    render(
      <StockBarItemComponent
        item={{
          ...issue1600Item,
          action: null,
          actionLabel: null,
          operationAdvice: 'buy or sell',
          sentimentScore: 28,
        }}
        isViewing={false}
        onClick={vi.fn()}
      />,
    );

    const badge = screen.getByTestId('history-card-badge');
    expect(within(badge).queryByText(/买入/)).not.toBeInTheDocument();
    expect(within(badge).queryByText(/卖出/)).not.toBeInTheDocument();
    // 无法映射时回退到空标签（不强行归因买卖方向）
    expect(within(badge).getByText(/情绪|Sentiment/)).toBeInTheDocument();
  });

  it('does not render financial compound English advice as an action badge', () => {
    const { rerender } = render(
      <StockBarItemComponent
        item={{
          ...issue1600Item,
          action: null,
          actionLabel: null,
          operationAdvice: 'no selloff risk',
          sentimentScore: 28,
        }}
        isViewing={false}
        onClick={vi.fn()}
      />,
    );

    let badge = screen.getByTestId('history-card-badge');
    expect(within(badge).queryByText(/持有/)).not.toBeInTheDocument();
    expect(within(badge).queryByText(/卖出/)).not.toBeInTheDocument();

    rerender(
      <StockBarItemComponent
        item={{
          ...issue1600Item,
          action: null,
          actionLabel: null,
          operationAdvice: 'sell-off risk remains low',
          sentimentScore: 31,
        }}
        isViewing={false}
        onClick={vi.fn()}
      />,
    );

    badge = screen.getByTestId('history-card-badge');
    expect(within(badge).queryByText(/卖出/)).not.toBeInTheDocument();
    expect(within(badge).queryByText(/持有/)).not.toBeInTheDocument();
  });

  it('does not render Chinese financial context legacy advice as an action badge', () => {
    const { rerender } = render(
      <StockBarItemComponent
        item={{
          ...issue1600Item,
          action: null,
          actionLabel: null,
          operationAdvice: '买盘增强，继续观察',
          sentimentScore: 32,
        }}
        isViewing={false}
        onClick={vi.fn()}
      />,
    );

    let badge = screen.getByTestId('history-card-badge');
    expect(within(badge).queryByText(/买入/)).not.toBeInTheDocument();

    rerender(
      <StockBarItemComponent
        item={{
          ...issue1600Item,
          action: null,
          actionLabel: null,
          operationAdvice: '卖压缓解，继续观察',
          sentimentScore: 34,
        }}
        isViewing={false}
        onClick={vi.fn()}
      />,
    );

    badge = screen.getByTestId('history-card-badge');
    expect(within(badge).queryByText(/卖出/)).not.toBeInTheDocument();
  });

  it('does not render multi-guard legacy advice as an action badge', () => {
    render(
      <StockBarItemComponent
        item={{
          ...issue1600Item,
          action: null,
          actionLabel: null,
          operationAdvice: 'risk alert, avoid buying',
          sentimentScore: 28,
        }}
        isViewing={false}
        onClick={vi.fn()}
      />,
    );

    const badge = screen.getByTestId('history-card-badge');
    expect(within(badge).queryByText(/回避/)).not.toBeInTheDocument();
    expect(within(badge).queryByText(/预警/)).not.toBeInTheDocument();
    expect(within(badge).queryByText(/买入/)).not.toBeInTheDocument();
  });

  it('renders the K-line engine score badge with action label', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        onDelete={vi.fn()}
        engineSignal={{
          stock_code: '600519',
          available: true,
          score: 72,
          bias: '看多',
          action_label: '强买',
          weekly_trend: 'up',
        }}
      />,
    );

    expect(screen.getByText('72')).toBeInTheDocument();
    expect(screen.getByText('强买')).toBeInTheDocument();
  });

  it('hides the engine badge when the signal is unavailable', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        onDelete={vi.fn()}
        engineSignal={{ stock_code: '600519', available: false, score: null, error: '日线样本不足' }}
      />,
    );

    expect(screen.queryByText('72')).not.toBeInTheDocument();
  });

  it('K线引擎减仓时把顶部优质入场徽标降级为暂缓', () => {
    render(
      <StockBarItemComponent
        item={{
          ...issue1600Item,
          action: 'buy',
          actionLabel: '买入',
          lastAnalysisTime: new Date().toISOString(),
        }}
        isViewing={false}
        onClick={vi.fn()}
        quote={{ ...tradingQuote, changePct: 2.0, volumeRatio: 1.8, high: 1515, low: 1490 }}
        strategy={{ entryStatus: 'allowed', entryReason: 'MA5多头支撑' } as any}
        engineSignal={{
          stock_code: '600519',
          available: true,
          score: 98,
          bias: '看空',
          action: 'reduce',
          action_label: '减仓',
          weekly_trend: 'down',
        }}
      />,
    );

    const badge = screen.getByTestId('history-card-badge');
    expect(within(badge).getByText(/暂缓/)).toBeInTheDocument();
    expect(within(badge).queryByText(/优质入场/)).not.toBeInTheDocument();
    expect(within(badge).queryByText(/可入场/)).not.toBeInTheDocument();
    expect(screen.getByText('减仓')).toBeInTheDocument();
  });

  it('筹码行在日线样本偏少时追加「⚠样本少」提示', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        chip={{
          avgCost: 4.28,
          profitRatio: 0.62,
          concentration90: 0.085,
          source: 'estimated_from_kline',
          mainForceDesc:
            '东方财富同款CYQ算法基于本地日线仓库估算（真实换手率衰减），未含主力资金明细，动向中性；仅 9 根日线，样本偏少、估算精度有限',
        }}
      />,
    );

    const chipLine = screen.getByText(/均成本4\.28/);
    expect(chipLine.textContent).toContain('获利62%');
    expect(chipLine.textContent).toContain('集中8.5%');
    expect(chipLine.textContent).toContain('⚠样本少');
  });

  it('筹码行在样本充足时不追加样本提示', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        chip={{
          avgCost: 4.28,
          profitRatio: 0.62,
          mainForceDesc: '筹码成本与获利比例变化平稳，主力动向中性',
        }}
      />,
    );

    const chipLine = screen.getByText(/均成本4\.28/);
    expect(chipLine.textContent).not.toContain('⚠样本少');
  });

  it('筹码行在仅命中「精度有限」时同样追加「⚠样本少」', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        chip={{ avgCost: 4.28, mainForceDesc: '本地日线估算精度有限，仅供参考' }}
      />,
    );

    expect(screen.getByText(/均成本4\.28/).textContent).toContain('⚠样本少');
  });

  it('该票正在分析时，卡面直接显示进度（用户诉求 ①：不用去控制台找）', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        taskProgress={42}
      />,
    );
    const bar = screen.getByTestId('stock-bar-task-progress');
    expect(bar.textContent).toContain('分析中 42%');
  });

  it('没有在跑任务时不显示进度条', () => {
    render(
      <StockBarItemComponent item={issue1600Item} isViewing={false} onClick={vi.fn()} />,
    );
    expect(screen.queryByTestId('stock-bar-task-progress')).not.toBeInTheDocument();
  });

  it('集合竞价窗口内展示徽标，但兜底推断档不展示伪造量能', () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      // 北京时间 09:18：工作日集合竞价窗口内
      vi.setSystemTime(new Date('2026-08-05T01:18:00Z'));
      render(
        <StockBarItemComponent
          item={issue1600Item}
          isViewing={false}
          onClick={vi.fn()}
          // 卡面没有真实竞价量能，形态只能由涨跌幅/量比推断
          quote={{ ...tradingQuote, changePct: 3, volumeRatio: 1.8 }}
        />,
      );
      const badge = screen.getByTestId('call-auction-badge-600519');
      fireEvent.mouseEnter(badge);
      // 推断档没有成交量明细，Popover 里不应出现成交量解构
      expect(screen.queryByText(/上排未匹配量/)).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('非集合竞价时段（收盘后）不展示竞价徽标', () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      // 北京时间 15:00：早已收盘
      vi.setSystemTime(new Date('2026-08-05T07:00:00Z'));
      render(
        <StockBarItemComponent
          item={issue1600Item}
          isViewing={false}
          onClick={vi.fn()}
          quote={tradingQuote}
        />,
      );
      expect(screen.queryByTestId('call-auction-badge-600519')).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('降级预测（新股统计先验）不展示预测四价与预LC', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        quote={tradingQuote}
        prediction={{
          open: 1501,
          high: 1510,
          low: 1490,
          close: 1505,
          prevClose: 1500,
          confidence: 0.2,
          probUp: 0.5,
          changePct: 0.33,
          source: 'listing-prior',
          degraded: true,
          rawOpen: 1501,
          rawHigh: 1510,
          rawLow: 1490,
          rawClose: 1505,
          note: '',
        }}
      />,
    );
    // 降级预测不参与任何判定，展示层同样不得出现
    expect(screen.queryByTestId('stock-bar-pred-ohlc')).not.toBeInTheDocument();
    expect(screen.queryByTestId('stock-bar-pred-lc')).not.toBeInTheDocument();
    // 没有可用预测时回退展示实时四价：今LC =（现价 1500.5 - 今日低 1480）/ 1480 ≈ +1.39%
    expect(screen.getByTestId('stock-bar-day-ohlc')).toBeInTheDocument();
    expect(screen.getByTestId('stock-bar-day-lc')).toHaveTextContent(/LC\s*\+1\.39%/);
  });

  it('置顶按钮点击触发 onPin（置顶状态由父级 store 持久化）', () => {
    const onPin = vi.fn();
    render(
      <StockBarItemComponent item={issue1600Item} isViewing={false} onClick={vi.fn()} onPin={onPin} />,
    );
    fireEvent.click(screen.getByRole('button', { name: '固定到前排' }));
    expect(onPin).toHaveBeenCalledWith('600519');
  });

  it('止损位跟随传入的全局阈值（-5% 时成本 100 → 止损 95.00）', () => {
    render(
      <StockBarItemComponent
        item={issue1600Item}
        isViewing={false}
        onClick={vi.fn()}
        quote={{ ...tradingQuote, price: 96.05, low: 95.2, prevClose: 100, changePct: -4 }}
        lockedInfo={{ buyPrice: 100, volume: 100, profitPct: -4 }}
        stopLossPct={-5}
      />,
    );
    expect(screen.getByText(/止损 95\.00/)).toBeInTheDocument();
    // 当日最低 95.2 尚未击穿 -5% 止损线
    expect(screen.queryByText(/⚠ 已破止损/)).not.toBeInTheDocument();
  });
});
