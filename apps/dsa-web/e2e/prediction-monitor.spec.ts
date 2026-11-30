import { expect, test, type Page } from '@playwright/test';

/**
 * E2E：甲乙分析品牌重命名 + 「入监控」按钮。
 *
 * 覆盖本轮 UI 变更：
 * 1. 预测面板标题由「Kronos」改为「甲乙分析」（含全屏标题）
 * 2. 预测面板「+加T / 已加T」改为「+入监控 / 已加监控」
 * 3. 报告头部新增「+ 入监控 / 已监控」按钮
 * 4. 两处按钮共享 t0Store 状态并持久化到 localStorage
 *
 * 全部通过 page.route 拦截网络，无需后端即可运行。
 */

const STOCK_CODE = '600519';

const HISTORY_ITEM = {
  id: 1,
  query_id: 'e2e-detailed-1',
  stock_code: STOCK_CODE,
  stock_name: '贵州茅台',
  report_type: 'detailed',
  sentiment_score: 78,
  operation_advice: '持有',
  created_at: '2026-09-25T10:00:00',
};

const REPORT_DETAIL = {
  meta: {
    id: 1,
    query_id: 'e2e-detailed-1',
    stock_code: STOCK_CODE,
    stock_name: '贵州茅台',
    report_type: 'detailed',
    report_language: 'zh',
    created_at: '2026-09-25T10:00:00',
    current_price: 1680.5,
    change_pct: 1.25,
  },
  summary: {
    analysis_summary: 'E2E 摘要：甲乙分析引擎输出',
    operation_advice: '持有',
    trend_prediction: '震荡偏多',
    sentiment_score: 78,
  },
  strategy: {
    ideal_buy: '1650',
    stop_loss: '1600',
    take_profit: '1800',
  },
  details: {},
};

const SETUP_STATUS = {
  isComplete: true,
  readyForSmoke: true,
  requiredMissingKeys: [],
  nextStepKey: null,
  checks: [],
};

function buildHistoryBars() {
  const bars = [];
  for (let i = 0; i < 12; i += 1) {
    const day = String(10 + i).padStart(2, '0');
    const close = 1650 + i * 3;
    bars.push({
      date: `2026-09-${day}`,
      open: close - 4,
      high: close + 8,
      low: close - 8,
      close,
      volume: 120000 + i * 1000,
    });
  }
  return bars;
}

function buildPredictedBars() {
  return [0, 1, 2].map((i) => {
    const close = 1690 + i * 10;
    return {
      date: `2026-09-${String(25 + i).padStart(2, '0')}`,
      open: close - 5,
      high: close + 10,
      low: close - 10,
      close,
      volume: 110000,
      prob_up: 0.6,
    };
  });
}

const FORECAST_RESPONSE = {
  success: true,
  stock_code: STOCK_CODE,
  stock_name: '贵州茅台',
  model_type: 'kronos-mini',
  historical_data: buildHistoryBars(),
  predicted_data: buildPredictedBars(),
  summary: {
    last_close: 1680.5,
    pred_final_close: 1720,
    pred_change_pct: 2.35,
    pred_max_close: 1735,
    pred_min_close: 1660,
    up_days: 2,
    down_days: 1,
    up_ratio: 66.7,
    next_day_open: 1685,
    next_day_high: 1710,
    next_day_low: 1670,
    next_day_close: 1700,
    next_day_change_pct: 1.16,
    next_day_prob_up: 0.62,
    next_day_direction: 'up',
    next_day_confidence: 0.6,
    next_day_action: 'buy',
    next_day_action_label: '逢低买入',
    next_day_action_reason: '趋势偏多',
    next_day_range_low: 1660,
    next_day_range_high: 1735,
  },
  engine_tier: 'kronos',
  as_of_date: '2026-09-24',
  generated_at: '2026-09-25T10:00:00',
  next_trading_date: '2026-09-25',
};

async function mockDashboardApi(page: Page) {
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();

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
      return route.fulfill({ json: SETUP_STATUS });
    }
    if (path === '/api/v1/analysis/tasks/stream') {
      return route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' });
    }
    if (path === '/api/v1/history' && method === 'GET') {
      if (url.searchParams.get('report_type') === 'market_review') {
        return route.fulfill({ json: { total: 0, page: 1, limit: 20, items: [] } });
      }
      return route.fulfill({ json: { total: 1, page: 1, limit: 20, items: [HISTORY_ITEM] } });
    }
    if (path === '/api/v1/history/1' && method === 'GET') {
      return route.fulfill({ json: REPORT_DETAIL });
    }
    if (path === '/api/v1/history/1/news') {
      return route.fulfill({ json: { total: 0, items: [] } });
    }
    if (path === '/api/v1/history/stocks') {
      return route.fulfill({ json: { total: 0, items: [] } });
    }
    if (path === '/api/v1/analysis/forecast') {
      return route.fulfill({ json: FORECAST_RESPONSE });
    }
    // 多周期 K 线：预测面板挂载时会读缓存，缺少 periods 会直接打断渲染
    if (path.startsWith('/api/v1/kline/')) {
      return route.fulfill({ json: { periods: [{ period: 'day', bars: [] }] } });
    }

    return route.fulfill({ json: {} });
  });
}

async function openReportPage(page: Page) {
  await page.addInitScript(() => {
    window.localStorage.setItem('dsa.uiLanguage', 'zh');
    window.localStorage.setItem('dsa_setup_wizard_dismissed', 'true');
    // 关闭「请使用电脑浏览器访问」首用提示，避免遮罩拦截点击
    window.localStorage.setItem('dsa:web-device-notice-dismissed-at', String(Date.now()));
  });
  await mockDashboardApi(page);
  await page.goto('/');
  await page.waitForLoadState('domcontentloaded');
  // 自动选中首条历史记录并渲染预测面板标题
  await expect(page.getByText('甲乙分析 · 个股研判与 3 日 K 线预测')).toBeVisible({ timeout: 30_000 });
}

test.use({ locale: 'zh-CN' });

test.describe('甲乙分析重命名 + 入监控按钮', () => {
  // 首次访问需要等待首页与预测面板的懒加载分包编译完成
  test.describe.configure({ timeout: 60_000 });

  test('预测面板与报告头部均展示新的品牌名和入监控入口', async ({ page }, testInfo) => {
    await openReportPage(page);

    // 1. 重命名后的预测面板标题（默认 3 日）
    await expect(page.getByText('甲乙分析 · 个股研判与 3 日 K 线预测')).toBeVisible();
    await expect(page.getByText('Kronos · 个股研判与 3 日 K 线预测')).toHaveCount(0);

    // 2. 预测面板「+入监控」按钮
    await expect(page.getByRole('button', { name: '+入监控', exact: true })).toBeVisible();

    // 3. 历史趋势抽屉内的「做T盯盘」按钮（通过 aria-label 精确定位）
    await page.getByRole('button', { name: '历史趋势' }).click();
    const headerMonitor = page.getByRole('button', { name: '做T盯盘', exact: true });
    await expect(headerMonitor).toBeVisible();
    await expect(headerMonitor).toHaveAttribute('aria-pressed', 'false');

    await testInfo.attach('prediction-monitor-entry', {
      body: await page.screenshot({ fullPage: true }),
      contentType: 'image/png',
    });
  });

  test('历史趋势抽屉点击盯盘后与预测面板状态联动', async ({ page }) => {
    await openReportPage(page);

    // 入口位于「历史趋势」抽屉的 K 线走势卡片
    await page.getByRole('button', { name: '历史趋势' }).click();
    const headerMonitor = page.getByRole('button', { name: '做T盯盘', exact: true });
    await headerMonitor.click();

    // 抽屉内按钮切换为已盯盘
    const headerMonitored = page.getByRole('button', { name: '已盯盘', exact: true });
    await expect(headerMonitored).toBeVisible();
    await expect(headerMonitored).toHaveAttribute('aria-pressed', 'true');

    // 返回报告后，预测面板按钮同步为已加监控
    await page.getByRole('button', { name: '返回当前报告' }).click();
    await expect(page.getByRole('button', { name: '已加监控', exact: true })).toBeVisible();

    // 再次进入抽屉取消盯盘，两侧同时回退
    await page.getByRole('button', { name: '历史趋势' }).click();
    await page.getByRole('button', { name: '已盯盘', exact: true }).click();
    await expect(page.getByRole('button', { name: '做T盯盘', exact: true })).toBeVisible();

    await page.getByRole('button', { name: '返回当前报告' }).click();
    await expect(page.getByRole('button', { name: '+入监控', exact: true })).toBeVisible();
  });

  test('预测面板点击入监控后持久化并在刷新后保持', async ({ page }) => {
    await openReportPage(page);

    await page.getByRole('button', { name: '+入监控', exact: true }).click();

    await expect(page.getByRole('button', { name: '已加监控', exact: true })).toBeVisible();

    // 抽屉内的盯盘按钮同步为已盯盘
    await page.getByRole('button', { name: '历史趋势' }).click();
    await expect(page.getByRole('button', { name: '已盯盘', exact: true })).toBeVisible();

    // 写入 localStorage（zustand persist key: t0-storage）
    const stored = await page.evaluate(() => window.localStorage.getItem('t0-storage'));
    expect(stored).toBeTruthy();
    expect(JSON.parse(stored as string).state.t0Watchlist).toContain(STOCK_CODE);

    // 刷新后仍处于监控状态
    await page.reload();
    await page.waitForLoadState('domcontentloaded');
    await expect(page.getByRole('button', { name: '已加监控', exact: true })).toBeVisible({ timeout: 30_000 });
    await page.getByRole('button', { name: '历史趋势' }).click();
    await expect(page.getByRole('button', { name: '已盯盘', exact: true })).toBeVisible();
  });

  test('全屏模式标题使用新的品牌名', async ({ page }) => {
    await openReportPage(page);

    await page.getByRole('button', { name: '全屏显示' }).click();

    // 全屏标题后紧跟股票代码 span，使用子串匹配
    await expect(page.getByText('甲乙分析 K线预测')).toBeVisible();
    await expect(page.getByText('Kronos K线预测')).toHaveCount(0);

    await page.getByRole('button', { name: '关闭全屏' }).click();
    await expect(page.getByText('甲乙分析 · 个股研判与 3 日 K 线预测')).toBeVisible();
  });

  test('切换预测天数后标题同步更新', async ({ page }) => {
    await openReportPage(page);

    // 标题栏只展示当前周期，切换需要先展开下拉
    await page.getByRole('button', { name: '快捷预测：3日' }).click();
    await page.getByRole('menuitemradio', { name: '7日' }).click();
    await expect(page.getByText('甲乙分析 · 个股研判与 7 日 K 线预测')).toBeVisible();

    await page.getByRole('button', { name: '快捷预测：7日' }).click();
    await page.getByRole('menuitemradio', { name: '5日' }).click();
    await expect(page.getByText('甲乙分析 · 个股研判与 5 日 K 线预测')).toBeVisible();
  });
});