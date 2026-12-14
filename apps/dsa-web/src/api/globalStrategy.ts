/**
 * 全局最优策略 API（/api/v1/global-strategy）
 *
 * 后端把 P0–P3 量化内核接成单一周期入口；本客户端只做传输与 snake→camel 转换，
 * 不含任何业务判断。三条安全约定在前端必须保持：
 *   · runCycle 默认 dryRun=true，页面不得默认勾选授权；
 *   · 预览请求里没有 outcome 字段，实际结果只能由 settleCycle 事后回填；
 *   · dispatchExecuted 与 dispatchRequested 分开显示，不能混为一谈。
 */
import apiClient from './index';
import { toCamelCase } from './utils';

const BASE = '/api/v1/global-strategy';

export interface GlobalStrategyCycleRequest {
  fourPriceRows?: Array<Record<string, unknown>>;
  positions?: Array<Record<string, unknown>>;
  candidates?: Array<Record<string, unknown>> | null;
  quotes?: Record<string, Record<string, unknown>>;
  features?: Record<string, Record<string, unknown>>;
  predictedByCode?: Record<string, Record<string, unknown>>;
  targetDate?: string | null;
  dryRun?: boolean;
  authorized?: boolean;
  note?: string;
  selection?: Record<string, unknown> | null;
  monitor?: Record<string, unknown> | null;
  exit?: Record<string, unknown> | null;
}

export interface GlobalStrategyCycleResult {
  cycleId: string;
  targetDate: string | null;
  status: string;
  pipeline: Record<string, unknown>;
  review: Record<string, any>;
  shadowIds: string[];
  dispatch: Array<Record<string, any>>;
  dispatchRequested: boolean;
  dispatchExecuted: boolean;
  createdAtMs: number;
  note: string;
}

export interface GlobalStrategySettleRequest {
  actualByCode: Record<string, Record<string, unknown>>;
  hitSignalsByCode?: Record<string, string[]>;
  missedSignalsByCode?: Record<string, string[]>;
}

export interface GlobalStrategySettleResult {
  cycleId: string;
  matched: number;
  settled: number;
  pending: number;
  review: Record<string, any>;
}

export interface GlobalStrategySettlementRequest {
  targetDate?: string | null;
  /** 允许回填当日（默认 false，严格 T+1）。 */
  allowSameDay?: boolean;
  maxCycles?: number;
}

export interface GlobalStrategySettlementResult {
  scannedCycles: number;
  processedCycles: number;
  settledRecords: number;
  pendingRecords: number;
  cycles: Array<Record<string, any>>;
  errors: Array<Record<string, any>>;
  review: Record<string, any>;
  policy: Record<string, any>;
}

export interface GlobalStrategyReview {
  records?: Record<string, number>;
  signals?: Record<string, any>;
  ohlcAccuracy?: Record<string, any> | null;
  latency?: Record<string, any>;
  calibrationSuggestions?: string[];
  cycles?: Record<string, any>;
}

export interface GlobalStrategyConfig {
  selection: Record<string, any>;
  monitor: Record<string, any>;
  exit: Record<string, any>;
  principles: string[];
  settlement?: Record<string, any>;
  serverDispatchGate: boolean;
  limits: { maxRows: number; maxPositions: number };
}

const CYCLE_TIMEOUT_MS = 90_000;

/** 运行一个周期。默认 dryRun，授权需显式打开且后端总闸已开。 */
export async function runCycle(
  payload: GlobalStrategyCycleRequest,
): Promise<GlobalStrategyCycleResult> {
  const { data } = await apiClient.post(`${BASE}/cycles`, payload, {
    timeout: CYCLE_TIMEOUT_MS,
  });
  return toCamelCase<GlobalStrategyCycleResult>(data);
}

/** 最近周期摘要（倒序）。 */
export async function listCycles(limit = 20): Promise<GlobalStrategyCycleResult[]> {
  const { data } = await apiClient.get(`${BASE}/cycles`, { params: { limit } });
  return toCamelCase<GlobalStrategyCycleResult[]>(data);
}

/** T+1 真实结果回填：唯一允许写入 outcome 的入口。 */
export async function settleCycle(
  cycleId: string,
  payload: GlobalStrategySettleRequest,
): Promise<GlobalStrategySettleResult> {
  const { data } = await apiClient.post(
    `${BASE}/cycles/${encodeURIComponent(cycleId)}/settle`,
    payload,
    { timeout: CYCLE_TIMEOUT_MS },
  );
  return toCamelCase<GlobalStrategySettleResult>(data);
}

/** 真实 T+1 回填：只读日线仓库，缺行保持 pending；默认不回填当日。 */
export async function runSettlement(
  payload: GlobalStrategySettlementRequest = {},
): Promise<GlobalStrategySettlementResult> {
  const { data } = await apiClient.post(`${BASE}/settlements/run`, payload, {
    timeout: CYCLE_TIMEOUT_MS,
  });
  return toCamelCase<GlobalStrategySettlementResult>(data);
}

/** 影子复盘：命中/误报/漏报与 OHLC 精度。 */
export async function getReview(cycleId?: string | null): Promise<GlobalStrategyReview> {
  const { data } = await apiClient.get(`${BASE}/review`, {
    params: cycleId ? { cycle_id: cycleId } : undefined,
  });
  return toCamelCase<GlobalStrategyReview>(data);
}

/** 峰值与动态止盈止损线状态。 */
export async function getState(): Promise<Record<string, Record<string, any>>> {
  const { data } = await apiClient.get(`${BASE}/state`);
  return toCamelCase<Record<string, Record<string, any>>>(data);
}

/** 提醒落地审计（含 dry-run 校验结果）。 */
export async function getAudit(limit = 50): Promise<Array<Record<string, any>>> {
  const { data } = await apiClient.get(`${BASE}/audit`, { params: { limit } });
  return toCamelCase<Array<Record<string, any>>>(data);
}

/** 口径与配置说明，供帮助弹窗使用。 */
export async function getConfig(): Promise<GlobalStrategyConfig> {
  const { data } = await apiClient.get(`${BASE}/config`, { silent: true });
  return toCamelCase<GlobalStrategyConfig>(data);
}

export const globalStrategyApi = {
  runCycle,
  listCycles,
  settleCycle,
  runSettlement,
  getReview,
  getState,
  getAudit,
  getConfig,
};

export default globalStrategyApi;
