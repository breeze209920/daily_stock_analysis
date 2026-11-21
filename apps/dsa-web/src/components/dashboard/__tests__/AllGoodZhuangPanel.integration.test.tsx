/**
 * 「全善庄名单 × 开盘前市场研判」集成测试
 *
 * 说明：
 *   AllGoodZhuangPanel 是「开盘前市场研判」中渲染的一个子面板，本用例按集成测试口径，
 *   渲染真实父组件 PreMarketAnalysisPanel，仅 mock 最外层 API，覆盖链路：
 *     API 层 → 游资降级管线（youzi 失败 → 龙虎榜 + 量化快照 + 复盘个股）→ 按代码合并去重
 *     → 分类 Tab 过滤 → 列表渲染 → 父级 onSelectStock 回调
 *
 * 重点回归：降级管线中 veteran / privateFund 同源，修复前「全部」列表会把同一只个股渲染两次
 *   （并触发 React 重复 key 警告）；修复后同一代码只保留一行，且分类 Tab 各自保留该个股。
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PreMarketAnalysisPanel } from '../PreMarketAnalysisPanel';
import type { MarketReviewAnalysis, PreMarketAnalysis } from '../../../api/preMarket';
import type { YouziOverview, YouziOverviewItem } from '../../../api/youzi';

const {
  getLatestMock,
  runAnalysisMock,
  mrGetLatestMock,
  mrRunAnalysisMock,
  teGetSummaryMock,
  youziOverviewMock,
  dragonTopMock,
  quantOverviewMock,
} = vi.hoisted(() => ({
  getLatestMock: vi.fn(),
  runAnalysisMock: vi.fn(),
  mrGetLatestMock: vi.fn(),
  mrRunAnalysisMock: vi.fn(),
  teGetSummaryMock: vi.fn(),
  youziOverviewMock: vi.fn(),
  dragonTopMock: vi.fn(),
  quantOverviewMock: vi.fn(),
}));

vi.mock('../../../api/preMarket', () => ({
  preMarketApi: { getLatest: getLatestMock, runAnalysis: runAnalysisMock },
  marketReviewApi: { getLatest: mrGetLatestMock, runAnalysis: mrRunAnalysisMock },
}));

vi.mock('../../../api/trendEval', () => ({
  trendEvalApi: { getSummary: teGetSummaryMock },
}));

vi.mock('../../../api/youzi', () => ({
  youziApi: { overview: youziOverviewMock, stock: vi.fn() },
}));

vi.mock('../../../api/dragonCatch', () => ({
  dragonCatchApi: { getTop3Dragons: dragonTopMock },
}));

vi.mock('../../../api/marketQuant', () => ({
  marketQuantApi: { getOverview: quantOverviewMock },
}));

// ── fixtures（与 PreMarketAnalysisPanel.test.tsx 保持一致，确保父组件渲染所需字段完整） ──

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

// ── 集成用例 ────────────────────────────────────────────────────────────────

const youziItem = (over: Partial<YouziOverviewItem> = {}): YouziOverviewItem => ({
  code: '600519',
  name: '贵州茅台',
  youzis: ['章盟主'],
  youziCount: 1,
  latestDate: '2026-08-05',
  firstDate: '2026-07-20',
  changeRate: 0.82,
  holdings: [],
  categories: ['veteran', 'private_fund'],
  system: {
    available: true,
    direction: '偏多',
    score: 76.2,
    probability: 68.5,
    valueScore: 76.2,
    action: '关注',
    reason: '系统量化雷达',
  },
  score: 76.2,
  direction: '偏多',
  capitalDirection: '牛散',
  consensus: false,
  divergence: false,
  reason: '章盟主 增持',
  tags: ['牛散', '私募'],
  ...over,
});

const youziOverview = (over: Partial<YouziOverview> = {}): YouziOverview => ({
  success: true,
  updateDate: '2026-08-05',
  updateTime: '08:35',
  dataRange: '近30日',
  totalLhbStocks: 12,
  activeYouziCount: 6,
  counts: { all: 1, hotMoney: 0, marketForce: 0, veteran: 1, privateFund: 1, consensus: 0, divergence: 0 },
  items: {
    all: [youziItem()],
    hotMoney: [],
    marketForce: [],
    veteran: [youziItem({ categories: ['veteran'] })],
    privateFund: [youziItem({ categories: ['private_fund'] })],
    consensus: [],
    divergence: [],
  },
  groups: [],
  simuInvestors: [],
  ...over,
});

describe('全善庄名单 × 开盘前研判（集成）', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getLatestMock.mockResolvedValue({ success: true, data: ANALYSIS });
    runAnalysisMock.mockResolvedValue({ success: true, data: ANALYSIS });
    mrGetLatestMock.mockResolvedValue({ success: true, data: MARKET_REVIEW });
    mrRunAnalysisMock.mockResolvedValue({ success: true, data: MARKET_REVIEW });
    teGetSummaryMock.mockResolvedValue({ success: true, data: { weeks: 4 } });
    dragonTopMock.mockResolvedValue({
      evaluated_at: '',
      total_screened: 0,
      passed_count: 0,
      top3_dragons: [],
      all_candidates: [],
    });
    quantOverviewMock.mockResolvedValue({ success: true, rankings: { nextDayProbability: [] } });
    // 默认：游资接口不可用 → 触发降级管线
    youziOverviewMock.mockResolvedValue({ success: false, error: 'unavailable' });
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  /**
   * 全善庄名单面板根节点。
   * 「个股分析预测」现在默认展开，同一只个股在该面板里也会出现一次，所以下面凡是要断言
   * 「本面板只渲染一行」的地方，都必须限定在本面板作用域内，不能再用全局计数。
   */
  const getZhuangPanel = () => {
    const root = screen.getByText('全善庄名单').closest('div.rounded-xl');
    expect(root).not.toBeNull();
    return root as HTMLElement;
  };

  it('降级路径：同一只个股在「全部」列表只渲染一行，且不产生重复 key 警告（回归）', async () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});

    render(<PreMarketAnalysisPanel />);
    expect(await screen.findByText('全善庄名单')).toBeInTheDocument();

    // 本面板内「贵州茅台」只渲染一行（个股分析预测里另有一次，不计入）
    await waitFor(() => expect(within(getZhuangPanel()).getAllByText('贵州茅台')).toHaveLength(1));
    // 头部计数与去重后的行数一致（修复前为 2 只）
    expect(screen.getByText('共 1 只')).toBeInTheDocument();
    // 降级管线确实被触发：游资失败后回落到龙虎榜 + 量化快照
    expect(youziOverviewMock).toHaveBeenCalled();
    expect(dragonTopMock).toHaveBeenCalled();
    expect(quantOverviewMock).toHaveBeenCalled();

    const logged = errorSpy.mock.calls.flat().map(String).join(' ');
    expect(logged).not.toContain('same key');

    errorSpy.mockRestore();
  });

  it('分类 Tab 与「全部」计数口径一致：牛散 / 私募 各自仍保留该个股', async () => {
    render(<PreMarketAnalysisPanel />);
    expect(await screen.findByText('全善庄名单')).toBeInTheDocument();
    await waitFor(() => expect(within(getZhuangPanel()).getAllByText('贵州茅台')).toHaveLength(1));

    fireEvent.click(screen.getByRole('button', { name: /牛散/ }));
    await waitFor(() => expect(within(getZhuangPanel()).getAllByText('贵州茅台')).toHaveLength(1));

    fireEvent.click(screen.getByRole('button', { name: /私募/ }));
    await waitFor(() => expect(within(getZhuangPanel()).getAllByText('贵州茅台')).toHaveLength(1));
  });

  it('点击「全善庄名单」中的个股行，联动父级 onSelectStock', async () => {
    const onSelectStock = vi.fn();
    render(<PreMarketAnalysisPanel onSelectStock={onSelectStock} />);
    expect(await screen.findByText('全善庄名单')).toBeInTheDocument();

    // 行按钮的无障碍名称由内容拼接（名称与代码间无空格），直接点击名称文本，事件冒泡到行按钮
    // 「个股分析预测」默认展开后全局会有两处同名文本，这里限定到本面板取行
    const row = await within(getZhuangPanel()).findByText('贵州茅台');
    fireEvent.click(row);

    expect(onSelectStock).toHaveBeenCalledWith('600519', '贵州茅台');
  });

  it('与「个股分析预测」面板共存：同一只个股在两个面板各出现一次（修复前为三次）', async () => {
    render(<PreMarketAnalysisPanel />);
    expect(await screen.findByText('全善庄名单')).toBeInTheDocument();

    // 「个股分析预测」默认展开：「全善庄名单」1 次 + 「个股分析预测」卡片 1 次
    await waitFor(() => expect(screen.getAllByText('贵州茅台')).toHaveLength(2));
    const card = screen.getByRole('button', { name: /600519 点击进入中控台/ });
    expect(within(card).getByText('贵州茅台')).toBeInTheDocument();
  });

  it('游资接口正常时沿用后端已去重的 all 列表与 counts，且不触发降级', async () => {
    youziOverviewMock.mockResolvedValue(youziOverview());

    render(<PreMarketAnalysisPanel />);
    expect(await screen.findByText('全善庄名单')).toBeInTheDocument();

    // 面板初始会用「个股分析预测」的快照先渲染一行（降级态），游资接口成功返回后才会换成
    // 「活跃席位 / 龙虎榜」计数；必须先等到成功态回填，再断言列表行，否则并行跑用例时
    // 列表行已出现、游资响应尚未落地，同步 getByText 会偶发失败。
    await waitFor(() => expect(screen.getByText('活跃席位 6 · 龙虎榜 12')).toBeInTheDocument());
    expect(within(getZhuangPanel()).getAllByText('贵州茅台')).toHaveLength(1);
    // 成功路径不应回落到龙虎榜 / 量化快照
    expect(dragonTopMock).not.toHaveBeenCalled();
    expect(quantOverviewMock).not.toHaveBeenCalled();
  });
});
