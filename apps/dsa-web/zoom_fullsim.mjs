import { chromium } from 'playwright';
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 900, height: 900 } });
await page.goto('file:///tmp/zoom_repro/fullsim.html');
await page.waitForTimeout(2000);
console.log(await page.evaluate(() => document.getElementById('log').textContent));
await browser.close();
