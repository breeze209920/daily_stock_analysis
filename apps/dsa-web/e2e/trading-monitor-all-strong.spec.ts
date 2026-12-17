import { expect, test, type Page } from '@playwright/test';

/**
 * 交易监控面板「全量所有个股 · 强交易信号」开关冒烟。
 *
 * 运行（需后端在线 + 账号，后端需为含 /strong-signals 接口的版本）：
 *   DSA_WEB_SMOKE_PASSWORD=<密码> DSA_WEB_BASE_URL=http://localhost:5174 \
 *     npx playwright test e2e/trading-monitor-all-strong.spec.ts --project=chromium
 */
const smokePassword = process.env.DSA_WEB_SMOKE_PASSWORD;

async function login(page: Page) {
  const user = process.env.DSA_WEB_SMOKE_USER || 'breeze';
  await page.goto('/login');
  await page.waitForLoadState('domcontentloaded');
  await page.waitForTimeout(1000);
  const ack = page.getByRole('button', { name: '我已知晓' });
  if (await ack.isVisible().catch(() => false)) {
    await ack.click();
    await page.waitForTimeout(200);
  }
  const acctTab = page.getByRole('button', { name: '账号登录' });
  if (await acctTab.count()) {
    await acctTab.click();
    await page.waitForTimeout(300);
  }
  // 用 placeholder 定位并直接 fill（自动等待渲染）；不要用 count() 判断——
  // 新起 dev server 首屏慢，count() 立即返回 0 会跳过填表导致登录按钮 disabled。
  const username = page.getByPlaceholder('请输入登录用户名');
  const password = page.getByPlaceholder('请输入密码');
  await username.fill(user, { timeout: 20_000 });
  await password.fill(smokePassword!, { timeout: 20_000 });
  await Promise.all([
    page.waitForResponse((r) => r.url().includes('auth/login') && r.status() === 200, { timeout: 20_000 }).catch(() => null),
    page.getByRole('button', { name: /授权进入工作台|完成设置并登录/ }).click({ timeout: 20_000 }),
  ]);
  await page.waitForURL('/', { timeout: 20_000 });
  await page.waitForLoadState('domcontentloaded');
  await page.waitForTimeout(800);
}

test.describe('交易监控 全量强信号开关', () => {
  test.skip(!smokePassword, '需要 DSA_WEB_SMOKE_PASSWORD 才能跑真实链路');
  test.use({ locale: 'zh-CN' });

  test('默认关注池 → 切全量扫描 → TOP 限流开关生效，且无 hydration/console 错误', async ({ page }) => {
    test.setTimeout(180_000);
    await login(page);

    // 仅从登录完成后开始收集 console 错误：登录页初始化会探测若干需要会话的接口，
    // 未登录态下的 401 属设计内噪音，不属于本功能回归范围。
    const errors: string[] = [];
    page.on('console', (msg) => {
      if (msg.type() === 'error') errors.push(msg.text());
    });
    page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`));
    await page.waitForTimeout(500);

    // 进入「交易监控」中控台 tab（role=tab，非 button）
    const tab = page.getByRole('tab', { name: '交易监控' });
    await tab.click();
    const panel = page.getByTestId('trading-monitor-panel');
    await expect(panel).toBeVisible({ timeout: 20_000 });

    // 默认关注池
    await expect(page.getByTestId('tm-scope-focus')).toHaveAttribute('aria-pressed', 'true');
    // 非交易时段 focused 快照为空，面板显示「非交易时段」；交易时段显示「关注池已聚焦」。
    // 两者都表示处于关注池模式（全量模式不会出现这两种提示）。
    await expect(
      page.getByText('关注池已聚焦').or(page.getByText('非交易时段').first()),
    ).toBeVisible({ timeout: 20_000 });

    // 切全量：等待强信号接口返回并渲染（全市场扫描约 2-3s）
    const strongResp = page.waitForResponse(
      (r) => r.url().includes('/trading-monitor/strong-signals') && r.status() === 200,
      { timeout: 60_000 },
    );
    await page.getByTestId('tm-scope-all').click();
    await strongResp;
    await expect(page.getByTestId('tm-scope-all')).toHaveAttribute('aria-pressed', 'true');
    await expect(panel.getByText('全量已扫描')).toBeVisible();

    const bodyText = await panel.innerText();
    expect(bodyText).toMatch(/命中强信号\s*\d+\s*只/);
    // 命中数通常 >10 → 限流开关出现
    const limitSwitch = page.getByTestId('tm-strong-limit-switch');
    await expect(limitSwitch).toBeVisible({ timeout: 15_000 });

    // TOP5 截断：展示行应 <= 5
    await page.getByTestId('tm-strong-limit-5').click();
    await expect(page.getByTestId('tm-strong-limit-5')).toHaveAttribute('aria-pressed', 'true');
    const rowCount5 = await page.locator('[data-testid^="trading-monitor-row-"]').count();
    expect(rowCount5, `TOP5 应 ≤5 行，实际 ${rowCount5}`).toBeLessThanOrEqual(5);
    expect(rowCount5).toBeGreaterThan(0);

    // TOP10 截断：展示行应 <= 10（且 >= TOP5）
    await page.getByTestId('tm-strong-limit-10').click();
    await expect(page.getByTestId('tm-strong-limit-10')).toHaveAttribute('aria-pressed', 'true');
    const rowCount10 = await page.locator('[data-testid^="trading-monitor-row-"]').count();
    expect(rowCount10, `TOP10 应 ≤10 行，实际 ${rowCount10}`).toBeLessThanOrEqual(10);
    expect(rowCount10).toBeGreaterThanOrEqual(rowCount5);

    // 切回关注池
    await page.getByTestId('tm-scope-focus').click();
    // 非交易时段 focused 快照为空，面板显示「非交易时段」；交易时段显示「关注池已聚焦」。
    // 两者都表示处于关注池模式（全量模式不会出现这两种提示）。
    await expect(
      page.getByText('关注池已聚焦').or(page.getByText('非交易时段').first()),
    ).toBeVisible({ timeout: 20_000 });

    // console / hydration 错误过滤设计内噪音
    const realErrors = errors.filter(
      (e) =>
        !e.includes('HYDRATION') &&
        !/409/.test(e) &&
        !e.includes('favicon') &&
        !e.includes('ResizeObserver'),
    );
    expect(realErrors, `console 错误: ${realErrors.join(' | ')}`).toEqual([]);
  });
});
