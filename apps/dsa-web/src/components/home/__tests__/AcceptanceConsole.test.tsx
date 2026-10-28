import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  getStatus: vi.fn(),
  run: vi.fn(),
  getAudit: vi.fn(),
}));

vi.mock('../../../api/acceptance', () => ({
  acceptanceApi: {
    getStatus: mocks.getStatus,
    run: mocks.run,
    getAudit: mocks.getAudit,
  },
}));

import { AcceptanceConsole } from '../AcceptanceConsole';

const check = (key: string, label: string, level: 'ok' | 'warn' | 'fail', detail: string) => ({
  key,
  label,
  level,
  detail,
});

const moduleStatus = (over: Record<string, unknown> = {}) => ({
  module: 'market_ledger',
  label: '全市场台账',
  status: 'ok',
  checkedAt: '2026-10-28T20:00:00',
  summary: '10 项：10 通过 / 0 告警 / 0 未通过',
  passed: 10,
  warn: 0,
  fail: 0,
  total: 10,
  checks: [],
  metrics: { targetDate: '2026-10-29', rows: 5576, verifiedPct: 100, syncPct: 99.98 },
  running: false,
  lastRunAt: '2026-10-28T20:00:00',
  lastRunId: 'run-1',
  repairs: [],
  ...over,
});

const statusPayload = (over: Record<string, unknown> = {}) => ({
  modules: [
    moduleStatus({
      status: 'fail',
      summary: '10 项：9 通过 / 0 告警 / 1 未通过',
      passed: 9,
      fail: 1,
      checks: [
        check('db_open', '库可读', 'ok', '表结构与必需列齐全（53 列）'),
        check('verify', '事后核验', 'fail', '93/93 行历史目标日未回填实际（100.0%）'),
      ],
      repairs: [
        { key: 'verify', action: 'verify_pending', ok: true, skipped: false, detail: '本轮回填实际四价 12 行（预算 200 行）' },
      ],
    }),
    moduleStatus({
      module: 'next_day_prediction',
      label: '下一交易日预测',
      metrics: { targetDate: '2026-10-29', items: 5575, coveragePct: 100, failed: 0, degraded: 12 },
    }),
  ],
  running: [],
  scheduler: { startedAt: '2026-10-28T09:00:00', tickSeconds: 600, alive: true, enabled: true },
  auditDir: 'data/acceptance',
  checkedAt: '2026-10-28T20:00:00',
  ...over,
});

describe('AcceptanceConsole（模块自动验收状态区）', () => {
  beforeEach(() => {
    mocks.getStatus.mockReset();
    mocks.run.mockReset();
    mocks.getAudit.mockReset();
    mocks.run.mockResolvedValue({ module: 'all', started: ['market_ledger'] });
  });

  it('折叠态只给一行结论：两模块各自的 X/10', async () => {
    mocks.getStatus.mockResolvedValue(statusPayload());

    render(<AcceptanceConsole />);

    const toggle = screen.getByRole('button', { name: /模块自动验收/ });
    await waitFor(() => {
      expect(toggle).toHaveTextContent('全市场台账 9/10');
    });
    expect(toggle).toHaveTextContent('下一交易日预测 10/10');
    // 折叠态不铺明细
    expect(screen.queryByText(/93\/93 行历史目标日未回填实际/)).toBeNull();
  });

  it('展开后给出缺失项明细与最近一轮自动修复动作', async () => {
    mocks.getStatus.mockResolvedValue(statusPayload());

    render(<AcceptanceConsole />);
    fireEvent.click(screen.getByRole('button', { name: /模块自动验收/ }));

    const section = await screen.findByRole('region', { name: '模块自动验收控制台' });
    expect(section.textContent).toContain('事后核验');
    expect(section.textContent).toContain('93/93 行历史目标日未回填实际');
    expect(section.textContent).toContain('最近一轮自动修复');
    expect(section.textContent).toContain('verify_pending');
    expect(section.textContent).toContain('已修复');
    // 全绿的模块给正结论，不铺问题清单
    expect(section.textContent).toContain('10 项验收全部通过');
    // 指标按模块口径展开
    expect(section.textContent).toContain('2026-10-29');
    expect(section.textContent).toContain('5,575');
  });

  it('「立即体检」触发一轮验收并回看状态', async () => {
    mocks.getStatus.mockResolvedValue(statusPayload());

    render(<AcceptanceConsole />);
    await waitFor(() => expect(mocks.getStatus).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole('button', { name: '立即体检' }));

    await waitFor(() => expect(mocks.run).toHaveBeenCalledWith('all'));
    expect(mocks.getStatus.mock.calls.length).toBeGreaterThanOrEqual(1);
  });

  it('调度关闭时不给「立即体检」入口，并说明原因', async () => {
    mocks.getStatus.mockResolvedValue(
      statusPayload({
        scheduler: { startedAt: null, tickSeconds: 600, alive: false, enabled: false },
      }),
    );

    render(<AcceptanceConsole />);

    const toggle = screen.getByRole('button', { name: /模块自动验收/ });
    await waitFor(() => expect(toggle).toHaveTextContent('自动验收已按配置关闭'));
    expect(screen.getByRole('button', { name: '立即体检' })).toBeDisabled();
  });

  it('接口失败时把错误显性化，而不是静默留空', async () => {
    mocks.getStatus.mockRejectedValue(new Error('验收状态读取失败：404'));

    render(<AcceptanceConsole />);

    await waitFor(() => {
      expect(screen.getByText(/验收状态读取失败：404/)).toBeInTheDocument();
    });
  });
});
