import { expect, test, type Page } from '@playwright/test';

const MIN_TARGET_PX = 44;
/**
 * 页面渲染出真实内容的最低控件数：低于它说明只扫到了加载态，结果不可信。
 *
 * 移动端底部浮动行并入页眉「更多」后，单页可见控件数整体减少约 4 个，
 * 窄屏空态页（关注 / 持仓、预警）只剩 3 个，因此下限取 3；
 * 加载态页面通常只有 0-1 个控件，仍能被这条断言拦住。
 */
const MIN_SCANNED_TARGETS = 3;

/**
 * 本用例只验证「布局与热区」，不验证业务链路，因此不依赖后端与许可证。
 *
 * 真实链路需要「已激活机器 + 平台账号」，CI 与本地都无法保证；这里沿用
 * `prediction-monitor.spec.ts` 的做法，用 `page.route` 把 API 全部拦掉，
 * 让应用壳在移动端真实渲染出来。
 */
async function mockShellApi(page: Page) {
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;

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
        json: { isComplete: true, readyForSmoke: true, requiredMissingKeys: [], nextStepKey: null, checks: [] },
      });
    }
    if (path === '/api/v1/analysis/tasks/stream') {
      return route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' });
    }
    return route.fulfill({ json: {} });
  });
}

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
  /** 实际参与判定的控件数量：过小说明页面没渲染出真实内容，扫描就是假通过 */
  checkedTargets: number;
};

async function openMobileShell(page: Page, path: string) {
  await page.addInitScript(() => {
    window.localStorage.setItem('dsa.uiLanguage', 'zh');
    window.localStorage.setItem('dsa_setup_wizard_dismissed', 'true');
    // 「请使用电脑浏览器访问」首用提示会在移动端盖住底栏，先标记为已关闭
    window.localStorage.setItem(
      'dsa:web-device-notice-dismissed-at',
      String(Date.now())
    );
  });
  await mockShellApi(page);
  await page.goto(path);
  await page.waitForLoadState('domcontentloaded');
}

/**
 * 等应用壳真正挂载后再扫描。
 *
 * 只等 domcontentloaded 会命中加载态：此时底栏已渲染、业务内容还没出来，
 * 扫描会「假通过」。这里用两个信号：移动端固定底栏出现（壳挂载）、
 * 可点击控件数量达到 minTargets（业务内容已渲染）。
 */
async function waitForAppShell(page: Page, minTargets: number) {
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

  await page.waitForFunction(
    (min) => document.querySelectorAll('button, [role="button"]').length >= min,
    minTargets,
    { timeout: 20_000 }
  );

  await page
    .waitForFunction(() => document.querySelectorAll('.animate-pulse').length === 0, null, {
      timeout: 15_000,
    })
    .catch(() => undefined);

  // 浮层入场动画会带 scale，动画期间量到的尺寸偏小；等有限次动画收尾再扫描。
  // 无限循环动画（骨架 pulse、状态呼吸灯）不计入，否则会一直等到超时。
  await page
    .waitForFunction(
      () =>
        document
          .getAnimations()
          .filter(
            (animation) =>
              animation.playState === 'running' &&
              animation.effect?.getTiming().iterations !== Infinity
          ).length === 0,
      null,
      { timeout: 10_000 }
    )
    .catch(() => undefined);
}

/**
 * 扫描当前视口内的可点击控件，产出过小控件与横向溢出。
 *
 * 页面内容是异步加载的：壳已挂载、控件总数也够了，但某次扫描仍可能命中
 * 列表重渲染 / 空态切换的瞬间，只扫到极少数控件。这种抖动会变成「偶发假失败」，
 * 因此控件数不足时重试，把不稳定因素收敛在扫描环节，而不是放宽断言。
 */
async function scanTargets(page: Page): Promise<TargetScanResult> {
  const scan = () =>
    page.evaluate((minPx: number): TargetScanResult => {
      const smallTargets: string[] = [];
      // 触控目标不只有 button：导航是 <a>，下拉与勾选是原生表单控件，
      // 只看 button 会漏掉大面积的可点区域（预警页曾因此只扫到 2 个控件）。
      const candidates = Array.from(
        document.querySelectorAll<HTMLElement>(
          [
            'button',
            'a[href]',
            'select',
            'input:not([type="hidden"])',
            'textarea',
            '[role="button"]',
            '[role="link"]',
            '[role="tab"]',
            '[role="switch"]',
            '[role="checkbox"]',
            '[role="menuitem"]',
          ].join(',')
        )
      );
      let checkedTargets = 0;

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

        checkedTargets += 1;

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
        checkedTargets,
      };
    }, MIN_TARGET_PX);

  let result = await scan();
  for (let attempt = 0; attempt < 2 && result.checkedTargets < MIN_SCANNED_TARGETS; attempt += 1) {
    await page.waitForTimeout(1000);
    result = await scan();
  }
  return result;
}

test.describe('mobile tap targets', () => {
  for (const route of MOBILE_ROUTES) {
    test(`${route.name}：可点击控件 ≥ ${MIN_TARGET_PX}px 且无横向溢出`, async ({ page }) => {
      await openMobileShell(page, route.path);
      await expect(page.locator('body')).toBeVisible();
      await waitForAppShell(page, MIN_SCANNED_TARGETS);

      const result = await scanTargets(page);

      expect(
        result.checkedTargets,
        `${route.name} 只扫描到 ${result.checkedTargets} 个控件，页面未渲染真实内容`
      ).toBeGreaterThanOrEqual(MIN_SCANNED_TARGETS);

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
    await openMobileShell(page, '/');
    await expect(page.locator('body')).toBeVisible();
    await waitForAppShell(page, MIN_SCANNED_TARGETS);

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
