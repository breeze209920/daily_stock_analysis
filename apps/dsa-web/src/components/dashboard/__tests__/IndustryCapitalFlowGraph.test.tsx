import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { IndustryFlowData } from '../../../api/industryFlow';
import { IndustryCapitalFlowGraph } from '../IndustryCapitalFlowGraph';

const flowData: IndustryFlowData = {
  tradeDate: '2026-10-17',
  generatedAt: '2026-10-17T02:30:00Z',
  period: '1d',
  periodDays: 1,
  minMembers: 3,
  levelScheme: '申万',
  source: 'warehouse:daily_bars',
  method: 'amount_x_change_pct',
  methodNote: '资金动能 = 成交额 × 涨跌幅（推导值，非逐笔主力资金）',
  market: { netFlowYi: 12.5, inflowYi: 20, outflowYi: 7.5, totalAmountYi: 820.5, avgChangePct: 0.9 },
  industries: [
    {
      code: '801080.SI', name: '电子', changePct: -1.2, amountYi: 512.3,
      memberCount: 42, memberTotal: 42, upCount: 10, downCount: 30, flatCount: 2,
      leader: null, laggard: null, netFlowYi: -6.1, flowStrength: 0.5,
      netFlowRatio: -0.012, breadth: 0.25,
    },
    {
      code: '801780.SI', name: '银行', changePct: 2.4, amountYi: 308.2,
      memberCount: 27, memberTotal: 27, upCount: 24, downCount: 3, flatCount: 0,
      leader: null, laggard: null, netFlowYi: 7.4, flowStrength: 0.6,
      netFlowRatio: 0.024, breadth: 0.89,
    },
  ],
  flows: [{ source: '801080.SI', target: '801780.SI', amountYi: 7.4, strength: 1 }],
  flowCoverage: 1,
  shownInflowYi: 7.4,
  stats: {
    industryCount: 2, subIndustryCount: 3, upIndustries: 1, downIndustries: 1,
    flatIndustries: 0, avgChangePct: 0.9, medianChangePct: 0.9,
  },
  universeSize: 5112,
  matchedCount: 5000,
  unmatchedCount: 12,
  totalAmountYi: 820.5,
};

describe('IndustryCapitalFlowGraph', () => {
  it('渲染画布与口径说明', () => {
    render(
      <IndustryCapitalFlowGraph data={flowData} period="1d" onPeriodChange={() => {}} />,
    );
    expect(screen.getByTestId('industry-flow-canvas')).toBeInTheDocument();
    expect(screen.getByText(/圆大小 = 成交额/)).toBeInTheDocument();
    expect(screen.getByText(/成交额 × 涨跌幅/)).toBeInTheDocument();
  });

  it('切换周期回调 5d / 20d', () => {
    const onPeriodChange = vi.fn();
    render(
      <IndustryCapitalFlowGraph data={flowData} period="1d" onPeriodChange={onPeriodChange} />,
    );
    fireEvent.click(screen.getByRole('button', { name: '5 日' }));
    expect(onPeriodChange).toHaveBeenCalledWith('5d');
    fireEvent.click(screen.getByRole('button', { name: '20 日' }));
    expect(onPeriodChange).toHaveBeenCalledWith('20d');
  });

  it('暂停/继续切换按钮文案', () => {
    render(
      <IndustryCapitalFlowGraph data={flowData} period="1d" onPeriodChange={() => {}} />,
    );
    fireEvent.click(screen.getByRole('button', { name: '暂停' }));
    expect(screen.getByRole('button', { name: '继续' })).toBeInTheDocument();
  });

  it('画布提供键盘等价入口：方向键切换行业节点、选中并可 Esc 取消', () => {
    render(
      <IndustryCapitalFlowGraph data={flowData} period="1d" onPeriodChange={() => {}} />,
    );
    const canvas = screen.getByTestId('industry-flow-canvas');
    const status = screen.getByTestId('industry-flow-keyboard-status');
    expect(canvas).toHaveAttribute('tabindex', '0');
    expect(canvas).toHaveAttribute('role', 'application');
    expect(canvas.getAttribute('aria-label')).toContain('方向键切换行业节点');

    fireEvent.keyDown(canvas, { key: 'ArrowRight' });
    expect(status).toHaveTextContent('行业 1/2：电子');
    expect(screen.getByText(/聚焦 电子/)).toBeInTheDocument();

    fireEvent.keyDown(canvas, { key: 'ArrowRight' });
    expect(status).toHaveTextContent('行业 2/2：银行');

    fireEvent.keyDown(canvas, { key: 'ArrowLeft' });
    expect(status).toHaveTextContent('行业 1/2：电子');

    fireEvent.keyDown(canvas, { key: 'Escape' });
    expect(status).toHaveTextContent('');
    expect(screen.queryByText(/聚焦 电子/)).not.toBeInTheDocument();
  });

  it('键盘选中行业等价于点击节点：显示该行业明细 tooltip', () => {
    render(
      <IndustryCapitalFlowGraph data={flowData} period="1d" onPeriodChange={() => {}} />,
    );
    const canvas = screen.getByTestId('industry-flow-canvas');
    fireEvent.keyDown(canvas, { key: 'ArrowRight' });
    const tooltip = screen.getByTestId('industry-flow-tooltip');
    expect(tooltip).toHaveTextContent('电子');
    expect(tooltip).toHaveTextContent('成交额');
  });
});
