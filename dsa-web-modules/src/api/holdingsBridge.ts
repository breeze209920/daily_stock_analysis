/**
 * 真实持仓打通 · API 集合
 *
 * 目标路径：apps/dsa-web/src/api/holdingsBridge.ts
 * 惯例：统一使用 apiClient + unwrap（见 src/api/notepad.ts / sanctum.ts）。
 *
 * 后端路由（需在 FastAPI 侧实现，见接入说明）：
 *   GET  /api/v1/holdings/list     → 真实持仓 + 资金汇总
 *   POST /api/v1/holdings/trade    → 平仓 / 做T / 增仓（按 source 分流账本）
 */
import apiClient from './index';
import type {
  HoldingsListResponse,
  TradeRequest,
} from '../types/holdings';

const BASE = '/api/v1/holdings';

// 项目 apiClient 的返回形态：{ code, data, msg } 或直接 data。
// 按工程既有 unwrap 惯例解包；如你的 apiClient 已自动解包，unwrapper 直接返回 r 即可。
type ApiEnvelope<T> = { code?: number; data?: T; msg?: string };
function unwrap<T>(r: ApiEnvelope<T> | T): T {
  if (r && typeof r === 'object' && 'data' in (r as ApiEnvelope<T>)) {
    return (r as ApiEnvelope<T>).data as T;
  }
  return r as T;
}

/** 拉取真实持仓（入口角标与面板共用这一份数据） */
export async function listHoldings(): Promise<HoldingsListResponse> {
  const r = await apiClient.get<ApiEnvelope<HoldingsListResponse>>(`${BASE}/list`);
  return unwrap(r);
}

/**
 * 提交一笔交易。后端按 source 分流账本：
 *   pendingImport    → lockedStocks（平仓=unlockStock，增仓=addTransaction(buy)，做T=sell+buy）
 *   portfolioBacked  → portfolio 主库（平仓后联动 unlockStock 清理关联 lockedStock）
 */
export async function submitTrade(req: TradeRequest): Promise<HoldingsListResponse> {
  const r = await apiClient.post<ApiEnvelope<HoldingsListResponse>>(
    `${BASE}/trade`,
    req,
  );
  return unwrap(r);
}

/** 手工新增持仓。estAmount = 买入价 × 数量，避免「成本变 0.56」的单价/金额口径错误。 */
export async function addHolding(payload: {
  name: string;
  code: string;
  estAmount: number;
  quantity: number;
}): Promise<HoldingsListResponse> {
  const r = await apiClient.post<ApiEnvelope<HoldingsListResponse>>(
    `${BASE}/add`,
    payload,
  );
  return unwrap(r);
}
