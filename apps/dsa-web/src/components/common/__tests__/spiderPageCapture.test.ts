import { describe, expect, it } from 'vitest';
import {
  scanPageContent,
  spiderPageContentSignature,
} from '../spiderPageCapture';

describe('spider page capture', () => {
  const setRect = (element: Element) => {
    element.getBoundingClientRect = () => ({
      x: 10,
      y: 10,
      width: 120,
      height: 24,
      top: 10,
      right: 130,
      bottom: 34,
      left: 10,
      toJSON: () => ({}),
    });
  };

  it('collects normal DOM, image alt text and open shadow roots', () => {
    document.body.innerHTML = `
      <main>
        <h1>Detail page</h1>
        <img alt="quarterly chart" />
        <div id="shadow-host"></div>
      </main>
    `;
    document.querySelectorAll('main, h1, img').forEach(setRect);
    const host = document.getElementById('shadow-host') as HTMLElement;
    setRect(host);
    const shadow = host.attachShadow({ mode: 'open' });
    shadow.innerHTML = '<p data-code="600519">shadow content</p>';
    shadow.querySelectorAll('p').forEach(setRect);

    const scan = scanPageContent(document, 100);
    const texts = scan.items.map((item) => item.element?.text);

    expect(texts).toContain('Detail page');
    expect(texts).toContain('quarterly chart');
    expect(texts).toContain('shadow content');
    expect(scan.shadowRoots).toBe(1);
    expect(new Set(scan.items.map((item) => item.itemKey)).size).toBe(scan.items.length);
    expect(scan.truncated).toBe(false);
  });

  it('reports truncation instead of pretending a capped scan is complete', () => {
    document.body.innerHTML = '<div><p>one</p><p>two</p><p>three</p></div>';
    document.querySelectorAll('p').forEach(setRect);
    const scan = scanPageContent(document, 1);
    expect(scan.items).toHaveLength(1);
    expect(scan.truncated).toBe(true);
  });

  it('builds a stable content signature without using capture time', () => {
    document.body.innerHTML = '<p>one</p><p>two</p>';
    const first = scanPageContent(document, 100).items;
    const second = scanPageContent(document, 100).items;
    expect(spiderPageContentSignature(first)).toBe(spiderPageContentSignature(second));
  });
});
