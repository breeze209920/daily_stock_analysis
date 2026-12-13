import { describe, expect, it } from 'vitest';

import { ALL_NAV_ITEMS } from '../../../app/navigation';
import { ALL_TOOLS } from '../../../pages/tools/toolRegistry';
import {
  HUB_ROUTES,
  HUB_ROUTE_BY_KEY,
  HUB_ROUTE_GROUPS,
  endpointTail,
  hubRouteStatusLabel,
  hubRoutesByGroup,
  isHubRouteOnline,
  summarizeHubRoutes,
  type HubRouteStatus,
} from '../hubRoutes';

/**
 * 路由中枢注册表的契约测试：
 * 1) 注册表必须与真实导航 / 工具清单完全对齐（防止「有路由但中枢没登记」的孤儿页）；
 * 2) 端点必须是后端 /api/v1 真实路径（防止画布显示编造的接口）；
 * 3) 汇总函数口径：已登记但不探测的路由不进在线率分母。
 */
describe('hubRoutes', () => {
  it('is a clean registry with unique keys and paths', () => {
    expect(HUB_ROUTES.length).toBeGreaterThan(0);
    expect(new Set(HUB_ROUTES.map((route) => route.key)).size).toBe(HUB_ROUTES.length);
    expect(new Set(HUB_ROUTES.map((route) => route.path)).size).toBe(HUB_ROUTES.length);
    expect(Object.keys(HUB_ROUTE_BY_KEY)).toHaveLength(HUB_ROUTES.length);
  });

  it('covers every real front-end route and nothing else', () => {
    const realPaths = [...ALL_NAV_ITEMS.map((item) => item.to), ...ALL_TOOLS.map((tool) => tool.path)]
      .filter((path, index, list) => list.indexOf(path) === index)
      .sort();
    const registeredPaths = HUB_ROUTES.map((route) => route.path).sort();
    expect(registeredPaths).toEqual(realPaths);
  });

  it('only references real backend v1 endpoints', () => {
    for (const route of HUB_ROUTES) {
      expect(route.path.startsWith('/')).toBe(true);
      expect(route.endpoint.startsWith('/api/v1/')).toBe(true);
      if (route.probe !== null) expect(route.probe.startsWith('/api/v1/')).toBe(true);
      expect(route.group).toBeTruthy();
      expect(route.label.length).toBeGreaterThan(0);
      expect(route.hint.length).toBeGreaterThan(0);
    }
  });

  it('groups cover every route exactly once', () => {
    const grouped = HUB_ROUTE_GROUPS.flatMap((group) => hubRoutesByGroup(group.key));
    expect(grouped).toHaveLength(HUB_ROUTES.length);
    expect(new Set(grouped.map((route) => route.key)).size).toBe(HUB_ROUTES.length);
  });

  it('marks routes without a cheap GET as registered-only', () => {
    const noProbe = HUB_ROUTES.filter((route) => route.probe === null);
    expect(noProbe.length).toBeGreaterThan(0);
    for (const route of noProbe) {
      expect(summarizeHubRoutes({ [route.key]: 'ok' }).total).toBe(HUB_ROUTES.length);
    }
  });

  it('summarizes only probed routes in the online ratio', () => {
    const statuses: Record<string, HubRouteStatus> = {};
    for (const route of HUB_ROUTES) statuses[route.key] = route.probe ? 'unknown' : 'registered';
    const blank = summarizeHubRoutes(statuses);
    expect(blank.hasResult).toBe(false);
    expect(blank.ratio).toBe(0);
    expect(blank.total).toBe(HUB_ROUTES.length);

    const probedKeys = HUB_ROUTES.filter((route) => route.probe).map((route) => route.key);
    statuses[probedKeys[0]] = 'ok';
    statuses[probedKeys[1]] = 'degraded';
    statuses[probedKeys[2]] = 'offline';
    statuses[probedKeys[3]] = 'auth';
    const mixed = summarizeHubRoutes(statuses);
    expect(mixed.probed).toBe(probedKeys.length);
    expect(mixed.online).toBe(1);
    expect(mixed.degraded).toBe(2);
    expect(mixed.offline).toBe(1);
    expect(mixed.hasResult).toBe(true);
    expect(mixed.ratio).toBeCloseTo(1 / probedKeys.length, 5);
  });

  it('degrades quietly when there is no status data at all', () => {
    const empty = summarizeHubRoutes(null);
    expect(empty.total).toBe(HUB_ROUTES.length);
    expect(empty.hasResult).toBe(false);
    expect(empty.ratio).toBe(0);
  });

  it('only counts a real 2xx probe as online', () => {
    expect(isHubRouteOnline('ok')).toBe(true);
    for (const status of ['unknown', 'degraded', 'auth', 'offline', 'registered'] as HubRouteStatus[]) {
      expect(isHubRouteOnline(status)).toBe(false);
    }
  });

  it('exposes readable status labels and short endpoint tails', () => {
    expect(hubRouteStatusLabel('ok')).toBe('在线');
    expect(hubRouteStatusLabel('registered')).toBe('已登记');
    expect(hubRouteStatusLabel('auth')).toBe('需登录');
    expect(endpointTail('/api/v1/dashboard/capabilities')).toBe('dashboard/capabilities');
    expect(endpointTail('/api/v1/notepad')).toBe('notepad');
    expect(endpointTail('/api/v1/a-very-long-module-name/another-extremely-long-endpoint')).toContain('…');
  });
});
