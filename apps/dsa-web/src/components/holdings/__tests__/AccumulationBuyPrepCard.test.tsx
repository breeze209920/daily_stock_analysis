import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { SimOrderAdvice } from '../../../api/sim';
import { buildAccumulationBuyPlan } from '../../../utils/accumulationBuyPlan';
import { AccumulationBuyPrepCard } from '../AccumulationBuyPrepCard';

const { createOrderMock } = vi.hoisted(() => ({ createOrderMock: vi.fn() }));

vi.mock('../../../api/sim', () => ({
  simApi: { createOrder: createOrderMock },
}));

// 下单条只做轻量替身：把「预览通过/不通过」暴露成按钮，专注验证弹窗的确认边界。
vi.mock('../../sim/SimOrderTicket', () => ({
  SimOrderTicket: ({ onSubmit }: { onSubmit: (a: unknown) => void }) => {
    const ok: SimOrderAdvice = {
      ok: true, errors: [], warnings: [], recommendedOrderType: 'limit',
      recommendedQuantity: 100, reasons: [], estimatedNotional: 1000, estimatedFee: 1,
      referencePrice: 10.5, limitBand: {}, checks: {}, marketAvailable: true,
      holdingQuantity: 0, availableCash: 50000,
    };
    return (
      <div>
        <button type="button" onClick={() => onSubmit(ok)}>生成预览</button>
        <button type="button" onClick={() => onSubmit(null)}>预览不通过</button>
      </div>
    );
  },
}));

const basePlanInput = {
  zone: {
    startDate: '2026-11-02', endDate: '2026-11-10', grade: 'medium',
    durationDays: 7, priceLow: 10, priceHigh: 11,
    verification: { forwardBars: 5, verdict: 'pending' as const, breakout: false },
  } as any,
  currentPrice: 10.5,
  availableCash: 50_000,
};

const base = buildAccumulationBuyPlan(basePlanInput)!;

describe('AccumulationBuyPrepCard 准备买入边界', () => {
  beforeEach(() => { createOrderMock.mockReset(); });

  it('展示预案价位与免责声明，必须手动确认才下单', async () => {
    render(
      <AccumulationBuyPrepCard
        open onClose={() => undefined}
        stockCode="002938" stockName="鹏鼎控股"
        accountId={7} positions={[]} availableCash={50_000}
        plan={base}
      />,
    );
    expect(screen.getByText(/主力吸筹 · 准备买入/)).toBeTruthy();
    expect(screen.getByTestId('accum-buy-plan').textContent).toContain('10.50');
    expect(screen.getByText(/需用户手动确认下单/)).toBeTruthy();
    // 未生成预览 → 确认按钮禁用，不触发下单
    const confirm = screen.getByRole('button', { name: '待预览' }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    expect(createOrderMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByText('生成预览'));
    await waitFor(() => expect((screen.getByRole('button', { name: '确认买入' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole('button', { name: '确认买入' }));
    await waitFor(() => expect(createOrderMock).toHaveBeenCalledTimes(1));
    expect(createOrderMock.mock.calls[0][1]).toMatchObject({ symbol: '002938', side: 'buy', orderType: 'limit' });
  });

  it('预览不通过时确认按钮保持禁用', async () => {
    render(
      <AccumulationBuyPrepCard
        open onClose={() => undefined}
        stockCode="002938" stockName="鹏鼎控股"
        accountId={7} positions={[]} availableCash={50_000}
        plan={base}
      />,
    );
    fireEvent.click(screen.getByText('预览不通过'));
    await waitFor(() => expect((screen.getByRole('button', { name: '待预览' }) as HTMLButtonElement).disabled).toBe(true));
    expect(createOrderMock).not.toHaveBeenCalled();
  });

  it('结构失效（跌破吸筹下沿）时禁用确认并提示原因', async () => {
    const invalid = buildAccumulationBuyPlan({ ...basePlanInput, currentPrice: 9.5 })!;
    expect(invalid.quantity).toBe(0);
    expect(invalid.unavailableReason).toContain('结构失效');
    render(
      <AccumulationBuyPrepCard
        open onClose={() => undefined}
        stockCode="002938" stockName="鹏鼎控股"
        accountId={7} positions={[]} availableCash={50_000}
        plan={invalid}
      />,
    );
    expect(screen.getAllByText(/结构失效/).length).toBeGreaterThan(0);
    expect((screen.getByRole('button', { name: '待预览' }) as HTMLButtonElement).disabled).toBe(true);
    expect(createOrderMock).not.toHaveBeenCalled();
  });
});
