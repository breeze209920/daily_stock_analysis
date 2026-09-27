import { systemApi } from '../api/system';
import { DEVICE_MACHINE_CODE_STORAGE_KEY } from './deviceIdentity';

/**
 * 全平台一键清系统缓存
 * 清理顺序：localStorage → sessionStorage → Service Worker Cache API → IndexedDB → 注销 SW → 后端系统缓存 → reload
 */
export async function clearSystemCache(
  onStatusChange?: (status: 'idle' | 'clearing' | 'success' | 'error') => void,
): Promise<void> {
  onStatusChange?.('clearing');

  try {
    // 1. localStorage（设备机器码是授权身份，不属于可清理缓存）
    try {
      const deviceMachineCode = localStorage.getItem(DEVICE_MACHINE_CODE_STORAGE_KEY);
      localStorage.clear();
      if (deviceMachineCode) {
        localStorage.setItem(DEVICE_MACHINE_CODE_STORAGE_KEY, deviceMachineCode);
      }
    } catch {
      /* 隐身模式或沙盒限制时忽略 */
    }

    // 2. sessionStorage
    try {
      sessionStorage.clear();
    } catch {
      /* 忽略 */
    }

    // 3. Service Worker Cache API（Web / PWA / Electron Renderer）
    if (typeof caches !== 'undefined') {
      try {
        const keys = await caches.keys();
        await Promise.all(keys.map((k) => caches.delete(k)));
      } catch {
        /* 忽略 */
      }
    }

    // 4. IndexedDB：列出全部数据库并删除
    if (typeof indexedDB !== 'undefined' && typeof indexedDB.databases === 'function') {
      try {
        const dbs = await indexedDB.databases();
        await Promise.all(
          dbs.map((db) =>
            db.name
              ? new Promise<void>((res, rej) => {
                  const req = indexedDB.deleteDatabase(db.name!);
                  req.onsuccess = () => res();
                  req.onerror = () => rej(req.error);
                  req.onblocked = () => res();
                })
              : Promise.resolve(),
          ),
        );
      } catch {
        /* 忽略 */
      }
    }

    // 5. 注销所有 Service Worker（确保 SW 缓存彻底失效）
    if ('serviceWorker' in navigator) {
      try {
        const registrations = await navigator.serviceWorker.getRegistrations();
        await Promise.all(registrations.map((r) => r.unregister()));
      } catch {
        /* 忽略 */
      }
    }

    // 6. 后端系统缓存（大盘天气 / 股票指数等），确保刷新后首页各模块拿到最新数据
    try {
      await systemApi.clearCache();
    } catch {
      /* 网络异常时忽略 */
    }

    onStatusChange?.('success');

    // 1.2 秒后刷新页面，让所有缓存状态完全重置
    setTimeout(() => {
      window.location.reload();
    }, 1200);
  } catch (_e) {
    onStatusChange?.('error');
    setTimeout(() => {
      onStatusChange?.('idle');
    }, 2500);
  }
}
