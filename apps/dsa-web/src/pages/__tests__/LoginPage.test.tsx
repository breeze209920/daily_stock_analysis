import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import LoginPage from '../LoginPage';

const { navigate, useSearchParamsMock, useAuthMock } = vi.hoisted(() => ({
  navigate: vi.fn(),
  useSearchParamsMock: vi.fn(),
  useAuthMock: vi.fn(),
}));

vi.mock('../../hooks', () => ({
  useAuth: () => useAuthMock(),
}));

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual<typeof import('react-router-dom')>('react-router-dom');
  return {
    ...actual,
    useNavigate: () => navigate,
    useSearchParams: () => useSearchParamsMock(),
  };
});

describe('LoginPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.localStorage.clear();
    document.documentElement.className = 'light';
    useSearchParamsMock.mockReturnValue([new URLSearchParams('redirect=%2Fsettings')]);
  });

  it('blocks registration when the confirmation password does not match', async () => {
    // 旧「单管理员密码首次设置」分支已停用（见 LoginPage 的 LEGACY_ADMIN_PASSWORD_LOGIN_ENABLED），
    // 同等校验语义现落在「注册码激活」流程：新密码需 >=8 位且与确认密码一致。
    const activateWithRegistrationCode = vi.fn();
    useAuthMock.mockReturnValue({
      login: vi.fn(),
      activateWithRegistrationCode,
      startTrial: vi.fn(),
      passwordSet: false,
      setupState: 'no_password',
      platformEnabled: true,
      registrationRequired: true,
      machineCode: 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF',
    });

    render(<LoginPage />);
    fireEvent.click(screen.getByRole('button', { name: '注册码激活' }));

    fireEvent.change(screen.getByLabelText('注册码'), { target: { value: 'STOCK-CODE-123456' } });
    fireEvent.change(screen.getByLabelText('设置登录账号'), { target: { value: 'stock_user' } });
    fireEvent.change(screen.getByLabelText('设置登录密码'), { target: { value: 'passwd-66' } });
    fireEvent.change(screen.getByLabelText('确认密码'), { target: { value: 'passwd-77' } });
    fireEvent.click(screen.getByRole('button', { name: '激活并创建账号' }));

    expect(await screen.findByText('两次输入的密码不一致')).toBeInTheDocument();
    expect(activateWithRegistrationCode).not.toHaveBeenCalled();
    expect(screen.getByLabelText('设置登录密码')).toHaveAttribute('data-appearance', 'login');
    expect(screen.getByLabelText('确认密码')).toHaveAttribute('data-appearance', 'login');
  });

  it('navigates to redirect after a successful login', async () => {
    // 平台登录已强制启用：账号密码登录需同时填写用户名与登录密码
    useAuthMock.mockReturnValue({
      login: vi.fn().mockResolvedValue({ success: true }),
      activateWithRegistrationCode: vi.fn(),
      passwordSet: true,
      setupState: 'enabled',
      platformEnabled: true,
      registrationRequired: false,
    });

    render(<LoginPage />);

    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'stock_user' } });
    fireEvent.change(screen.getByLabelText('登录密码'), { target: { value: 'passwd6' } });
    fireEvent.click(screen.getByRole('button', { name: '授权进入工作台' }));

    await waitFor(() => expect(navigate).toHaveBeenCalledWith('/settings', { replace: true }));
    expect(screen.getByLabelText('登录密码')).toHaveAttribute('data-appearance', 'login');
  });

  it('activates a machine with machine code and registration code', async () => {
    const activateWithRegistrationCode = vi.fn().mockResolvedValue({ success: true });
    useAuthMock.mockReturnValue({
      login: vi.fn(),
      activateWithRegistrationCode,
      startTrial: vi.fn(),
      passwordSet: false,
      setupState: 'no_password',
      platformEnabled: true,
      registrationRequired: true,
      machineCode: 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF',
    });

    render(<LoginPage />);
    fireEvent.click(screen.getByRole('button', { name: '注册码激活' }));

    expect(screen.getByDisplayValue('STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('注册码'), { target: { value: 'STOCK-CODE-123456' } });
    fireEvent.change(screen.getByLabelText('设置登录账号'), { target: { value: 'stock_user' } });
    fireEvent.change(screen.getByLabelText('设置登录密码'), { target: { value: 'account-password' } });
    fireEvent.change(screen.getByLabelText('确认密码'), { target: { value: 'account-password' } });
    fireEvent.click(screen.getByRole('button', { name: '激活并创建账号' }));

    await waitFor(() => expect(activateWithRegistrationCode).toHaveBeenCalledWith(
      'STOCK-CODE-123456',
      'stock_user',
      'account-password',
    ));
    expect(navigate).toHaveBeenCalledWith('/settings', { replace: true });
  });

  it('logs in an existing account and links another browser automatically', async () => {
    const login = vi.fn().mockResolvedValue({ success: true });
    useAuthMock.mockReturnValue({
      login,
      activateWithRegistrationCode: vi.fn(),
      startTrial: vi.fn(),
      passwordSet: false,
      setupState: 'no_password',
      platformEnabled: true,
      registrationRequired: true,
      machineCode: 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF',
    });

    render(<LoginPage />);

    fireEvent.click(screen.getByRole('button', { name: '账号登录' }));
    fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'stock_user' } });
    fireEvent.change(screen.getByLabelText('登录密码'), { target: { value: 'account-password' } });
    fireEvent.click(screen.getByRole('button', { name: '授权进入工作台' }));

    await waitFor(() => expect(login).toHaveBeenCalledWith('stock_user', 'account-password'));
    expect(navigate).toHaveBeenCalledWith('/settings', { replace: true });
  });

  it('defaults to the account login tab and keeps registration second', () => {
    useAuthMock.mockReturnValue({
      login: vi.fn(),
      activateWithRegistrationCode: vi.fn(),
      passwordSet: false,
      setupState: 'no_password',
      platformEnabled: true,
      registrationRequired: true,
      machineCode: 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF',
    });

    render(<LoginPage />);

    const tabs = screen.getAllByRole('button');
    const loginTab = screen.getByRole('button', { name: '账号登录' });
    const registerTab = screen.getByRole('button', { name: '注册码激活' });
    expect(tabs.indexOf(loginTab)).toBeLessThan(tabs.indexOf(registerTab));
    expect(screen.getByRole('button', { name: '授权进入工作台' })).toBeInTheDocument();
    expect(screen.getByLabelText('用户名')).toBeInTheDocument();
    expect(screen.queryByLabelText('注册码')).not.toBeInTheDocument();
  });

  it('keeps the brand on one line and exposes contact links', () => {
    useAuthMock.mockReturnValue({
      login: vi.fn(),
      activateWithRegistrationCode: vi.fn(),
      startTrial: vi.fn(),
      passwordSet: false,
      setupState: 'no_password',
      platformEnabled: true,
      registrationRequired: true,
      machineCode: 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF',
    });

    render(<LoginPage />);
    fireEvent.click(screen.getByRole('button', { name: '注册码激活' }));

    const brand = screen.getByText('JIAYI').closest('h2');
    expect(brand).not.toBeNull();
    expect(brand!).toHaveClass('whitespace-nowrap');
    expect(screen.getByText('Analysis Engine')).toBeInTheDocument();
    expect(screen.getByText('V3.X QUANTITATIVE SYSTEM')).toBeInTheDocument();

    const activationButton = screen.getByRole('button', { name: '激活并创建账号' });
    expect(activationButton.parentElement).toHaveClass('grid-cols-1');
    expect(screen.queryByRole('button', { name: '试用一天' })).not.toBeInTheDocument();

    expect(screen.getByText('联系客服 QQVX：3332992')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'https://www.jiayiai.vip/' })).toHaveAttribute(
      'href',
      'https://www.jiayiai.vip/',
    );
    expect(screen.getByRole('link', { name: 'https://stock.jiayiai.vip/' })).toHaveAttribute(
      'href',
      'https://stock.jiayiai.vip/',
    );
  });

  it('pastes a registration code from the clipboard', async () => {
    const readText = vi.fn().mockResolvedValue('STOCK-PASTED-CODE');
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { readText },
    });
    useAuthMock.mockReturnValue({
      login: vi.fn(),
      activateWithRegistrationCode: vi.fn(),
      startTrial: vi.fn(),
      passwordSet: false,
      setupState: 'no_password',
      platformEnabled: true,
      registrationRequired: true,
      machineCode: 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF',
    });

    render(<LoginPage />);
    fireEvent.click(screen.getByRole('button', { name: '注册码激活' }));
    fireEvent.click(screen.getByRole('button', { name: '粘贴' }));

    await waitFor(() => {
      expect(screen.getByLabelText('注册码')).toHaveValue('STOCK-PASTED-CODE');
    });
  });

  it('does not override login theme tokens inline so light mode can take effect', () => {
    useAuthMock.mockReturnValue({
      login: vi.fn(),
      passwordSet: true,
      setupState: 'enabled',
    });

    const { container } = render(<LoginPage />);
    const pageRoot = container.firstElementChild as HTMLElement | null;

    expect(pageRoot).not.toBeNull();
    expect(pageRoot?.getAttribute('style') ?? '').not.toContain('--login-bg-main');
  });
});
