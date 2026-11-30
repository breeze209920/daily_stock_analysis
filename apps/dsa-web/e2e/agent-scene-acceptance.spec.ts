import { expect, test, type Page } from '@playwright/test';

/**
 * 首页「Agent Skills · 实时推理中枢」大屏验收脚本。
 *
 * 对应两个问题：
 * 1. 「盯盘工作台」HUD 胶囊的**位置与旋转**：必须锚定在画布底部右侧、与「推理中枢」胶囊
 *    同一基线、互不重叠、完整落在画布内，且自身及祖先链上不得带任何旋转变换。
 * 2. 「推理中枢 · 离线」：WebSocket 握手成功后必须显示「在线」；默认用假 WebSocket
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
        if (message.type === 'subscribe_crawler') {
          window.setTimeout(() => this.emit({ type: 'crawler_subscribed', code: message.code }), 10);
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
        // matrix3d 的 m12/m13/m21/m23 等非对角项非零即为旋转/斜切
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

/** 断言「盯盘工作台」胶囊位于画布底部右侧、与中枢胶囊同基线、不重叠、不旋转。 */
async function assertHudLayout(page: Page, scene: string) {
  const { canvasBox, workbenchBox, hubBox, rotation } = await readHudGeometry(page);

  expect(canvasBox, `[${scene}] 画布未渲染`).not.toBeNull();
  expect(workbenchBox, `[${scene}] 工作台胶囊不可见`).not.toBeNull();
  expect(hubBox, `[${scene}] 推理中枢胶囊不可见`).not.toBeNull();
  if (!canvasBox || !workbenchBox || !hubBox) return;

  const canvas = canvasBox as Box;
  const bench = workbenchBox as Box;
  const hub = hubBox as Box;

  // 1) 完整落在画布内（允许 1px 舍入误差）
  expect(bench.x, `[${scene}] 工作台胶囊左溢出画布`).toBeGreaterThanOrEqual(canvas.x - 1);
  expect(bench.y, `[${scene}] 工作台胶囊上溢出画布`).toBeGreaterThanOrEqual(canvas.y - 1);
  expect(bench.x + bench.width, `[${scene}] 工作台胶囊右溢出画布`)
    .toBeLessThanOrEqual(canvas.x + canvas.width + 1);
  expect(bench.y + bench.height, `[${scene}] 工作台胶囊下溢出画布`)
    .toBeLessThanOrEqual(canvas.y + canvas.height + 1);

  // 2) 与「推理中枢」胶囊同一基线（都锚定 bottom-6.5%）
  const bottomDelta = Math.abs(
    (bench.y + bench.height) - (hub.y + hub.height),
  );
  expect(bottomDelta, `[${scene}] 工作台与中枢胶囊底边未对齐（差 ${bottomDelta}px）`)
    .toBeLessThanOrEqual(6);

  // 3) 工作台在中枢左侧且不重叠
  expect(bench.x + bench.width, `[${scene}] 工作台胶囊与中枢胶囊重叠`)
    .toBeLessThanOrEqual(hub.x + 1);

  // 4) 工作台位于画布右半区、下半区（用中心点判断；胶囊较宽，用左边缘会误报）
  expect(bench.x + bench.width / 2, `[${scene}] 工作台胶囊不在画布右半区`)
    .toBeGreaterThan(canvas.x + canvas.width * 0.5);
  expect(bench.y + bench.height / 2, `[${scene}] 工作台胶囊不在画布下半区`)
    .toBeGreaterThan(canvas.y + canvas.height * 0.5);

  // 5) 自身及祖先链无旋转 / 斜切
  expect(rotation.rotated, `[${scene}] 工作台胶囊被旋转：${rotation.node}`).toBe(false);
}

test.use({ locale: 'zh-CN' });

test.describe('实时推理中枢大屏验收', () => {
  test.describe.configure({ timeout: 90_000 });

  test('「盯盘工作台」胶囊：位置正确、无旋转（场景 A 与场景 B）', async ({ page }, testInfo) => {
    await preparePage(page);
    await installFakeHubSocket(page);
    await page.goto('/');

    const workbench = page.getByTestId('scene-workbench-open');
    await expect(workbench).toBeVisible({ timeout: 30_000 });
    await expect(workbench).toHaveAttribute('aria-expanded', 'false');

    // 场景 A（0–12s）
    await assertHudLayout(page, '场景 A');

    // 进入「一人一桌一电脑」场景 B（15.5–24s）：时钟从 6.2s 起播，约 17s 后落在场景 B。
    await page.waitForTimeout(17_000);
    await assertHudLayout(page, '场景 B');

    // 场景 B 截图作为人工复核证据
    await testInfo.attach('scene-b-hud', {
      body: await page.screenshot(),
      contentType: 'image/png',
    });

    // 展开 / 收起工作台仍可用
    await workbench.click();
    await expect(page.getByTestId('scene-workbench-close')).toHaveAttribute('aria-expanded', 'true');
    await page.getByTestId('scene-workbench-close').click();
    await expect(page.getByTestId('scene-workbench-close')).toHaveAttribute('aria-expanded', 'false');
  });

  test('推理中枢握手成功后显示「在线」而不是「离线」', async ({ page }) => {
    await preparePage(page);
    await installFakeHubSocket(page);
    await page.goto('/');

    // 假 WebSocket 会依次推送 connected / hello_ack，中枢应从「连接中/握手中」收敛到「在线」。
    await expect(page.getByText(/推理中枢 · 在线/)).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText(/推理中枢 · 离线/)).toHaveCount(0);

    // 握手帧已实际发出：hello 必须出现在出站帧序列里。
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
