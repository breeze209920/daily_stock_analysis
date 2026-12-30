/**
 * 设计令牌运行时访问层。
 *
 * 颜色唯一真源是 `src/index.css` 的 `:root`：
 * - `--palette-*`：统一色板（hex 原值，明暗主题一致），供 canvas / 图表库 / 内联样式 / SVG 属性使用；
 * - `--semantic-*`：语义别名（随主题切换），用于 Tailwind 语义类或纯 CSS 场景。
 *
 * 使用约定：
 * - TS/TSX 统一用 `palette('red-09')` 取色：返回解析后的 hex，可直接用于 canvas、
 *   lightweight-charts、SVG 属性、内联 style 以及 `${color}22` 这类 alpha 拼接；
 * - 纯 CSS 文件直接写 `var(--palette-red-09)`；
 * - 业务代码不再写死 hex，新增色值先登记到 `index.css` 色板段（半透明变体命名：基色令牌 + `a` + alpha，如 `red-09a22`）。
 */

const paletteCache = new Map<string, string>();

function readRootToken(name: string): string {
  if (typeof window === 'undefined' || typeof document === 'undefined') return '';
  try {
    return window.getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  } catch {
    return '';
  }
}

/** 读取 `:root` 上的令牌原始值。不缓存，适合随主题切换的语义令牌。 */
export function resolveToken(name: string, fallback = ''): string {
  return readRootToken(name) || fallback;
}

/**
 * 读取统一色板令牌（`red-09` → `--palette-red-09`）。
 * 色板值不随主题变化，首次解析成功后缓存；测试或热更新改了色板可调用 resetPaletteCache()。
 * 解析不到时返回 fallback 且不写入缓存，避免环境未就绪时把空值固化下来。
 */
export function palette(key: string, fallback = ''): string {
  const name = `--palette-${key}`;
  const cached = paletteCache.get(name);
  if (cached !== undefined) return cached;
  const value = readRootToken(name) || fallback;
  if (value) paletteCache.set(name, value);
  return value;
}

/** 清空色板解析缓存（主题/令牌热更新、测试环境注入令牌后调用）。 */
export function resetPaletteCache(): void {
  paletteCache.clear();
}
