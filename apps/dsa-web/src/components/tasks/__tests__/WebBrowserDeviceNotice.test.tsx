import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { WebBrowserDeviceNotice } from '../WebBrowserDeviceNotice';

const runtime = vi.hoisted(() => ({
  isBrowserWebRuntime: vi.fn(() => true),
}));

vi.mock('../../../utils/runtimePlatform', () => ({
  isBrowserWebRuntime: runtime.isBrowserWebRuntime,
}));

describe('WebBrowserDeviceNotice', () => {
  beforeEach(() => {
    window.localStorage.clear();
    runtime.isBrowserWebRuntime.mockReturnValue(true);
  });

  it('shows a first-use browser notice and records acknowledgement', () => {
    render(<WebBrowserDeviceNotice mode="modal" />);

    expect(screen.getByText('账号授权说明')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '我已知晓' }));

    expect(screen.queryByText('账号授权说明')).not.toBeInTheDocument();
    expect(window.localStorage.getItem('dsa:web-device-notice-dismissed-at')).toBeTruthy();
  });

  it('keeps a compact reminder in browser authorization surfaces', () => {
    render(<WebBrowserDeviceNotice mode="inline" />);

    expect(screen.getByText('授权说明')).toBeInTheDocument();
  });

  it('does not render in desktop or mobile app runtimes', () => {
    runtime.isBrowserWebRuntime.mockReturnValue(false);
    render(<WebBrowserDeviceNotice mode="modal" />);

    expect(screen.queryByText('账号授权说明')).not.toBeInTheDocument();
  });
});
