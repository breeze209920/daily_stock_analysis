import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { industryHeatmapApi, type IndustryHeatmapData } from '../../../api/industryHeatmap';
import { IndustryHeatmapPanel } from '../IndustryHeatmapPanel';

vi.mock('../../../api/industryHeatmap', () => ({
  industryHeatmapApi: {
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

describe('IndustryHeatmapPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(industryHeatmapApi.get).mockResolvedValue({ success: true, data: heatmapData });
  });

  it('渲染全行业方块、汇总统计与领涨/领跌提示', async () => {
    render(<IndustryHeatmapPanel />);

    expect(await screen.findByText('货币金融服务')).toBeInTheDocument();
    expect(screen.getByText('研究和试验发展')).toBeInTheDocument();
    expect(screen.getByText('+1.25%')).toBeInTheDocument();
    expect(screen.getByText('-2.50%')).toBeInTheDocument();
    expect(screen.getByText('2 个行业')).toBeInTheDocument();
    expect(screen.getByText('上涨行业 1')).toBeInTheDocument();
    expect(screen.getByText('下跌行业 1')).toBeInTheDocument();
    expect(screen.getByText('数据 2026-10-08')).toBeInTheDocument();
    expect(screen.getByText(/未归行业 324 只/)).toBeInTheDocument();
    // 方块悬浮说明改由项目 Tooltip 组件承载（治理规则禁止原生 title）。
    // 结构：grid item（外层 div，只挂 gridColumn）> Tooltip 触发器 span > 视觉方块 div > 文本 span，
    // 故从文本向上两级即可拿到触发器；内容渲染到 body 的 role="tooltip"。
    const tileTrigger = (name: string) => screen.getByText(name).closest('div')!.parentElement!;

    fireEvent.mouseEnter(tileTrigger('货币金融服务'));
    await waitFor(() =>
      expect(screen.getByRole('tooltip')).toHaveTextContent(/货币金融服务[\s\S]*领涨 浦发银行 \+5\.10%/),
    );
    fireEvent.mouseLeave(tileTrigger('货币金融服务'));

    fireEvent.mouseEnter(tileTrigger('研究和试验发展'));
    await waitFor(() =>
      expect(screen.getByRole('tooltip')).toHaveTextContent(/研究和试验发展[\s\S]*领跌 特锐德 -6\.00%/),
    );
    expect(industryHeatmapApi.get).toHaveBeenCalledWith(3);
  });

  it('按成交额降序排列方块，并按成交额排名分档控制面积', async () => {
    render(<IndustryHeatmapPanel />);
    await screen.findByText('货币金融服务');

    const grid = screen.getByTestId('industry-heatmap-grid');
    const tiles = Array.from(grid.children) as HTMLElement[];
    // 512.3 亿 > 308.25 亿：成交额大的排前面，行业位置才能逐日稳定
    expect(tiles[0].textContent).toContain('货币金融服务');
    expect(tiles[1].textContent).toContain('研究和试验发展');
    // 两个行业都落在成交额排名前 6，面积分档为跨 3 列
    expect(tiles[0].style.gridColumn).toBe('span 3');
    expect(tiles[1].style.gridColumn).toBe('span 3');
  });

  it('后端返回 success=false 时展示其后端提示文案', async () => {
    vi.mocked(industryHeatmapApi.get).mockResolvedValue({
      success: false,
      data: null,
      message: '日线仓库繁忙或被写入任务占用，请稍后重试',
    });

    render(<IndustryHeatmapPanel />);

    expect(
      await screen.findByText('日线仓库繁忙或被写入任务占用，请稍后重试'),
    ).toBeInTheDocument();
  });

  it('请求异常时展示加载失败兜底文案', async () => {
    vi.mocked(industryHeatmapApi.get).mockRejectedValue(new Error('network down'));

    render(<IndustryHeatmapPanel />);

    expect(await screen.findByText('行业热力图加载失败')).toBeInTheDocument();
  });

  it('切换成分股口径后按新的 min_members 重新取数', async () => {
    render(<IndustryHeatmapPanel />);
    await screen.findByText('货币金融服务');
    expect(industryHeatmapApi.get).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: '全部行业' }));

    await waitFor(() => {
      expect(industryHeatmapApi.get).toHaveBeenCalledWith(1);
    });
    expect(industryHeatmapApi.get).toHaveBeenCalledTimes(2);
  });

  it('刷新按钮触发重新取数', async () => {
    render(<IndustryHeatmapPanel />);
    await screen.findByText('货币金融服务');

    fireEvent.click(screen.getByRole('button', { name: /刷新/ }));

    await waitFor(() => {
      expect(industryHeatmapApi.get).toHaveBeenCalledTimes(2);
    });
  });
});
