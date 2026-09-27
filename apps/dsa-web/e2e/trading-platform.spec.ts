import { expect, test, type Page } from '@playwright/test';

const platformUser = {
  id: 1,
  username: 'admin',
  display_name: '平台管理员',
  email: 'admin@example.com',
  role: 'admin',
  status: 'active',
  must_change_password: false,
  created_at: '2026-09-17T00:00:00',
  updated_at: '2026-09-17T00:00:00',
};

const klineBars = Array.from({ length: 30 }, (_, index) => {
  const close = 205 + index * 0.45 + Math.sin(index / 3) * 2.6;
  const open = close - (index % 2 === 0 ? 1.1 : -0.7);
  return {
    timestamp_utc: 1789516800 + index * 86400,
    trade_date: `2026-08-${String(index + 1).padStart(2, '0')}`,
    open,
    high: Math.max(open, close) + 1.8,
    low: Math.min(open, close) - 1.6,
    close,
    volume: 800000 + index * 42000,
    amount: (800000 + index * 42000) * close,
    source: 'mock',
  };
});

async function mockPlatformApi(page: Page) {
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    const method = route.request().method();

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
    if (path === '/api/v1/alphasift/status') {
      return route.fulfill({ json: { enabled: false } });
    }
    if (path === '/api/v1/platform/auth/status') {
      return route.fulfill({
        json: {
          enabled: true,
          bootstrap_required: false,
          authenticated: true,
          user: platformUser,
        },
      });
    }
    if (path === '/api/v1/platform/runtime/health') {
      return route.fulfill({
        json: {
          status: 'ok',
          process_role: 'api',
          database_backend: 'postgresql',
          workers: [
            {
              worker_id: 'stock-trading-1',
              role: 'stock-trading',
              status: 'running',
              heartbeat_at: '2026-09-17T10:00:00',
            },
          ],
        },
      });
    }
    if (path === '/api/v1/platform/market-data/quote') {
      return route.fulfill({
        json: {
          market: url.searchParams.get('market') || 'us',
          symbol: url.searchParams.get('symbol') || 'AAPL',
          source: 'mock-quote',
          price: 225.35,
          open: 221.8,
          high: 227.2,
          low: 220.6,
          previous_close: 220.2,
          change: 5.15,
          change_percent: 2.34,
          volume: 1830000,
          amount: null,
          currency: 'USD',
          provider_timestamp: '2026-09-17T10:00:00Z',
        },
      });
    }
    if (path === '/api/v1/platform/market-data/kline') {
      return route.fulfill({
        json: {
          market: url.searchParams.get('market') || 'us',
          symbol: url.searchParams.get('symbol') || 'AAPL',
          timeframe: '1D',
          bars: klineBars,
          total: klineBars.length,
        },
      });
    }
    if (path === '/api/v1/platform/strategies' && method === 'GET') {
      return route.fulfill({
        json: [
          {
            id: 1,
            owner_id: 1,
            name: 'AAPL Dual EMA',
            description: '',
            market: 'us',
            symbol: 'AAPL',
            instrument_id: 1,
            strategy_type: 'quantdinger_v2',
            execution_mode: 'paper',
            broker_id: 'paper',
            status: 'stopped',
            initial_capital: 100000,
            current_version_id: 2,
            created_at: '2026-09-17T00:00:00',
            updated_at: '2026-09-17T00:00:00',
          },
        ],
      });
    }
    if (path === '/api/v1/platform/backtests') {
      return route.fulfill({
        json: {
          items: [
            {
              id: 5,
              strategy_id: 1,
              strategy_version_id: 2,
              instrument_id: 1,
              timeframe: '1D',
              status: 'completed',
              initial_capital: 100000,
              metrics: {
                total_return: 0.125,
                max_drawdown: -0.032,
                sharpe_ratio: 1.84,
                trade_count: 8,
              },
              error_message: '',
              created_at: '2026-09-17T00:00:00',
              finished_at: '2026-09-17T00:01:00',
            },
          ],
          total: 1,
        },
      });
    }
    if (path === '/api/v1/platform/backtests/5') {
      return route.fulfill({
        json: {
          id: 5,
          strategy_id: 1,
          strategy_version_id: 2,
          instrument_id: 1,
          timeframe: '1D',
          status: 'completed',
          initial_capital: 100000,
          metrics: {
            total_return: 0.125,
            max_drawdown: -0.032,
            sharpe_ratio: 1.84,
            trade_count: 8,
            closed_trade_count: 6,
            win_rate: 0.6667,
          },
          error_message: '',
          created_at: '2026-09-17T00:00:00',
          finished_at: '2026-09-17T00:01:00',
          trades: [],
          equity: Array.from({ length: 12 }, (_, index) => ({
            timestamp_utc: 1789516800 + index * 86400,
            equity: 100000 + index * 1100 + Math.sin(index / 2) * 480,
            cash: 100000 - index * 300,
            position_quantity: 100,
            close: 220 + index * 0.8,
          })),
        },
      });
    }
    if (path === '/api/v1/platform/strategies/1/account') {
      return route.fulfill({
        json: {
          strategy_id: 1,
          initial_capital: 100000,
          cash_available: 97200,
          cash_frozen: 0,
          total_cash: 97200,
          updated_at: '2026-09-17T00:01:00',
        },
      });
    }
    if (path === '/api/v1/platform/strategies/1/cash-ledger') {
      return route.fulfill({
        json: [
          {
            id: 1,
            event_type: 'initial',
            amount: 100000,
            cash_after: 100000,
            frozen_after: 0,
            order_intent_id: null,
            note: 'initial capital',
            created_at: '2026-09-17T00:00:00',
          },
        ],
      });
    }
    if (path === '/api/v1/platform/strategies/1/positions') {
      return route.fulfill({
        json: [
          {
            id: 1,
            strategy_id: 1,
            instrument_id: 1,
            market: 'us',
            symbol: 'AAPL',
            name: 'Apple',
            broker_id: 'paper',
            side: 'long',
            quantity: 10,
            avg_entry_price: 220,
            current_price: 225.35,
            market_value: 2253.5,
            unrealized_pnl: 53.5,
            realized_pnl: 0,
            updated_at: '2026-09-17T00:01:00',
          },
        ],
      });
    }
    if (path === '/api/v1/platform/strategies/1/trades') {
      return route.fulfill({
        json: [
          {
            id: 1,
            strategy_id: 1,
            instrument_id: 1,
            market: 'us',
            symbol: 'AAPL',
            name: 'Apple',
            order_intent_id: 1,
            side: 'buy',
            quantity: 10,
            price: 220,
            notional: 2200,
            fee: 1.1,
            realized_pnl: 0,
            broker_id: 'paper',
            created_at: '2026-09-17T00:00:01',
          },
        ],
      });
    }
    if (path === '/api/v1/platform/strategies/1/equity') {
      return route.fulfill({
        json: {
          items: klineBars.slice(-12).map((bar, index) => ({
            captured_at: bar.trade_date,
            equity: 100000 + index * 640,
            realized_pnl: 0,
            unrealized_pnl: index * 640,
            initial_capital: 100000,
          })),
          metrics: {
            initial_capital: 100000,
            current_equity: 107040,
            total_return: 0.0704,
            max_drawdown: -0.018,
            total_pnl: 7040,
            point_count: 12,
            started_at: klineBars[18].trade_date,
            updated_at: klineBars[29].trade_date,
          },
        },
      });
    }
    if (path === '/api/v1/platform/strategies/1/interventions') {
      return route.fulfill({
        json: {
          auto: {
            source: 'strategy',
            order_count: 8,
            filled_count: 7,
            filled_quantity: 70,
            notional: 15400,
            realized_pnl: 320,
            fee: 7.7,
          },
          manual: {
            source: 'manual',
            order_count: 1,
            filled_count: 1,
            filled_quantity: 10,
            notional: 2200,
            realized_pnl: 0,
            fee: 1.1,
          },
          items: [
            {
              order_id: 1,
              strategy_id: 1,
              market: 'us',
              symbol: 'AAPL',
              name: 'Apple',
              side: 'buy',
              order_type: 'market',
              quantity: 10,
              quantity_filled: 10,
              reference_price: 220,
              avg_fill_price: 220,
              status: 'filled',
              realized_pnl: 0,
              created_at: '2026-09-17T00:00:00',
              filled_at: '2026-09-17T00:00:01',
            },
          ],
        },
      });
    }
    if (path === '/api/v1/platform/orders') {
      return route.fulfill({
        json: {
          items: [
            {
              id: 1,
              user_id: 1,
              strategy_id: 1,
              credential_id: null,
              instrument_id: 1,
              market: 'us',
              symbol: 'AAPL',
              name: 'Apple',
              broker_id: 'paper',
              source: 'manual',
              metadata: {},
              side: 'buy',
              order_type: 'market',
              quantity: 10,
              limit_price: 0,
              reference_price: 220,
              quantity_filled: 10,
              avg_fill_price: 220,
              fee: 1.1,
              status: 'filled',
              client_order_id: 'sp-1-client',
              broker_order_id: 'paper-order-1',
              attempts: 1,
              error_message: '',
              created_at: '2026-09-17T00:00:00',
              updated_at: '2026-09-17T00:00:01',
            },
          ],
          total: 1,
        },
      });
    }
    if (path === '/api/v1/platform/broker-credentials') {
      return route.fulfill({
        json: {
          items: [
            {
              id: 1,
              name: 'Alpaca Paper',
              broker_id: 'alpaca',
              environment: 'paper',
              key_hint: 'PKTE...7890',
              is_active: true,
              last_verified_at: '2026-09-17T00:00:00',
              last_error: '',
            },
          ],
          total: 1,
        },
      });
    }
    if (path === '/api/v1/platform/users') {
      return route.fulfill({ json: [platformUser] });
    }
    if (path.includes('/platform/brokers/') && path.endsWith('/reconciliation')) {
      return route.fulfill({
        json: { credential_id: 1, status: 'ok', items: [] },
      });
    }
    if (path.includes('/platform/brokers/') && path.endsWith('/snapshot')) {
      return route.fulfill({ json: null });
    }
    if (path.includes('/platform/brokers/') && path.endsWith('/positions')) {
      return route.fulfill({ json: { items: [], total: 0 } });
    }
    return route.fulfill({ json: {} });
  });
}

test.use({ locale: 'zh-CN' });

test('trading platform opens from the grouped tools page', async ({ page }) => {
  await mockPlatformApi(page);
  await page.goto('/tools');
  await page.waitForLoadState('domcontentloaded');

  await page.getByRole('button', { name: '交易平台' }).click();
  await expect(page.getByRole('heading', { name: '多用户交易平台' })).toBeVisible();
  await expect(page.getByText('策略执行台负责什么')).toBeVisible();
  await expect(page.getByRole('navigation', { name: '策略执行台页签' })).toBeVisible();
});

test('trading platform renders all operational tabs', async ({ page }, testInfo) => {
  await mockPlatformApi(page);
  await page.goto('/trading-platform');
  await page.waitForLoadState('domcontentloaded');

  await expect(page.getByRole('heading', { name: '多用户交易平台' })).toBeVisible();
  await expect(page.getByText('策略执行台负责什么')).toBeVisible();
  await expect(page.getByText('运行时状态')).toBeVisible();
  await expect(page.getByText('stock-trading-1')).toBeVisible();
  await testInfo.attach('trading-platform-overview', {
    body: await page.screenshot({ fullPage: true }),
    contentType: 'image/png',
  });

  await page.getByRole('button', { name: '策略与回测' }).click();
  await expect(page.getByRole('heading', { name: 'AAPL Dual EMA' })).toBeVisible();
  await expect(page.getByRole('cell', { name: '12.5%' })).toBeVisible();
  await expect(page.getByRole('img', { name: 'US AAPL 走势与波段图' })).toBeVisible();

  await page.getByRole('button', { name: /打开策略标的走势/ }).click();
  await expect(page.getByRole('heading', { name: /个股中控台/ })).toBeVisible();
  await expect(page.getByText('走势与波段图')).toBeVisible();
  await expect(page.getByText('风险收益比')).toBeVisible();
  await page.getByRole('button', { name: /关闭/ }).click();

  await page.getByRole('button', { name: '订单', exact: true }).click();
  await expect(page.getByText('filled', { exact: true }).first()).toBeVisible();

  await page.getByRole('button', { name: '券商账户' }).click();
  await expect(page.getByText('Alpaca Paper')).toBeVisible();

  await page.getByRole('button', { name: '用户与权限' }).click();
  await expect(page.getByRole('table').getByText('平台管理员')).toBeVisible();
});

test('trading platform remains readable on mobile', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockPlatformApi(page);
  await page.goto('/trading-platform');
  await page.waitForLoadState('domcontentloaded');

  await expect(page.getByRole('heading', { name: '多用户交易平台' })).toBeVisible();
  await expect(page.getByRole('button', { name: '概览' })).toBeVisible();
  await testInfo.attach('trading-platform-mobile', {
    body: await page.screenshot({ fullPage: true }),
    contentType: 'image/png',
  });
});
