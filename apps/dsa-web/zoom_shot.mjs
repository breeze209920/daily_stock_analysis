import { chromium } from 'playwright';
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 900, height: 900 } });
await page.goto('file:///tmp/zoom_repro/shot.html');
await page.waitForFunction(() => document.title === 'ready');
await page.screenshot({ path: '/tmp/zoom_repro/shot.png', fullPage: true });
await browser.close();
