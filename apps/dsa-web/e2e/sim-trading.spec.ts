import { expect, test, type Page } from '@playwright/test';

const user = {
  id: 1,
  username: 'trader',
  display_name: '模拟交易员',
  email: '',
  role: 'trader',
  status: 'active',
  must_change_password: false,
  created_at: '2026-09-20T00:00:00',
  updated_at: '2026-09-20T00:00:00',
};

const equityPoints = Array.from({ length: 24 }, (_, index) => {
  const day = 22 + Math.floor(index / 8);
  const hour = 6 + (index % 8);
  const equity = 100000 + index * 120 + Math.sin(index / 2) * 260;
  return {
    capturedAt: `2026-09-${String(day).padStart(2, '0')}T${String(hour).padStart(2, '0')}:00:00Z`,
    cash: 50000,
    marketValue: equity - 50000,
    equity,
    realizedPnl: equity - 100000,
    unrealizedPnl: 0,
    initialCapital: 100000,
  };
});

async function mockSimApi(page: Page) {
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path === '/api/v1/auth/status') {
      return route.fulfill({ json: { authEnabled: false, loggedIn: false, passwordSet: false } });
    }
    if (path === '/api/v1/platform/auth/status') {
      return route.fulfill({
        json: {
          enabled: true,
          bootstrap_required: false,
          authenticated: true,
          machine_code: 'STOCK-TEST',
          account_machine_code: 'STOCK-TEST',
          user,
        },
      });
    }
    if (path === '/api/v1/sim/account') {
      return route.fulfill({
        json: {
          id: 1,
          userId: 1,
          name: '我的模拟账户',
          mode: 'hybrid',
          status: 'active',
          note: '',
          initialCapital: 100000,
          cashAvailable: 50000,
          cashFrozen: 0,
          realizedPnl: 2800,
          equity: {
            cashAvailable: 50000,
            cashFrozen: 0,
            cashTotal: 50000,
            marketValue: 52800,
            costValue: 50000,
            equity: 102800,
            initialCapital: 100000,
            netDeposit: 100000,
            realizedPnl: 2800,
            unrealizedPnl: 0,
            totalPnl: 2800,
            totalReturnPct: 2.8,
          },
        },
      });
    }
    if (path === '/api/v1/sim/accounts/1/ledger') {
      return route.fulfill({
        json: [
          {
            id: 1,
            eventType: 'freeze',
            amount: -150100,
            cashAfter: 50000,
            frozenAfter: 150100,
            refType: 'order',
            refId: 1,
            orderId: 1,
            symbol: '600519',
            name: '贵州茅台',
            market: 'cn',
            side: 'buy',
            orderType: 'market',
            quantity: 100,
            quantityFilled: 0,
            referencePrice: 1500,
            avgFillPrice: 0,
            orderStatus: 'pending',
            source: 'auto',
            strategyId: 1,
            reason: '量化候选入选',
            note: '下单冻结资金',
            createdAt: '2026-09-26T10:00:00Z',
          },
        ],
      });
    }
    if (path === '/api/v1/sim/strategies/catalog') {
      return route.fulfill({
        json: [
          {
            type: 'momentum_follow',
            label: '入选跟随（自动选股专用）',
            description: '跟随每日量化候选建仓。',
            defaults: { ma_period: 10, max_gain_pct: 6 },
          },
        ],
      });
    }
    if (path === '/api/v1/sim/account/auto') {
      return route.fulfill({
        json: {
          enabled: false,
          tickSeconds: 300,
          lastSummary: '',
          strategy: null,
          universeMode: 'auto',
          universeSize: 10,
          riskLimits: {
            maxAmplitudePct: 8,
            maxTurnoverRate: 15,
            maxChangePct: 9.5,
          },
          t0: {
            config: {
              enabled: false,
              highPct: 0.8,
              lowPct: 0.2,
              ratio: 0.3,
              minSpreadPct: 0.8,
              settlementHhmm: '14:40',
              maxRounds: 1,
            },
            stats: { rounds: 0, closed: 0, open: 0, expired: 0, success: 0, successRatePct: 0, totalPnl: 0 },
          },
          candidates: [],
          snapshot: { available: true, tradeDate: '2026-09-26', universeSize: 5300, dataSource: 'warehouse.duckdb' },
        },
      });
    }
    if (path === '/api/v1/sim/accounts/1/signals') {
      return route.fulfill({ json: [] });
    }
    if (path === '/api/v1/sim/accounts/1/auto/logs') {
      return route.fulfill({
        json: [
          {
            id: 1,
            accountId: 1,
            userId: 1,
            strategyId: 1,
            trigger: 'scheduler',
            status: 'completed',
            startedAt: '2026-09-26T10:00:00Z',
            finishedAt: '2026-09-26T10:00:02Z',
            durationMs: 2000,
            tradeDate: '2026-09-26',
            universeSize: 5300,
            candidateCount: 1,
            signalCount: 1,
            executedCount: 1,
            filledCount: 1,
            errorCount: 0,
            t0Opened: 0,
            t0Closed: 0,
            summary: '盯盘 1 策略；信号 1 条，成交 1 笔，自动选股 1 只',
            t0Summary: '',
            config: { snapshot: { tradeDate: '2026-09-26', universeSize: 5300 } },
            candidates: [
              {
                code: '600519',
                name: '贵州茅台',
                close: 1500,
                probabilityPct: 72.5,
                riskRewardRatio: 1.8,
                trendScore: 80,
              },
            ],
            signals: [
              {
                id: 1,
                strategyId: 1,
                accountId: 1,
                symbol: '600519',
                action: 'buy',
                quantity: 100,
                price: 1500,
                reason: '量化候选入选',
              },
            ],
            executed: [],
            errors: [],
            equity: { equity: 100100 },
            errorMessage: '',
            createdAt: '2026-09-26T10:00:02Z',
          },
        ],
      });
    }
    if (path === '/api/v1/sim/accounts/1/equity') {
      return route.fulfill({
        json: {
          items: equityPoints,
          metrics: {
            initialCapital: 100000,
            currentEquity: 102800,
            totalReturnPct: 2.8,
            totalPnl: 2800,
            maxDrawdownPct: -1.2,
            pointCount: equityPoints.length,
          },
          current: {},
        },
      });
    }
    if (path === '/api/v1/sim/accounts/1/performance') {
      return route.fulfill({
        json: {
          metrics: { totalReturnPct: 2.8, totalPnl: 2800, maxDrawdownPct: -1.2, pointCount: 24 },
          current: {},
          trades: {
            tradeCount: 6,
            closedCount: 4,
            winCount: 3,
            lossCount: 1,
            winRatePct: 75,
            grossProfit: 3600,
            grossLoss: 800,
            profitFactor: 4.5,
            totalFee: 76.22,
            realizedPnl: 2800,
          },
        },
      });
    }
    if (path === '/api/v1/sim/accounts/1/intervention-report') {
      return route.fulfill({
        json: {
          auto: { source: 'auto', orderCount: 6, filledCount: 6, filledQuantity: 800, notional: 52000, realizedPnl: 2800, fee: 76.22 },
          manual: { source: 'manual', orderCount: 0, filledCount: 0, filledQuantity: 0, notional: 0, realizedPnl: 0, fee: 0 },
          items: [],
        },
      });
    }
    if (path === '/api/v1/sim/accounts/1/execution-comparison') {
      return route.fulfill({
        json: {
          totalOrders: 0,
          sampledOrders: 0,
          accountId: 1,
          windowDays: 30,
          sources: { manual: null, auto: null },
          rejections: {},
          daily: {},
          sharedSymbols: [],
          trailIntegrity: {},
          verdict: { overall: 'tie', overallLabel: '样本不足', score: { manual: 0, auto: 0, tie: 0 }, notes: [] },
          method: 'median',
          trades: {},
        },
      });
    }
    if (path === '/api/v1/sim/accounts/1/t0/records') {
      return route.fulfill({
        json: { config: {}, stats: { rounds: 0, closed: 0, open: 0, expired: 0, success: 0, successRatePct: 0, totalPnl: 0 }, records: [] },
      });
    }
    if (path === '/api/v1/sim/accounts/1/positions') {
      return route.fulfill({
        json: [
          {
            id: 1,
            accountId: 1,
            symbol: '600519',
            name: '贵州茅台',
            market: 'cn',
            quantity: 100,
            availableQuantity: 100,
            frozenQuantity: 0,
            avgCost: 1500,
            lastPrice: 1528,
            marketValue: 152800,
            unrealizedPnl: 2800,
            pnlPct: 1.87,
            realizedPnl: 0,
          },
        ],
      });
    }
    return route.fulfill({ json: {} });
  });
}

// 首次访问 /sim 需要等待懒加载分包编译完成，放宽单测超时
test.describe.configure({ timeout: 60_000 });

test('simulated trading performance shows trend, daily pnl and clickable symbols', async ({ page }) => {
  await mockSimApi(page);
  await page.goto('/sim');
  // 首次访问需要等待 /sim 懒加载分包编译完成
  await expect(page.getByRole('heading', { name: '模拟交易台' })).toBeVisible({ timeout: 30_000 });

  // 资金账户：委托冻结流水（复盘组 → 资金账户）
  await page.getByRole('button', { name: '复盘', exact: true }).click();
  await page.getByRole('button', { name: '资金账户' }).click();
  await expect(page.getByText('买入冻结', { exact: true }).first()).toBeVisible();

  // 绩效复盘 -> 人机执行对比 -> 跳回台账与绩效
  await page.getByRole('button', { name: '绩效复盘' }).click();
  await page.getByRole('button', { name: '人机执行对比' }).click();
  await page.getByRole('button', { name: '台帐与绩效' }).click();

  await expect(page.getByText('净值趋势与日盈亏')).toBeVisible();
  await expect(page.getByText('日盈亏', { exact: true }).first()).toBeVisible();
  await expect(page.getByText(/盈利日/).first()).toBeVisible();
  await expect(page.getByRole('cell', { name: /贵州茅台/ })).toBeVisible();

  await page.getByRole('button', { name: '600519' }).first().click();
  await expect(page.getByRole('heading', { name: '贵州茅台 (600519) 走势分析' })).toBeVisible();

  await page.getByRole('button', { name: /关闭/ }).click();
  await page.getByRole('button', { name: '自动', exact: true }).click();
  await page.getByRole('button', { name: '自动操盘', exact: true }).click();
  const expandConfig = page.getByRole('button', { name: /展开配置/ });
  await expect(expandConfig).toBeVisible();
  await expect(page.getByLabel('策略类型')).not.toBeVisible();
  await expandConfig.click();
  await expect(page.getByRole('button', { name: /收起配置/ })).toBeVisible();
  await expect(page.getByLabel('策略类型')).toBeVisible();

  await page.getByRole('button', { name: '复盘', exact: true }).click();
  await page.getByRole('button', { name: '绩效复盘' }).click();
  await page.getByRole('button', { name: '自动操盘日志' }).click();
  await expect(page.getByText('自动量化操盘日志')).toBeVisible();
  await expect(page.getByText('量化候选').first()).toBeVisible();
});

test('simulated trading workbench stays within a mobile viewport', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockSimApi(page);
  await page.goto('/sim');

  await expect(page.getByRole('heading', { name: '模拟交易台' })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole('button', { name: '复盘', exact: true })).toBeVisible();
  await page.getByRole('button', { name: '复盘', exact: true }).click();
  await expect(page.getByRole('button', { name: '资金账户' })).toBeVisible();
  const pageOverflow = async () =>
    page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  const clippedLabels = async () =>
    page.evaluate(() =>
      Array.from(document.querySelectorAll<HTMLElement>('button, h1, h2, h3'))
        .filter((element) => {
          const style = window.getComputedStyle(element);
          return element.scrollWidth > element.clientWidth + 1
            && style.overflowX !== 'hidden'
            && style.textOverflow !== 'ellipsis';
        })
        .map((element) => element.textContent?.trim())
        .filter(Boolean),
    );

  expect(await pageOverflow()).toBeLessThanOrEqual(1);
  expect(await clippedLabels()).toEqual([]);

  await page.getByRole('button', { name: '自动', exact: true }).click();
  await page.getByRole('button', { name: '自动操盘', exact: true }).click();
  await expect(page.getByRole('button', { name: /展开配置/ })).toBeVisible();
  expect(await pageOverflow()).toBeLessThanOrEqual(1);
  expect(await clippedLabels()).toEqual([]);

  await page.getByRole('button', { name: '复盘', exact: true }).click();
  await page.getByRole('button', { name: '绩效复盘' }).click();
  await expect(page.getByText('净值趋势与日盈亏')).toBeVisible();
  expect(await pageOverflow()).toBeLessThanOrEqual(1);
  expect(await clippedLabels()).toEqual([]);

  await page.locator('main').first().evaluate((element) => {
    element.scrollTop = 700;
  });
  const stickyTop = await page.getByRole('navigation', { name: '模拟交易主功能' }).evaluate(
    (element) => element.getBoundingClientRect().top,
  );
  expect(Math.abs(stickyTop)).toBeLessThanOrEqual(1);

});
