import { expect, test, type Page } from '@playwright/test';

const smokePassword = process.env.DSA_WEB_SMOKE_PASSWORD;
const MIN_TARGET_PX = 44;

test.skip(!smokePassword, 'Set DSA_WEB_SMOKE_PASSWORD to run mobile tap-target checks.');

/**
 * 移动端冒烟覆盖页：只挑高频页面，避免把一次扫描拖成全站回归。
 * 页面切换由 Shell 的移动底栏承担，路由与桌面端完全一致。
 */
const MOBILE_ROUTES = [
  { name: '首页', path: '/' },
  { name: '选股', path: '/screening' },
  { name: '关注 / 持仓', path: '/portfolio' },
  { name: '预警', path: '/alerts' },
  { name: '工具', path: '/tools' },
  { name: '设置', path: '/settings' },
];

type TargetScanResult = {
  /** 小于 MIN_TARGET_PX 的可点击控件描述，最多保留 20 条 */
  smallTargets: string[];
  /** 文档横向溢出像素数（>1 视为布局错乱） */
  horizontalOverflowPx: number;
};

async function login(page: Page) {
  await page.goto('/login');
  await page.waitForLoadState('domcontentloaded');

  const passwordInput = page.locator('#password');
  if (!(await passwordInput.isVisible({ timeout: 2_000 }).catch(() => false))) {
    // 已登录（会话复用）或后端关闭鉴权时直接返回
    return;
  }

  await passwordInput.fill(smokePassword!);
  await page.getByRole('button', { name: /授权进入工作台|完成设置并登录/ }).click();
  await page.waitForLoadState('domcontentloaded');
}

/**
 * 等应用壳真正挂载后再扫描。
 *
 * 只等 domcontentloaded 会命中骨架屏：骨架里几乎没有 button，热区扫描会「假通过」，
 * 底栏也还没渲染。这里以「移动端固定底栏出现」作为壳挂载信号，再等骨架块
 * （animate-pulse）退场，避免把占位块当成真实控件统计。
 */
async function waitForAppShell(page: Page) {
  await page.waitForFunction(() => {
    const bottomNav = Array.from(document.querySelectorAll('nav')).find((el) => {
      const style = window.getComputedStyle(el);
      const rect = el.getBoundingClientRect();
      return (
        style.position === 'fixed' &&
        rect.width > 200 &&
        rect.height > 0 &&
        rect.bottom >= window.innerHeight - 2
      );
    });
    return Boolean(bottomNav);
  }, null, { timeout: 20_000 });

  await page
    .waitForFunction(() => document.querySelectorAll('.animate-pulse').length === 0, null, {
      timeout: 15_000,
    })
    .catch(() => undefined);
}

test.describe('mobile tap targets', () => {
  test.beforeEach(async ({ page }) => {
    await login(page);
  });

  for (const route of MOBILE_ROUTES) {
    test(`${route.name}：可点击控件 ≥ ${MIN_TARGET_PX}px 且无横向溢出`, async ({ page }) => {
      await page.goto(route.path);
      await page.waitForLoadState('domcontentloaded');
      await expect(page.locator('body')).toBeVisible();
      await waitForAppShell(page);

      const result = await page.evaluate((minPx: number): TargetScanResult => {
        const smallTargets: string[] = [];
        const candidates = Array.from(
          document.querySelectorAll<HTMLElement>('button, [role="button"]')
        );

        for (const el of candidates) {
          // data-compact 是移动端热区的显式豁免，由交付说明逐条登记
          if (el.hasAttribute('data-compact') || el.closest('[data-compact]')) continue;

          const style = window.getComputedStyle(el);
          if (
            style.display === 'none' ||
            style.visibility === 'hidden' ||
            style.pointerEvents === 'none'
          ) {
            continue;
          }

          const rect = el.getBoundingClientRect();
          if (rect.width <= 0 || rect.height <= 0) continue;
          // 视口外的元素不参与判定，避免长页面滚动位置造成误报
          if (rect.bottom < 0 || rect.top > window.innerHeight) continue;

          if (rect.height < minPx || rect.width < minPx) {
            const label =
              el.getAttribute('aria-label') ||
              el.textContent?.trim().slice(0, 24) ||
              el.tagName.toLowerCase();
            const classes = String(el.className).slice(0, 60);
            smallTargets.push(
              `${label} (${Math.round(rect.width)}x${Math.round(rect.height)}) @ ${classes}`
            );
          }
        }

        const doc = document.documentElement;
        return {
          smallTargets: smallTargets.slice(0, 20),
          horizontalOverflowPx: Math.max(0, doc.scrollWidth - doc.clientWidth),
        };
      }, MIN_TARGET_PX);

      expect(
        result.smallTargets,
        `${route.name} 存在小于 ${MIN_TARGET_PX}px 的可点击控件`
      ).toEqual([]);
      expect(
        result.horizontalOverflowPx,
        `${route.name} 出现横向溢出（${result.horizontalOverflowPx}px）`
      ).toBeLessThanOrEqual(1);
    });
  }

  /**
   * 固定层遮挡：底栏是 `position: fixed`，主滚动区必须预留等高的底部留白，
   * 否则页面最后一行内容会被永久压在底栏下面、点不到也看不全。
   */
  test('底部导航不遮挡主内容（main 底部留白 ≥ 底栏高度）', async ({ page }) => {
    await page.goto('/');
    await page.waitForLoadState('domcontentloaded');
    await expect(page.locator('body')).toBeVisible();
    await waitForAppShell(page);

    const result = await page.evaluate(() => {
      const bottomNav = Array.from(document.querySelectorAll<HTMLElement>('nav')).find((el) => {
        const style = window.getComputedStyle(el);
        const rect = el.getBoundingClientRect();
        return (
          style.position === 'fixed' &&
          style.display !== 'none' &&
          rect.width > 200 &&
          rect.height > 0 &&
          rect.bottom >= window.innerHeight - 2
        );
      });
      const main = document.querySelector<HTMLElement>('main');
      return {
        bottomNavHeight: bottomNav ? Math.round(bottomNav.getBoundingClientRect().height) : 0,
        mainPaddingBottom: main
          ? Math.round(Number.parseFloat(window.getComputedStyle(main).paddingBottom) || 0)
          : -1,
      };
    });

    expect(result.bottomNavHeight, '移动端底栏未渲染').toBeGreaterThan(0);
    expect(
      result.mainPaddingBottom,
      `主滚动区底部留白 ${result.mainPaddingBottom}px < 底栏 ${result.bottomNavHeight}px，末条内容会被遮挡`
    ).toBeGreaterThanOrEqual(result.bottomNavHeight - 1);
  });
});
