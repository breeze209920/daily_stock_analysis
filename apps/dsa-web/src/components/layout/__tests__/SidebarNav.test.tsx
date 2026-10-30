import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { SidebarNav } from '../SidebarNav';

const mockLogout = vi.fn().mockResolvedValue(undefined);
const mockGetAlphaSiftStatus = vi.fn().mockResolvedValue({ enabled: false, available: false, installSpecIsDefault: false });

const completionBadgeState = { value: true };

vi.mock('../../../contexts/AuthContext', () => ({
  useAuth: () => ({
    authEnabled: true,
    logout: mockLogout,
  }),
}));

vi.mock('../../../stores/agentChatStore', () => ({
  useAgentChatStore: (selector: (state: { completionBadge: boolean }) => unknown) =>
    selector({ completionBadge: completionBadgeState.value }),
}));

vi.mock('../../../api/alphasift', () => ({
  ALPHASIFT_CONFIG_CHANGED_EVENT: 'alphasift-config-changed',
  SYSTEM_CONFIG_CHANGED_EVENT: 'dsa-system-config-changed',
  alphasiftApi: {
    getStatus: () => mockGetAlphaSiftStatus(),
  },
}));

describe('SidebarNav', () => {
  it('hides the screening navigation item while AlphaSift is disabled', () => {
    mockGetAlphaSiftStatus.mockResolvedValueOnce({ enabled: false, available: false, installSpecIsDefault: false });

    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav />
      </MemoryRouter>,
    );

    expect(screen.queryByRole('link', { name: '选股' })).not.toBeInTheDocument();
  });

  it('shows the screening navigation item when AlphaSift is enabled', async () => {
    mockGetAlphaSiftStatus.mockResolvedValueOnce({ enabled: true, available: false, installSpecIsDefault: false });

    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('link', { name: '选股' })).toHaveAttribute('href', '/screening');
  });

  it('places screening directly after chat when AlphaSift is enabled', async () => {
    mockGetAlphaSiftStatus.mockResolvedValueOnce({ enabled: true, available: false, installSpecIsDefault: false });

    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav />
      </MemoryRouter>,
    );

    await screen.findByRole('link', { name: '选股' });
    const hrefs = screen.getAllByRole('link').map((link) => link.getAttribute('href'));
    expect(hrefs.slice(0, 5)).toEqual(['/', '/chat', '/decision-signals', '/screening', '/portfolio']);
  });

  it('refreshes the screening navigation item after any config save event', async () => {
    mockGetAlphaSiftStatus
      .mockResolvedValueOnce({ enabled: false, available: false, installSpecIsDefault: false })
      .mockResolvedValueOnce({ enabled: true, available: false, installSpecIsDefault: false });

    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav />
      </MemoryRouter>,
    );

    expect(screen.queryByRole('link', { name: '选股' })).not.toBeInTheDocument();
    window.dispatchEvent(new Event('dsa-system-config-changed'));

    expect(await screen.findByRole('link', { name: '选股' })).toHaveAttribute('href', '/screening');
    await waitFor(() => expect(mockGetAlphaSiftStatus.mock.calls.length).toBeGreaterThanOrEqual(2));
  });

  it('shows the shared completion badge only when chat completion is pending', () => {
    completionBadgeState.value = true;

    const { rerender } = render(
      <MemoryRouter initialEntries={['/chat']}>
        <SidebarNav />
      </MemoryRouter>,
    );

    expect(screen.getByTestId('chat-completion-badge')).toBeInTheDocument();
    expect(screen.getByLabelText('问股有新消息')).toBeInTheDocument();

    completionBadgeState.value = false;
    rerender(
      <MemoryRouter initialEntries={['/chat']}>
        <SidebarNav />
      </MemoryRouter>,
    );

    expect(screen.queryByTestId('chat-completion-badge')).not.toBeInTheDocument();
  });

  it('does not render theme or language controls in the sidebar', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav collapsed />
      </MemoryRouter>,
    );

    expect(screen.queryByRole('button', { name: /切换主题/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /切换界面语言/ })).not.toBeInTheDocument();
  });

  it('shows collapsed navigation labels in a portal tooltip', async () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav collapsed variant="rail" />
      </MemoryRouter>,
    );

    const homeLink = screen.getByRole('link', { name: '首页' });
    fireEvent.mouseEnter(homeLink.parentElement as HTMLElement);

    const tooltip = await screen.findByRole('tooltip');
    expect(tooltip).toHaveTextContent('首页');
    expect(tooltip.parentElement).toBe(document.body);
  });

  it('renders the tools navigation item and marks it active', () => {
    render(
      <MemoryRouter initialEntries={['/tools']}>
        <SidebarNav />
      </MemoryRouter>,
    );

    const toolsLink = screen.getByRole('link', { name: '工具' });
    expect(toolsLink).toHaveAttribute('href', '/tools');
    expect(toolsLink).toHaveClass('font-medium');
  });

  it('keeps the trading platform scoped to the system domain with an ops tag', () => {
    render(
      <MemoryRouter initialEntries={['/tools']}>
        <SidebarNav collapsed={false} />
      </MemoryRouter>,
    );

    expect(screen.getByRole('link', { name: '交易平台' })).toHaveAttribute('href', '/trading-platform');
    // 服务器目录与交易平台都是低频运维入口，抽屉里统一标注。
    expect(screen.getAllByText('运维')).toHaveLength(2);
  });

  it('groups navigation entries under the five domains when expanded', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav collapsed={false} />
      </MemoryRouter>,
    );

    for (const label of ['行情分析', '持仓与交易', '监控预警', '复盘研究', '系统']) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
  });

  it('renders the simulated trading navigation item and marks it active', () => {
    render(
      <MemoryRouter initialEntries={['/sim']}>
        <SidebarNav />
      </MemoryRouter>,
    );

    const simLink = screen.getByRole('link', { name: '模拟量化交易' });
    expect(simLink).toHaveAttribute('href', '/sim');
    expect(simLink).toHaveClass('font-medium');
  });

  it('opens the logout confirmation and confirms logout', async () => {
    render(
      <MemoryRouter initialEntries={['/chat']}>
        <SidebarNav />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: '退出' }));

    expect(await screen.findByRole('heading', { name: '退出登录' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '确认退出' }));
    expect(mockLogout).toHaveBeenCalled();
  });
});
