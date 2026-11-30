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
  poolAnalysisApi: {
    stats: (...args: unknown[]) => poolStatsMock(...args),
    get: vi.fn().mockResolvedValue({ available: false }),
  },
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
  expectedOpenPct: 0.85,
  expectedHighPct: 2.42,
  expectedLowPct: -0.6,
  expectedClosePct: 2.3,
  open: 8.34, high: 8.47, low: 8.22, close: 8.46,
  amplitudePct: 2.86,
  probUp: 71.2,
  engineTier: 'engine',
  // 综合口径：三口径百分位均值 + 综合名次（单口径榜行内也会展示综合分做横向对照）
  compositeScore: 61.2,
  compositeRank: 7,
  pctPrevClose: 52.0,
  pctOpenToClose: 66.0,
  pctLowToClose: 65.6,
  targetDate: '2026-10-19',
  predictedAt: '2026-10-16T20:31:00',
  ...over,
});

const payload = (over: Record<string, unknown> = {}) => ({
  basis: 'composite',
  targetDate: '2026-10-19',
  asOf: '2026-10-16T17:29:05',
  cohortSize: 5361,
  // 首个 gainer 带 fillProb 字段（历史遗留，前端不再消费加权展示）
  gainers: [
    item({ fillProb: 0.5 }),
    item({ stockCode: '301041', stockName: '甲', engineTier: 'kronos', expectedPct: 12.31 }),
  ],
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
    // 「只看高精度」默认开启且会持久化：清掉上个用例留下的选择，保证从默认状态起步
    window.localStorage.removeItem('dsa_four_price_accuracy_high');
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

  it('台账尚未生成：文案区分于「读取失败」，不把正常等待说成故障', async () => {
    getFourPriceRankMock.mockResolvedValue(
      payload({
        cohortSize: 0, gainers: [], losers: [],
        error: '台账库不存在: data/kronos_next_day_ledger.db',
        errorCode: 'ledger_missing',
      }),
    );

    renderPanel();

    expect(await screen.findByText(/台账尚未生成/)).toBeTruthy();
    expect(screen.queryByText(/台账读取失败，稍后自动重试/)).toBeNull();
  });

  it('台账不可读：文案指向文件占用/损坏，而不是「尚未生成」', async () => {
    getFourPriceRankMock.mockResolvedValue(
      payload({
        cohortSize: 0, gainers: [], losers: [],
        error: 'unable to open database file',
        errorCode: 'ledger_unreadable',
      }),
    );

    renderPanel();

    expect(await screen.findByText(/台账暂时不可读/)).toBeTruthy();
    expect(screen.queryByText(/台账尚未生成/)).toBeNull();
  });

  it('导出全量：给出 CSV 下载链接（带目标日），口径与榜单同源', async () => {
    getFourPriceRankMock.mockResolvedValue(payload());

    renderPanel();

    const link = await screen.findByTestId('four-price-rank-csv');
    expect(link.getAttribute('href')).toBe(
      '/api/v1/jiayi-score/four-price-rank.csv?target_date=2026-10-19&basis=composite&accuracy=high',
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

  it('目标日批次完整：进度条按样本/全市场显示完成度', async () => {
    getFourPriceRankMock.mockResolvedValue(
      payload({ cohortSize: 5361, universeSize: 5373, coveragePct: 99.8 }),
    );

    renderPanel();

    const bar = await screen.findByTestId('four-price-batch-progress');
    expect(bar.textContent).toBe('10-19 批次 5361/5373 · 完成度 99.8%');
    expect(bar.textContent).not.toContain('回退');
  });

  it('回退到旧批次时：进度条显示最新日（未达标）的完成度', async () => {
    getFourPriceRankMock.mockResolvedValue(
      payload({
        targetDateFallback: true,
        latestLedgerTargetDate: '2026-11-12',
        latestLedgerCohortSize: 51,
        latestLedgerThreshold: 4823,
        latestLedgerProgressPct: 1.1,
      }),
    );

    renderPanel();

    const bar = await screen.findByTestId('four-price-batch-progress');
    expect(bar.textContent).toBe('11-12 批次 51/4823 · 完成度 1.1%');
    // 未达门槛用琥珀色，与达标批次的成功色区分
    expect(bar.innerHTML).toContain('bg-amber-500');
    expect(bar.innerHTML).not.toContain('bg-success');
  });

  it('档位开关：切到「引擎+面板」时按 strict 重新取数，导出链接也跟着换口径', async () => {
    getFourPriceRankMock.mockResolvedValue(payload({ excludedFallback: 11 }));

    renderPanel();

    await screen.findByTestId('four-price-rank-gainers');
    expect(getFourPriceRankMock).toHaveBeenCalledWith({
      limit: 10,
      tier: 'all',
      basis: 'composite',
      accuracy: 'high',
    });
    expect(screen.getByTestId('four-price-rank-csv').getAttribute('href')).toBe(
      '/api/v1/jiayi-score/four-price-rank.csv?target_date=2026-10-19&basis=composite&accuracy=high',
    );

    fireEvent.click(screen.getByTestId('four-price-tier-strict'));

    await waitFor(() => {
      expect(getFourPriceRankMock).toHaveBeenCalledWith({
        limit: 10,
        tier: 'strict',
        basis: 'composite',
        accuracy: 'high',
      });
    });
    expect(screen.getByTestId('four-price-tier-strict').getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByTestId('four-price-tier-all').getAttribute('aria-pressed')).toBe('false');
    expect(screen.getByTestId('four-price-rank-csv').getAttribute('href')).toBe(
      '/api/v1/jiayi-score/four-price-rank.csv?target_date=2026-10-19&tier=strict&basis=composite&accuracy=high',
    );
  });

  it('「只看高精度」默认开启并记住选择：关闭后请求与导出链接回到旧契约', async () => {
    getFourPriceRankMock.mockResolvedValue(
      payload({
        accuracy: 'high',
        accuracyRule: '近 3 期已核对 ≥2 期，准确率（精准+标准）≥2/3，精准率（精准）≥1/2',
        accuracyExcluded: 5073,
        accuracyFilteredSize: 318,
      }),
    );

    renderPanel();

    await screen.findByTestId('four-price-rank-gainers');
    // 默认只看高精度：首屏请求就带 accuracy
    expect(getFourPriceRankMock).toHaveBeenCalledWith({
      limit: 10,
      tier: 'all',
      basis: 'composite',
      accuracy: 'high',
    });
    expect(screen.getByTestId('four-price-accuracy-high').getAttribute('aria-checked')).toBe('true');
    // 门槛在全量样本上判，可排名只数（318）直接写在开关上
    expect(screen.getByTestId('four-price-accuracy-high').textContent).toContain('318');
    expect(screen.getByTestId('four-price-rank-panel').textContent).toContain('高精度 · 综合强度前 5');
    // 导出链接必须跟面板同一口径，否则“筛完再导出”会拿到未过滤的全量
    expect(screen.getByTestId('four-price-rank-csv').getAttribute('href')).toBe(
      '/api/v1/jiayi-score/four-price-rank.csv?target_date=2026-10-19&basis=composite&accuracy=high',
    );

    // 关掉高精度 → 回到全量，请求对象与旧契约逐字一致，并把选择写进 localStorage
    fireEvent.click(screen.getByTestId('four-price-accuracy-high'));

    await waitFor(() => {
      expect(getFourPriceRankMock).toHaveBeenCalledWith({
        limit: 10,
        tier: 'all',
        basis: 'composite',
      });
    });
    expect(screen.getByTestId('four-price-accuracy-high').getAttribute('aria-checked')).toBe('false');
    expect(screen.getByTestId('four-price-rank-csv').getAttribute('href')).toBe(
      '/api/v1/jiayi-score/four-price-rank.csv?target_date=2026-10-19&basis=composite',
    );
    expect(window.localStorage.getItem('dsa_four_price_accuracy_high')).toBe('false');
  });

  it('高精度过滤后没有任何标的：空态说明门槛，而不是误报「台账为空」', async () => {
    getFourPriceRankMock.mockResolvedValue(
      payload({
        gainers: [],
        losers: [],
        accuracy: 'high',
        accuracyExcluded: 5291,
        accuracyFilteredSize: 0,
      }),
    );

    renderPanel();

    // 默认只看高精度：首屏即命中空态，不需要再点开关
    await waitFor(() => {
      const text = screen.getByTestId('four-price-rank-panel').textContent || '';
      expect(text).toContain('没有通过精度门槛的标的');
      expect(text).toContain('准确率（精准+标准）≥2/3');
    });
  });

  it('默认综合强度（三口径百分位均值）；切到低→收 / 开→收 时整榜换数据，行内只显示当前口径', async () => {
    getFourPriceRankMock.mockResolvedValue(payload());

    renderPanel();

    const gainers = await screen.findByTestId('four-price-rank-gainers');
    expect(screen.getByText('高精度 · 综合强度前 5（全量百分位均值）')).toBeInTheDocument();
    expect(screen.getByTestId('four-price-gain-composite').getAttribute('aria-pressed')).toBe('true');
    await waitFor(() => expect(getFourPriceRankMock).toHaveBeenCalledWith({
      limit: 10,
      tier: 'all',
      basis: 'composite',
      accuracy: 'high',
    }));
    // 综合榜右侧直接给 0~100 的综合分与全量综合名次
    expect(
      within(gainers).getByTestId('four-price-composite-score-600623').textContent,
    ).toContain('61.2');
    // 综合榜行内并列「低→收」原始涨幅（(8.46 − 8.22) / 8.22 = +2.92%），只随行展示、不参与综合排序
    expect(
      within(gainers).getByTestId('four-price-composite-low-600623').textContent,
    ).toContain('+2.92%');

    fireEvent.click(screen.getByTestId('four-price-gain-low-ohlc'));

    await waitFor(() => expect(getFourPriceRankMock).toHaveBeenCalledWith({
      limit: 10,
      tier: 'all',
      basis: 'low_to_close',
      accuracy: 'high',
    }));
    expect(screen.getByText('高精度 · 低→收预期涨幅前 5')).toBeInTheDocument();
    expect(screen.getByText('高精度 · 低→收预期跌幅前 5')).toBeInTheDocument();
    const lowGains = within(gainers).getAllByTestId(/four-price-day-gains-/)[0];
    expect(lowGains.textContent).toContain('低→收');
    expect(lowGains.textContent).toContain('+2.92%');
    // 名次按原始 LC；加权值已废弃，行内不再展示
    expect(within(gainers).queryByTestId(/four-price-lc-weighted-/)).toBeNull();
    // 开→收 不再作为副指标并排展示，避免被误读成同一榜单的名次
    expect(lowGains.textContent).not.toContain('开→收');
    expect(lowGains.textContent).not.toContain('+1.44%');
    expect(lowGains.textContent).not.toContain('8.46');
    expect(screen.getByTestId('four-price-gain-low-ohlc').getAttribute('aria-pressed')).toBe('true');
    // 单口径榜行内保留综合分徽标：换个口径也能按同一把尺子对照名次
    expect(within(gainers).getByTestId('four-price-composite-600623')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('four-price-gain-day-ohlc'));

    expect(screen.getByTestId('four-price-gain-day-ohlc').getAttribute('aria-pressed')).toBe('true');
    await waitFor(() => expect(getFourPriceRankMock).toHaveBeenCalledWith({
      limit: 10,
      tier: 'all',
      basis: 'open_to_close',
      accuracy: 'high',
    }));
    expect(screen.getByText('高精度 · 开→收预期涨幅前 5')).toBeInTheDocument();
    expect(screen.getByText('高精度 · 开→收预期跌幅前 5')).toBeInTheDocument();
    await waitFor(() => {
      const dayGains = within(screen.getByTestId('four-price-rank-gainers'))
        .getAllByTestId(/four-price-day-gains-/)[0];
      expect(dayGains.textContent).toContain('开→收');
      expect(dayGains.textContent).toContain('+1.44%');
      expect(dayGains.textContent).not.toContain('低→收');
    });

    fireEvent.click(screen.getByTestId('four-price-gain-prev-close'));

    expect(screen.getByTestId('four-price-gain-prev-close').getAttribute('aria-pressed')).toBe('true');
    await waitFor(() => expect(getFourPriceRankMock).toHaveBeenCalledWith({
      limit: 10,
      tier: 'all',
      basis: 'prev_close',
      accuracy: 'high',
    }));
    expect(screen.getByText('高精度 · 收盘预期涨幅前 5')).toBeInTheDocument();
    expect(screen.getByText('高精度 · 收盘预期跌幅前 5')).toBeInTheDocument();
    await waitFor(() => {
      expect(
        within(screen.getByTestId('four-price-rank-gainers'))
          .queryAllByTestId(/four-price-day-gains-/),
      ).toHaveLength(0);
    });
    const prevCloseGainers = screen.getByTestId('four-price-rank-gainers');
    expect(prevCloseGainers.textContent).toContain('8.27');
    expect(prevCloseGainers.textContent).toContain('→');
    expect(prevCloseGainers.textContent).toContain('+2.30%');
  });

  it('首屏后预取另外三种口径，切换时直接命中缓存、不出现空列表', async () => {
    getFourPriceRankMock.mockImplementation(async ({ basis }: { basis?: string }) => (
      payload({
        basis,
        gainers: [
          item(
            !basis || basis === 'composite'
              ? { stockCode: '600904', stockName: '综合冠军' }
              : basis === 'open_to_close'
                ? { stockCode: '600901', stockName: '日内冠军' }
                : basis === 'low_to_close'
                  ? { stockCode: '600902', stockName: '低收冠军' }
                  : { stockCode: '600903', stockName: '持仓冠军' },
          ),
        ],
        losers: [],
      })
    ));

    renderPanel();
    expect(await screen.findByText('综合冠军')).toBeInTheDocument();
    // 首屏回来后会在后台把其余三种口径都取进来（同一 SWR 缓存）
    await waitFor(() => expect(getFourPriceRankMock).toHaveBeenCalledWith(
      expect.objectContaining({ basis: 'open_to_close' }),
    ));
    await waitFor(() => expect(getFourPriceRankMock).toHaveBeenCalledWith(
      expect.objectContaining({ basis: 'low_to_close' }),
    ));
    await waitFor(() => expect(getFourPriceRankMock).toHaveBeenCalledWith(
      expect.objectContaining({ basis: 'prev_close' }),
    ));

    fireEvent.click(screen.getByTestId('four-price-gain-day-ohlc'));
    expect(screen.getByText('日内冠军')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('four-price-gain-prev-close'));
    // 命中预取缓存：同步即可看到新口径结果，不用等待网络
    expect(screen.getByText('持仓冠军')).toBeInTheDocument();
  });

  it('切换口径时重新取全市场榜单，而不是原地重排当前 10 行', async () => {
    getFourPriceRankMock.mockImplementation(async ({ basis }: { basis?: string }) => (
      payload({
        basis,
        gainers: [
          item(
            !basis || basis === 'composite'
              ? { stockCode: '600904', stockName: '综合冠军' }
              : basis === 'open_to_close'
                ? { stockCode: '600901', stockName: '日内冠军' }
                : basis === 'low_to_close'
                  ? { stockCode: '600902', stockName: '低收冠军' }
                  : { stockCode: '600903', stockName: '持仓冠军' },
          ),
        ],
        losers: [],
      })
    ));

    renderPanel();
    expect(await screen.findByText('综合冠军')).toBeInTheDocument();

    fireEvent.click(screen.getByTestId('four-price-gain-day-ohlc'));

    expect(await screen.findByText('日内冠军')).toBeInTheDocument();
    expect(screen.queryByText('综合冠军')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('four-price-gain-prev-close'));

    expect(await screen.findByText('持仓冠军')).toBeInTheDocument();
    expect(screen.queryByText('日内冠军')).not.toBeInTheDocument();
  });

  it('默认只展示 TOP5，开关切到 TOP10 再收起，且切换不重复取数', async () => {
    const many = (prefix: string, direction: 1 | -1) =>
      Array.from({ length: 10 }, (_, index) => item({
        stockCode: `${prefix}${String(index).padStart(2, '0')}`,
        stockName: `${prefix}-${index}`,
        expectedPct: direction * (10 - index),
      }));
    getFourPriceRankMock.mockResolvedValue(payload({
      gainers: many('600', 1),
      losers: many('688', -1),
    }));

    renderPanel();

    const gainers = await screen.findByTestId('four-price-rank-gainers');
    const losers = screen.getByTestId('four-price-rank-losers');
    await waitFor(() => expect(within(gainers).getAllByRole('button')).toHaveLength(5));
    expect(within(losers).getAllByRole('button')).toHaveLength(5);
    expect(screen.getByText('高精度 · 综合强度前 5（全量百分位均值）')).toBeInTheDocument();

    const toggle = screen.getByTestId('four-price-top10-toggle');
    expect(toggle).toHaveAttribute('aria-checked', 'false');
    expect(toggle.getAttribute('data-state')).toBe('collapsed');
    // 一次取满 10 条：名次由后端在全量样本上排好，前端只截取展示
    expect(getFourPriceRankMock).toHaveBeenCalledWith(expect.objectContaining({ limit: 10 }));
    const callsBeforeToggle = getFourPriceRankMock.mock.calls.length;

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-checked', 'true');
    await waitFor(() => expect(within(gainers).getAllByRole('button')).toHaveLength(10));
    expect(within(losers).getAllByRole('button')).toHaveLength(10);
    expect(screen.getByText('高精度 · 综合强度前 10（全量百分位均值）')).toBeInTheDocument();
    expect(getFourPriceRankMock.mock.calls.length).toBe(callsBeforeToggle);

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-checked', 'false');
    await waitFor(() => expect(within(gainers).getAllByRole('button')).toHaveLength(5));
    expect(screen.getByText('高精度 · 综合强度前 5（全量百分位均值）')).toBeInTheDocument();
  });

  it('档位与涨幅口径选项都位于台账自检摘要行内', async () => {
    getFourPriceRankMock.mockResolvedValue(payload());

    renderPanel();

    const selfCheckRow = await screen.findByTestId('four-price-self-check');
    expect(within(selfCheckRow).getByTestId('four-price-tier-filter')).toBeInTheDocument();
    expect(within(selfCheckRow).getByTestId('four-price-gain-mode')).toBeInTheDocument();
    expect(within(selfCheckRow).getByText('同时全部')).toBeInTheDocument();
    expect(within(selfCheckRow).getByText('引擎+面板')).toBeInTheDocument();
    expect(within(selfCheckRow).getByText('综合 全口径')).toBeInTheDocument();
    expect(within(selfCheckRow).getByText('日内 开→收')).toBeInTheDocument();
    expect(within(selfCheckRow).getByText('日内 低→收（预LC）')).toBeInTheDocument();
    expect(within(selfCheckRow).getByText('持仓 前收→收盘')).toBeInTheDocument();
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

  it('默认不显示单独收盘涨幅；缺概率显示 --，切回前收口径后恢复排序涨幅', async () => {
    getFourPriceRankMock.mockResolvedValue(payload());

    renderPanel();

    const losers = await screen.findByTestId('four-price-rank-losers');
    expect(losers.textContent).not.toContain('-8.22%');
    expect(losers.textContent).toContain('--');       // probUp=null → --
    expect(within(losers).queryByText('0%')).not.toBeInTheDocument();   // 绝不把缺失折成 0

    fireEvent.click(screen.getByTestId('four-price-gain-prev-close'));
    await waitFor(() => {
      expect(screen.getByTestId('four-price-rank-losers').textContent).toContain('-8.22%');
    });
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

  it('全市场分布 + 榜单聚合：涨跌家数、中位、可成交概率一行给全（低→收中位即原始值）', async () => {
    getFourPriceRankMock.mockResolvedValue(
      payload({
        stats: {
          basis: 'low_to_close',
          n: 5361,
          up: 4102,
          down: 1210,
          flat: 49,
          medianPct: 0.42,
          meanPct: 0.31,
          p10Pct: -4.87,
          p90Pct: 5.63,
          lowToCloseMedianPct: 1.28,
          fillProbMedian: 0.51,
          amplitudeMedianPct: 4.12,
          tierCounts: { engine: 4102, kronos: 1201, fallback: 58 },
          topN: 10,
          gainersMedianPct: 6.11,
          gainersMeanPct: 6.42,
          losersMedianPct: -5.87,
          losersMeanPct: -6.03,
          gainersExcessPct: 5.69,
          gainersMultiple: 14.55,
        },
      }),
    );

    renderPanel();

    const row = await screen.findByTestId('four-price-aggregate');
    expect(row.textContent).toContain('全市场 5361 只');
    expect(row.textContent).toContain('涨 4102');
    expect(row.textContent).toContain('跌 1210');
    expect(row.textContent).toContain('低→收中位 +0.42%');
    // 名次回到原始 LC 后，中位就是原始值，不再单列「低→收原始中位」造成重复读数
    expect(row.textContent).not.toContain('原始中位');
    expect(row.textContent).not.toContain('可成交中位');
  });

  it('旧后端不返回 stats：整行不渲染，不留空壳', async () => {
    getFourPriceRankMock.mockResolvedValue(payload());

    renderPanel();

    await screen.findByTestId('four-price-rank-gainers');
    expect(screen.queryByTestId('four-price-aggregate')).toBeNull();
  });

  it('行内给「最近3期」四档计数：不新增行，悬停才展开 MAPE / ≤1% / 区间覆盖', async () => {
    getFourPriceRankMock.mockResolvedValue(
      payload({
        gainers: [
          item({
            recentAccuracy: {
              periods: 3,
              targetDates: ['2026-10-21', '2026-10-20', '2026-10-19'],
              verified: 2,
              pending: 1,
              grades: { 精准: 1, 标准: 0, 偏离: 0, 错误: 1 },
              mapeClosePct: 5.8,
              hit1Pct: 50,
              rangeCoveragePct: 50,
            },
          }),
        ],
      }),
    );

    renderPanel();

    const chip = await screen.findByTestId('four-price-recent-600623');
    // 极简计数：只放期数与非零档位，零值档位留给悬停明细
    expect(chip.textContent).toContain('3期');
    expect(chip.textContent).toContain('准1');
    expect(chip.textContent).toContain('错1');
    expect(chip.textContent).not.toContain('标0');
    expect(chip.textContent).not.toContain('偏0');

    fireEvent.mouseEnter(chip.parentElement as HTMLElement);
    const tip = await screen.findByRole('tooltip');
    expect(tip.textContent).toContain('收盘 MAPE 5.80%');
    expect(tip.textContent).toContain('≤1% 50.0%');
    expect(tip.textContent).toContain('区间覆盖 50.0%');
    expect(tip.textContent).toContain('待核对 1');
  });
});
