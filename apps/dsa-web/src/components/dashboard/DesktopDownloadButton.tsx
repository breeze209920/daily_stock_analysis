import type React from 'react';
import { useMemo } from 'react';
import { MonitorDown } from 'lucide-react';
import { Tooltip } from '../common';
import { useUiLanguage } from '../../contexts/UiLanguageContext';
import { useDesktopRelease } from '../../hooks';
import type { UiTextKey } from '../../i18n/uiText';
import { cn } from '../../utils/cn';
import {
  detectDesktopPlatform,
  resolveDesktopDownloadTarget,
  type DesktopPlatform,
} from '../../utils/desktopRelease';

const PLATFORM_LABEL_KEY: Record<DesktopPlatform, UiTextKey> = {
  win: 'home.desktopDownloadPlatformWindows',
  mac: 'home.desktopDownloadPlatformMac',
  other: 'home.desktopDownloadPlatformGeneric',
};

interface DesktopDownloadButtonProps {
  className?: string;
}

/**
 * 中控台 TAB 卡片右端的「桌面端」快捷入口：
 * 按当前系统匹配 GitHub Release 里的安装包，一键下载 / 打开；
 * 匹配不上（如 Linux）就退到 Release 页，不猜、不 404。
 */
export const DesktopDownloadButton: React.FC<DesktopDownloadButtonProps> = ({ className = '' }) => {
  const { t } = useUiLanguage();
  const { state } = useDesktopRelease();

  const platform = useMemo(() => detectDesktopPlatform(), []);
  const target = useMemo(
    () => resolveDesktopDownloadTarget(state.release, platform),
    [state.release, platform],
  );

  const version = state.release?.version ?? '';
  const platformLabel = t(PLATFORM_LABEL_KEY[platform]);

  let tooltip: string;
  if (state.release) {
    if (!target.isDirectInstaller) {
      tooltip = t('home.desktopDownloadTitleNoAsset');
    } else if (version) {
      tooltip = t('home.desktopDownloadTitleVersioned', { version, platform: platformLabel });
    } else {
      tooltip = t('home.desktopDownloadTitle', { platform: platformLabel });
    }
  } else if (state.status === 'error') {
    tooltip = t('home.desktopDownloadError');
  } else {
    tooltip = t('home.desktopDownloadPreparing');
  }

  return (
    <Tooltip content={tooltip}>
      <a
        href={target.url}
        target="_blank"
        rel="noopener noreferrer"
        aria-label={t('home.desktopDownloadAria')}
        data-testid="desktop-download-button"
        data-platform={platform}
        className={cn(
          'flex h-8 shrink-0 items-center gap-1.5 rounded-lg border border-transparent px-2.5 text-xs text-muted-text transition-colors duration-200',
          'hover:bg-hover hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
          state.status === 'loading' && 'opacity-70',
          className,
        )}
      >
        <MonitorDown className="h-4 w-4" aria-hidden="true" />
        <span className="hidden whitespace-nowrap sm:inline">{t('home.desktopDownload')}</span>
      </a>
    </Tooltip>
  );
};

export default DesktopDownloadButton;
