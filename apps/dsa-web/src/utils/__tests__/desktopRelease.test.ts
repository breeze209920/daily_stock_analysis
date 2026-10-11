import { describe, expect, it } from 'vitest';
import {
  DESKTOP_RELEASE_FALLBACK_URL,
  detectDesktopPlatform,
  normalizeRelease,
  pickDesktopAsset,
  resolveDesktopDownloadTarget,
  type ReleaseAsset,
} from '../desktopRelease';

const WIN_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36';
const MAC_UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15';
const IPHONE_UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1';
const LINUX_UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36';

const ASSETS: ReleaseAsset[] = [
  { name: 'daily-stock-analysis-windows-installer-v1.2.0.exe', browser_download_url: 'https://example.com/win.exe' },
  { name: 'daily-stock-analysis-windows-uninstaller-v1.2.0.exe', browser_download_url: 'https://example.com/uninstall.exe' },
  { name: 'Daily Stock Analysis-1.2.0-arm64.dmg', browser_download_url: 'https://example.com/mac-arm64.dmg' },
  { name: 'Daily Stock Analysis-1.2.0-x64.dmg', browser_download_url: 'https://example.com/mac-x64.dmg' },
  { name: 'latest.yml', browser_download_url: 'https://example.com/latest.yml' },
];

describe('detectDesktopPlatform', () => {
  it('识别 Windows / macOS 桌面端', () => {
    expect(detectDesktopPlatform(WIN_UA)).toBe('win');
    expect(detectDesktopPlatform(MAC_UA)).toBe('mac');
  });

  it('iOS 的 UA 含 "like Mac OS X" 也不能当成 mac', () => {
    expect(detectDesktopPlatform(IPHONE_UA)).toBe('other');
  });

  it('Linux / 未知 UA 归为 other', () => {
    expect(detectDesktopPlatform(LINUX_UA)).toBe('other');
    expect(detectDesktopPlatform('SomethingElse/1.0')).toBe('other');
  });
});

describe('pickDesktopAsset', () => {
  it('Windows 选安装版 exe 并跳过卸载器', () => {
    expect(pickDesktopAsset(ASSETS, 'win')?.browser_download_url).toBe('https://example.com/win.exe');
  });

  it('macOS 优先 arm64，其次 x64', () => {
    expect(pickDesktopAsset(ASSETS, 'mac')?.name).toContain('arm64');
    const x64Only = ASSETS.filter((asset) => !asset.name.includes('arm64'));
    expect(pickDesktopAsset(x64Only, 'mac')?.name).toContain('x64');
  });

  it('没有匹配项时返回 null', () => {
    expect(pickDesktopAsset(ASSETS, 'other')).toBeNull();
    expect(pickDesktopAsset([{ name: 'a.dmg', browser_download_url: 'u' }], 'win')).toBeNull();
    expect(pickDesktopAsset(undefined, 'win')).toBeNull();
  });
});

describe('normalizeRelease', () => {
  it('归一化 tag / 链接，并过滤缺链接的资源', () => {
    const release = normalizeRelease({
      tag_name: 'v1.2.0',
      html_url: 'https://github.com/ZhuLinsen/daily_stock_analysis/releases/tag/v1.2.0',
      published_at: '2026-10-01T00:00:00Z',
      assets: [
        { name: 'a.exe', browser_download_url: 'https://example.com/a.exe', size: 10 },
        { name: 'broken.exe' },
      ],
    });
    expect(release?.version).toBe('1.2.0');
    expect(release?.assets).toHaveLength(1);
    expect(release?.assets[0].size).toBe(10);
  });

  it('脏数据降级为 null', () => {
    expect(normalizeRelease(null)).toBeNull();
    expect(normalizeRelease('nope')).toBeNull();
    expect(normalizeRelease({})).toBeNull();
  });
});

describe('resolveDesktopDownloadTarget', () => {
  it('命中安装包时给直链', () => {
    const release = normalizeRelease({ tag_name: 'v1.2.0', html_url: 'https://example.com/r', assets: ASSETS });
    const target = resolveDesktopDownloadTarget(release, 'win');
    expect(target.isDirectInstaller).toBe(true);
    expect(target.url).toBe('https://example.com/win.exe');
    expect(target.fileName).toContain('installer');
  });

  it('无匹配或没拿到 Release 时退到 Release 页', () => {
    const release = normalizeRelease({ tag_name: 'v1.2.0', html_url: 'https://example.com/r', assets: ASSETS });
    const noMatch = resolveDesktopDownloadTarget(release, 'other');
    expect(noMatch.isDirectInstaller).toBe(false);
    expect(noMatch.url).toBe('https://example.com/r');

    const empty = resolveDesktopDownloadTarget(null, 'win');
    expect(empty.url).toBe(DESKTOP_RELEASE_FALLBACK_URL);
  });
});
