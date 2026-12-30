import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import * as scrollRootUtils from '../../../utils/scrollRoot';
import { SidebarNav } from '../SidebarNav';

const mockLogout = vi.fn().mockResolvedValue(undefined);
const mockGetAlphaSiftStatus = vi.fn().mockResolvedValue({ enabled: false, available: false, installSpecIsDefault: false });

const completionBadgeState = { value: true };
const authState = { enabled: true };

vi.mock('../../../contexts/AuthContext', () => ({
  useAuth: () => ({
    authEnabled: authState.enabled,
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
  afterEach(() => {
    authState.enabled = true;
    vi.restoreAllMocks();
  });

  it('hides the screening navigation item while AlphaSift is disabled', async () => {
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
    expect(hrefs.slice(0, 5)).toEqual(['/', '/chat', '/screening', '/portfolio', '/sim']);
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

  it('keeps low-frequency modules inside the tools entry', () => {
    render(
      <MemoryRouter initialEntries={['/tools']}>
        <SidebarNav collapsed={false} />
      </MemoryRouter>,
    );

    expect(screen.getByRole('link', { name: '工具' })).toHaveAttribute('href', '/tools');
    for (const name of ['服务器目录', '记事本', '机器人看板', '决策 / 信号', '操盘手册', '告警', '新股识别', '用量', '深度工作流']) {
      expect(screen.queryByRole('link', { name })).not.toBeInTheDocument();
    }
  });

  it('groups navigation entries under the multi-item domains when expanded', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav collapsed={false} />
      </MemoryRouter>,
    );

    for (const label of ['行情分析', '持仓与交易', '系统']) {
      expect(screen.getAllByText(label).length).toBeGreaterThan(0);
    }
    expect(screen.queryByText('监控预警')).not.toBeInTheDocument();
    expect(screen.queryByText('复盘研究')).not.toBeInTheDocument();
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

  it('renders the former right-side floating buttons as quick actions inside the sidebar', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav collapsed variant="rail" />
      </MemoryRouter>,
    );

    const group = screen.getByTestId('sidebar-quick-actions');
    expect(group).toBeInTheDocument();
    expect(within(group).getByRole('button', { name: '打开今日最佳买入推荐' })).toBeInTheDocument();
    expect(within(group).getByRole('button', { name: '打开全链路权重评分趋势日志浮窗' })).toBeInTheDocument();
    expect(within(group).getByRole('button', { name: '打开甲乙智能助手浮窗' })).toBeInTheDocument();
    expect(within(group).getByRole('status', { name: '实时推理中枢 · 离线' })).toBeInTheDocument();
  });

  it('shows the reasoning hub connection state when the sidebar is expanded', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav collapsed={false} />
      </MemoryRouter>,
    );

    expect(screen.getByTestId('reasoning-hub-status')).toHaveTextContent('实时推理中枢 · 离线');
  });

  it('does not render page search while keeping the remaining quick actions', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav collapsed variant="rail" />
      </MemoryRouter>,
    );

    expect(screen.queryByRole('button', { name: '搜索页面 / 功能' })).not.toBeInTheDocument();
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();
    expect(screen.queryByText('没有匹配的页面')).not.toBeInTheDocument();
    expect(within(screen.getByTestId('sidebar-quick-actions')).getAllByRole('button').length).toBeGreaterThan(0);
  });

  it('restores the global back-to-top action using registered scroll roots', () => {
    const scrollSpy = vi.spyOn(scrollRootUtils, 'scrollToTop').mockImplementation(() => {});
    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav collapsed variant="rail" />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole('button', { name: '回到顶部' }));

    expect(scrollSpy).toHaveBeenCalledWith('smooth');
  });

  it('renders only one back-to-top action, placed in flow directly above logout', () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav collapsed variant="rail" />
      </MemoryRouter>,
    );

    const matches = screen.getAllByRole('button', { name: '回到顶部' });
    expect(matches).toHaveLength(1);
    expect(screen.queryByTestId('home-stock-bar-back-to-top')).not.toBeInTheDocument();

    const backToTop = matches[0];
    const bottom = screen.getByTestId('sidebar-bottom-actions');
    expect(bottom.contains(backToTop)).toBe(true);
    expect(backToTop.closest('.fixed')).toBeNull();
    expect(backToTop.querySelector('.rounded-full')).not.toBeNull();

    const bottomButtons = within(bottom).getAllByRole('button');
    expect(bottomButtons.map((button) => button.getAttribute('aria-label'))).toEqual(['回到顶部', '退出']);
  });

  it('keeps back-to-top at the sidebar bottom even when logout is hidden', () => {
    authState.enabled = false;
    render(
      <MemoryRouter initialEntries={['/']}>
        <SidebarNav collapsed={false} />
      </MemoryRouter>,
    );

    expect(screen.queryByRole('button', { name: '退出' })).not.toBeInTheDocument();
    const bottom = screen.getByTestId('sidebar-bottom-actions');
    expect(within(bottom).getAllByRole('button').map((button) => button.getAttribute('aria-label'))).toEqual(['回到顶部']);
  });

  it('scrolls registered page and stock-bar scroll roots when back-to-top is clicked', () => {
    const mainRoot = document.createElement('div');
    mainRoot.setAttribute('data-scroll-root', 'main');
    const stockBarRoot = document.createElement('div');
    stockBarRoot.setAttribute('data-scroll-root', 'scroll-area');
    const mainScrollTo = vi.fn();
    const stockBarScrollTo = vi.fn();
    mainRoot.scrollTo = mainScrollTo as unknown as typeof mainRoot.scrollTo;
    stockBarRoot.scrollTo = stockBarScrollTo as unknown as typeof stockBarRoot.scrollTo;
    document.body.append(mainRoot, stockBarRoot);

    try {
      render(
        <MemoryRouter initialEntries={['/']}>
          <SidebarNav collapsed variant="rail" />
        </MemoryRouter>,
      );

      fireEvent.click(screen.getByTestId('sidebar-back-to-top'));

      expect(mainScrollTo).toHaveBeenCalledWith({ top: 0, behavior: 'smooth' });
      expect(stockBarScrollTo).toHaveBeenCalledWith({ top: 0, behavior: 'smooth' });
    } finally {
      mainRoot.remove();
      stockBarRoot.remove();
    }
  });
});
