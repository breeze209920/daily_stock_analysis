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
  data?: T;
  detail?: string | { message?: string };
}

export function unwrapEnvelope<T>(payload: unknown): T {
  const parsed = toCamelCase<ApiEnvelope<T>>(payload);
  if (!parsed || parsed.data === undefined) {
    const detail = parsed?.detail;
    const message = typeof detail === 'string' ? detail : detail?.message;
    throw new Error(message || '接口返回缺少 data 字段');
  }
  return parsed.data;
}
