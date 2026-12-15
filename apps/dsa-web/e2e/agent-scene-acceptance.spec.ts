import { expect, test, type Page } from '@playwright/test';

/**
 * 首页「AGENT SKILLS · 实时推理中枢」大屏验收脚本。
 *
 * 对应重构后的形态：
 * 1. 「一人一桌一电脑」是**唯一常驻场景**，不再有 27s 的全屏大屏 ↔ 房间推拉，
 *    所以 HUD 胶囊位置恒定；这里仍验证「位置正确 / 与中枢胶囊同基线 / 不重叠 / 无旋转」。
 * 2. 显示器内的中枢登记了系统全部真实路由接口；展开工作台必须看到路由矩阵，
 *    点击名称要真的跳到对应前端路由（接口打通）。
 * 3. 「推理中枢 · 离线」：WebSocket 握手成功后必须显示「在线」；默认用假 WebSocket
 *    确定性验证前端展示链路，真实后端链路用 DSA_EXPECT_HUB_ONLINE=1 单独验收。
 *
 * 运行方式：
 *   cd apps/dsa-web
 *   npx playwright test e2e/agent-scene-acceptance.spec.ts
 *
 * 真实链路（需先启动后端 / 已部署实例与登录态）：
 *   DSA_EXPECT_HUB_ONLINE=1 npx playwright test e2e/agent-scene-acceptance.spec.ts
 */

const HUB_TEXT = /推理中枢 · (在线|握手中|连接中|离线)/;

/** 首页依赖的只读接口全部 mock，避免验收脚本受后端状态影响。 */
async function mockHttp(page: Page) {
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;

    if (path === '/api/v1/auth/status') {
      return route.fulfill({
        json: {
          authEnabled: false,
          loggedIn: false,
          passwordSet: false,
          passwordChangeable: false,
          setupState: 'no_password',
        },
      });
    }
    if (path === '/api/v1/platform/auth/status') {
      return route.fulfill({
        json: { enabled: false, bootstrap_required: false, authenticated: false, user: null },
      });
    }
    if (path === '/api/v1/system/config/setup/status') {
      return route.fulfill({
        json: {
          isComplete: true,
          readyForSmoke: true,
          requiredMissingKeys: [],
          nextStepKey: null,
          checks: [],
        },
      });
    }
    // 大屏 K 线：返回空 bars，前端回落到内置演示序列，不影响 HUD 布局断言。
    if (path.startsWith('/api/v1/kline/')) {
      return route.fulfill({ json: { periods: [{ period: 'day', bars: [] }] } });
    }
    // 路由中枢的轻量 GET 探测：统一返回 200，节点显示「在线」。
    return route.fulfill({ json: {} });
  });
}

/**
 * 假 WebSocket：复刻后端握手时序（open → connected → hello → hello_ack），
 * 让「推理中枢 · 在线」可在无后端环境下确定性复现。
 */
async function installFakeHubSocket(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as Record<string, any>;
    w.__dsaWsUrls = [];
    w.__dsaWsFrames = [];

    class FakeWebSocket {
      static CONNECTING = 0;
      static OPEN = 1;
      static CLOSING = 2;
      static CLOSED = 3;
      CONNECTING = 0;
      OPEN = 1;
      CLOSING = 2;
      CLOSED = 3;
      readyState = 0;
      url: string;
      onopen: any = null;
      onmessage: any = null;
      onclose: any = null;
      onerror: any = null;

      constructor(url: string) {
        this.url = url;
        w.__dsaWsUrls.push(url);
        window.setTimeout(() => {
          this.readyState = 1;
          this.onopen?.({});
          this.emit({ type: 'connected' });
        }, 20);
      }

      send(raw: string) {
        let message: any = {};
        try {
          message = JSON.parse(raw);
        } catch {
          message = {};
        }
        w.__dsaWsFrames.push(message.type);
        if (message.type === 'hello') {
          window.setTimeout(() => this.emit({ type: 'hello_ack', modules: message.modules }), 10);
        }
        if (message.type === 'weather_subscribe') {
          window.setTimeout(() => this.emit({
            type: 'weather',
            data: { status: 'sunny', temperature: 22, description: '晴' },
          }), 10);
        }
      }

      emit(data: any) {
        this.onmessage?.({ data: JSON.stringify(data) });
      }

      close() {
        this.readyState = 3;
        this.onclose?.({ code: 1000 });
      }

      addEventListener() {}
      removeEventListener() {}
    }

    w.WebSocket = FakeWebSocket as unknown as typeof WebSocket;
  });
}

async function preparePage(page: Page) {
  await page.addInitScript(() => {
    window.localStorage.setItem('dsa.uiLanguage', 'zh');
    window.localStorage.setItem('dsa_setup_wizard_dismissed', 'true');
    window.localStorage.setItem('dsa:web-device-notice-dismissed-at', String(Date.now()));
  });
  await mockHttp(page);
}

interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** 读取 HUD 三方的几何信息与「工作台」胶囊的旋转状态。 */
async function readHudGeometry(page: Page) {
  const canvas = page.locator('canvas').first();
  const workbench = page.getByTestId('scene-workbench-open');
  const hub = page.getByText(HUB_TEXT).first();

  const [canvasBox, workbenchBox, hubBox] = await Promise.all([
    canvas.boundingBox(),
    workbench.boundingBox(),
    hub.boundingBox(),
  ]);

  const rotation = await workbench.evaluate((el) => {
    const pick = (raw: string) => {
      if (!raw || raw === 'none') return false;
      const m2 = raw.match(/matrix\(([^)]+)\)/);
      if (m2) {
        const [, b, c] = m2[1].split(',').map(Number);
        return Math.abs(b) > 0.01 || Math.abs(c) > 0.01;
      }
      const m3 = raw.match(/matrix3d\(([^)]+)\)/);
      if (m3) {
        const parts = m3[1].split(',').map(Number);
        return [parts[1], parts[2], parts[4], parts[6]].some((v) => Math.abs(v) > 0.01);
      }
      return true;
    };
    let node: Element | null = el;
    while (node && node !== document.body) {
      const style = window.getComputedStyle(node);
      if (pick(style.transform)) return { rotated: true, node: node.tagName + '.' + node.className };
      if (style.rotate && style.rotate !== 'none' && style.rotate !== '0deg') {
        return { rotated: true, node: node.tagName + '.' + node.className };
      }
      node = node.parentElement;
    }
    return { rotated: false, node: '' };
  });

  return { canvasBox, workbenchBox, hubBox, rotation };
}

/**
 * 断言 HUD 布局：工作台胶囊与推理中枢胶囊同处画布**顶部状态条**（scene-status-hud，
 * `absolute right-3 top-2`），二者垂直居中对齐、横向相邻不重叠、不旋转、不越界。
 *
 * 2026-12-15 契约同步：旧版把工作台胶囊做在画布底部、按「底边对齐 + 下半区」断言；
 * 现设计已改为顶部单条状态条（起播/17s 后锚点恒定），断言须跟随实现，否则只是陈旧
 * 断言导致的假失败——见问题清单 P02。
 */
async function assertHudLayout(page: Page, scene: string) {
  const { canvasBox, workbenchBox, hubBox, rotation } = await readHudGeometry(page);

  expect(canvasBox, `[${scene}] 画布未渲染`).not.toBeNull();
  expect(workbenchBox, `[${scene}] 工作台胶囊不可见`).not.toBeNull();
  expect(hubBox, `[${scene}] 推理中枢胶囊不可见`).not.toBeNull();
  if (!canvasBox || !workbenchBox || !hubBox) return;

  const canvas = canvasBox as Box;
  const bench = workbenchBox as Box;
  const hub = hubBox as Box;

  expect(bench.x, `[${scene}] 工作台胶囊左溢出画布`).toBeGreaterThanOrEqual(canvas.x - 1);
  expect(bench.y, `[${scene}] 工作台胶囊上溢出画布`).toBeGreaterThanOrEqual(canvas.y - 1);
  expect(bench.x + bench.width, `[${scene}] 工作台胶囊右溢出画布`)
    .toBeLessThanOrEqual(canvas.x + canvas.width + 1);
  expect(bench.y + bench.height, `[${scene}] 工作台胶囊下溢出画布`)
    .toBeLessThanOrEqual(canvas.y + canvas.height + 1);

  // 顶部状态条用 items-center：两胶囊按垂直中心对齐（字号不同，底边不再强制相等）。
  const centerDelta = Math.abs((bench.y + bench.height / 2) - (hub.y + hub.height / 2));
  expect(centerDelta, `[${scene}] 工作台与中枢胶囊垂直中心未对齐（差 ${centerDelta}px）`)
    .toBeLessThanOrEqual(6);

  // 工作台在左、中枢在右，横向相邻不重叠（HUD 自左向右排列，中间仅一条分隔线）。
  expect(bench.x + bench.width, `[${scene}] 工作台胶囊与中枢胶囊重叠`)
    .toBeLessThanOrEqual(hub.x + 1);

  expect(bench.x + bench.width / 2, `[${scene}] 工作台胶囊不在画布右半区`)
    .toBeGreaterThan(canvas.x + canvas.width * 0.5);
  expect(bench.y + bench.height / 2, `[${scene}] 工作台胶囊不在画布上半区`)
    .toBeLessThan(canvas.y + canvas.height * 0.5);

  expect(rotation.rotated, `[${scene}] 工作台胶囊被旋转：${rotation.node}`).toBe(false);
}

test.use({ locale: 'zh-CN' });

test.describe('实时推理中枢大屏验收', () => {
  test.describe.configure({ timeout: 90_000 });

  test('单一「一人一桌一电脑」场景：HUD 位置恒定、无旋转', async ({ page }, testInfo) => {
    await preparePage(page);
    await installFakeHubSocket(page);
    await page.goto('/');

    const workbench = page.getByTestId('scene-workbench-open');
    await expect(workbench).toBeVisible({ timeout: 30_000 });
    await expect(workbench).toHaveAttribute('aria-expanded', 'false');

    // 首帧（总动画刚起播）
    await assertHudLayout(page, '起播');

    // 旧版 17s 后会切到房间场景并改变 HUD 锚点；新版单一场景，锚点必须保持不动。
    await page.waitForTimeout(17_000);
    await assertHudLayout(page, '17s 后');

    await testInfo.attach('single-desk-scene', {
      body: await page.screenshot(),
      contentType: 'image/png',
    });

    await workbench.click();
    await expect(page.getByTestId('scene-workbench-close')).toHaveAttribute('aria-expanded', 'true');
    await page.getByTestId('scene-workbench-close').click();
    await expect(page.getByTestId('scene-workbench-close')).toHaveAttribute('aria-expanded', 'false');
  });

  test('中枢登记全部路由接口，点击可打开对应前端路由', async ({ page }) => {
    await preparePage(page);
    await installFakeHubSocket(page);
    await page.goto('/');

    await page.getByTestId('scene-workbench-open').click();
    const matrix = page.getByTestId('scene-hub-route-matrix');
    await expect(matrix).toBeVisible({ timeout: 30_000 });
    await expect(matrix).toContainText('路由接口 · 中枢打通状态');

    // 18 条真实业务路由全部登记（导航 8 + 工具 10）；只数行，不含 matrix / refresh 容器
    await expect(matrix.locator('[data-hub-route-row]')).toHaveCount(18);
    await expect(page.getByTestId('scene-hub-route-sim')).toContainText('/api/v1/sim/account');

    // 点击「模拟交易」名称 → 前端路由真的跳转
    await page.getByTestId('scene-hub-route-sim').getByRole('button').first().click();
    await expect(page).toHaveURL(/\/sim$/, { timeout: 15_000 });
  });

  test('推理中枢握手成功后显示「在线」而不是「离线」', async ({ page }) => {
    await preparePage(page);
    await installFakeHubSocket(page);
    await page.goto('/');

    await expect(page.getByText(/推理中枢 · 在线/)).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText(/推理中枢 · 离线/)).toHaveCount(0);

    const frames = await page.evaluate(() => (
      (window as unknown as Record<string, string[]>).__dsaWsFrames ?? []
    ));
    expect(frames, '未发出 hello 握手帧').toContain('hello');
  });

  test('真实链路：推理中枢应在线（需 DSA_EXPECT_HUB_ONLINE=1）', async ({ page }) => {
    test.skip(
      process.env.DSA_EXPECT_HUB_ONLINE !== '1',
      '默认跳过真实链路；设置 DSA_EXPECT_HUB_ONLINE=1 并对已登录实例运行',
    );

    await page.addInitScript(() => {
      window.localStorage.setItem('dsa.uiLanguage', 'zh');
      window.localStorage.setItem('dsa_setup_wizard_dismissed', 'true');
      window.localStorage.setItem('dsa:web-device-notice-dismissed-at', String(Date.now()));
    });
    await page.goto('/');

    const hub = page.getByText(HUB_TEXT).first();
    await expect(hub).toBeVisible({ timeout: 30_000 });
    await expect(
      page.getByText(/推理中枢 · 在线/),
      '中枢停留在离线：检查 WebSocket 是否被 4401 鉴权拒绝、后端 /ws 是否可达、登录态是否有效',
    ).toBeVisible({ timeout: 25_000 });
  });
});
