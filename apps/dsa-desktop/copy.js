/**
 * 桌面端壳层文案表。
 *
 * 桌面端（Electron 主进程）的原生对话框、托盘菜单和系统通知不在 Web 文案表里，
 * 这里单独收口：默认文案在 `DEFAULTS` 中作为 fallback，覆盖值来自 JSON 文件，
 * 每次调用都按 mtime 重新读取，改完文件下一次弹窗即生效，不需要重新编译或重启。
 *
 * 覆盖文件位置（按优先级）：
 * 1. 环境变量 `DSA_DESKTOP_COPY_FILE` 指向的 JSON；
 * 2. `main.js` 启动时通过 `configure({ overrideFile })` 注入的用户数据目录文件
 *    （`<userData>/desktop-copy.json`）。
 *
 * 文件格式为扁平对象：`{ "desktop.update.checking": "正在检查更新..." }`；
 * 缺失、非法 JSON 或读失败时一律回退默认文案，不会渲染空白。
 */

const fs = require('fs');

const DEFAULTS = Object.freeze({
  'desktop.update.currentVersionFallback': '当前版本',
  'desktop.update.latestVersionFallback': '最新版本',

  'desktop.update.error.invalidVersion': '当前桌面端版本不是有效的语义化版本，无法检查更新。',
  'desktop.update.error.missingTag': 'GitHub Release 未返回可识别的语义化版本标签。',
  'desktop.update.error.compareFailed': '版本比较失败，无法判断是否存在可用更新。',
  'desktop.update.available': '发现新版本 {version}，可前往 GitHub Releases 下载更新。',
  'desktop.update.upToDate': '当前桌面端已是最新版本。',

  'desktop.dialog.updateAvailable.title': '发现新版本',
  'desktop.dialog.updateAvailable.message': '检测到桌面端新版本 {version}',
  'desktop.dialog.updateAvailable.detail': '当前版本 {currentVersion}。新版本将跳转到 GitHub Releases 下载页，不会静默下载或自动安装。',
  'desktop.dialog.updateAvailable.buttons.later': '稍后',
  'desktop.dialog.updateAvailable.buttons.download': '前往下载',

  'desktop.update.error.installModeUnsupported': '当前运行模式不支持自动安装更新。',
  'desktop.update.error.installPlatformUnsupported': '当前平台不支持自动安装更新。',
  'desktop.update.error.notDownloaded': '更新尚未下载完成，无法自动安装。',
  'desktop.update.installing': '正在重启并安装更新...',
  'desktop.update.error.prepareFailed': '更新安装准备失败：{reason}',
  'desktop.update.error.installFailed': '更新安装失败：{reason}。可先保存草稿并前往下载页，或稍后重试。',

  'desktop.dialog.updateDownloaded.title': '更新已下载',
  'desktop.dialog.updateDownloaded.message': '桌面端新版本 {version} 已下载',
  'desktop.dialog.updateDownloaded.detail': '重启应用后会自动完成安装。未保存的设置草稿请先保存。',
  'desktop.dialog.updateDownloaded.buttons.later': '稍后',
  'desktop.dialog.updateDownloaded.buttons.install': '立即重启安装',

  'desktop.update.checking': '正在检查桌面端更新...',
  'desktop.update.checking.background': '正在后台检查桌面端更新...',
  'desktop.update.availableDownloading': '发现新版本 {version}，正在后台下载更新...',
  'desktop.update.downloading': '正在下载桌面端更新...',
  'desktop.update.downloading.percent': '正在下载桌面端更新（{percent}%）...',
  'desktop.update.downloaded': '新版本 {version} 已下载，可重启应用完成安装。',
  'desktop.update.downloaded.noVersion': '新版本已下载，可重启应用完成安装。',
  'desktop.update.error.autoFailed': '自动更新失败：{reason}',
  'desktop.update.error.checkFailed': '检查更新失败：{reason}',
  'desktop.update.error.restoreFailed': '上次更新安装未完成或恢复运行时文件失败，已保留备份目录 {backupRoot}，请确认后手动恢复并重启应用。明细：{details}',

  'desktop.tray.menu.openWorkspace': 'Open DSA Workspace',
  'desktop.tray.menu.newsCapture': '资讯速记 (Ctrl+Shift+S)',
  'desktop.tray.menu.forceRunAnalysis': 'Force Run Analysis',
  'desktop.tray.menu.quit': 'Quit',
  'desktop.tray.tooltip': 'Daily Stock Analysis (Running in background)',

  'desktop.notification.title': 'Daily Stock Analysis',
  'desktop.notification.trayBody': 'App is still running in the background. You can access it from the system tray.',
  'desktop.notification.manualRunBody': 'Manual analysis triggered in background.',

  'desktop.loading.title': 'Daily Stock Analysis',
  'desktop.loading.subtitle': 'Launching local analysis service',
  'desktop.loading.status': 'Preparing backend and loading UI...',
  'desktop.loading.tips': 'If this takes long, check your API keys and network connectivity.',
});

let overrideFilePath = process.env.DSA_DESKTOP_COPY_FILE || null;
let overrideCache = { file: null, mtimeMs: -1, entries: {} };

/** 由 main.js 在拿到 app 用户数据目录后调用。 */
function configure({ overrideFile } = {}) {
  if (overrideFile) overrideFilePath = overrideFile;
  overrideCache = { file: null, mtimeMs: -1, entries: {} };
}

/**
 * 按 mtime 读取覆盖文件：文件被改写后下一次调用立即生效，无需重启。
 * 读取失败（文件不存在 / JSON 非法 / 权限问题）时返回空对象，交给默认文案兜底。
 */
function readOverrides() {
  const file = overrideFilePath;
  if (!file) return {};
  try {
    const stat = fs.statSync(file);
    if (overrideCache.file === file && overrideCache.mtimeMs === stat.mtimeMs) {
      return overrideCache.entries;
    }
    const parsed = JSON.parse(fs.readFileSync(file, 'utf8'));
    const entries = parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
    overrideCache = { file, mtimeMs: stat.mtimeMs, entries };
    return entries;
  } catch {
    return {};
  }
}

function interpolate(template, params) {
  if (!params) return template;
  return template.replace(/\{(\w+)\}/g, (match, name) => {
    const value = params[name];
    return value === undefined || value === null ? match : String(value);
  });
}

/** 解析文案：覆盖值 → 默认文案 → 键名。 */
function copy(key, params) {
  const overrides = readOverrides();
  const override = overrides[key];
  const template = typeof override === 'string' ? override : DEFAULTS[key];
  if (typeof template !== 'string') return key;
  return interpolate(template, params);
}

module.exports = { copy, configure, DEFAULTS, copyKeys: Object.keys(DEFAULTS) };
