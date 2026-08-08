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
});
