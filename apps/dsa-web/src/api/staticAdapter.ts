/**
 * GitHub Pages 静态数据适配器（仅 VITE_STATIC_DATA=1 时启用）。
 *
 * Pages 没有后端：把 axios 请求在原 client 上就地接管——
 *   · GET  → 映射到站点内 `data-api/<端点>.json`（由 scripts/export_static_data.py 从本地 API 导出并提交）
 *   · 写操作 → 一律返回 405（Pages 是只读站），不返回假成功
 *
 * 设计取舍：
 *   - 不改 50+ 个 api/*.ts 模块，只替换 apiClient.defaults.adapter 一处，避免污染业务代码。
 *   - 静态数据缺文件时返回 404（带清晰提示），由原 SWR/错误边界处理，而不是静默给空数组——
 *     静默空数据会让"看着有页面、其实没数据"比明确报错更难排查。
 *   - 写操作一律不假成功：Pages 上提交订单/告警这类动作必须有明确反馈。
 */
import type { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios';

/** data-api 挂载点：相对站点根，Pages 子路径部署由 Vite base 自动注入 */
export const DATA_API_PREFIX = 'data-api';

/** 需要跳过的请求（这些端点在静态模式下没有意义，直接给空/错误） */
const NON_STATIC_PREFIXES = [
  '/api/v1/agent/',
  '/api/v1/stream',
  '/api/v1/events',
] as const;

export interface StaticAdapterOptions {
  /** 站点 base，例如 '/daily_stock_analysis/' */
  base?: string;
  /** 静态数据清单（构建时注入），用于给出更友好的提示 */
  manifest?: Set<string>;
}

function normalizePath(url?: string): string {
  if (!url) return '';
  const withoutQuery = url.split('?')[0] || '';
  return withoutQuery.startsWith('/') ? withoutQuery : `/${withoutQuery}`;
}

/**
 * 把请求映射为静态 JSON 文件名，规则与 scripts/export_static_data.py 的 file_name() 完全一致：
 *   /api/v1/jiayi-score/four-price-rank + {basis, tier}
 *     → jiayi-score__four-price-rank__basis-xxx__tier-yyy.json
 * 只有 `basis`/`tier` 会改变快照内容，因此仅这两个参数进文件名；
 * `limit`（前端本地截取）、`accuracy`（快照未分档）、`target_date`（快照只有一个日期）
 * 一律忽略——否则前端切"高精度"或带日期时会请求到不存在的文件名而 404。
 */
const STATIC_VARIANT_KEYS = ['basis', 'tier'] as const;

export function staticDataPath(
  path: string,
  params?: Record<string, unknown> | null,
): string {
  const clean = normalizePath(path);
  const withoutApi = clean.replace(/^\/api\/v1\//, '').replace(/^\//, '');
  const segments = withoutApi.split('/').filter(Boolean);
  let name = segments.length ? segments.join('__') : 'index';

  const extra = Object.entries(params ?? {})
    .filter(([key, value]) => (STATIC_VARIANT_KEYS as readonly string[]).includes(key)
      && value != null && value !== '' && value !== 'all')
    .map(([key, value]) => [key, String(value)] as [string, string])
    .sort(([a], [b]) => a.localeCompare(b));
  if (extra.length) {
    const suffix = extra.map(([key, value]) => `${key}-${value}`).join('__')
      .replace(/[^A-Za-z0-9_-]/g, '-');
    name = `${name}__${suffix}`;
  }
  return `${DATA_API_PREFIX}/${name}.json`;
}

function makeResponse(config: InternalAxiosRequestConfig, data: unknown,
                      status: number, statusText: string): AxiosResponse {
  return {
    data,
    status,
    statusText,
    headers: {},
    config,
  } as AxiosResponse;
}

/**
 * 静态模式下把 GET 映射到仓库 JSON。
 * 由 api/index.ts 在 VITE_STATIC_DATA=1 时装配。
 */
export function createStaticAdapter(options: StaticAdapterOptions = {}): AxiosAdapter {
  const base = (options.base ?? '').replace(/\/$/, '');
  const cache = new Map<string, Promise<AxiosResponse>>();

  return async function staticAdapter(config: InternalAxiosRequestConfig): Promise<AxiosResponse> {
    const method = (config.method ?? 'get').toLowerCase();
    const path = normalizePath(config.url);
    const params = config.params as Record<string, unknown> | undefined;
    const dataUrl = `${base}/${staticDataPath(path, params)}`;

    if (method === 'get' || method === 'head') {
      if (NON_STATIC_PREFIXES.some((p) => path.startsWith(p))) {
        return makeResponse(config, { error: 'static_mode_unsupported', path }, 405,
          '静态站点不支持该接口');
      }
      let pending = cache.get(dataUrl);
      if (!pending) {
        pending = fetch(dataUrl, { credentials: 'omit' })
          .then((resp) => {
            if (!resp.ok) {
              throw Object.assign(new Error(`静态数据缺失：${dataUrl}（HTTP ${resp.status}）`), {
                isAxiosError: true,
                response: makeResponse(config, {
                  error: 'static_data_missing',
                  path,
                  dataUrl,
                  hint: '请先运行 scripts/export_static_data.py 导出该端点',
                }, resp.status, resp.statusText),
                config,
              });
            }
            return resp.json();
          })
          .then((json) => makeResponse(config, json, 200, 'OK'))
          .catch((err) => {
            cache.delete(dataUrl);
            throw err;
          });
        cache.set(dataUrl, pending);
      }
      return pending;
    }

    // 写操作一律明确拒绝：没有任何本地落库实现，返回 ok:true 会让用户误以为持仓已保存。
    // 需要写能力时请用本地 5173 + 8000 后端。
    return makeResponse(config, {
      error: 'static_mode_write_blocked',
      path,
      message: 'GitHub Pages 是只读静态站点，该操作需要后端服务。',
    }, 405, '静态站点不支持写操作');
  };
}
