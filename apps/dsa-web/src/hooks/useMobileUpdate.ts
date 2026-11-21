import { useState, useCallback, useEffect } from 'react';
import { Capacitor } from '@capacitor/core';
import { WEB_BUILD_INFO } from '../utils/constants';

export type MobileUpdateState = {
  status: 'idle' | 'checking' | 'update-available' | 'up-to-date' | 'error';
  currentVersion: string;
  latestVersion: string;
  releaseUrl: string;
  message: string;
};

function compareVersions(v1: string, v2: string) {
  const parts1 = v1.split('.').map(Number);
  const parts2 = v2.split('.').map(Number);
  const maxLen = Math.max(parts1.length, parts2.length);
  
  for (let i = 0; i < maxLen; i++) {
    const num1 = parts1[i] || 0;
    const num2 = parts2[i] || 0;
    if (num1 > num2) return 1;
    if (num1 < num2) return -1;
  }
  return 0;
}

export function useMobileUpdate() {
  const isNative = Capacitor.isNativePlatform();
  const [state, setState] = useState<MobileUpdateState>({
    status: 'idle',
    currentVersion: WEB_BUILD_INFO.version,
    latestVersion: '',
    releaseUrl: '',
    message: '',
  });

  const checkForUpdates = useCallback(async (manual = false) => {
    if (!isNative) return;

    setState((prev) => ({
      ...prev,
      status: 'checking',
      message: manual ? '正在检查移动端更新...' : '正在后台检查移动端更新...',
    }));

    try {
      const response = await fetch('https://api.github.com/repos/ZhuLinsen/daily_stock_analysis/releases/latest', {
        headers: {
          'Accept': 'application/vnd.github.v3+json',
        }
      });
      
      if (!response.ok) {
        throw new Error(`GitHub API Error: ${response.status}`);
      }
      
      const data = await response.json();
      let latestVersion = data.tag_name || '';
      if (latestVersion.startsWith('v')) {
        latestVersion = latestVersion.substring(1);
      }
      
      const currentVersion = WEB_BUILD_INFO.version;
      const releaseUrl = data.html_url || 'https://github.com/ZhuLinsen/daily_stock_analysis/releases/latest';
      
      const isNewer = compareVersions(latestVersion, currentVersion) > 0;
      
      if (isNewer) {
        setState({
          status: 'update-available',
          currentVersion,
          latestVersion,
          releaseUrl,
          message: `发现新版本 ${latestVersion}，请前往下载最新 IPA。`,
        });
      } else {
        setState({
          status: 'up-to-date',
          currentVersion,
          latestVersion,
          releaseUrl,
          message: '当前移动端已是最新版本。',
        });
      }
    } catch (error) {
      setState((prev) => ({
        ...prev,
        status: 'error',
        message: `检查更新失败: ${error instanceof Error ? error.message : String(error)}`,
      }));
    }
  }, [isNative]);

  useEffect(() => {
    if (isNative) {
      checkForUpdates(false);
    }
  }, [isNative, checkForUpdates]);

  return {
    isNative,
    updateState: state,
    checkForUpdates,
  };
}
