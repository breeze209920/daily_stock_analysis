import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { industryHeatmapApi, type IndustryHeatmapData } from '../../../api/industryHeatmap';
import { industryFlowApi, type IndustryFlowData } from '../../../api/industryFlow';
import { IndustryHeatmapPanel } from '../IndustryHeatmapPanel';

vi.mock('../../../api/industryHeatmap', () => ({
  industryHeatmapApi: {
    get: vi.fn(),
  },
}));

vi.mock('../../../api/industryFlow', () => ({
  industryFlowApi: {
    get: vi.fn(),
  },
}));

const heatmapData: IndustryHeatmapData = {
  tradeDate: '2026-10-08',
  generatedAt: '2026-10-08T09:00:00Z',
  minMembers: 3,
  universeSize: 5112,
  matchedCount: 4788,
  unmatchedCount: 324,
  industryTotal: 83,
  totalAmountYi: 18200.5,
  stats: {
    industryCount: 2,
    upIndustries: 1,
    downIndustries: 1,
    flatIndustries: 0,
    avgChangePct: 0.5,
    medianChangePct: 0.5,
  },
  industries: [
    {
      name: '货币金融服务',
      changePct: 1.25,
      memberCount: 42,
      upCount: 30,
      downCount: 10,
      flatCount: 2,
      amountYi: 512.3,
      leader: { code: '600000', name: '浦发银行', changePct: 5.1 },
      laggard: { code: '601398', name: '工商银行', changePct: -1.2 },
    },
    {
      name: '研究和试验发展',
      changePct: -2.5,
      memberCount: 27,
      upCount: 3,
      downCount: 24,
      flatCount: 0,
      amountYi: 308.25,
      leader: null,
      laggard: { code: '300001', name: '特锐德', changePct: -6 },
    },
  ],
};

const forceData = {
  tradeDate: '2026-10-08',
  generatedAt: '2026-10-08T09:00:00Z',
  period: '1d',
  periodDays: 1,
  minMembers: 3,
  levelScheme: '申万',
  source: 'akshare:sw_index_first_info',
  method: 'amount_x_change_pct',
  methodNote: '资金动能 = 成交额 × 涨跌幅（推导值，非逐笔主力资金）',
  universeSize: 5112,
  matchedCount: 5200,
  unmatchedCount: 12,
  totalAmountYi: 18200.5,
  market: {
    netFlowYi: 12.5,
    inflowYi: 20,
    outflowYi: 7.5,
    totalAmountYi: 18200.5,
    avgChangePct: 1.1,
  },
  flows: [
    { source: '801080.SI', target: '801780.SI', amountYi: 12.5, strength: 1 },
  ],
  flowCoverage: 1,
  shownInflowYi: 12.5,
  stats: {
    industryCount: 2,
    subIndustryCount: 3,
    upIndustries: 1,
    downIndustries: 1,
    flatIndustries: 0,
    avgChangePct: 1.1,
    medianChangePct: 1.1,
  },
  industries: [
    {
      code: '801780.SI',
      name: '银行',
      changePct: 1.8,
      amountYi: 512.3,
      memberCount: 42,
      memberTotal: 42,
      upCount: 30,
      downCount: 10,
      flatCount: 2,
      leader: { code: '600000', name: '浦发银行', changePct: 5.1 },
      laggard: { code: '601398', name: '工商银行', changePct: -1.2 },
      childrenCount: 2,
      children: [
        {
          code: '801782.SI',
          name: '国有大型银行',
          changePct: 1.2,
          amountYi: 300,
          memberCount: 6,
          memberTotal: 6,
          upCount: 5,
          downCount: 1,
          flatCount: 0,
          leader: { code: '601398', name: '工商银行', changePct: 2.2 },
          laggard: null,
          childrenCount: 0,
          children: [],
        },
        {
          code: '801783.SI',
          name: '股份制银行',
          changePct: 2.4,
          amountYi: 212.3,
          memberCount: 9,
          memberTotal: 9,
          upCount: 8,
          downCount: 1,
          flatCount: 0,
          leader: { code: '600000', name: '浦发银行', changePct: 5.1 },
          laggard: null,
          childrenCount: 0,
          children: [],
        },
      ],
    },
    {
      code: '801080.SI',
      name: '电子',
      changePct: -0.4,
      amountYi: 308.25,
      memberCount: 27,
      memberTotal: 27,
      upCount: 9,
      downCount: 18,
      flatCount: 0,
      leader: null,
      laggard: { code: '300782', name: '卓胜微', changePct: -6 },
      childrenCount: 1,
      children: [
        {
          code: '801081.SI',
          name: '半导体',
          changePct: -0.4,
          amountYi: 200,
          memberCount: 27,
          memberTotal: 27,
          upCount: 9,
          downCount: 18,
          flatCount: 0,
          leader: null,
          laggard: { code: '300782', name: '卓胜微', changePct: -6 },
          childrenCount: 0,
          children: [],
        },
      ],
    },
  ],
} as unknown as IndustryFlowData;

const switchToGrid = async () => {
  fireEvent.click(await screen.findByTestId('industry-view-grid'));
  return screen.findByTestId('industry-heatmap-grid');
};

describe('IndustryHeatmapPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(industryHeatmapApi.get).mockResolvedValue({ success: true, data: heatmapData });
    vi.mocked(industryFlowApi.get).mockResolvedValue({ success: true, data: forceData });
  });

  it('默认渲染可动势力图：层级计数、申万口径统计与画布', async () => {
    render(<IndustryHeatmapPanel />);

    expect(await screen.findByText('行业势力图')).toBeInTheDocument();
    expect(screen.getByTestId('industry-flow-canvas')).toBeInTheDocument();
    expect(await screen.findByText('2 一级 · 3 二级')).toBeInTheDocument();
    expect(screen.getByText('上涨行业 1')).toBeInTheDocument();
    expect(screen.getByText('下跌行业 1')).toBeInTheDocument();
    expect(screen.getByText(/未归行业 12 只/)).toBeInTheDocument();
    expect(screen.getByText(/圆大小 = 成交额/)).toBeInTheDocument();
    expect(industryFlowApi.get).toHaveBeenCalledWith('1d', 3);
  });

  it('切到热力图后仍渲染原有方块、汇总统计与领涨/领跌提示', async () => {
    render(<IndustryHeatmapPanel />);
    await switchToGrid();

    expect(screen.getByText('全行业分类热力图')).toBeInTheDocument();
    expect(screen.getByText('货币金融服务')).toBeInTheDocument();
    expect(screen.getByText('研究和试验发展')).toBeInTheDocument();
    expect(screen.getByText('+1.25%')).toBeInTheDocument();
    expect(screen.getByText('-2.50%')).toBeInTheDocument();
    expect(screen.getByText('2 个行业')).toBeInTheDocument();
    expect(industryHeatmapApi.get).toHaveBeenCalledWith(3);

    // 方块悬浮说明改由项目 Tooltip 组件承载（治理规则禁止原生 title）
    const tileTrigger = (name: string) =>
      screen.getByRole('button', { name: new RegExp(name) }).parentElement!;
    fireEvent.mouseEnter(tileTrigger('货币金融服务'));
    await waitFor(() =>
      expect(screen.getByRole('tooltip')).toHaveTextContent(/货币金融服务[\s\S]*领涨 浦发银行 \+5\.10%/),
    );
  });

  it('热力图方块按成交额降序，并按排名分档控制面积', async () => {
    render(<IndustryHeatmapPanel />);
    const grid = await switchToGrid();
    const tiles = Array.from(grid.children) as HTMLElement[];
    expect(tiles[0].textContent).toContain('货币金融服务');
    expect(tiles[1].textContent).toContain('研究和试验发展');
    expect(tiles[0].style.gridColumn).toBe('span 3');
    expect(tiles[1].style.gridColumn).toBe('span 3');
  });

  it('点击热力图方块展开行业明细，再次点击收起', async () => {
    render(<IndustryHeatmapPanel />);
    await switchToGrid();

    const tile = screen.getByRole('button', { name: /货币金融服务/ });
    fireEvent.click(tile);
    expect(await screen.findByTestId('industry-heatmap-selection')).toHaveTextContent(
      /货币金融服务[\s\S]*领涨 浦发银行/,
    );
    expect(tile).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(tile);
    await waitFor(() => expect(screen.queryByTestId('industry-heatmap-selection')).not.toBeInTheDocument());
  });

  it('势力图接口返回 success=false 时展示后端提示文案', async () => {
    vi.mocked(industryFlowApi.get).mockResolvedValue({
      success: false,
      data: null,
      message: '行业层级词典未就绪：先跑 scripts/sync_industry_hierarchy.py',
    });

    render(<IndustryHeatmapPanel />);

    expect(
      await screen.findByText('行业层级词典未就绪：先跑 scripts/sync_industry_hierarchy.py'),
    ).toBeInTheDocument();
  });

  it('热力图请求异常时展示加载失败兜底文案', async () => {
    vi.mocked(industryHeatmapApi.get).mockRejectedValue(new Error('network down'));

    render(<IndustryHeatmapPanel />);
    // 该场景下没有方块，不能等 grid 出现，直接切视图看兜底文案
    fireEvent.click(await screen.findByTestId('industry-view-grid'));

    expect(await screen.findByText('行业热力图加载失败')).toBeInTheDocument();
  });

  it('切换成分股口径后按新的 min_members 重新取数', async () => {
    render(<IndustryHeatmapPanel />);
    await screen.findByTestId('industry-flow-canvas');
    expect(industryFlowApi.get).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: '全部行业' }));

    await waitFor(() => {
      expect(industryFlowApi.get).toHaveBeenCalledWith('1d', 1);
    });
    expect(industryHeatmapApi.get).toHaveBeenCalledWith(1);
  });

  it('刷新按钮只刷新当前视图的接口', async () => {
    render(<IndustryHeatmapPanel />);
    await screen.findByTestId('industry-flow-canvas');
    expect(industryFlowApi.get).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /刷新/ }));

    await waitFor(() => expect(industryFlowApi.get).toHaveBeenCalledTimes(2));
    expect(industryHeatmapApi.get).toHaveBeenCalledTimes(1);
  });
});
