import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ChangePasswordCard } from '../ChangePasswordCard';

const { changePasswordMock } = vi.hoisted(() => ({
  changePasswordMock: vi.fn(),
}));

vi.mock('../../../hooks', () => ({
  useAuth: () => ({ changePassword: changePasswordMock }),
}));

describe('ChangePasswordCard', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('submits valid passwords and shows a success alert that auto-dismisses', async () => {
    vi.useFakeTimers();
    try {
      changePasswordMock.mockResolvedValue({ success: true });
      render(<ChangePasswordCard />);

      fireEvent.change(screen.getByLabelText('当前密码'), { target: { value: 'old-pass' } });
      fireEvent.change(screen.getByLabelText('新密码'), { target: { value: 'new-pass-123' } });
      fireEvent.change(screen.getByLabelText('确认新密码'), { target: { value: 'new-pass-123' } });
      fireEvent.click(screen.getByRole('button', { name: '保存新密码' }));
      // 改密前强制进入「核对新密码」步骤，需再确认一次才会真正提交
      fireEvent.click(screen.getByRole('button', { name: '确认无误，提交' }));

      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(changePasswordMock).toHaveBeenCalledWith('old-pass', 'new-pass-123', 'new-pass-123');
      expect(screen.getByText('修改成功')).toBeInTheDocument();
      expect(screen.getByLabelText('当前密码')).toHaveValue('');
      expect(screen.getByLabelText('新密码')).toHaveValue('');

      await act(async () => {
        await vi.advanceTimersByTimeAsync(4000);
      });
      expect(screen.queryByText('修改成功')).not.toBeInTheDocument();
    } finally {
      vi.clearAllTimers();
      vi.useRealTimers();
    }
  });

  it('requires the current password before submitting', async () => {
    render(<ChangePasswordCard />);
    fireEvent.change(screen.getByLabelText('新密码'), { target: { value: 'new-pass-123' } });
    fireEvent.change(screen.getByLabelText('确认新密码'), { target: { value: 'new-pass-123' } });
    fireEvent.click(screen.getByRole('button', { name: '保存新密码' }));

    expect(await screen.findByText('请输入当前密码')).toBeInTheDocument();
    expect(changePasswordMock).not.toHaveBeenCalled();
  });

  it('requires the new password before submitting', async () => {
    render(<ChangePasswordCard />);
    fireEvent.change(screen.getByLabelText('当前密码'), { target: { value: 'old-pass' } });
    fireEvent.click(screen.getByRole('button', { name: '保存新密码' }));

    expect(await screen.findByText('请输入新密码')).toBeInTheDocument();
    expect(changePasswordMock).not.toHaveBeenCalled();
  });

  it('rejects passwords shorter than six characters', async () => {
    render(<ChangePasswordCard />);
    fireEvent.change(screen.getByLabelText('当前密码'), { target: { value: 'old-pass' } });
    fireEvent.change(screen.getByLabelText('新密码'), { target: { value: '12345' } });
    fireEvent.change(screen.getByLabelText('确认新密码'), { target: { value: '12345' } });
    fireEvent.click(screen.getByRole('button', { name: '保存新密码' }));

    expect(await screen.findByText('新密码至少 6 位')).toBeInTheDocument();
    expect(changePasswordMock).not.toHaveBeenCalled();
  });

  it('rejects mismatched confirmation passwords', async () => {
    render(<ChangePasswordCard />);
    fireEvent.change(screen.getByLabelText('当前密码'), { target: { value: 'old-pass' } });
    fireEvent.change(screen.getByLabelText('新密码'), { target: { value: 'new-pass-123' } });
    fireEvent.change(screen.getByLabelText('确认新密码'), { target: { value: 'different-456' } });
    fireEvent.click(screen.getByRole('button', { name: '保存新密码' }));

    expect(await screen.findByText('两次输入的密码不一致')).toBeInTheDocument();
    expect(changePasswordMock).not.toHaveBeenCalled();
  });

  it('surfaces the backend failure message', async () => {
    changePasswordMock.mockResolvedValue({ success: false, error: '服务端拒绝修改' });
    render(<ChangePasswordCard />);

    fireEvent.change(screen.getByLabelText('当前密码'), { target: { value: 'old-pass' } });
    fireEvent.change(screen.getByLabelText('新密码'), { target: { value: 'new-pass-123' } });
    fireEvent.change(screen.getByLabelText('确认新密码'), { target: { value: 'new-pass-123' } });
    fireEvent.click(screen.getByRole('button', { name: '保存新密码' }));
    fireEvent.click(screen.getByRole('button', { name: '确认无误，提交' }));

    expect(await screen.findByText('服务端拒绝修改')).toBeInTheDocument();
  });
});
