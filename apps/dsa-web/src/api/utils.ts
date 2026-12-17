import camelcaseKeys from 'camelcase-keys';

/**
 * 将 snake_case 对象键转换为 camelCase
 * @param data API 响应数据 (snake_case)
 * @returns 转换后的 camelCase 对象
 */
export function toCamelCase<T>(data: unknown): T {
    if (data === null || data === undefined) {
        return data as T;
    }
    return camelcaseKeys(data as Record<string, unknown>, { deep: true }) as T;
}

/**
 * 统一 API 包络解包：把 snake_case 响应转为 camelCase 后取出 data 字段。
 * 收敛 acceptance / dashboard / monitorAgents 三处逐字复制的 Envelope + unwrap 实现。
 * detail 支持 string 或 { message }，两者都作为错误文案兜底，语义与原实现一致。
 */
/** 去掉值为 undefined 的键：收敛 alerts / decisionSignals 两处重复实现。 */
export function omitUndefined(input: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(input).filter(([, value]) => value !== undefined),
  );
}

export interface ApiEnvelope<T> {
  success?: boolean;
  message?: string | null;
  data?: T;
  detail?: string | { message?: string };
}

/**
 * 判断一个响应体是否为统一包络（全量响应包迁移 opt-in 基础设施）。
 *
 * 判定条件：非空对象、非数组，且同时具备 ``success`` 与 ``data`` 键。
 * 这样既能识别后端 ``{success,message,data}`` 包络，又不会把含 ``data``
 * 字段的普通业务对象（如 ``{detail:{...}}`` 或领域模型）误判为包络。
 */
export function isApiEnvelope(payload: unknown): payload is ApiEnvelope<unknown> {
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return false;
  const probe = payload as Record<string, unknown>;
  if (!('success' in probe)) return false;
  // 标准包络（含 data）或错误型包络（含 detail）都视为包络；
  // 后者保留既有「解包时报错」语义，避免把后端错误体当裸数据透传。
  return 'data' in probe || 'detail' in probe || 'message' in probe;
}

/**
 * 统一 API 包络解包（双模，向后兼容）。
 *
 * - 若 payload 是包络：取出 data 字段（行为与迁移前完全一致）；
 * - 若 payload 是裸数据：原样返回，使同一 helper 可用于尚未迁移的端点。
 *
 * 这样在后端 opt-in 开启「全量包络」后，既有 15 处调用点无需任何改动即可继续工作，
 * 同时为后续逐端点迁移提供统一的解包入口。
 */
export function unwrapEnvelope<T>(payload: unknown): T {
  if (!isApiEnvelope(payload)) {
    return payload as T;
  }
  const parsed = toCamelCase<ApiEnvelope<T>>(payload);
  if (!parsed || parsed.data === undefined) {
    const detail = parsed?.detail;
    const message = typeof detail === 'string' ? detail : detail?.message;
    throw new Error(message || '接口返回缺少 data 字段');
  }
  return parsed.data;
}
