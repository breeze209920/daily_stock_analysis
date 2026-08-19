import { chromium } from 'playwright';
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 900, height: 1300 } });
await page.goto('file:///tmp/zoom_repro/probe2.html');
await page.waitForFunction(() => document.title === 'ready');
await page.screenshot({ path: '/tmp/zoom_repro/probe2.png', fullPage: true });
await browser.close();
