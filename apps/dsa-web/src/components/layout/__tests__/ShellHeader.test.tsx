import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { UiLanguageProvider } from '../../../contexts/UiLanguageContext';
import { ShellHeader } from '../ShellHeader';

const { useLocationMock } = vi.hoisted(() => ({
  useLocationMock: vi.fn(() => ({ pathname: '/chat' })),
}));

vi.mock('react-router-dom', () => ({
  useLocation: useLocationMock,
}));

vi.mock('../../i18n/UiLanguageToggle', () => ({
  UiLanguageToggle: () => <div data-testid="lang-toggle" />,
}));

vi.mock('../../theme/ThemeToggle', () => ({
  ThemeToggle: () => <div data-testid="theme-toggle" />,
}));

vi.mock('../NotificationCenter', () => ({
  NotificationCenter: () => <div data-testid="notification-center" />,
}));

const renderHeader = (props?: Partial<React.ComponentProps<typeof ShellHeader>>) => {
  const onToggleSidebar = vi.fn();
  const onOpenMobileNav = vi.fn();
  const utils = render(
    <UiLanguageProvider>
      <ShellHeader collapsed={false} onToggleSidebar={onToggleSidebar} onOpenMobileNav={onOpenMobileNav} {...props} />
    </UiLanguageProvider>,
  );
  return { onToggleSidebar, onOpenMobileNav, ...utils };
};

describe('ShellHeader', () => {
  it('renders route title and fixed widgets', () => {
    renderHeader();

    expect(screen.getByText(/问股|Ask/)).toBeInTheDocument();
    expect(screen.getByTestId('notification-center')).toBeInTheDocument();
    expect(screen.getByTestId('lang-toggle')).toBeInTheDocument();
    expect(screen.getByTestId('theme-toggle')).toBeInTheDocument();
  });

  it('renders fallback title for unknown routes', async () => {
    vi.mocked(useLocationMock).mockReturnValue({ pathname: '/unknown' });
    renderHeader();

    expect(screen.getAllByText(/Daily Stock Analysis/).length).toBeGreaterThan(0);
  });

  it('toggles sidebar on click', () => {
    const { onToggleSidebar } = renderHeader();

    fireEvent.click(screen.getByLabelText(/折叠侧边栏|Collapse sidebar/));
    expect(onToggleSidebar).toHaveBeenCalledTimes(1);
  });

  it('shows expand label when collapsed', () => {
    renderHeader({ collapsed: true });

    expect(screen.getByLabelText(/展开侧边栏|Expand sidebar/)).toBeInTheDocument();
  });

  it('opens mobile nav on click', () => {
    const { onOpenMobileNav } = renderHeader();

    fireEvent.click(screen.getByLabelText(/打开导航菜单|Open navigation/));
    expect(onOpenMobileNav).toHaveBeenCalledTimes(1);
  });
});
