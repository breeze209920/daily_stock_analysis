import { describe, expect, it } from 'vitest';

import { ALL_NAV_ITEMS, MOBILE_NAV_ITEMS, NAV_SECTIONS } from '../navigation';
import { PAGE_LOADERS } from '../pageLoaders';
import { ALL_TOOLS } from '../../pages/tools/toolRegistry';

/** 全屏预览页刻意独立于 Shell 与导航，不登记入口。 */
const STANDALONE_ROUTES = ['/force-map-preview'];

const routePaths = Object.keys(PAGE_LOADERS);

describe('navigation model', () => {
  it('only links to routes that actually exist', () => {
    for (const item of ALL_NAV_ITEMS) {
      expect(routePaths).toContain(item.to);
    }
  });

  it('registers every shell route as a navigation or tool entry', () => {
    const navPaths = new Set(ALL_NAV_ITEMS.map((item) => item.to));
    const toolPaths = new Set(ALL_TOOLS.map((item) => item.path));
    const orphans = routePaths.filter(
      (path) => !STANDALONE_ROUTES.includes(path) && !navPaths.has(path) && !toolPaths.has(path),
    );
    expect(orphans).toEqual([]);
  });

  it('keeps keys and paths unique across domains', () => {
    expect(new Set(ALL_NAV_ITEMS.map((item) => item.key)).size).toBe(ALL_NAV_ITEMS.length);
    expect(new Set(ALL_NAV_ITEMS.map((item) => item.to)).size).toBe(ALL_NAV_ITEMS.length);
  });

  it('keeps mobile entries a subset of the shared model', () => {
    expect(MOBILE_NAV_ITEMS).toHaveLength(4);
    for (const item of MOBILE_NAV_ITEMS) {
      expect(ALL_NAV_ITEMS).toContain(item);
    }
  });

  it('does not leave empty domains', () => {
    for (const section of NAV_SECTIONS) {
      expect(section.items.length).toBeGreaterThan(0);
    }
  });
});
