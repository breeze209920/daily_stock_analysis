import type { AxiosInstance } from 'axios';

import { isApiEnvelope } from './utils';
import { toCamelCase } from './utils';

/**
 * 统一响应包络解包拦截器（全量响应包迁移 opt-in 配套，默认不安装）。
 *
 * 背景：后端 opt-in 开启后会把 /api/v1/ 的 2xx JSON 响应统一包成
 * `{success, message, data}`。前端 90+ 处直接消费 `response.data` 的调用点
 * 期望的是裸数据，因此需要一个全局拦截器把包络透明还原为裸数据，
 * 使这些消费点零改动即可对齐。
 *
 * 设计约束：
 * - 只处理成功响应（本拦截器挂在 response.use 的成功分支）；错误响应仍走
 *   api/index.ts 既有错误拦截器，保持 `detail` 结构不变。
 * - 只对「确认为包络」的响应解包：数组 / 裸对象 / SSE 文本等原样透传，
 *   因此即便后端只对部分端点开启包络，或静态部署模式（VITE_STATIC_DATA=1）
 *   返回裸 JSON，行为都与现状一致。
 * - 必须由调用方显式安装；默认不安装 => 零行为变化。
 */
export function installEnvelopeUnwrapInterceptor(client: AxiosInstance): () => void {
  const id = client.interceptors.response.use((response) => {
    const payload = response.data;
    // 拦截器只在「确实携带 data 字段」时解包：错误型包络（success:false /
    // detail）与裸数据一律透传，避免把成功响应错误地解成 undefined。
    if (isApiEnvelope(payload) && 'data' in (payload as Record<string, unknown>)) {
      // 与 unwrapEnvelope 保持一致：先 camelCase 化再取 data，
      // 避免包络内业务字段仍是 snake_case。
      response.data = toCamelCase<{ data?: unknown }>(payload).data;
    }
    return response;
  });
  return () => client.interceptors.response.eject(id);
}

/** 供测试与显式场景复用：是否应依据环境变量安装拦截器。 */
export function envelopeInterceptorEnabled(env: Record<string, string | undefined>): boolean {
  const raw = (env.VITE_RESPONSE_ENVELOPE ?? '').trim().toLowerCase();
  return raw === '1' || raw === 'true' || raw === 'yes' || raw === 'on';
}
