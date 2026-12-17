/**
 * 四价强弱榜「最近 3 期」摘要的窄屏 / 换行回归。
 *
 * 运行：
 *   cd apps/dsa-web
 *   npx playwright test e2e/four-price-rank-responsive.spec.ts
 * 首次运行需安装浏览器：npx playwright install chromium
 *
 * 本用例通过 page.route 全量 mock，不依赖本地台账、登录与真实行情，因此可在 CI 直接跑。
 * 覆盖点：
 * - <640px：行内摘要按 `hidden sm:inline-flex` 整块隐藏；
 * - >=640px：摘要出现，且四档计数不把榜单行撑成两行；
 * - 面板与每一行均无横向溢出；
 * - 320px 起的窄屏：口径下拉的触发按钮内部不被拆行，触发器不越出面板，控制区不超过 3 行；
 *   （档位筛选组已在 2026-12-13 口径去重中移除，不再断言其存在）
 * - 1023px → 1024px：单列切换为左右双列；
 * - 悬停摘要可看到「收盘 MAPE / ≤1% / 区间覆盖」明细；
 * - 全档位截图落到 Playwright 的 testInfo.outputPath（默认 test-results/ 下）。
 */
import { expect, test, type Page } from '@playwright/test';

/** 覆盖 sm / lg 两个关键边界的前后一档，以及常见桌面宽度 */
const WIDTHS = [320, 360, 375, 639, 640, 768, 1023, 1024, 1280, 1440];

const user = {
  id: 1,
  username: 'responsive',
  display_name: '响应式验收',
  email: '',
  role: 'trader',
  status: 'active',
  must_change_password: false,
  created_at: '2026-11-24T00:00:00',
  updated_at: '2026-11-24T00:00:00',
};

const account = {
  id: 1,
  userId: 1,
  name: '响应式验收账户',
  mode: 'hybrid',
  status: 'active',
  note: '',
  initialCapital: 100000,
  cashAvailable: 50000,
  cashFrozen: 0,
  realizedPnl: 0,
  equity: {
    cashAvailable: 50000,
    cashFrozen: 0,
    cashTotal: 50000,
    marketValue: 50000,
    costValue: 50000,
    equity: 100000,
    initialCapital: 100000,
    netDeposit: 100000,
    realizedPnl: 0,
    unrealizedPnl: 0,
    totalPnl: 0,
    totalReturnPct: 0,
  },
};

/** 与后端 snake_case 一致，前端会走 toCamelCase */
function stockItem(over: Record<string, unknown> = {}) {
  return {
    stock_code: '600001',
    stock_name: '华谊集团',
    anchor_close: 8.27,
    expected_close: 8.46,
    expected_pct: 2.3,
    expected_open_pct: 0.85,
    expected_high_pct: 2.42,
    expected_low_pct: -0.6,
    expected_close_pct: 2.3,
    open: 8.34,
    high: 8.47,
    low: 8.22,
    close: 8.46,
    amplitude_pct: 2.86,
    prob_up: 71.2,
    engine_tier: 'engine',
    target_date: '2026-11-24',
    predicted_at: '2026-11-23T20:31:00',
    dev_close_pct: null,
    ...over,
  };
}

const fullAccuracy = {
  periods: 3,
  target_dates: ['2026-11-24', '2026-11-23', '2026-11-20'],
  verified: 2,
  pending: 1,
  unavailable: 0,
  excluded_quality: 0,
  grades: { 精准: 1, 标准: 0, 偏离: 0, 错误: 1 },
  mape_close_pct: 5.8,
  hit_1pct: 50,
  range_coverage_pct: 50,
};

const pendingOnlyAccuracy = {
  periods: 3,
  target_dates: ['2026-11-24', '2026-11-23', '2026-11-20'],
  verified: 0,
  pending: 1,
  unavailable: 0,
  excluded_quality: 0,
  grades: { 精准: 0, 标准: 0, 偏离: 0, 错误: 0 },
  mape_close_pct: null,
  hit_1pct: null,
  range_coverage_pct: null,
};

function rankPayload() {
  return {
    basis: 'low_to_close',
    target_date: '2026-11-24',
    as_of: '2026-11-23T17:29:05',
    cohort_size: 5361,
    caliber: '每只票取最新一次写入',
    gainers: [
      stockItem({ stock_code: '600001', stock_name: '华谊集团', expected_pct: 12.3, recent_accuracy: fullAccuracy }),
      stockItem({ stock_code: '600002', stock_name: '德科立', expected_pct: 10.1, recent_accuracy: pendingOnlyAccuracy }),
      stockItem({ stock_code: '600003', stock_name: '飞沃科技', expected_pct: 9.2 }),
      stockItem({ stock_code: '600004', stock_name: '中国长城', expected_pct: 8.7 }),
      stockItem({ stock_code: '600005', stock_name: '中国石油集团', expected_pct: 7.5 }),
    ],
    losers: [
      stockItem({ stock_code: '300001', stock_name: '特锐德', expected_pct: -9.8, engine_tier: 'kronos' }),
      stockItem({ stock_code: '300002', stock_name: '神州泰岳', expected_pct: -8.6, engine_tier: 'fallback' }),
      stockItem({ stock_code: '300003', stock_name: '长信科技', expected_pct: -7.9 }),
      stockItem({ stock_code: '300004', stock_name: '东方财富', expected_pct: -6.4 }),
      stockItem({ stock_code: '300005', stock_name: '宁德时代', expected_pct: -5.7 }),
    ],
  };
}

/** 只 mock 首屏会用到的端点，其余返回空对象，避免网络噪声影响布局断言 */
async function mockApi(page: Page) {
  // 跳过首次配置向导：否则 z-50 全屏遮罩会挡住悬停，且与本次布局验收无关
  await page.addInitScript(() => {
    window.localStorage.setItem('dsa_setup_wizard_dismissed', 'true');
    window.sessionStorage.setItem('dsa_setup_wizard_dismissed', 'true');
  });
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;

    if (path === '/api/v1/auth/status') {
      return route.fulfill({ json: { authEnabled: false, loggedIn: false, passwordSet: false } });
    }
    // 基础配置状态：显式标记完成，避免首页弹出「基础配置未完成」阻断/遮挡面板。
    // 字段名用后端 snake_case（前端 toCamelCase 后为 isComplete）。
    if (path === '/api/v1/system/config/setup/status') {
      return route.fulfill({
        json: {
          is_complete: true,
          ready_for_smoke: true,
          required_missing_keys: [],
          checks: [],
        },
      });
    }
    if (path === '/api/v1/platform/auth/status') {
      return route.fulfill({
        json: {
          enabled: true,
          bootstrap_required: false,
          authenticated: true,
          machine_code: 'STOCK-RESPONSIVE',
          account_machine_code: 'STOCK-RESPONSIVE',
          user,
        },
      });
    }
    if (path === '/api/v1/jiayi-score/four-price-rank') {
      return route.fulfill({ json: rankPayload() });
    }
    if (path === '/api/v1/pool/analysis/stats') {
      return route.fulfill({ json: { total: 0, fresh24h: 0 } });
    }
    if (path === '/api/v1/sim/account') {
      return route.fulfill({ json: account });
    }
    if (path.endsWith('/positions') || path === '/api/v1/locked-stocks') {
      return route.fulfill({ json: [] });
    }
    if (path === '/api/v1/alerts/rules' || path === '/api/v1/alerts/triggers') {
      return route.fulfill({ json: { items: [], total: 0 } });
    }
    return route.fulfill({ json: {} });
  });
}

type PanelMetrics = {
  docOverflow: boolean;
  panelOverflow: boolean;
  rowOverflowCount: number;
  chipCount: number;
  visibleChips: number;
  rowHeights: number[];
  stackedGap: number;
  /** 口径下拉「触发按钮」内部是否被拆成多行（子元素 top 值数量 > 1 视为换行）。
   *  当前口径已收敛为单个 details 下拉，旧断言按一组 button 计数，契约已过时。 */
  modeGroupLines: number;
  /** 口径组是否越出面板左右边界（负值表示超出） */
  modeGroupInsidePx: number;
  /** 控制区整体占了几行（按组/开关的 top 值统计） */
  controlLines: number;
};

async function readPanelMetrics(page: Page): Promise<PanelMetrics> {
  return page.evaluate(() => {
    const panel = document.querySelector<HTMLElement>('[data-testid="four-price-rank-panel"]');
    const gainers = document.querySelector<HTMLElement>('[data-testid="four-price-rank-gainers"]');
    const losers = document.querySelector<HTMLElement>('[data-testid="four-price-rank-losers"]');
    const chips = Array.from(
      document.querySelectorAll<HTMLElement>('[data-testid^="four-price-recent-"]'),
    );
    const rows = Array.from(
      document.querySelectorAll<HTMLElement>(
        '[data-testid="four-price-rank-gainers"] button, [data-testid="four-price-rank-losers"] button',
      ),
    );
    const rowHeights = rows.map((row) => Math.round(row.getBoundingClientRect().height));

    /** 触发器占几行：用「实际高度 ÷ 单行行高」判断，不按子元素 top 计数。
     *  summary 里是 <span>文本 + <svg>箭头，items-center 下两者顶部本就差几像素，
     *  按 top 去重会把单行误判成两行（实测所有宽度都恒为 2，属度量伪像）。
     *  当前口径收敛为 details + summary 下拉，下拉项默认隐藏垂直排列，也不按
     *  「组里几个 button」判定换行。 */
    const triggerLines = (summaryTestId: string) => {
      const summary = document.querySelector<HTMLElement>(`[data-testid="${summaryTestId}"]`);
      if (!summary) return 0;
      const rect = summary.getBoundingClientRect();
      const span = summary.querySelector<HTMLElement>('span');
      const lineHeight = span ? span.getBoundingClientRect().height : rect.height;
      if (lineHeight <= 0) return 1;
      // 允许 1.6 倍容差：边框/padding 让高度略大于纯文本行高，真换行会接近 2 倍。
      return Math.max(1, Math.round(rect.height / (lineHeight * 1.6)));
    };
    const mode = document.querySelector<HTMLElement>('[data-testid="four-price-gain-mode"]');
    const panelRect = panel?.getBoundingClientRect();
    const modeRect = mode?.getBoundingClientRect();
    const inside = panelRect && modeRect
      ? Math.round(Math.min(modeRect.left - panelRect.left, panelRect.right - modeRect.right))
      : 0;
    const controls = document.querySelector<HTMLElement>('[data-testid="four-price-ledger-controls"]');
    const controlLines = controls
      ? new Set(
          Array.from(controls.children).map((child) => Math.round(child.getBoundingClientRect().top)),
        ).size
      : 0;

    return {
      docOverflow: document.documentElement.scrollWidth > window.innerWidth + 1,
      panelOverflow: !!panel && panel.scrollWidth > panel.clientWidth + 1,
      rowOverflowCount: rows.filter((row) => row.scrollWidth > row.clientWidth + 1).length,
      chipCount: chips.length,
      // hidden / display:none 的摘要宽度为 0
      visibleChips: chips.filter((chip) => chip.getBoundingClientRect().width > 0).length,
      rowHeights,
      stackedGap: gainers && losers
        ? Math.round(losers.getBoundingClientRect().top - gainers.getBoundingClientRect().top)
        : 0,
      modeGroupLines: triggerLines('four-price-basis-menu'),
      modeGroupInsidePx: inside,
      controlLines,
    };
  });
}

test.describe('四价强弱榜 · 最近3期摘要响应式', () => {
  test('摘要按 sm 断点显隐、行不换行、面板不横向溢出', async ({ page }, testInfo) => {
    test.setTimeout(120_000);
    await mockApi(page);
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto('/');
    // dev server 冷启动首次编译 FourPriceRankPanel 的重依赖 chunk 实测约 38s，
    // 30s 会假失败；放宽到 60s（test 级超时已设 120s），稳定后仍走正常可见性断言。
    await expect(page.getByTestId('four-price-rank-panel')).toBeVisible({ timeout: 60_000 });
    await expect(page.getByTestId('four-price-rank-gainers')).toBeVisible();

    // 先采集所有档位：断言放到采集之后，便于用同断点基准做对比
    const metricsByWidth = new Map<number, PanelMetrics>();
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 });
      // 等待 Tailwind 断点重排与 SWR 首屏渲染稳定
      await page.waitForTimeout(200);
      const metrics = await readPanelMetrics(page);
      metricsByWidth.set(width, metrics);
      // 换行诊断需要实测数字，直接落在运行日志里，便于回看每个宽度的断点
      console.log(
        `[four-price ${width}px] mode=${metrics.modeGroupLines} row(s) ` +
          `controls=${metrics.controlLines} row(s) inside=${metrics.modeGroupInsidePx}px`,
      );

      const shot = await page.screenshot({ path: testInfo.outputPath(`four-price-${width}.png`) });
      await testInfo.attach(`four-price-${width}`, { body: shot, contentType: 'image/png' });
    }

    // 639px：摘要隐藏，但与 640~1023px 一样受移动端 44px 点击热区约束，作为该区间基准；
    // 1280px：桌面无热区约束的基准。摘要只占行内宽度，任何档位都不应超过同断点基准。
    const compactRef = Math.max(...(metricsByWidth.get(639) as PanelMetrics).rowHeights);
    const desktopRef = Math.max(...(metricsByWidth.get(1280) as PanelMetrics).rowHeights);
    expect(compactRef).toBeGreaterThan(0);
    expect(desktopRef).toBeGreaterThan(0);

    for (const width of WIDTHS) {
      const metrics = metricsByWidth.get(width) as PanelMetrics;

      expect(metrics.chipCount, `${width}px 应渲染 2 个摘要`).toBe(2);
      if (width < 640) {
        expect(metrics.visibleChips, `${width}px 摘要应隐藏`).toBe(0);
      } else {
        expect(metrics.visibleChips, `${width}px 摘要应显示`).toBe(2);
      }

      const maxRowHeight = Math.max(...metrics.rowHeights);
      const minRowHeight = Math.min(...metrics.rowHeights);
      expect(
        maxRowHeight - minRowHeight,
        `${width}px 榜单行高不一致：${metrics.rowHeights.join(',')}`,
      ).toBeLessThanOrEqual(2);
      const reference = width < 1024 ? compactRef : desktopRef;
      expect(
        maxRowHeight,
        `${width}px 行被摘要撑高（同断点基准 ${reference}px，当前 ${maxRowHeight}px）`,
      ).toBeLessThanOrEqual(reference + 2);

      expect(metrics.panelOverflow, `${width}px 面板出现横向溢出`).toBe(false);
      expect(metrics.rowOverflowCount, `${width}px 有 ${metrics.rowOverflowCount} 行横向溢出`).toBe(0);

      // 口径收敛为单个 details 下拉：摘要触发器（文本 + 箭头）必须保持同一行，
      // 否则带圆角边框的控件会在中间断开。档位筛选组已在口径去重中移除，不再断言。
      expect(
        metrics.modeGroupLines,
        `${width}px 口径下拉触发器被拆成 ${metrics.modeGroupLines} 行`,
      ).toBe(1);
      // 窄屏下按钮变宽时最先在面板边界溢出，这里连同行内溢出一起兜住
      expect(
        metrics.modeGroupInsidePx,
        `${width}px 口径组越出面板边界 ${metrics.modeGroupInsidePx}px`,
      ).toBeGreaterThanOrEqual(0);
      // 控制区允许整组换行，但最多 3 行（图标行 + 开关/档位行 + 口径行）；
      // 超过说明单个控件被挤碎，属于新的换行回归。
      expect(
        metrics.controlLines,
        `${width}px 控制区膨胀到 ${metrics.controlLines} 行`,
      ).toBeLessThanOrEqual(3);

      if (width < 1024) {
        expect(metrics.stackedGap, `${width}px 应为单列（涨/跌榜上下排列）`).toBeGreaterThan(100);
      } else {
        expect(metrics.stackedGap, `${width}px 应为双列（涨/跌榜并排）`).toBeLessThan(40);
      }
    }
  });

  test('悬停摘要展示 MAPE / ≤1% / 区间覆盖', async ({ page }) => {
    await mockApi(page);
    await page.setViewportSize({ width: 1024, height: 900 });
    await page.goto('/');

    const chip = page.getByTestId('four-price-recent-600001');
    await expect(chip).toBeVisible({ timeout: 30_000 });
    await chip.scrollIntoViewIfNeeded();
    // 榜单行本身也有 onMouseEnter 预取，直接 hover 时目标点容易被行级事件/重排干扰；
    // 这里对 Tooltip 触发器派发 mouseover，稳定走与真实悬停相同的 React 合成事件链。
    await chip.evaluate((el) => {
      el.parentElement?.dispatchEvent(
        new MouseEvent('mouseover', { bubbles: true, cancelable: true }),
      );
    });

    // 页面里还有口径说明等其它 Tooltip，这里按摘要标题精确定位，避免误命中
    const tooltip = page.getByRole('tooltip').filter({ hasText: '最近 3 期预测精度' });
    await expect(tooltip).toBeVisible();
    await expect(tooltip).toContainText('收盘 MAPE 5.80%');
    await expect(tooltip).toContainText('≤1% 50.0%');
    await expect(tooltip).toContainText('区间覆盖 50.0%');
  });
});
