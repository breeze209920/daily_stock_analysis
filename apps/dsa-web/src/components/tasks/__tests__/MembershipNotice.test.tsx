import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MembershipNotice } from '../MembershipNotice';

const { membershipNoticeMock, authorizationNoticeMock } = vi.hoisted(() => ({
  membershipNoticeMock: vi.fn(),
  authorizationNoticeMock: vi.fn(),
}));

vi.mock('../../../api/platform', () => ({
  platformApi: {
    membershipNotice: membershipNoticeMock,
    authorizationNotice: authorizationNoticeMock,
  },
}));

vi.mock('../../../contexts/AuthContext', () => ({
  useOptionalAuth: () => ({ platformEnabled: true }),
}));

describe('MembershipNotice', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    membershipNoticeMock.mockResolvedValue({
      enabled: true,
      available: true,
      title: '会员通知',
      content: '本月会员服务正常。',
      badge: '会员',
      updated_at: '2026-09-26',
      link_text: '查看详情',
      link_url: 'https://example.com/member',
      items: [{ title: '服务时间', content: '工作日 09:00-18:00', date: '2026-09-26' }],
    });
    authorizationNoticeMock.mockResolvedValue({
      enabled: true,
      available: true,
      title: '授权中心公告',
      content: '续期后 30 秒内自动恢复。',
      badge: '授权',
      updated_at: '',
      link_text: '',
      link_url: '',
      items: [],
    });
  });

  it('renders membership content from the task panel file endpoint', async () => {
    render(<MembershipNotice />);

    expect(await screen.findByText('会员通知')).toBeInTheDocument();
    expect(screen.getByText('本月会员服务正常。')).toBeInTheDocument();
    expect(screen.getByText('服务时间')).toBeInTheDocument();
    expect(membershipNoticeMock).toHaveBeenCalled();
  });

  it('renders authorization footer content from stock1.json endpoint', async () => {
    render(<MembershipNotice source="authorization" fallbackText="" />);

    expect(await screen.findByText('授权中心公告')).toBeInTheDocument();
    expect(screen.getByText('续期后 30 秒内自动恢复。')).toBeInTheDocument();
    expect(authorizationNoticeMock).toHaveBeenCalled();
  });
});
