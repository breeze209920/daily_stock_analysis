import { expect, test, type Locator } from '@playwright/test';

const enabled = process.env.DSA_NAV_SMOKE === '1';
const baseURL = process.env.DSA_NAV_BASE_URL;
const smokePassword = process.env.DSA_WEB_SMOKE_PASSWORD;

test.skip(!enabled, 'Set DSA_NAV_SMOKE=1 to run local navigation timing checks.');
test.setTimeout(300_000);
test.use({ locale: 'zh-CN', ...(baseURL ? { baseURL } : {}) });

type TimingResult = {
  label: string;
  durationMs: number;
  ok: boolean;
};

type SlowRequest = {
  label: string;
  durationMs: number;
  status: number;
  method: string;
  url: string;
};

async function dismissDeviceNoticeIfPresent(page: import('@playwright/test').Page) {
  const confirm = page.getByRole('button', { name: /我已知晓|Got it/ });
  if (await confirm.isVisible({ timeout: 1_500 }).catch(() => false)) {
    await confirm.click();
  }
}

/**
 * 受保护路由（问股 / 持仓 / 模拟 / 禅静室）需要登录会话。
 * 本地 http 下 trial 会话 cookie 带 Secure 标记不会被回传，因此优先用密码登录；
 * 未提供密码时退回 trial 流程（HTTPS 实例可用）。
 */
async function loginWithPassword(page: import('@playwright/test').Page) {
  await page.goto('/login');
  await page.waitForLoadState('domcontentloaded');

  const homeLink = page.getByRole('link', { name: '首页' });
  if (await homeLink.isVisible({ timeout: 2_000 }).catch(() => false)) {
    return;
  }

  const passwordInput = page.locator('#password');
  const submitButton = page.getByRole('button', { name: /授权进入工作台|完成设置并登录/ });
  await expect(passwordInput).toBeVisible({ timeout: 10_000 });
  await passwordInput.fill(smokePassword!);

  await Promise.all([
    page.waitForResponse(
      (response) => response.url().includes('/api/v1/auth/login') && response.status() === 200,
      { timeout: 15_000 },
    ),
    submitButton.click(),
  ]);

  await page.waitForURL('/', { timeout: 15_000 });
  await page.waitForLoadState('domcontentloaded');
}

test('navigation timings and runtime issues', async ({ page }, testInfo) => {
  const machineCode = process.env.DSA_NAV_SMOKE_MACHINE || 'STOCK-SMOKE-NAV-20260926';
  const failedResponses: string[] = [];
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  const timings: TimingResult[] = [];
  const slowRequests: SlowRequest[] = [];
  const requestStartedAt = new Map<import('@playwright/test').Request, number>();
  let currentLabel = '启动';

  page.on('request', (request) => {
    requestStartedAt.set(request, Date.now());
  });
  page.on('requestfinished', async (request) => {
    const startedAt = requestStartedAt.get(request);
    requestStartedAt.delete(request);
    if (startedAt === undefined) return;
    const durationMs = Date.now() - startedAt;
    if (durationMs < 1_000) return;
    const response = await request.response();
    slowRequests.push({
      label: currentLabel,
      durationMs,
      status: response?.status() ?? 0,
      method: request.method(),
      url: request.url(),
    });
  });
  page.on('requestfailed', async (request) => {
    const startedAt = requestStartedAt.get(request);
    requestStartedAt.delete(request);
    if (startedAt === undefined) return;
    const durationMs = Date.now() - startedAt;
    if (durationMs < 1_000) return;
    slowRequests.push({
      label: currentLabel,
      durationMs,
      status: -1,
      method: request.method(),
      url: request.url(),
    });
  });

  page.on('response', (response) => {
    if (response.status() >= 400) {
      failedResponses.push(`${response.status()} ${response.request().method()} ${response.url()}`);
    }
  });
  page.on('console', (message) => {
    if (message.type() === 'error') {
      consoleErrors.push(message.text());
    }
  });
  page.on('pageerror', (error) => {
    pageErrors.push(error.stack || error.message);
  });

  if (smokePassword) {
    await loginWithPassword(page);
  } else {
    const trial = await page.request.post('/api/v1/platform/auth/trial', {
      data: { machine_code: machineCode },
      headers: { 'X-Device-Machine-Code': machineCode },
    });
    expect(trial.ok(), await trial.text()).toBeTruthy();
  }

  const measure = async (label: string, action: () => Promise<void>, ready: Locator) => {
    currentLabel = label;
    const startedAt = Date.now();
    let ok = true;
    try {
      await action();
      await expect(ready).toBeVisible({ timeout: 35_000 });
    } catch {
      ok = false;
    }
    const durationMs = Date.now() - startedAt;
    timings.push({ label, durationMs, ok });
    console.log(`[nav-smoke] ${ok ? 'OK' : 'FAIL'} ${label}: ${durationMs}ms`);
  };

  const clickNav = (name: string) =>
    page.getByRole('link', { name }).first().click({ timeout: 10_000 });

  await measure(
    '首页',
    () => page.goto('/').then(() => undefined),
    page.getByPlaceholder(/输入股票代码或名称/),
  );
  await dismissDeviceNoticeIfPresent(page);
  await measure('问股', () => clickNav('问股'), page.getByTestId('chat-workspace'));
  await measure('关注 / 持仓', () => clickNav('关注 / 持仓'), page.getByRole('heading', { name: '资产与战术中控台' }));
  await measure('模拟量化交易', () => clickNav('模拟量化交易'), page.getByRole('heading', { name: '股票量化分析与模拟操盘系统' }));
  await measure('工具台', () => clickNav('工具'), page.getByRole('heading', { name: '工具台' }));

  const tools: Array<{ label: string; ready: Locator }> = [
    { label: '决策 / 信号', ready: page.getByRole('heading', { name: 'AI 建议' }) },
    { label: '新股识别', ready: page.getByRole('heading', { name: '新股识别' }) },
    { label: '操盘手册', ready: page.getByRole('heading', { name: '操盘手册' }) },
    { label: '告警', ready: page.getByRole('heading', { name: '告警中心' }) },
    { label: '机器人看板', ready: page.getByRole('heading', { name: '甲乙智能决策台' }) },
    { label: '回测', ready: page.getByRole('heading', { name: '分布式量化回测' }) },
    { label: '深度工作流', ready: page.getByRole('heading', { name: 'Agent 深度工作流' }) },
    { label: '用量', ready: page.getByRole('heading', { name: 'Token 用量监控' }) },
    { label: '记事本', ready: page.getByRole('heading', { name: '记事本' }) },
    { label: '服务器目录', ready: page.getByRole('heading', { name: '服务器目录浏览' }) },
  ];

  for (const tool of tools) {
    await measure(
      `工具 / ${tool.label}`,
      () => page.getByRole('button', { name: tool.label }).click({ timeout: 10_000 }),
      tool.ready,
    );
  }

  await measure('设置', () => clickNav('设置'), page.getByRole('heading', { name: '系统设置' }));

  const report = {
    timings,
    slowRequests,
    failedResponses: Array.from(new Set(failedResponses)),
    consoleErrors: Array.from(new Set(consoleErrors)),
    pageErrors: Array.from(new Set(pageErrors)),
  };
  console.log(`[nav-smoke] report=${JSON.stringify(report)}`);
  await testInfo.attach('navigation-smoke-report', {
    body: JSON.stringify(report, null, 2),
    contentType: 'application/json',
  });

  expect(pageErrors).toEqual([]);
  expect(timings.filter((item) => !item.ok)).toEqual([]);
});
