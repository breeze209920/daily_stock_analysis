/**
 * 个股详情跳转（统一入口，与四价强弱榜 / 临时持仓对齐）
 *
 * 目标路径：apps/dsa-web/src/utils/navigation.ts
 * 优先级：宿主注入的全局桥接 > 站内 hash 路由。
 * 真实工程若有 onSelectStock 上下文，直接传入即可覆盖默认行为。
 */
export type SelectStockHandler = (code: string, name: string) => void;

const DEFAULT: SelectStockHandler = (code) => {
  if (typeof window === 'undefined') return;
  const w = window as unknown as { __selectStock?: SelectStockHandler };
  if (typeof w.__selectStock === 'function') w.__selectStock(code, code);
  else window.location.hash = `#/stock/${code}`;
};

/** 归一化：未传 handler 时用默认跳转，保证任何组件都不会死点击 */
export function resolveSelectStock(fn?: SelectStockHandler): SelectStockHandler {
  return fn ?? DEFAULT;
}
