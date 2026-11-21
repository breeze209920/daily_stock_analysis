/**
 * 模块自动验收闭环接口
 *
 * 对应后端（`api/v1/endpoints/acceptance.py`）：
 * - GET  /api/v1/acceptance/status  两个模块的实时体检结论 / 修复结果 / 调度状态
 * - GET  /api/v1/acceptance/audit   最近若干轮审计记录
 * - POST /api/v1/acceptance/run     人工触发一轮验收（异步，管理员）
 *
 * 契约：每个模块固定 10 项 `checks`，前端按 `X/10` 展示；`level` 只有 ok/warn/fail 三档。
 */

import apiClient from './index';
import { toCamelCase } from './utils';

export type AcceptanceLevel = 'ok' | 'warn' | 'fail';

export interface AcceptanceCheck {
  key: string;
  label: string;
  level: AcceptanceLevel;
  detail: string;
}

export interface AcceptanceRepairAction {
  key: string;
  action: string;
  ok: boolean;
  skipped: boolean;
  detail: string;
}

export interface AcceptanceModuleStatus {
  module: string;
  label: string;
  status: AcceptanceLevel;
  checkedAt: string;
  summary: string;
  passed: number;
  warn: number;
  fail: number;
  total: number;
  checks: AcceptanceCheck[];
  metrics: Record<string, unknown>;
  running: boolean;
  lastRunAt?: string | null;
  lastRunId?: string | null;
  repairs?: AcceptanceRepairAction[];
  trigger?: string;
}

export interface AcceptanceScheduler {
  startedAt: string | null;
  tickSeconds: number | null;
  alive: boolean;
  enabled: boolean;
}

export interface AcceptanceStatus {
  modules: AcceptanceModuleStatus[];
  running: string[];
  scheduler: AcceptanceScheduler;
  auditDir: string;
  checkedAt: string;
}

export interface AcceptanceAuditRecord {
  runId: string;
  module: string;
  trigger: string;
  startedAt: string;
  finishedAt: string;
  durationMs: number;
  before: { status: AcceptanceLevel; summary: string; checks: AcceptanceCheck[] };
  repairs: AcceptanceRepairAction[];
  after: { status: AcceptanceLevel; summary: string; checks: AcceptanceCheck[] };
  metrics: Record<string, unknown>;
  ok: boolean;
}

interface Envelope<T> {
  success?: boolean;
  data?: T;
  detail?: string | { message?: string };
}

function unwrap<T>(payload: unknown): T {
  const parsed = toCamelCase<Envelope<T>>(payload);
  if (!parsed || parsed.data === undefined) {
    const detail = parsed?.detail;
    const message = typeof detail === 'string' ? detail : detail?.message;
    throw new Error(message || '接口返回缺少 data 字段');
  }
  return parsed.data;
}

export const acceptanceApi = {
  async getStatus(): Promise<AcceptanceStatus> {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/acceptance/status',
      { silent: true },
    );
    return unwrap<AcceptanceStatus>(response.data);
  },

  async getAudit(limit = 20, day?: string): Promise<AcceptanceAuditRecord[]> {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/acceptance/audit',
      { params: { limit, ...(day ? { day } : {}) }, silent: true },
    );
    return unwrap<{ records: AcceptanceAuditRecord[] }>(response.data).records ?? [];
  },

  async run(module: 'all' | 'market_ledger' | 'next_day_prediction' = 'all'): Promise<{
    module: string;
    started: string[];
  }> {
    const response = await apiClient.post<Record<string, unknown>>(
      '/api/v1/acceptance/run',
      undefined,
      { params: { module }, silent: true },
    );
    return unwrap<{ module: string; started: string[] }>(response.data);
  },
};
