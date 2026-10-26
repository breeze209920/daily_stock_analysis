import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { PreMarketAnalysisPanel } from '../PreMarketAnalysisPanel';
import type { MarketReviewAnalysis, PreMarketAnalysis } from '../../../api/preMarket';

const { getLatestMock, runAnalysisMock, mrGetLatestMock, mrRunAnalysisMock, teGetSummaryMock } = vi.hoisted(() => ({
  getLatestMock: vi.fn(),
  runAnalysisMock: vi.fn(),
  mrGetLatestMock: vi.fn(),
  mrRunAnalysisMock: vi.fn(),
  teGetSummaryMock: vi.fn(),
}));

vi.mock('../../../api/preMarket', () => ({
  preMarketApi: {
    getLatest: getLatestMock,
    runAnalysis: runAnalysisMock,
  },
  marketReviewApi: {
    getLatest: mrGetLatestMock,
    runAnalysis: mrRunAnalysisMock,
  },
}));

vi.mock('../../../api/trendEval', () => ({
  trendEvalApi: {
    getSummary: teGetSummaryMock,
  },
}));

// The all-good-zhuang panel owns its own marketQuant SWR chain and has a
// dedicated integration test. Keep this panel test isolated from real XHR.
vi.mock('../AllGoodZhuangPanel', () => ({
  AllGoodZhuangPanel: () => null,
}));

const ANALYSIS: PreMarketAnalysis = {
  id: 1,
  record_date: '2026-08-05',
  risk_posture: 'risk_on',
  posture_label: '偏多',
  global_score: 1.25,
  coverage: 1,
  summary: '隔夜外围市场综合评分为 +1.25，整体姿态：偏多。',
  cached: false,
  index_groups: [
    {
      region: 'us',
      label: '隔夜美股',
      weight: 0.4,
      avg_change_pct: 1.5,
      indices: [
        { code: 'SPX', name: '标普500', change_pct: 1.2 },
        { code: 'IXIC', name: '纳斯达克', change_pct: 2.1 },
      ],
    },
    {
      region: 'kr',
      label: '韩国股市',
      weight: 0.2,
      avg_change_pct: 0.5,
      indices: [{ code: 'KS11', name: 'KOSPI', change_pct: 0.5 }],
    },
  ],
  sector_groups: [
    {
      key: 'industry',
      label: '行业板块',
      top: [
        {
          name: '半导体',
          change_pct: 1.0,
          expected_score: 0.6,
          direction: 'up',
          direction_label: '看涨',
          drivers: ['自身动能贡献 +0.60（板块涨跌幅 +1.00%）', '外围评分传导贡献 +0.50（全球综合分 +1.25）', '领涨榜第 1 位，短期资金关注度与上行动能较强'],
        },
      ],
      bottom: [
        {
          name: '地产',
          change_pct: -1.0,
          expected_score: -0.6,
          direction: 'down',
          direction_label: '看跌',
          drivers: ['自身动能贡献 -0.60（板块涨跌幅 -1.00%）', '领跌榜第 1 位，资金流出与下行压力较明显'],
        },
      ],
    },
    { key: 'concept', label: '概念板块', top: [], bottom: [] },
    { key: 'region', label: '地域板块', top: [], bottom: [] },
  ],
  macro: {
    items: [
      { code: 'VIX', name: '恐慌指数VIX', current: 13.5, change: -0.2, change_pct: -1.2, prev_close: 13.7 },
      { code: 'TNX', name: '美债10Y收益率', current: 4.21, change: 0.01, change_pct: 0.3, prev_close: 4.2 },
    ],
  },
  us_volume: { items: { SPX: { name: '标普500', volume: 100, prev_volume: 80, ratio: 1.25 } } },
  data_status: {
    overall: 'partial',
    groups: [
      { region: 'us', label: '隔夜美股', status: 'partial', missing: ['DJI'] },
      { region: 'kr', label: '韩国股市', status: 'ok', missing: [] },
    ],
  },
  report: {
    collected_at: '2026-08-05T08:30:00+08:00',
    source: '数据来源：Yahoo Finance / 东方财富 / 新浪财经，采集时间：2026-08-05T08:30:00+08:00（北京时间）',
    market_assessment: {
      title: '一、市场整体态势分析',
      text: '基于全球综合评分体系，当前市场整体姿态为「偏多」，全球综合评分为 +1.25。恐慌指数 VIX 当前 13.5，风险偏好较高。',
      indicators: [
        { code: 'VIX', label: '恐慌指数', current: '13.5', change_pct: '-1.20%', direction: 'down' },
        { code: 'TNX', label: '美债10Y收益率', current: '4.21', change_pct: '+0.30%', direction: 'up' },
        { code: 'DXY', label: '美元指数', current: '—', change_pct: '数据缺失', direction: 'flat' },
        { code: 'WTI', label: 'WTI原油', current: '—', change_pct: '数据缺失', direction: 'flat' },
        { code: 'GOLD', label: 'COMEX黄金', current: '—', change_pct: '数据缺失', direction: 'flat' },
      ],
    },
    global_market: {
      title: '二、全球市场表现分析',
      sections: [
        { heading: '隔夜美股市场回顾', text: '隔夜美股三大指数：标普500收于 7,736.52（+1.79%）。' },
        { heading: '数据缺失标注与替代分析', text: '本次采集存在数据缺失：隔夜美股 缺失 1 项（DJI）。' },
      ],
    },
    strategy: {
      title: '三、投资策略建议',
      allocation: { core: 40, satellite: 35, theme: 25 },
      text: '当前市场姿态「偏多」，建议采用核心 / 卫星 / 主题三层配置。',
      profiles: [
        { name: '稳健型', text: '以核心配置为主，优先红利方向。' },
        { name: '平衡型', text: '按比例执行并动态调整。' },
        { name: '进取型', text: '适度提高主题仓位并严控止损。' },
      ],
    },
    risk_disclosure: {
      title: '四、风险提示',
      text: '风险提示：VIX 当前 13.5。',
      items: [
        { name: '宏观经济风险', monitor: '美债10Y收益率', plan: '经济数据不及预期时主动降仓' },
        { name: '政策变动风险', monitor: '监管新规发布', plan: '配置政策明确支持方向' },
        { name: '市场流动性风险', monitor: '两市成交额', plan: '控制单日加仓节奏' },
        { name: '国际市场波动风险', monitor: 'VIX 恐慌指数', plan: '推迟追高并设置更严格止损' },
      ],
    },
  },
  created_at: '2026-08-05T08:30:00',
};

const MARKET_REVIEW: MarketReviewAnalysis = {
  id: 1,
  record_date: '2026-08-05',
  risk_posture: 'risk_on',
  global_score: 1.25,
  cached: false,
  collected_at: '2026-08-05T08:35:00+08:00',
  created_at: '2026-08-05T08:35:00',
  report: {
    collected_at: '2026-08-05T08:35:00+08:00',
    source: '数据来源：akshare 新浪财经 / 腾讯行情 / 东方财富，采集时间：2026-08-05T08:35:00+08:00（北京时间）',
    market_assessment: {
      title: '市场整体态势',
      text: '外围乐观。',
      indicators: [],
    },
    market_review: {
      title: '全球市场表现',
      sections: [{ heading: '美股', text: '三大指数收涨。' }],
    },
    index_review: {
      title: '大盘复盘（技术面）',
      summary: '上证指数收于 3878.43（+0.82%），技术形态多头排列。综合技术评分 72，整体偏强。',
      indices: [
        {
          code: 'sh000001',
          name: '上证指数',
          close: 3878.43,
          change_pct: 0.82,
          trend: '多头排列',
          trend_label: '多头排列（上行趋势）',
          ma_alignment: 'MA5>MA10>MA20',
          ma5: 3841.2,
          ma10: 3799.5,
          ma20: 3720.1,
          ma60: 3610.8,
          bias_ma5: 0.97,
          volume_ratio_5d: 1.08,
          volume_trend: '量能正常',
          macd_dif: 28.41,
          macd_dea: 24.15,
          macd_bar: 8.52,
          macd_status: 'bullish',
          macd_signal: '✓ 多头排列，持续上涨',
          rsi_6: 68.2,
          rsi_12: 63.5,
          rsi_24: 58.1,
          rsi_status: '中性',
          rsi_signal: '中性',
          support_levels: [3720.1, 3799.5],
          resistance_levels: [3841.2, 3920.0],
          signal_score: 72,
          playbook_action: '持有',
          kline: { days: 3, up_days: 2, down_days: 1, recent_changes: [0.5, -0.2, 0.8], range_high: 3885.0, range_low: 3832.1 },
          summary: '上证指数收于 3,878.43（+0.82%），技术形态多头排列。',
        },
      ],
      sector_rotation: {
        industry: {
          label: '行业板块',
          top: [{ name: '半导体', change_pct: 1.5, direction: 'up' }],
          bottom: [{ name: '煤炭', change_pct: -1.2, direction: 'down' }],
        },
      },
    },
    stock_section: {
      title: '个股分析预测',
      summary: '共研判 1 只个股：短期看多 1 只。代表标的：贵州茅台(看多)。',
      stocks: [
        {
          code: '600519',
          name: '贵州茅台',
          close: 1685.5,
          tech_score: 72,
          news_count: 2,
          news_impact: 0.8,
          value_rating: 'high',
          value_rating_label: '高价值',
          short_term: { direction: '看多', score: 0.62 },
          medium_term: { direction: '看多', score: 0.58 },
          support_levels: [1620.0, 1588.0],
          resistance_levels: [1720.0, 1760.0],
          stop_loss: 1601.23,
          risk_factors: ['RSI 接近超买，短期有回调压力'],
          explanation: '技术面评分 72（多头排列）；全球资讯关联 2 条，影响 +0.8；价值评级 高价值',
        },
      ],
    },
    strategy: {
      title: '投资策略建议',
      position: '积极（总仓位 70%-80%）',
      allocation: { core: 45, satellite: 35, theme: 20 },
      focus: '贵州茅台',
      text: '外围姿态偏多，建议积极配置。',
      risk_control: ['单只个股止损位设为关键支撑下方 5%'],
    },
    risk_disclosure: {
      title: '风险提示',
      text: '注意高位波动。',
      items: [],
    },
  },
  data_status: { overall: 'ok', missing: [] },
};

describe('PreMarketAnalysisPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getLatestMock.mockResolvedValue({ success: true, data: ANALYSIS });
    runAnalysisMock.mockResolvedValue({ success: true, data: ANALYSIS });
    mrGetLatestMock.mockResolvedValue({ success: true, data: MARKET_REVIEW });
    mrRunAnalysisMock.mockResolvedValue({ success: true, data: MARKET_REVIEW });
    teGetSummaryMock.mockResolvedValue({
      success: true,
      data: {
        weeks: 4,
        trend_eval: {
          until: '2026-08-06',
          weeks: 4,
          baseline_1d: 47.9,
          buckets: [
            { band: '80-100', label: '强烈买入', samples: 183, up_rate: 53.0 },
            { band: '60-79', label: '买入', samples: 512, up_rate: 49.0 },
            { band: '40-59', label: '观望', samples: 3179, up_rate: 48.8 },
            { band: '20-39', label: '减仓', samples: 1091, up_rate: 49.6 },
          ],
          strong_bucket: { band: '80-100', label: '强烈买入', samples: 183, up_rate: 53.0 },
          advice: ['分桶单调性反转：买入(48.6%) 低于 观望(48.8%)'],
          top_signals: [],
          weak_signals: [],
          short_coverage: { short_samples: 1692, trend_directional: 6877, short_ratio: 24.6 },
          climax_monitor: { healthy_rate_1d: 61.2, climax_rate_1d: 40.5, climax_share_2plus: 33.3 },
          climax_threshold: {
            base_rate_1d: 62.0,
            strong_samples: 200,
            flags: { accel: { samples: 40, directional: 20, hit_rate_1d: 40.0, delta_pp: -22.0 } },
            current_ret3_threshold: 3.0,
            current_pctb_threshold: 0.9,
            suggested_ret3_threshold: 2.0,
            suggested_pctb_threshold: null,
            ret3_buckets: [
              { bucket: 'le2', samples: 80, directional: 100, hit_rate_1d: 63.0, delta_pp: 1.0 },
              { bucket: '2-3', samples: 40, directional: 40, hit_rate_1d: 50.0, delta_pp: -12.0 },
            ],
            pctb_buckets: [
              { bucket: 'le85', samples: 90, directional: 100, hit_rate_1d: 63.0, delta_pp: 1.0 },
              { bucket: 'gt95', samples: 20, directional: 20, hit_rate_1d: 35.0, delta_pp: -27.0 },
            ],
          },
          weight_proposal: ['滚动窗口权重微调（短期(1日)）：形态偏置+2 · 周线共振+1，合计 +3'],
          weight_calibration: {
            window_days: 28,
            until: '2026-08-06',
            start: '2026-07-09',
            baseline_1d: 47.9,
            baseline_5d: 50.1,
            directional_1d: 1000,
            directional_5d: 900,
            short_term: {
              candle_bias: {
                samples: 200, directional: 180, rate_1d: 62.0, rate_5d: null, delta_pp: 14.1,
                proposed_delta: 2, unstable: false,
                rationale: '形态偏置命中率 62.0%高于基线 47.9%（14.1pp），权重放大2 档',
              },
              weekly: {
                samples: 200, directional: 180, rate_1d: 55.0, rate_5d: null, delta_pp: 7.1,
                proposed_delta: 1, unstable: false,
                rationale: '周线共振命中率 55.0%高于基线 47.9%（7.1pp），权重放大1 档',
              },
              _summary: { proposed_total: 3, proposal: { candle_bias: 2, weekly: 1 } },
            },
            medium_term: {
              divergence: {
                samples: 200, directional: 180, rate_1d: null, rate_5d: 40.0, delta_pp: -10.1,
                proposed_delta: -2, unstable: false,
                rationale: '背离命中率 40.0%低于基线 50.1%（-10.1pp），权重收紧2 档',
              },
              _summary: { proposed_total: -2, proposal: { divergence: -2 } },
            },
          },
        },
        prediction_verification: {
          until: '2026-08-06',
          weeks: 4,
          weekly: [],
          cumulative: {
            short_term: { samples: 30, directional: 28, hit_rate: 46.7, avg_return: 0.001 },
            medium_term: { samples: 30, directional: 27, hit_rate: 55.6, avg_return: 0.004 },
          },
          verified: 30,
          pending: 5,
        },
      },
    });
  });

  it('渲染风险姿态、全球指数与板块方向', async () => {
    render(<PreMarketAnalysisPanel />);
    await waitFor(() => {
      expect(getLatestMock).toHaveBeenCalled();
    });
    expect(await screen.findByText('开盘前市场研判')).toBeInTheDocument();
    expect(screen.getByText('整体姿态：偏多')).toBeInTheDocument();
    expect(screen.getAllByText('隔夜美股').length).toBeGreaterThan(0);
    expect(screen.getAllByText('韩国股市').length).toBeGreaterThan(0);
    // 行业板块领涨方向
    expect(screen.getAllByText('半导体').length).toBeGreaterThan(0);
    expect(screen.getAllByText('看涨').length).toBeGreaterThan(0);
    expect(screen.getAllByText('看跌').length).toBeGreaterThan(0);
    // 板块前三驱动因素
    expect(screen.getByText(/自身动能贡献 \+0\.60/)).toBeInTheDocument();
    // 风险偏好指标
    expect(screen.getByText('恐慌指数')).toBeInTheDocument();
    expect(screen.getByText('-1.20%')).toBeInTheDocument();
    // 数据缺失标注
    expect(screen.getByText(/部分缺失: DJI/)).toBeInTheDocument();
  });

  it('投资策略建议默认展开；风险提示默认折叠，点标题展开', async () => {
    render(<PreMarketAnalysisPanel />);
    await screen.findByText('开盘前市场研判');

    // 投资策略建议默认展开
    expect(screen.getByText('核心 40%')).toBeInTheDocument();
    expect(screen.getByText('卫星 35%')).toBeInTheDocument();
    expect(screen.getByText('主题 25%')).toBeInTheDocument();
    expect(screen.getByText(/核心 \/ 卫星 \/ 主题三层配置/)).toBeInTheDocument();
    expect(screen.getByText('稳健型：')).toBeInTheDocument();
    expect(screen.getByText('进取型：')).toBeInTheDocument();

    // 风险提示默认折叠
    expect(screen.queryByText('宏观经济风险')).not.toBeInTheDocument();

    // 数据来源标注始终展示
    expect(screen.getByText(/数据来源：Yahoo Finance/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /风险提示/ }));
    expect(screen.getByText('宏观经济风险')).toBeInTheDocument();
    expect(screen.getByText('国际市场波动风险')).toBeInTheDocument();
  });

  it('切换概念板块选项卡', async () => {
    render(<PreMarketAnalysisPanel />);
    await screen.findByText('开盘前市场研判');
    fireEvent.click(screen.getAllByRole('button', { name: '概念板块' })[0]);
    expect(screen.getByText('暂无板块数据')).toBeInTheDocument();
  });

  it('大盘复盘与个股分析预测章节默认展开', async () => {
    render(<PreMarketAnalysisPanel />);
    await screen.findByText('开盘前市场研判');

    // 大盘复盘：三大指数技术面（默认展开）
    expect(screen.getByText('大盘研判')).toBeInTheDocument();
    expect(await screen.findByText('上证指数')).toBeInTheDocument();
    expect(screen.getByText('多头排列（上行趋势）')).toBeInTheDocument();
    expect(screen.getByText(/MA5 3841/)).toBeInTheDocument();
    expect(screen.getByText(/支撑 3720.1\/3799.5/)).toBeInTheDocument();
    expect(screen.getByText(/压力 3841.2\/3920/)).toBeInTheDocument();
    expect(screen.getByText(/近3日：2涨 1跌/)).toBeInTheDocument();
    // MACD 状态英文枚举映射为中文展示（多头）
    expect(screen.getByText('多头')).toBeInTheDocument();
    // 板块轮动
    expect(screen.getByText(/领涨：半导体/)).toBeInTheDocument();
    expect(screen.getByText(/领跌：煤炭/)).toBeInTheDocument();

    // 个股分析预测（默认展开）
    // 同一只个股也会出现在「全善庄名单」等其它面板，这里限定在个股卡片作用域内断言，避免跨面板重名歧义
    const stockCard = screen.getByRole('button', { name: /600519 点击进入中控台/ });
    expect(within(stockCard).getByText('贵州茅台')).toBeInTheDocument();
    expect(within(stockCard).getByText('600519')).toBeInTheDocument();
    expect(within(stockCard).getByText(/短 看多/)).toBeInTheDocument();
    expect(within(stockCard).getByText(/中 看多/)).toBeInTheDocument();
    expect(within(stockCard).getByText(/止损 1601.23/)).toBeInTheDocument();
    expect(within(stockCard).getByText(/资讯 2 条 · 影响 \+0.8/)).toBeInTheDocument();
    expect(within(stockCard).getByText('价值 高价值')).toBeInTheDocument();
    expect(within(stockCard).getByText(/RSI 接近超买/)).toBeInTheDocument();
    expect(within(stockCard).getByText(/技术面评分 72/)).toBeInTheDocument();
  });

  it('个股分析预测的个股卡片可点击进入中控台', async () => {
    const onSelectStock = vi.fn();
    render(<PreMarketAnalysisPanel onSelectStock={onSelectStock} />);
    await screen.findByText('开盘前市场研判');

    // 个股分析预测默认展开，直接点卡片即可
    fireEvent.click(screen.getByRole('button', { name: /点击进入中控台/ }));

    expect(onSelectStock).toHaveBeenCalledWith('600519', '贵州茅台');
  });

  it('指数数据缺失时隐藏大盘研判 banner，避免空数据温度误导', async () => {
    mrGetLatestMock.mockResolvedValue({
      success: true,
      data: {
        ...MARKET_REVIEW,
        report: {
          ...MARKET_REVIEW.report,
          index_review: {
            ...MARKET_REVIEW.report.index_review,
            indices: [],
            sector_rotation: {},
          },
        },
      },
    });
    render(<PreMarketAnalysisPanel />);
    await screen.findByText('开盘前市场研判');

    // 章节默认展开，无需点击
    expect(screen.queryByText('大盘研判')).not.toBeInTheDocument();
    // 报告自带摘要仍展示，数据源缺失时以文本兜底而非伪温度
    expect(screen.getByText(/上证指数收于 3878\.43/)).toBeInTheDocument();
  });

  it('章节默认展开，点击标题行可折叠', async () => {
    render(<PreMarketAnalysisPanel />);
    await screen.findByText('开盘前市场研判');

    // 默认展开：个股分析预测内容可见
    expect(screen.getByRole('button', { name: /600519 点击进入中控台/ })).toBeInTheDocument();

    // 点标题行收起后内容消失
    fireEvent.click(screen.getByRole('button', { name: /个股分析预测/ }));
    expect(screen.queryByRole('button', { name: /600519 点击进入中控台/ })).not.toBeInTheDocument();
  });

  it('三张卡按列状布局铺开（两列时最长的一张通栏），顺序为 大盘复盘 → 模型可信度（含投资策略建议/风险提示）→ 个股分析预测', async () => {
    render(<PreMarketAnalysisPanel />);
    await screen.findByText('开盘前市场研判');

    // 布局容器：由「大盘复盘」标题行向上找到带 data-testid 的祖先
    const gridButton = screen.getAllByRole('button', { name: /大盘复盘/ })[0];
    const layout = gridButton.closest('[data-testid="premarket-layout"]');
    expect(layout).not.toBeNull();

    const className = (layout as HTMLElement).className;
    // grid + items-start：卡片各自按内容高度，不被同行拉平（避免大片空白）
    expect(className).toContain('grid');
    expect(className).toContain('grid-cols-1');
    expect(className).toContain('lg:grid-cols-2');
    expect(className).toContain('2xl:grid-cols-3');
    expect(className).toContain('items-start');
    // 不再用 CSS 瀑布列：3 张卡在 2 列下必然是 1 张 vs 2 张分列，两列高度天生悬殊
    expect(className).not.toContain('columns-');

    // 个股分析预测（最长的一张）在 ≥1024px 时通栏
    const stockCard = screen.getByRole('button', { name: /个股分析预测/ }).closest('div');
    expect((stockCard as HTMLElement).className).toContain('lg:col-span-2');

    // 五块都在容器内，且出现顺序与设计一致：
    // 投资策略建议 / 风险提示 已并入「模型可信度」卡内同框，所以排在「个股分析预测」之前
    const text = (layout as HTMLElement).textContent ?? '';
    const positions = ['大盘复盘', '模型可信度', '投资策略建议', '风险提示', '个股分析预测']
      .map((title) => text.indexOf(title));
    positions.forEach((pos) => expect(pos).toBeGreaterThanOrEqual(0));
    expect(positions).toEqual([...positions].sort((a, b) => a - b));
  });

  it('模型可信度章节默认展开，展示命中率、分桶校准与再校准建议', async () => {
    render(<PreMarketAnalysisPanel />);
    await screen.findByText('开盘前市场研判');

    // 默认展开（列状全显示），无需点击
    expect(screen.getByText(/融合预测验证/)).toBeInTheDocument();
    expect(screen.getByText('已验证')).toBeInTheDocument();
    expect(screen.getByText('待验证')).toBeInTheDocument();
    expect(screen.getByText(/短期3日命中率/)).toBeInTheDocument();
    expect(screen.getByText('46.7%')).toBeInTheDocument();
    expect(screen.getByText('55.6%')).toBeInTheDocument();
    // 趋势信号台账：整体命中率 + 分桶校准
    expect(screen.getByText(/整体 1 日方向命中率/)).toBeInTheDocument();
    expect(screen.getByText('47.9%')).toBeInTheDocument();
    expect(screen.getByText('强烈买入')).toBeInTheDocument();
    expect(screen.getByText('53%')).toBeInTheDocument();
    // 强共振档监控：80-100 vs 买入档
    expect(screen.getByText(/强共振档监控/)).toBeInTheDocument();
    expect(screen.getByText(/80-100/)).toBeInTheDocument();
    expect(screen.getByText(/vs 买入档 49%/)).toBeInTheDocument();
    expect(screen.getByText(/· 校准正常/)).toBeInTheDocument();
    // 再校准建议
    expect(screen.getAllByText(/再校准建议/).length).toBeGreaterThan(1);
    expect(screen.getByText(/分桶单调性反转/)).toBeInTheDocument();
    // climax 降级监控
    expect(screen.getByText(/climax 降级监控/)).toBeInTheDocument();
    expect(screen.getByText(/健康强共振 61.2%/)).toBeInTheDocument();
    expect(screen.getByText(/· 降级方向正确/)).toBeInTheDocument();
    // climax 阈值校准（强共振人群内逐旗标/分段命中率）
    expect(screen.getByText(/climax 阈值校准/)).toBeInTheDocument();
    expect(screen.getByText(/0旗标基线 62% · 强共振 200 样本/)).toBeInTheDocument();
    expect(screen.getByText('旗标衰减: accel 40%(-22)')).toBeInTheDocument();
    expect(screen.getByText('ret3分段: le2 63% 2-3 50%')).toBeInTheDocument();
    // climax 阈值校准：当前生效阈值 + 机器可读建议 + env 落地提示
    expect(screen.getByText(/当前阈值 ret3 3% · %B 0.9/)).toBeInTheDocument();
    expect(screen.getByText(/建议 ret3 ↓2%/)).toBeInTheDocument();
    expect(screen.getByText(/落地: KLINE_CLIMAX_RET3_THRESHOLD=2/)).toBeInTheDocument();
    // 滚动窗口权重微调：短期/中期维度提案（统一口径）
    expect(screen.getByText('权重校准（滚动 28 日 · 基线1日 47.9%）')).toBeInTheDocument();
    expect(screen.getByText('形态偏置+2 · 周线+1（合计 +3）')).toBeInTheDocument();
    expect(screen.getByText('背离-2（合计 -2）')).toBeInTheDocument();
  });

  it('综合研判未生成时展示空态并可手动生成', async () => {
    mrGetLatestMock.mockResolvedValue({ success: true, data: null });
    render(<PreMarketAnalysisPanel />);
    await screen.findByText('开盘前市场研判');
    expect(screen.getByText(/大盘复盘（三大指数技术面）尚未生成/)).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: /立即生成/ })[0]);
    await waitFor(() => {
      expect(mrRunAnalysisMock).toHaveBeenCalledWith(true);
    });
    await waitFor(() => {
      expect(screen.queryByText(/大盘复盘（三大指数技术面）尚未生成/)).not.toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: /大盘复盘/ })).toBeInTheDocument();
  });

  it('无数据时展示空态并可手动触发分析', async () => {
    getLatestMock.mockResolvedValue({ success: true, data: null, message: '今日尚无开盘前分析' });
    render(<PreMarketAnalysisPanel />);
    await screen.findByText(/今日尚无开盘前分析/);
    fireEvent.click(screen.getByRole('button', { name: /立即分析/ }));
    await waitFor(() => {
      expect(runAnalysisMock).toHaveBeenCalledWith(true);
    });
    // 触发后展示结果
    await screen.findByText('开盘前市场研判');
  });

  it('加载失败展示错误信息', async () => {
    getLatestMock.mockRejectedValue(new Error('boom'));
    render(<PreMarketAnalysisPanel />);
    expect(await screen.findByText('加载开盘前分析失败')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /立即分析/ })).toBeInTheDocument();
  });

  it('外围权重与板块口径都取后端真值：权重用 group.weight（40%/20%，不再是硬编码 35%），并展示口径说明', async () => {
    render(<PreMarketAnalysisPanel />);
    await screen.findByText('开盘前市场研判');

    // 权重徽章来自后端 group.weight（us=0.4 → 40%、kr=0.2 → 20%）；
    // 前端曾硬编码 35%，与后端算分口径（0.40）不一致，这里锁死不要再写回
    expect(screen.getByText('权重 40%')).toBeInTheDocument();
    expect(screen.getByText('权重 20%')).toBeInTheDocument();
    expect(screen.queryByText('权重 35%')).not.toBeInTheDocument();

    // 板块方向口径说明：板块动量 ×0.6 + 外围综合分 ×0.4（解释「外围偏空但板块看涨」）
    expect(screen.getByText(/板块动量 × 0\.6 \+ 外围综合分 × 0\.4/)).toBeInTheDocument();
    // 外围对每个板块的贡献 = 全球综合分 1.25 × 0.4 = 0.50
    expect(screen.getByText('0.50')).toBeInTheDocument();
  });

  it('所有 truncate 的文本节点都带 min-w-0（flex 子项默认不收缩，只写 truncate 会失效）', async () => {
    const { container } = render(<PreMarketAnalysisPanel />);
    await screen.findByText('开盘前市场研判');

    // p 是块级元素（宽度由父级决定），truncate 本身即生效，不需要 min-w-0；这里只查 flex 子项
    const truncated = Array.from(container.querySelectorAll('span, h3')).filter(
      (el) => String(el.className).indexOf('truncate') >= 0,
    );
    // 至少覆盖：面板标题、市场组名、指数名、板块名、个股名
    expect(truncated.length).toBeGreaterThanOrEqual(5);
    truncated.forEach((el) => {
      expect(String(el.className)).toContain('min-w-0');
    });
  });
});
