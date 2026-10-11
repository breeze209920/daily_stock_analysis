/**
 * 桌面端安装包匹配：把 GitHub Release 的资源列表映射到「当前系统该下哪一个」。
 *
 * 发布方是 electron-builder（apps/dsa-desktop/package.json 的 publish 段）：
 *   Windows → NSIS 安装包 `daily-stock-analysis-windows-installer-v<ver>.exe`
 *   macOS   → `Daily Stock Analysis-<ver>-arm64.dmg`（也兼容 x64/intel 命名）
 * 匹配不上时不猜测，直接给 Release 页，让用户自己挑——比"点了 404"好。
 */

export type DesktopPlatform = 'win' | 'mac' | 'other';

export interface ReleaseAsset {
  name: string;
  browser_download_url: string;
  size?: number;
}

export interface DesktopReleaseInfo {
  version: string;
  releaseUrl: string;
  publishedAt?: string;
  assets: ReleaseAsset[];
}

/** 发布仓库与「兜底链接」，与 apps/dsa-desktop 的 publish 段、useMobileUpdate 保持一致。 */
export const DESKTOP_RELEASE_REPO = 'ZhuLinsen/daily_stock_analysis';
export const DESKTOP_RELEASE_API = `https://api.github.com/repos/${DESKTOP_RELEASE_REPO}/releases/latest`;
export const DESKTOP_RELEASE_FALLBACK_URL = `https://github.com/${DESKTOP_RELEASE_REPO}/releases/latest`;

/**
 * 运行环境判定：只区分 win/mac/其它（其它一律去 Release 页）。
 *
 * iOS 的 UA 里同样带 "like Mac OS X"，必须先排除，否则会给手机推 macOS 的 dmg。
 */
export const detectDesktopPlatform = (userAgent = ''): DesktopPlatform => {
  const ua = userAgent || (typeof navigator !== 'undefined' ? navigator.userAgent : '');
  if (/iPhone|iPad|iPod/i.test(ua) || (/Macintosh/i.test(ua) && /Mobile\//i.test(ua))) {
    return 'other';
  }
  if (/Windows|Win32|Win64/i.test(ua)) return 'win';
  if (/Macintosh|Mac OS X|MacIntel/i.test(ua)) return 'mac';
  return 'other';
};

const isMacInstaller = (name: string) => name.toLowerCase().endsWith('.dmg');
const isWinInstaller = (name: string) => {
  const lower = name.toLowerCase();
  return lower.endsWith('.exe') && !lower.includes('uninstall');
};

/**
 * 选出当前系统该下载的资源；没有匹配返回 ``null``（调用方退到 Release 页）。
 * macOS 优先 arm64（仓库当前只出 arm64 dmg），其次 x64/intel，最后任意 dmg。
 */
export const pickDesktopAsset = (
  assets: ReleaseAsset[] | undefined,
  platform: DesktopPlatform,
): ReleaseAsset | null => {
  const list = Array.isArray(assets) ? assets : [];
  if (platform === 'win') {
    return list.find((asset) => isWinInstaller(asset?.name || '')) ?? null;
  }
  if (platform === 'mac') {
    const dmgs = list.filter((asset) => isMacInstaller(asset?.name || ''));
    if (dmgs.length === 0) return null;
    return (
      dmgs.find((asset) => /arm64|aarch64/i.test(asset.name))
      ?? dmgs.find((asset) => /x64|intel|amd64/i.test(asset.name))
      ?? dmgs[0]
    );
  }
  return null;
};

/** 把 GitHub 的 release JSON 归一化成面板要用的结构（脏数据一律降级为空）。 */
export const normalizeRelease = (payload: unknown): DesktopReleaseInfo | null => {
  if (!payload || typeof payload !== 'object') return null;
  const raw = payload as Record<string, unknown>;
  const tag = typeof raw.tag_name === 'string' ? raw.tag_name : '';
  const url = typeof raw.html_url === 'string' ? raw.html_url : '';
  if (!tag && !url) return null;
  const assets = Array.isArray(raw.assets) ? raw.assets : [];
  return {
    version: tag.replace(/^v/i, ''),
    releaseUrl: url || DESKTOP_RELEASE_FALLBACK_URL,
    publishedAt: typeof raw.published_at === 'string' ? raw.published_at : undefined,
    assets: assets
      .map((item) => {
        const asset = (item || {}) as Record<string, unknown>;
        return {
          name: typeof asset.name === 'string' ? asset.name : '',
          browser_download_url:
            typeof asset.browser_download_url === 'string' ? asset.browser_download_url : '',
          size: typeof asset.size === 'number' ? asset.size : undefined,
        };
      })
      .filter((asset) => asset.name && asset.browser_download_url),
  };
};

export interface DesktopDownloadTarget {
  /** 下载 / 打开地址：匹配到安装包时是直链，否则是 Release 页。 */
  url: string;
  /** 匹配到的安装包文件名；走 Release 页兜底时为 null。 */
  fileName: string | null;
  /** 是否命中「当前系统对应的安装包直链」。 */
  isDirectInstaller: boolean;
}

/** 把（可能还没拿到的）Release 信息收敛成一个「点了就有结果」的链接。 */
export const resolveDesktopDownloadTarget = (
  release: DesktopReleaseInfo | null | undefined,
  platform: DesktopPlatform,
): DesktopDownloadTarget => {
  const asset = pickDesktopAsset(release?.assets, platform);
  if (asset) {
    return { url: asset.browser_download_url, fileName: asset.name, isDirectInstaller: true };
  }
  return {
    url: release?.releaseUrl || DESKTOP_RELEASE_FALLBACK_URL,
    fileName: null,
    isDirectInstaller: false,
  };
};
