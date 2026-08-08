import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { NotificationCenter } from '../NotificationCenter';
import { notificationsApi } from '../../../api/notifications';

const { mutateMock } = vi.hoisted(() => ({ mutateMock: vi.fn() }));

vi.mock('swr', () => ({
  default: () => ({ data: swrData, mutate: mutateMock, isLoading: false }),
}));

vi.mock('../../../api/notifications', () => ({
  notificationsApi: {
    getNotifications: vi.fn(),
    markAsRead: vi.fn().mockResolvedValue({ success: true }),
    markAllAsRead: vi.fn().mockResolvedValue({ success: true }),
  },
}));

const swrData = {
  items: [
    {
      id: 1,
      trigger_id: 9,
      channel: 'web',
      success: false,
      created_at: '2026-08-04T09:00:00',
      diagnostics: JSON.stringify({ title: '价格预警', content: '茅台触及目标价', level: 1 }),
    },
    {
      id: 2,
      trigger_id: 10,
      channel: 'web',
      success: true,
      created_at: '2026-08-04T08:00:00',
      diagnostics: JSON.stringify({ title: '任务完成', content: '', level: 2 }),
    },
  ],
  total: 2,
  page: 1,
  page_size: 50,
};

describe('NotificationCenter', () => {
  it('renders trigger button with unread badge', () => {
    render(<NotificationCenter />);
    expect(screen.getByRole('button')).toBeInTheDocument();
  });

  it('opens popover with notification list and parsed diagnostics', async () => {
    render(<NotificationCenter />);
    fireEvent.click(screen.getByRole('button'));

    expect(await screen.findByText('价格预警')).toBeInTheDocument();
    expect(screen.getByText('茅台触及目标价')).toBeInTheDocument();
    expect(screen.getByText('任务完成')).toBeInTheDocument();
  });

  it('marks single notification as read', async () => {
    render(<NotificationCenter />);
    fireEvent.click(screen.getByRole('button'));
    const markButtons = await screen.findAllByTitle('标记为已读');
    fireEvent.click(markButtons[0]);

    expect(notificationsApi.markAsRead).toHaveBeenCalledWith(1);
    await waitFor(() => expect(mutateMock).toHaveBeenCalled());
  });

  it('marks all as read via header button', async () => {
    render(<NotificationCenter />);
    fireEvent.click(screen.getByRole('button'));

    fireEvent.click(await screen.findByRole('button', { name: '全部已读' }));
    expect(notificationsApi.markAllAsRead).toHaveBeenCalled();
    expect(mutateMock).toHaveBeenCalled();
  });

  it('handles invalid diagnostics gracefully', async () => {
    const broken = { ...swrData, items: [{ id: 3, trigger_id: 1, channel: 'web', success: false, created_at: 'x', diagnostics: '{bad' }] };
    Object.assign(swrData, broken);
    render(<NotificationCenter />);
    fireEvent.click(screen.getByRole('button'));
    expect(await screen.findByText('通知')).toBeInTheDocument();
  });
});
