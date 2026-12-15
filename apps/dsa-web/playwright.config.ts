import { defineConfig, devices } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const currentDir = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(currentDir, '../..');
const shouldRunWebSmoke = !!process.env.DSA_WEB_SMOKE_PASSWORD;
/**
 * 指向已部署实例时（`DSA_WEB_BASE_URL=https://...`）不再本地起 dev server，
 * 直接对远端前端做布局验收；未设置时仍是本地 4173。
 */
const externalBaseUrl = (process.env.DSA_WEB_BASE_URL || '').trim().replace(/\/$/, '');

function resolveBackendCommand() {
  if (process.env.DSA_WEB_SMOKE_BACKEND_CMD) {
    return process.env.DSA_WEB_SMOKE_BACKEND_CMD;
  }

  const unixVenvPython = path.join(repoRoot, '.venv', 'bin', 'python');
  if (fs.existsSync(unixVenvPython)) {
    return `${unixVenvPython} main.py --webui-only --host 127.0.0.1 --port 8000`;
  }

  const windowsVenvPython = path.join(repoRoot, '.venv', 'Scripts', 'python.exe');
  if (fs.existsSync(windowsVenvPython)) {
    return `"${windowsVenvPython}" main.py --webui-only --host 127.0.0.1 --port 8000`;
  }

  return 'python main.py --webui-only --host 127.0.0.1 --port 8000';
}

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  // P12：本套 E2E 共享一个本地 dev server（webServer），多 worker 并发起停会让
  // Vite 的 websocket 在高频 page.goto 下抛 ECONNABORTED，造成随机的 toBeVisible
  // 超时假失败（全量 6 失败里 4 个属此类，隔离单跑即通过）。布局/路由验收用例
  // 本身不追求吞吐，固定单 worker 换取确定性；真实并发由后端单元测试覆盖。
  workers: 1,
  retries: process.env.CI ? 2 : 0,
  reporter: 'list',
  use: {
    baseURL: externalBaseUrl || 'http://127.0.0.1:4173',
    locale: 'zh-CN',
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
  },
  // 前端 dev server 始终启动（供 page.route 全量 mock 的用例使用）；
  // 后端仅在提供 DSA_WEB_SMOKE_PASSWORD 时启动（真实链路 smoke 用例）；
  // 指定 DSA_WEB_BASE_URL 时直接对已部署实例执行，不再本地起服务。
  webServer: externalBaseUrl
    ? undefined
    : [
        ...(shouldRunWebSmoke
          ? [
              {
                command: resolveBackendCommand(),
                cwd: repoRoot,
                url: 'http://127.0.0.1:8000/api/v1/auth/status',
                reuseExistingServer: !process.env.CI,
                timeout: 120_000,
              },
            ]
          : []),
        {
          command: 'npm run dev -- --host 127.0.0.1 --port 4173',
          cwd: currentDir,
          url: 'http://127.0.0.1:4173',
          reuseExistingServer: !process.env.CI,
          timeout: 120_000,
          // E2E 下关闭「请使用电脑浏览器访问」首用弹窗，避免遮罩拦截点击
          env: { VITE_WEB_DEVICE_NOTICE_ENABLED: 'false' },
        },
      ],
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
      // 移动端热区扫描只在移动视口 project 下执行，避免重复跑三次
      testIgnore: /mobile-tap-targets\.spec\.ts/,
    },
    {
      name: 'mobile-chrome',
      testMatch: /mobile-tap-targets\.spec\.ts/,
      use: { ...devices['Pixel 7'] },
    },
    {
      // 最窄档：375×667（iPhone SE / 老款 Android），覆盖小屏换行与溢出
      name: 'mobile-narrow',
      testMatch: /mobile-tap-targets\.spec\.ts/,
      use: {
        ...devices['Desktop Chrome'],
        viewport: { width: 375, height: 667 },
        hasTouch: true,
        isMobile: true,
      },
    },
    {
      // 主流 iPhone 档：390×844（iPhone 12/13/14），覆盖 iOS 安全区与竖屏长页。
      // 刻意沿用 Chromium 引擎：webkit 需额外 `playwright install webkit`，
      // 会让 CI 多一份浏览器依赖；iOS Safari 的真实差异走真机清单核对。
      name: 'mobile-iphone',
      testMatch: /mobile-tap-targets\.spec\.ts/,
      use: {
        ...devices['Desktop Chrome'],
        viewport: { width: 390, height: 844 },
        hasTouch: true,
        isMobile: true,
      },
    },
  ],
});
