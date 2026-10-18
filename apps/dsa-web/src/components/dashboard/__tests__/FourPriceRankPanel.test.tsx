import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import React from 'react';
import { SWRConfig } from 'swr';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { getFourPriceRankMock } = vi.hoisted(() => ({ getFourPriceRankMock: vi.fn() }));
// 只桩"取数"，URL 构造函数走真实实现：这样用例断言的就是真实的导出地址契约
vi.mock('../../../api/jiayiScore', async () => {
  const actual = await vi.importActual<typeof import('../../../api/jiayiScore')>('../../../api/jiayiScore');
  return { ...actual, getFourPriceRank: getFourPriceRankMock };
});

const { poolStatsMock } = vi.hoisted(() => ({ poolStatsMock: vi.fn() }));
vi.mock('../../../api/poolAnalysis', () => ({
  poolAnalysisApi: { stats: (...args: unknown[]) => poolStatsMock(...args) },
}));

import { FourPriceRankPanel } from '../FourPriceRankPanel';

/** SWR 默认缓存是全局的：每个用例必须给独立的 provider，否则会读到上一个用例的数据 */
const renderPanel = (props: React.ComponentProps<typeof FourPriceRankPanel> = {}) =>
  render(
    <SWRConfig value={{ provider: () => new Map() }}>
      <FourPriceRankPanel {...props} />
    </SWRConfig>,
  );

const item = (over: Record<string, unknown> = {}) => ({
  stockCode: '600623',
  stockName: '华谊集团',
  anchorClose: 8.27,
  expectedClose: 8.46,
  expectedPct: 2.3,
  open: 8.34, high: 8.47, low: 8.22, close: 8.46,
  amplitudePct: 2.86,
  probUp: 71.2,
  engineTier: 'engine',
  targetDate: '2026-10-19',
  predictedAt: '2026-10-16T20:31:00',
  ...over,
});

const payload = (over: Record<string, unknown> = {}) => ({
  targetDate: '2026-10-19',
  asOf: '2026-10-16T17:29:05',
  cohortSize: 5361,
  gainers: [item(), item({ stockCode: '301041', stockName: '甲', engineTier: 'kronos', expectedPct: 12.31 })],
  losers: [item({ stockCode: '688260', stockName: '乙', expectedPct: -8.22, probUp: null })],
  caliber: '每只票取最新一次写入',
  selfCheck: selfCheck(),
  ...over,
});

const selfCheck = (over: Record<string, unknown> = {}) => ({
  status: 'ok',
  checkedAt: '2026-10-16T21:30:00',
  summary: '9 项：9 通过 / 0 告警 / 0 未通过',
  cohortSize: 5373,
  rawRows: 6120,
  usableRows: 5373,
  prevTargetDate: '2026-10-16',
  prevCohortSize: 5390,
  checks: [
    { key: 'cohort', label: '样本量', level: 'ok', detail: '5373 只，上一目标日 2026-10-16 为 5390 只' },
    { key: 'sequence', label: '写入时序', level: 'ok', detail: '写入 2026-10-16 → 2026-10-16，早于目标日 2026-10-19' },
    { key: 'freshness', label: '新鲜度', level: 'ok', detail: '最新写入距现在 2.1 小时' },
    { key: 'span', label: '写入跨度', level: 'ok', detail: '写入跨度 1.8 小时' },
    { key: 'dedupe', label: '归一化行', level: 'ok', detail: '原始 6120 行 → 去重 5373 只（同一票盘中重算 13.9%）；有效 5373 行，剔除不可用 747 行' },
    { key: 'fields', label: '字段完整性', level: 'ok', detail: '概率缺失 3.1%、振幅缺失 0.0%（基数 5373 行）' },
    { key: 'price', label: '价格合理性', level: 'ok', detail: '锚定价 <1 元 3 只（0.06%，行内已标「低价待核」）' },
    { key: 'extreme', label: '极值分布', level: 'ok', detail: '|预期涨幅| >20% 的 2 只（0.04%）' },
    { key: 'tier', label: '档位构成', level: 'ok', detail: '引擎档 4102 只（76%）／面板档 1271 只（24%，实测精度较差，已在面板提示）' },
  ],
  ...over,
});

describe('FourPriceRankPanel（四价强弱榜）', () => {
  beforeEach(() => {
    getFourPriceRankMock.mockReset();
    poolStatsMock.mockReset();
    poolStatsMock.mockResolvedValue({ total: 0, fresh24h: 0 });
  });

  it('档位徽标分三档：引擎 / 面板 / 兜底，兜底不再与"未写档位"混为一个标签', async () => {
    getFourPriceRankMock.mockResolvedValue(
      payload({
        losers: [
          item({ stockCode: '301697', stockName: '贝特利', engineTier: 'fallback', expectedPct: -14.07 }),
          item({ stockCode: '688260', stockName: '昀冢科技', engineTier: null, expectedPct: -8.22 }),
        ],
      }),
    );

    renderPanel();

    const losers = await screen.findByTestId('four-price-rank-losers');
    expect(within(losers).getAllByText('兜底').length).toBe(1);
    expect(within(losers).getAllByText('未标档').length).toBe(1);
    expect(within(losers).queryByText('兜底')?.getAttribute('class')).toContain('text-muted-text');
    // 顶部提示要把"兜底档最不可信"说出来，而不是只讲面板档
    expect(screen.getByTestId('four-price-rank-panel').textContent).toContain('兜底');
  });

  it('导出全量：给出 CSV 下载链接（带目标日），口径与榜单同源', async () => {
    getFourPriceRankMock.mockResolvedValue(payload());

    renderPanel();

    const link = await screen.findByTestId('four-price-rank-csv');
    expect(link.getAttribute('href')).toBe(
      '/api/v1/jiayi-score/four-price-rank.csv?target_date=2026-10-19',
    );
    expect(link.getAttribute('download')).not.toBeNull();
    expect(link.getAttribute('aria-label')).toBe(
      '导出样本台账 CSV（该目标日全量，每只票最新一次写入）',
    );
  });

  it('覆盖率按"与样本对得上"的只数展示：池表行数不进分子', async () => {
    getFourPriceRankMock.mockResolvedValue(payload());
    poolStatsMock.mockResolvedValue({
      total: 284,          // 池表行数（含带后缀的回填行与重复行）
      fresh24h: 284,
      matchedTotal: 279,   // 去后缀去重后、且属于本次样本的只数
      distinctTotal: 274,
      outsideSample: 0,
      universeSize: 5373,
      coveragePct: 5.2,
    });

    renderPanel();

    const chip = await screen.findByTestId('four-price-pool-coverage');
    expect(chip.textContent).toBe('池内 279/5373（5.2%）');
  });

  it('档位开关：切到「引擎+面板」时按 strict 重新取数，导出链接也跟着换口径', async () => {
    getFourPriceRankMock.mockResolvedValue(payload({ excludedFallback: 11 }));

    renderPanel();

    await screen.findByTestId('four-price-rank-gainers');
    expect(getFourPriceRankMock).toHaveBeenCalledWith({ limit: 5, tier: 'all' });
    expect(screen.getByTestId('four-price-rank-csv').getAttribute('href')).toBe(
      '/api/v1/jiayi-score/four-price-rank.csv?target_date=2026-10-19',
    );

    fireEvent.click(screen.getByTestId('four-price-tier-strict'));

    await waitFor(() => {
      expect(getFourPriceRankMock).toHaveBeenCalledWith({ limit: 5, tier: 'strict' });
    });
    expect(screen.getByTestId('four-price-tier-strict').getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByTestId('four-price-tier-all').getAttribute('aria-pressed')).toBe('false');
    expect(screen.getByTestId('four-price-rank-csv').getAttribute('href')).toBe(
      '/api/v1/jiayi-score/four-price-rank.csv?target_date=2026-10-19&tier=strict',
    );
  });

  it('显示样本 / 台账自检结果：全通过给摘要，告警/未通过把明细铺在行内', async () => {
    getFourPriceRankMock.mockResolvedValueOnce(payload());
    renderPanel();

    const okRow = await screen.findByTestId('four-price-self-check');
    expect(okRow.textContent).toContain('台账自检 · 通过 9/9');
    expect(okRow.textContent).toContain('9 项：9 通过');

    // 换成"写入不全 + 混批次"的台账：未通过项必须直接可见（不能只藏在悬停里）
    getFourPriceRankMock.mockResolvedValue(
      payload({
        selfCheck: selfCheck({
          status: 'fail',
          summary: '9 项：7 通过 / 1 告警 / 1 未通过',
          checks: [
            { key: 'cohort', label: '样本量', level: 'fail', detail: '1832 只，低于下限 4000（本次写入明显不全）' },
            { key: 'span', label: '写入跨度', level: 'warn', detail: '同一目标日写入跨度 27.4 小时（> 12h，疑似混了多批次）' },
          ],
        }),
      }),
    );
    fireEvent.click(screen.getByLabelText('刷新四价强弱榜'));
    await waitFor(() => {
      expect(screen.getByTestId('four-price-self-check').textContent).toContain('台账自检 · 未通过 0/2');
    });
    const failRow = screen.getByTestId('four-price-self-check');
    expect(failRow.textContent).toContain('样本量：1832 只，低于下限 4000');
    expect(failRow.textContent).toContain('写入跨度：同一目标日写入跨度 27.4 小时');
  });

  it('两档都收：逐行给「引擎/面板」档位徽标，并在顶部标明面板档实测精度', async () => {
    getFourPriceRankMock.mockResolvedValue(payload());

    renderPanel();

    const gainers = await screen.findByTestId('four-price-rank-gainers');
    expect(within(gainers).getAllByText('引擎').length).toBeGreaterThan(0);
    expect(within(gainers).getAllByText('面板').length).toBeGreaterThan(0);
    // 顶部精度提示（用户指定的口径：面板档 MAPE 4.9% / 包住率 38%）
    expect(screen.getByTestId('four-price-rank-panel').textContent).toContain('close MAPE 4.9%');
    expect(screen.getByTestId('four-price-rank-panel').textContent).toContain('包住率 38%');
    // 头部元信息
    expect(screen.getByTestId('four-price-rank-panel').textContent).toContain('2026-10-19');
    expect(screen.getByTestId('four-price-rank-panel').textContent).toContain('5361');
  });

  it('涨跌幅与缺概率的降级显示：面板档无 prob 时显示 --，不臆造数字', async () => {
    getFourPriceRankMock.mockResolvedValue(payload());

    renderPanel();

    const losers = await screen.findByTestId('four-price-rank-losers');
    expect(losers.textContent).toContain('-8.22%');
    expect(losers.textContent).toContain('--');       // probUp=null → --
    expect(losers.textContent).not.toContain('0%');   // 绝不把缺失折成 0
  });

  it('点击某一行：回调带上股票代码 + 名称（直达个股控制台，名称不再退化成代码）', async () => {
    getFourPriceRankMock.mockResolvedValue(payload());
    const onSelectStock = vi.fn();

    renderPanel({ onSelectStock });

    const gainers = await screen.findByTestId('four-price-rank-gainers');
    fireEvent.click(within(gainers).getByText('华谊集团'));

    expect(onSelectStock).toHaveBeenCalledWith('600623', '华谊集团');
  });

  it('台账为空：给出「每晚 20:30 生成」的可执行提示，而不是空面板', async () => {
    getFourPriceRankMock.mockResolvedValue(
      payload({ gainers: [], losers: [], cohortSize: 0, targetDate: null }),
    );

    renderPanel();

    await waitFor(() => {
      expect(screen.getByTestId('four-price-rank-panel').textContent).toContain('20:30');
    });
  });
});
