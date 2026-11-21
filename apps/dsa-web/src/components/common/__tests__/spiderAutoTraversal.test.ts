import { afterEach, describe, expect, it, vi } from 'vitest';
import { SpiderAutoTraversal } from '../spiderAutoTraversal';

const setMetrics = (
  element: HTMLElement,
  metrics: {
    clientHeight: number;
    scrollHeight: number;
    clientWidth: number;
    scrollWidth: number;
  },
) => {
  for (const [name, value] of Object.entries(metrics)) {
    Object.defineProperty(element, name, { configurable: true, value });
  }
  element.scrollTo = vi.fn() as unknown as typeof element.scrollTo;
  element.scrollIntoView = vi.fn();
};

describe('spider auto traversal', () => {
  afterEach(() => {
    document.body.innerHTML = '';
    vi.restoreAllMocks();
  });

  it('covers window and nested vertical/horizontal segments before completing', () => {
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 600 });
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 800 });
    Object.defineProperty(document.documentElement, 'scrollHeight', {
      configurable: true,
      value: 2400,
    });
    Object.defineProperty(document.documentElement, 'scrollWidth', {
      configurable: true,
      value: 1200,
    });
    Object.defineProperty(document.body, 'scrollHeight', {
      configurable: true,
      value: 2400,
    });
    Object.defineProperty(document.body, 'scrollWidth', {
      configurable: true,
      value: 1200,
    });
    document.body.innerHTML = '<section id="nested"><div>item</div></section>';
    const nested = document.getElementById('nested') as HTMLElement;
    nested.style.overflowY = 'auto';
    nested.style.overflowX = 'auto';
    setMetrics(nested, {
      clientHeight: 240,
      scrollHeight: 1000,
      clientWidth: 300,
      scrollWidth: 900,
    });
    const scrollTo = vi.spyOn(window, 'scrollTo').mockImplementation(() => undefined);

    const traversal = new SpiderAutoTraversal(document, window);
    traversal.setCrawlSpeed(100);
    traversal.begin(0);
    let now = 1000;
    let steps = 0;
    let position = traversal.position();
    while (!position.complete && steps < 100) {
      const observed = traversal.consume(now);
      if (observed) {
        position = traversal.advance(now, 'stable-content') ?? position;
        steps += 1;
      }
      now += 1000;
    }

    expect(steps).toBeGreaterThan(4);
    expect(position.complete).toBe(true);
    expect(position.progress).toBe(1);
    expect(position.coverage.horizontalSegments).toBeGreaterThan(0);
    expect(position.coverage.scrollContainers).toBeGreaterThan(0);
    expect(position.total).toBeGreaterThanOrEqual(4);
    expect(scrollTo).toHaveBeenCalled();
    expect(nested.scrollTo).toHaveBeenCalled();
    traversal.restore();
  });

  it('never reports 100 percent before the stability passes finish', () => {
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 400 });
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 800 });
    Object.defineProperty(document.documentElement, 'scrollHeight', {
      configurable: true,
      value: 400,
    });
    Object.defineProperty(document.documentElement, 'scrollWidth', {
      configurable: true,
      value: 800,
    });
    const traversal = new SpiderAutoTraversal(document, window);
    traversal.begin(0);
    const first = traversal.consume(1000);
    expect(first?.progress).toBe(0);
    expect(first?.complete).toBe(false);
    const settling = traversal.advance(1000, 'same');
    expect(settling?.progress).toBeLessThan(1);
    expect(settling?.phase).toBe('settling');
    const second = traversal.consume(2000);
    expect(second?.phase).toBe('settling');
    expect(second?.progress).toBeLessThan(1);
    traversal.advance(2000, 'same');
    traversal.consume(3000);
    const completed = traversal.advance(3000, 'same');
    expect(completed?.complete).toBe(true);
    expect(completed?.progress).toBe(1);
  });
});
