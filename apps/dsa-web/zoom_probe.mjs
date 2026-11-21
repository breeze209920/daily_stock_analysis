import { chromium } from 'playwright';
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 900, height: 900 } });
page.on('pageerror', e => console.log('[pageerror]', e.message));
await page.goto('file:///tmp/zoom_repro/probe.html');
await page.waitForTimeout(800);
console.log(await page.evaluate(() => document.getElementById('log').textContent));
await browser.close();
