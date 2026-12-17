import { expect, test, type APIRequestContext, type Page } from '@playwright/test';

/**
 * 全链路回归冒烟：预测OHLC → 强度TOP5 → 临时持仓 → 真实持仓 → 中控台展示 → 盯盘。
 *
 * 运行（真实链路，需后端在线 + 账号）：
 *   DSA_WEB_SMOKE_PASSWORD=<密码> DSA_WEB_BASE_URL=http://localhost:5173 \
 *     npm run test:smoke -- fullchain-smoke.spec.ts
 *
 * 不提供 DSA_WEB_SMOKE_PASSWORD 时整组跳过（与项目其它 spec 一致）。
 * 标的从强度榜 TOP1 动态获取，不硬编码，避免跨日榜单变化导致假失败。
 */
const smokePassword = process.env.DSA_WEB_SMOKE_PASSWORD;

type NodeResult = { label: string; ok: boolean; ms: number; note: string };
const results: NodeResult[] = [];

/** 通用「接口返回有效结构」判定：兼容 success 包装、data 包装、裸对象/数组，排除错误体。 */
const isOkBody = (b: any): boolean =>
  !!b && typeof b === 'object' && !b.error && !b.detail &&
  (b.success === true || !!b.data || Array.isArray(b.items) || Array.isArray(b.entries) || Object.keys(b).length > 0);

async function apiNode(
  request: APIRequestContext,
  label: string,
  path: string,
  assert: (body: any) => boolean | string,
  opts: { allowEmpty?: boolean } = {},
) {
  const started = Date.now();
  let ok = true;
  let note = '';
  try {
    const resp = await request.get(path, { timeout: 30_000 });
    const ms = Date.now() - started;
    if (!resp.ok()) {
      ok = false;
      note = `HTTP ${resp.status()}`;
    } else {
      const body = await resp.json().catch(() => null);
      if (body == null) {
        ok = false;
        note = 'non-JSON response';
      } else {
        const verdict = assert(body);
        if (verdict !== true) {
          // 明确标注为「正常空态」的节点不算失败
          if (opts.allowEmpty && verdict === 'empty') {
            note = `正常空态 (${ms}ms)`;
          } else {
            ok = false;
            note = typeof verdict === 'string' ? verdict : '字段校验失败';
          }
        } else {
          note = `${ms}ms`;
        }
      }
    }
  } catch (e) {
    ok = false;
    note = (e as Error).message.slice(0, 120);
  }
  results.push({ label, ok, ms: Date.now() - started, note });
  expect.soft(ok, `${label}: ${note}`).toBeTruthy();
}

async function login(page: Page) {
  const user = process.env.DSA_WEB_SMOKE_USER || 'breeze';
  await page.goto('/login');
  await page.waitForLoadState('domcontentloaded');
  await page.waitForTimeout(1200);
  // 该应用登录页先弹「我已知晓」授权说明，默认停在「注册码激活」tab，需切到「账号登录」
  const ack = page.getByRole('button', { name: '我已知晓' });
  if (await ack.isVisible().catch(() => false)) {
    await ack.click();
    await page.waitForTimeout(250);
  }
  const acctTab = page.getByRole('button', { name: '账号登录' });
  if (await acctTab.count()) {
    await acctTab.click();
    await page.waitForTimeout(400);
  }
  const username = page.locator('#accountUsername');
  const password = page.locator('#accountPassword');
  if (await username.count() && await password.count()) {
    await username.fill(user);
    await password.fill(smokePassword!);
    await Promise.all([
      page.waitForResponse((r) => r.url().includes('auth/login') && r.status() === 200, { timeout: 20_000 }).catch(() => null),
      page.getByRole('button', { name: /授权进入工作台|完成设置并登录/ }).click(),
    ]);
    await page.waitForURL('/', { timeout: 20_000 });
  }
  await page.waitForLoadState('domcontentloaded');
  await page.waitForTimeout(1000);
  // 确认登录态落到 context cookie，供 page.request 直调 API 使用
  const cookies = await page.context().cookies();
  expect(cookies.some((c) => c.name === 'sp_session'), '登录应写入 sp_session cookie').toBeTruthy();
}

test.describe('fullchain smoke', () => {
  test.skip(!smokePassword, '需要 DSA_WEB_SMOKE_PASSWORD 才能跑真实链路');
  test.use({ locale: 'zh-CN' });

  test.beforeEach(() => { results.length = 0; });

  test('A 预测OHLC + B 强度TOP5 + C 临时持仓 + D 真实持仓 + E 中控台 + F 盯盘：逐节点连通', async ({ page }) => {
    test.setTimeout(240_000); // 23 节点串行 + 预测精度接口 10s，需放宽 test 级超时
    await login(page);
    const request = page.request; // 与 page 共享登录 cookie

    // 先取强度榜 TOP1 作为贯穿标的（跨日不硬编码）
    const rankResp = await request.get('/api/v1/jiayi-score/four-price-rank?limit=5&basis=composite&accuracy=high', { timeout: 30_000 });
    expect(rankResp.ok(), await rankResp.text()).toBeTruthy();
    const rank = await rankResp.json();
    const top = rank?.gainers?.[0] || rank?.data?.gainers?.[0];
    const code: string = top?.code || '301345'; // 榜单为空时回退，保证后续节点仍可跑

    // A. 预测 OHLC 生成
    await apiNode(request, 'A1 预测能力', '/api/v1/dashboard/capabilities', isOkBody);
    await apiNode(request, 'A2 四价预测', `/api/v1/dashboard/ohlc-forecast/${code}`, isOkBody);
    await apiNode(request, 'A3 预测精度', '/api/v1/dashboard/ohlc-accuracy?days=30', isOkBody);
    await apiNode(request, 'A4 Kronos台账', '/api/v1/kronos/next-day-live?limit=5', (b) => Array.isArray(b.items) || Array.isArray(b.data?.items));

    // B. 强度 TOP5 选票
    await apiNode(request, 'B1 四价强度榜', '/api/v1/jiayi-score/four-price-rank?limit=5&basis=composite&accuracy=high', (b) => Array.isArray(b.gainers) || Array.isArray(b.data?.gainers));
    await apiNode(request, 'B2 候选池', '/api/v1/candidate-pool', isOkBody);
    await apiNode(request, 'B3 T+2决策辅助', `/api/v1/jiayi-score/decision-assist?code=${code}&mode=short`, isOkBody);

    // C. 临时持仓（每日强度前5）
    await apiNode(request, 'C1 今日候选', '/api/v1/temp-holdings', (b) => !!b && Array.isArray(b.items));
    await apiNode(request, 'C2 已确认', '/api/v1/temp-holdings/confirmed', (b) => Array.isArray(b.items) || !!b.data);
    await apiNode(request, 'C3 失效历史', '/api/v1/temp-holdings/history?limit=10', (b) => Array.isArray(b.items) || !!b.data);

    // D. 真实持仓同步
    await apiNode(request, 'D1 持仓快照', '/api/v1/portfolio/snapshot', isOkBody);
    await apiNode(request, 'D2 持仓advisory', `/api/v1/portfolio/positions/${code}/advisory`, isOkBody);
    await apiNode(request, 'D3 持仓风险', '/api/v1/portfolio/risk', (b) => !!b && (!!b.as_of || !!b.data));

    // E. 中控台展示数据
    await apiNode(request, 'E1 资金画像', '/api/v1/market-review/market-force-map', isOkBody);
    await apiNode(request, 'E2 实时行情', `/api/v1/realtime/quote/${code}`, isOkBody);
    await apiNode(request, 'E3 UI文案', '/api/v1/ui-text/bundle', isOkBody);

    // F. 盯盘指标 / 推送 / 展示
    await apiNode(request, "F1' 盯盘(显式code)", `/api/v1/intraday/watch?codes=${code}&refresh=true&include_signals=true`, (b) => {
      const d = b.data || b;
      const snap = d.snapshot || d;
      return (d.watch_count ?? snap.watch_count) > 0 || Array.isArray(snap.stocks) ? true : 'empty';
    }, { allowEmpty: true });
    await apiNode(request, 'F2 盯盘信号', '/api/v1/intraday/signals?days=1', isOkBody);
    await apiNode(request, 'F3 吸筹快照', '/api/v1/accumulation-monitor/snapshot', isOkBody);
    await apiNode(request, 'F4 吸筹告警', '/api/v1/accumulation-monitor/alerts', isOkBody);
    await apiNode(request, 'F5 盯盘agents', '/api/v1/monitor-agents/metrics', isOkBody);
    await apiNode(request, 'F6 告警通知', '/api/v1/alerts/notifications', isOkBody);
    await apiNode(request, 'F7 偏离守卫', '/api/v1/intraday/deviation-guard/alerts', isOkBody);

    const failed = results.filter((r) => !r.ok);
    console.log(`[fullchain] ${results.length - failed.length}/${results.length} 节点通过 | 标的=${code}`);
    failed.forEach((r) => console.log(`  FAIL ${r.label}: ${r.note}`));
    expect(failed, `失败节点：${failed.map((r) => r.label).join(', ') || '无'}`).toHaveLength(0);
  });

  test('个股中控台资金画像渲染 + 无 hydration/console 错误', async ({ page }, testInfo) => {
    await login(page);
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    const hydrationWarns: string[] = [];
    page.on('console', (m) => {
      const t = m.text();
      // 409 是「正在分析中」幂等保护的预期响应，前端有 DuplicateTaskError 处理，不算真实 console 错误
      const isExpected409 = /409 \(Conflict\)|status of 409/i.test(t);
      if (m.type() === 'error' && !isExpected409) consoleErrors.push(t.slice(0, 300));
      if (/hydration|did not match|cannot be a descendant/i.test(t)) hydrationWarns.push(t.slice(0, 300));
    });
    page.on('pageerror', (e) => pageErrors.push(e.message.slice(0, 300)));

    // 搜索个股回车进入分析，等待中控台资金画像面板出现真实数据
    const box = page.locator('input[placeholder*="600519"]').first();
    await expect(box).toBeVisible({ timeout: 10_000 });
    await box.click();
    await box.fill('301345');
    await box.press('Enter');

    const panel = page.locator('[data-testid="market-force-context-panel"]');
    let ready = false;
    for (let i = 0; i < 40; i++) {
      await page.waitForTimeout(1500);
      if (await panel.count()) {
        const txt = await panel.innerText();
        if (/亿|%|资金画像暂不可用/.test(txt) && !/正在补齐/.test(txt)) { ready = true; break; }
      }
    }
    expect(ready, '资金画像面板应在超时前渲染出真实数据').toBeTruthy();

    const cards = panel.locator('div.grid > div');
    await expect(cards).toHaveCount(8, { timeout: 10_000 });
    await panel.scrollIntoViewIfNeeded();
    await page.waitForTimeout(300);
    await panel.screenshot({ path: testInfo.outputPath('fullchain-market-force.png') });

    // 来源徽标应同时存在「个」(个股直连) 与「行」(行业代理) 至少其一
    const badgeTexts = await panel.locator('span[title*="直连"], span[title*="代理"]').allInnerTexts();
    expect(badgeTexts.length, '每张卡应有来源徽标').toBeGreaterThan(0);
    expect(badgeTexts.some((t) => t.includes('个')) || badgeTexts.some((t) => t.includes('行'))).toBeTruthy();

    console.log(`[fullchain] UI: cards=8 badges=${badgeTexts.length} consoleErr=${consoleErrors.length} hydration=${hydrationWarns.length}`);
    expect(hydrationWarns, `hydration 警告：${hydrationWarns.join(' | ')}`).toHaveLength(0);
    expect(pageErrors, `页面异常：${pageErrors.join(' | ')}`).toHaveLength(0);
    expect(consoleErrors, `console 错误：${consoleErrors.join(' | ')}`).toHaveLength(0);
  });
});
