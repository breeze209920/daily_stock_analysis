import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthorizationCapsule } from '../AuthorizationCapsule';

const {
  authorizationMock,
  authorizationNoticeMock,
  changePasswordMock,
  rebindCurrentDeviceMock,
  refreshStatusMock,
} = vi.hoisted(() => ({
  authorizationMock: vi.fn(),
  authorizationNoticeMock: vi.fn(),
  changePasswordMock: vi.fn(),
  rebindCurrentDeviceMock: vi.fn(),
  refreshStatusMock: vi.fn().mockResolvedValue(undefined),
}));

vi.mock('../../../api/platform', () => ({
  platformApi: {
    authorization: authorizationMock,
    authorizationNotice: authorizationNoticeMock,
    changePassword: changePasswordMock,
    rebindCurrentDevice: rebindCurrentDeviceMock,
  },
}));

vi.mock('../../../contexts/AuthContext', () => ({
  useOptionalAuth: () => ({
    platformEnabled: true,
    accessInfo: {
      access_type: 'licensed',
      label: '注册版',
      is_permanent: false,
      expires_at: '2026-12-31T00:00:00',
      remaining_seconds: 86400,
      plan: 'Professional',
    },
    refreshStatus: refreshStatusMock,
  }),
}));

describe('AuthorizationCapsule', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authorizationNoticeMock.mockResolvedValue({
      enabled: true,
      available: true,
      title: '授权服务信息',
      content: '请通过注册机管理端办理续期。',
      badge: '服务',
      updated_at: '2026-09-19',
      link_text: '',
      link_url: '',
      items: [],
    });
    authorizationMock.mockResolvedValue({
      machine_code: 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF',
      entitlement_machine_code: 'STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF',
      machine_matches_entitlement: true,
      device: {
        hostname: 'stock-host',
        os_name: 'Windows',
        os_version: '11',
        architecture: 'AMD64',
        processor: 'CPU',
        logical_cores: 16,
        python_version: '3.12.0',
      },
      user: {
        id: 1,
        username: 'stock_machine',
        display_name: '授权用户',
        email: '',
        role: 'admin',
        status: 'active',
        must_change_password: false,
      },
      access: {
        access_type: 'licensed',
        label: '注册版',
        expires_at: '2026-12-31T00:00:00',
        remaining_seconds: 86400,
        is_permanent: false,
        plan: 'Professional',
      },
      registration: {
        status: 'active',
        status_label: '授权有效',
        max_sessions: 1,
        registration_code_status: 'bound',
        registration_code_label: '已绑定本机',
        registered: true,
        revoked: false,
        is_permanent: false,
        license_id: 'L-STOCK-1',
        license_type: 'Professional',
        license_user_name: '授权用户',
        company_name: '示例公司',
        contact_phone: '13800000000',
        email: 'user@example.com',
        remark: '年度授权',
        created_at: '2026-01-01T00:00:00',
        expires_at: '2026-12-31T00:00:00',
        days_remaining: 103,
        remaining_seconds: 86400,
        last_checked_at: '2026-09-19T00:00:00',
        remote_error: '',
      },
      vendor: {
        name: 'JiaYi',
        product_name: 'JiaYi Daily Stock',
        app_code: 'STOCK',
        license_service: '授权中心已连接',
        support_channel: '注册机管理端',
        license_service_configured: true,
      },
    });
  });

  it('opens the full authorization detail from the capsule', async () => {
    render(<AuthorizationCapsule />);

    fireEvent.click(screen.getByRole('button', { name: /查看授权详情/ }));

    expect(await screen.findByText('授权与设备详情')).toBeInTheDocument();
    expect(screen.getByText('已绑定本机')).toBeInTheDocument();
    expect(screen.getByText('STOCK-AAAAAA-BBBBBB-CCCCCC-DDDDDD-EEEEEE-FFFFFF')).toBeInTheDocument();
    expect(screen.getByText('stock-host')).toBeInTheDocument();
    expect(screen.getByText('JiaYi Daily Stock')).toBeInTheDocument();
    expect(await screen.findByText('授权服务信息')).toBeInTheDocument();
    expect(screen.getByText('单开')).toBeInTheDocument();
    expect(screen.getByText('可升级：单开 / 多开 请联系客服：QQVX:3332992')).toBeInTheDocument();
    expect(authorizationMock).toHaveBeenCalledWith(false);
    expect(authorizationNoticeMock).toHaveBeenCalled();
  });

  it('shows the configured multi-session policy', async () => {
    const baseDetail = await authorizationMock();
    authorizationMock.mockResolvedValueOnce({
      ...baseDetail,
      registration: {
        ...baseDetail.registration,
        max_sessions: 3,
      },
    });

    render(<AuthorizationCapsule />);
    fireEvent.click(screen.getByRole('button', { name: /查看授权详情/ }));

    expect(await screen.findByText('支持 3 开')).toBeInTheDocument();
    expect(screen.getByText(/所有会话共享同一账号云端个人数据仓/)).toBeInTheDocument();
    expect(screen.getByText(/个人账户数据库会定期生成留存快照/)).toBeInTheDocument();
  });

  it('allows changing the account password from authorization details', async () => {
    changePasswordMock.mockResolvedValue(undefined);
    render(<AuthorizationCapsule />);

    fireEvent.click(screen.getByRole('button', { name: /查看授权详情/ }));
    await screen.findByText('授权与设备详情');
    fireEvent.click(screen.getByRole('button', { name: '修改密码' }));

    fireEvent.change(screen.getByLabelText('当前密码'), {
      target: { value: 'old-password' },
    });
    fireEvent.change(screen.getByLabelText('新密码'), {
      target: { value: 'new-password-88' },
    });
    fireEvent.change(screen.getByLabelText('确认新密码'), {
      target: { value: 'new-password-88' },
    });
    fireEvent.click(screen.getByRole('button', { name: '保存新密码' }));
    // 改密前强制进入「核对新密码」步骤，需再确认一次才会真正提交
    fireEvent.click(screen.getByRole('button', { name: '确认无误，提交' }));

    await waitFor(() => expect(changePasswordMock).toHaveBeenCalledWith(
      'old-password',
      'new-password-88',
    ));
    expect(await screen.findByText('密码已修改，当前会话已自动续期')).toBeInTheDocument();
    expect(refreshStatusMock).toHaveBeenCalled();
  });

  it('offers to move the account license to a changed device code', async () => {
    const currentMachine = 'STOCK-FA3F84-8D12F8-56C41D-3C2459-471253-691C6A';
    const boundMachine = 'STOCK-2739B7-BBD9E5-E2906D-4C6EB1-5F31A5-1FFB45';
    const baseDetail = await authorizationMock();
    authorizationMock.mockResolvedValueOnce({
      ...baseDetail,
      machine_code: currentMachine,
      entitlement_machine_code: boundMachine,
      machine_matches_entitlement: false,
    });
    rebindCurrentDeviceMock.mockResolvedValue({
      ...baseDetail,
      machine_code: currentMachine,
      entitlement_machine_code: currentMachine,
      machine_matches_entitlement: true,
      registration: {
        ...baseDetail.registration,
        license_id: 'L-MOVED',
      },
    });

    render(<AuthorizationCapsule />);
    fireEvent.click(screen.getByRole('button', { name: /查看授权详情/ }));

    expect(await screen.findByText('当前设备与授权绑定设备不一致')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '迁移到当前设备' }));

    await waitFor(() => expect(rebindCurrentDeviceMock).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(refreshStatusMock).toHaveBeenCalledTimes(1));
  });
});
