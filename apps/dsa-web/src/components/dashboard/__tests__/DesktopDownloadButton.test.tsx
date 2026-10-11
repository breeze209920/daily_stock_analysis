import { render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DesktopDownloadButton } from '../DesktopDownloadButton';
import { __resetDesktopReleaseCache } from '../../../hooks/useDesktopRelease';
import { DESKTOP_RELEASE_FALLBACK_URL } from '../../../utils/desktopRelease';

const WIN_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36';
const MAC_UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/17.0 Safari/605.1.15';
const LINUX_UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36';

const RELEASE = {
  tag_name: 'v1.2.0',
  html_url: 'https://github.com/ZhuLinsen/daily_stock_analysis/releases/tag/v1.2.0',
  assets: [
    { name: 'daily-stock-analysis-windows-installer-v1.2.0.exe', browser_download_url: 'https://example.com/win.exe' },
    { name: 'Daily Stock Analysis-1.2.0-arm64.dmg', browser_download_url: 'https://example.com/mac-arm64.dmg' },
  ],
};

const setUserAgent = (ua: string) => {
  Object.defineProperty(window.navigator, 'userAgent', { configurable: true, get: () => ua });
};

const mockFetch = vi.fn();

describe('DesktopDownloadButton', () => {
  beforeEach(() => {
    __resetDesktopReleaseCache();
    mockFetch.mockReset();
    vi.stubGlobal('fetch', mockFetch);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('Windows 上匹配到安装版 exe 直链', async () => {
    setUserAgent(WIN_UA);
    mockFetch.mockResolvedValue({ ok: true, json: async () => RELEASE });

    render(<DesktopDownloadButton />);

    const link = screen.getByTestId('desktop-download-button');
    await waitFor(() => expect(link).toHaveAttribute('href', 'https://example.com/win.exe'));
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('data-platform', 'win');
    expect(link).toHaveAccessibleName('下载桌面端');
    expect(screen.getByText('桌面端')).toBeTruthy();
  });

  it('macOS 上优先 arm64 dmg', async () => {
    setUserAgent(MAC_UA);
    mockFetch.mockResolvedValue({ ok: true, json: async () => RELEASE });

    render(<DesktopDownloadButton />);

    await waitFor(() =>
      expect(screen.getByTestId('desktop-download-button')).toHaveAttribute('href', 'https://example.com/mac-arm64.dmg'),
    );
  });

  it('无匹配平台时退到 Release 页', async () => {
    setUserAgent(LINUX_UA);
    mockFetch.mockResolvedValue({ ok: true, json: async () => RELEASE });

    render(<DesktopDownloadButton />);

    await waitFor(() =>
      expect(screen.getByTestId('desktop-download-button')).toHaveAttribute('href', RELEASE.html_url),
    );
  });

  it('接口失败时仍可点：退回 GitHub Releases 兜底链接', async () => {
    setUserAgent(WIN_UA);
    mockFetch.mockRejectedValue(new Error('network down'));

    render(<DesktopDownloadButton />);

    await waitFor(() => expect(mockFetch).toHaveBeenCalledTimes(1));
    expect(screen.getByTestId('desktop-download-button')).toHaveAttribute('href', DESKTOP_RELEASE_FALLBACK_URL);
  });

  it('缓存命中时复用上一次结果，不重复请求', async () => {
    setUserAgent(WIN_UA);
    mockFetch.mockResolvedValue({ ok: true, json: async () => RELEASE });

    const first = render(<DesktopDownloadButton />);
    await waitFor(() =>
      expect(screen.getByTestId('desktop-download-button')).toHaveAttribute('href', 'https://example.com/win.exe'),
    );
    first.unmount();

    render(<DesktopDownloadButton />);
    expect(screen.getByTestId('desktop-download-button')).toHaveAttribute('href', 'https://example.com/win.exe');
    expect(mockFetch).toHaveBeenCalledTimes(1);
  });
});
