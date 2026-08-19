import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { AlertTriggerHistory } from '../AlertTriggerHistory';
import type { AlertTriggerItem } from '../../../types/alerts';

const baseTrigger: AlertTriggerItem = {
  id: 42,
  ruleId: 7,
  target: '600519',
  status: 'triggered',
  triggeredAt: '2026-08-09T10:00:00+08:00',
  reason: '价格上穿 1500',
};

describe('AlertTriggerHistory', () => {
  it('renders triggers with target and reason', () => {
    render(<AlertTriggerHistory triggers={[baseTrigger]} />);
    expect(screen.getByText('600519')).toBeInTheDocument();
    expect(screen.getByText('价格上穿 1500')).toBeInTheDocument();
  });

  it('fires onViewNotifications when the 通知 button is clicked', () => {
    const onViewNotifications = vi.fn();
    render(
      <AlertTriggerHistory triggers={[baseTrigger]} onViewNotifications={onViewNotifications} />,
    );
    fireEvent.click(screen.getByRole('button', { name: /通知/ }));
    expect(onViewNotifications).toHaveBeenCalledWith(baseTrigger);
  });

  it('hides the 通知 button when no handler is provided', () => {
    render(<AlertTriggerHistory triggers={[baseTrigger]} />);
    expect(screen.queryByRole('button', { name: /通知/ })).not.toBeInTheDocument();
  });

  it('触发记录带决策信号时渲染应对建议（低吸+关键价位）', () => {
    const trigger: AlertTriggerItem = {
      ...baseTrigger,
      observedValue: 100,
      decisionSignalSummary: {
        action: 'buy',
        entryLow: 98.5,
        entryHigh: 100.2,
        stopLoss: 96.8,
        targetPrice: 104,
      },
    };
    render(<AlertTriggerHistory triggers={[trigger]} />);
    expect(screen.getByText('低吸')).toBeInTheDocument();
    expect(screen.getByText(/入场区间 98.50~100.20 元/)).toBeInTheDocument();
    expect(screen.getByText(/目标价 104.00 元/)).toBeInTheDocument();
  });

  it('无决策信号时应对建议列显示占位符', () => {
    render(<AlertTriggerHistory triggers={[baseTrigger]} />);
    expect(screen.getAllByText('--').length).toBeGreaterThan(0);
  });
});
