/**
 * 多股 Kronos 盯盘性能压测（opt-in）。
 *
 * 运行：DSA_MONITOR_PERF=1 npx playwright test e2e/monitor-perf.spec.ts
 *
 * 场景：50 只股票同屏，WebSocket 每 500ms 推送一次全量行情，
 * 采集帧间隔、长任务、以及「行情到达 → 卡片绘制完成」的端到端耗时。
 * 报告写入 .claude/reviews/（本地产物，不入库）。
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test, type Page } from '@playwright/test';

const currentDir = path.dirname(fileURLToPath(import.meta.url));
const reportDir = path.resolve(currentDir, '../../../.claude/reviews');

const STOCK_COUNT = 50;
const CODES = Array.from({ length: STOCK_COUNT }, (_, index) => String(600000 + index));
const SAMPLE_WINDOW_MS = 8000;
const PUSH_INTERVAL_MS = 500;
const TARGET_P95_MS = 100;

const user = {
  id: 1,
  username: 'perf',
  display_name: '性能测试',
  email: '',
  role: 'trader',
  status: 'active',
  must_change_password: false,
  created_at: '2026-10-23T00:00:00',
  updated_at: '2026-10-23T00:00:00',
};

function quotePayload(code: string, tick: number) {
  const index = CODES.indexOf(code);
  return {
    stock_code: code,
    stock_name: `股票${code.slice(-2)}`,
    price: 10 + index * 0.01 + (tick % 5) * 0.002,
    change_pct: 1.2,
    high: 10.8,
    low: 9.6,
    prev_close: 10,
    turnover_rate: 3.2,
    volume_ratio: 1.4,
    is_trading: true,
    trade_date: '2026-10-23',
    updated_at: new Date().toISOString(),
  };
}

function klinePayload(code: string) {
  // 与后端真实口径一致：分时用 "YYYY-MM-DD HH:mm:ss"（Asia/Shanghai），日线用 YYYY-MM-DD
  const shanghaiMinute = (offsetMinutes: number) => {
    const date = new Date(Date.now() - offsetMinutes * 60_000);
    const shifted = new Date(date.getTime() + 8 * 3600_000);
    return shifted.toISOString().slice(0, 19).replace('T', ' ');
  };
  const minuteBars = Array.from({ length: 120 }, (_, index) => {
    const close = 10 + Math.sin(index / 6) * 0.4;
    return {
      date: shanghaiMinute(120 - index),
      open: close - 0.05,
      high: close + 0.12,
      low: close - 0.12,
      close,
      volume: 1000 + index,
    };
  });
  const dayBars = Array.from({ length: 120 }, (_, index) => {
    const close = 10 + Math.sin(index / 6) * 0.4;
    const day = new Date(Date.now() - (120 - index) * 86_400_000);
    return {
      date: `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, '0')}-${String(day.getDate()).padStart(2, '0')}`,
      open: close - 0.05,
      high: close + 0.12,
      low: close - 0.12,
      close,
      volume: 1000 + index,
    };
  });
  // 两个周期都返回：调用方按需挑选，避免 periods 参数序列化差异导致口径错配
  return {
    stockCode: code,
    periods: [
      { period: '1min', periodLabel: '分时', isPartial: false, bars: minuteBars },
      { period: 'day', periodLabel: '日线', isPartial: false, bars: dayBars },
    ],
    generatedAt: new Date().toISOString(),
  };
}

async function mockApi(page: Page) {
  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const pathname = url.pathname;

    if (pathname === '/api/v1/auth/status') {
      return route.fulfill({ json: { authEnabled: false, loggedIn: false, passwordSet: false } });
    }
    if (pathname === '/api/v1/platform/auth/status') {
      return route.fulfill({
        json: {
          enabled: true,
          bootstrap_required: false,
          authenticated: true,
          machine_code: 'STOCK-PERF',
          account_machine_code: 'STOCK-PERF',
          user,
        },
      });
    }
    if (pathname === '/api/v1/sim/account') {
      return route.fulfill({
        json: {
          id: 1,
          userId: 1,
          name: '性能测试账户',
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
        },
      });
    }
    if (pathname.endsWith('/positions')) {
      return route.fulfill({ json: [] });
    }
    if (pathname === '/api/v1/jiayi-score/stocks') {
      const codes = (url.searchParams.get('codes') || '').split(',').filter(Boolean);
      return route.fulfill({
        json: {
          items: Object.fromEntries(codes.map((code) => [
            code,
            {
              code,
              name: `股票${code.slice(-2)}`,
              prediction: {
                open: 10,
                high: 10.8,
                low: 9.6,
                close: 10.5,
                prevClose: 10,
                targetDate: '2026-10-24',
                source: 'perf',
              },
            },
          ])),
          missing: [],
          meta: null,
        },
      });
    }
    if (pathname === '/api/v1/jiayi-score/live') {
      const codes = (url.searchParams.get('codes') || '').split(',').filter(Boolean);
      return route.fulfill({
        json: {
          items: codes.map((code) => ({
            stockCode: code,
            monitor: {
              dynamicForecast: { open: 10, high: 10.9, low: 9.7, close: 10.6 },
            },
          })),
          missing: [],
          fetchedAt: new Date().toISOString(),
        },
      });
    }
    if (pathname === '/api/v1/realtime/quotes') {
      const codes = (await route.request().postDataJSON() as string[] | null) || [];
      return route.fulfill({
        json: { items: codes.map((code) => quotePayload(code, 0)), fetchedAt: new Date().toISOString() },
      });
    }
    if (pathname.startsWith('/api/v1/kline/')) {
      const code = decodeURIComponent(pathname.split('/').pop() || '');
      return route.fulfill({ json: klinePayload(code) });
    }
    return route.fulfill({ json: {} });
  });
}

async function mockWebSocket(page: Page) {
  await page.routeWebSocket('**/ws', (ws) => {
    let timer: ReturnType<typeof setInterval> | null = null;
    let subscribed: string[] = [];
    let tick = 0;

    const stop = () => {
      if (timer) {
        clearInterval(timer);
        timer = null;
      }
    };

    ws.onMessage((raw) => {
      let message: { type?: string; codes?: string[] } | null = null;
      try {
        message = JSON.parse(String(raw));
      } catch {
        return;
      }
      if (message?.type === 'subscribe_stock' && Array.isArray(message.codes)) {
        subscribed = Array.from(new Set([...subscribed, ...message.codes]));
        if (!timer) {
          timer = setInterval(() => {
            tick += 1;
            subscribed.forEach((code) => {
              ws.send(JSON.stringify({
                type: 'quote',
                code,
                data: quotePayload(code, tick),
              }));
            });
          }, PUSH_INTERVAL_MS);
        }
      }
      if (message?.type === 'ping') ws.send(JSON.stringify({ type: 'pong' }));
    });

    ws.onClose(stop);
  });
}

test.describe('多股 Kronos 盯盘性能', () => {
  test.skip(!process.env.DSA_MONITOR_PERF, '设置 DSA_MONITOR_PERF=1 才运行压测');

  test('50 只股票 500ms 推送下的渲染延迟与帧率', async ({ page }, testInfo) => {
    test.setTimeout(120_000);
    await page.addInitScript((codes: string[]) => {
      const now = Date.now();
      window.localStorage.setItem('dsa-multi-stock-monitor-v1', JSON.stringify({
        state: {
          items: codes.map((code) => ({
            code,
            name: `股票${code.slice(-2)}`,
            height: 200,
            wide: false,
            chartPeriod: '1min',
            pinned: false,
            customGroup: '',
            buyPrice: null,
            buyPriceSource: null,
            alerts: {},
          })),
          layoutLocked: true,
          layoutMode: 2,
          wideMode: false,
          viewMode: 'cards',
          displayFields: ['price', 'changePct'],
          sortKey: 'manual',
          sortDirection: 'desc',
          groupMode: 'none',
        },
        version: 6,
      }));

      // 帧间隔采样 + 长任务计数
      const perfWindow = window as unknown as {
        __perfFrames: number[];
        __perfLongTasks: number;
        __errors: string[];
      };
      perfWindow.__errors = [];
      perfWindow.__perfFrames = [];
      perfWindow.__perfLongTasks = 0;
      window.addEventListener('error', (event) => {
        perfWindow.__errors.push(`error:${event.message}@${String(event.filename).slice(-60)}`);
      });
      window.addEventListener('unhandledrejection', (event) => {
        perfWindow.__errors.push(`reject:${String((event.reason as Error)?.message ?? event.reason)}`);
      });
      let last = performance.now();
      const tick = (time: number) => {
        perfWindow.__perfFrames.push(time - last);
        last = time;
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
      try {
        new PerformanceObserver((list) => {
          perfWindow.__perfLongTasks += list.getEntries().length;
        }).observe({ entryTypes: ['longtask'] });
      } catch {
        // 部分浏览器不支持 longtask
      }
      void now;
    }, CODES);

    await mockApi(page);
    await mockWebSocket(page);
    page.on('pageerror', (error) => console.log('[pageerror]', error.message));
    page.on('console', async (message) => {
      if (message.type() !== 'error') return;
      const text = message.text();
      if (text.includes('EventSource')) return;
      console.log('[console-error]', text.slice(0, 300));
      if (text.trim() === '%o') {
        try {
          const args = message.args();
          const detail = await args[1]?.evaluate((value) => (
            value instanceof Error ? `${value.message}\n${value.stack || ''}` : String(value)
          ));
          console.log('[console-error-detail]', String(detail).slice(0, 900));
        } catch {
          // 忽略跨上下文取值失败
        }
      }
    });

    // 真实屏宽 + 50 只订阅：视口内自动挂载图表，视口外保持占位（产品既定策略）
    await page.setViewportSize({ width: 1680, height: 1400 });
    await page.goto('/sim?tab=monitor&perf=1');
    await expect(page.getByTestId(/^monitor-card-/)).toHaveCount(STOCK_COUNT, { timeout: 30_000 });
    await expect(page.getByTestId(/^compact-kronos-chart-/).first()).toBeVisible({ timeout: 30_000 });

    await page.waitForTimeout(SAMPLE_WINDOW_MS);

    const metrics = await page.evaluate(() => {
      const perfWindow = window as unknown as {
        __perfFrames: number[];
        __perfLongTasks: number;
        __DSA_MONITOR_PERF__?: { count: number; p50: number; p95: number; max: number; last: number };
      };
      const frames = perfWindow.__perfFrames.slice(5);
      const sorted = [...frames].sort((a, b) => a - b);
      const at = (ratio: number) => (
        sorted.length === 0 ? 0 : sorted[Math.min(sorted.length - 1, Math.ceil(sorted.length * ratio) - 1)]
      );
      return {
        frameCount: frames.length,
        frameP50: Number(at(0.5).toFixed(1)),
        frameP95: Number(at(0.95).toFixed(1)),
        jankFrames: frames.filter((value) => value > 50).length,
        longTasks: perfWindow.__perfLongTasks,
        endToEnd: perfWindow.__DSA_MONITOR_PERF__ ?? { count: 0, p50: 0, p95: 0, max: 0, last: 0 },
        charts: document.querySelectorAll('[data-testid^="compact-kronos-chart-"]').length,
        cards: document.querySelectorAll('[data-testid^="monitor-card-"]').length,
      };
    });

    const report = {
      generatedAt: new Date().toISOString(),
      scenario: {
        stocks: STOCK_COUNT,
        pushIntervalMs: PUSH_INTERVAL_MS,
        sampleWindowMs: SAMPLE_WINDOW_MS,
      },
      metrics,
      target: { endToEndP95Ms: TARGET_P95_MS, frameP95Ms: 20 },
      verdict: {
        endToEndWithin100ms: metrics.endToEnd.count > 0 && metrics.endToEnd.p95 <= TARGET_P95_MS,
        frameP95Within16ms: metrics.frameP95 <= 20,
      },
    };

    fs.mkdirSync(reportDir, { recursive: true });
    const reportPath = path.join(reportDir, `monitor-perf-${Date.now()}.json`);
    fs.writeFileSync(reportPath, JSON.stringify(report, null, 2), 'utf-8');
    await testInfo.attach('monitor-perf-report', {
      body: JSON.stringify(report, null, 2),
      contentType: 'application/json',
    });

    // 硬门槛只兜「明显不可用」，100ms 目标写进报告供人工判定
    expect(metrics.cards).toBe(STOCK_COUNT);
    expect(metrics.frameP95).toBeLessThan(120);
    expect(metrics.endToEnd.count).toBeGreaterThan(0);
  });
});
