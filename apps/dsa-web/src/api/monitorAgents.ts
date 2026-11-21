/**
 * 盯盘大屏模块化 Agent 接口
 *
 * 对应后端（`api/v1/endpoints/monitor_agents.py`）：
 * - GET  /api/v1/monitor-agents/agents
 * - POST /api/v1/monitor-agents/agents/{key}/toggle
 * - GET  /api/v1/monitor-agents/run/{code}
 * - GET  /api/v1/monitor-agents/agents/{key}/run/{code}
 *
 * 约定：10 个单元的输出统一为 `MonitorAgentOutput`，前端只消费该契约；
 * 四价结果复用 `types/ohlc.ts` 的标准字段，不新增一套价格口径。
 */

import apiClient from './index';
import { toCamelCase } from './utils';

export type AgentStatus = 'ok' | 'insufficient' | 'skipped' | 'error' | 'timeout' | 'tripped';
export type AgentBias = 'bullish' | 'bearish' | 'neutral';
export type ValidationVerdict = 'pass' | 'warn' | 'reject';

export interface MonitorAgentOutput {
  key: string;
  label: string;
  dimension: string;
  status: AgentStatus;
  score: number | null;
  bias: AgentBias;
  confidence: number;
  weight: number;
  features: Record<string, unknown>;
  payload: Record<string, unknown>;
  notes: string[];
  error: string | null;
  elapsedMs: number;
  /** 排队等待时长（毫秒），用于观察并行层资源争抢。 */
  queueMs?: number;
  /** 执行次数（含重试），大于 1 表示发生过异常重试。 */
  attempts?: number;
}

export interface MonitorAgentDescriptor {
  key: string;
  label: string;
  dimension: string;
  description: string;
  weight: number;
  directional: boolean;
  minBars: number;
  enabled: boolean;
  runOrder: number;
  prerequisites: string[];
}

export interface MonitorAgentConsensus {
  score: number;
  bias: AgentBias;
  tiltPct: number;
  agreement: number;
  participation: number;
  votes: Array<{
    key: string;
    label: string;
    score: number;
    bias: AgentBias;
    confidence: number;
    effectiveWeight: number;
    contribution: number;
  }>;
  riskFlags: string[];
}

export interface MonitorAgentValidation {
  verdict: ValidationVerdict;
  issues: string[];
  warnings: string[];
  checks: Record<string, unknown>;
}

export interface MonitorAgentSummary {
  total: number;
  ok: number;
  skipped: number;
  insufficient: number;
  error: number;
  /** 以下为调度层新增计数，旧版后端不返回时为 undefined。 */
  timeout?: number;
  tripped?: number;
  retried?: number;
  elapsedMs?: number;
  verdict: ValidationVerdict | null;
  overall: 'ok' | 'degraded' | 'blocked' | 'unavailable';
  bias: AgentBias;
  score: number | null;
  confidence: number;
}

export interface MonitorAgentRun {
  schemaVersion: number;
  code: string;
  asOf: string | null;
  source: string;
  generatedAt: string;
  marketCode: string | null;
  agents: MonitorAgentOutput[];
  consensus: MonitorAgentConsensus | null;
  ohlc: Record<string, unknown> | null;
  validation: MonitorAgentValidation | null;
  summary: MonitorAgentSummary;
  registry: MonitorAgentDescriptor[];
}

export interface MonitorAgentCatalog {
  masterEnabled: boolean;
  agents: MonitorAgentDescriptor[];
}

export interface MonitorAgentDebug {
  schemaVersion: number;
  code: string;
  asOf: string | null;
  source: string;
  generatedAt: string;
  agent: MonitorAgentOutput;
  trace: MonitorAgentOutput[];
  summary: MonitorAgentSummary;
  registry: MonitorAgentDescriptor[];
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

export const monitorAgentsApi = {
  async getAgents(): Promise<MonitorAgentCatalog> {
    const response = await apiClient.get<Record<string, unknown>>(
      '/api/v1/monitor-agents/agents',
      { silent: true },
    );
    return unwrap<MonitorAgentCatalog>(response.data);
  },

  async toggle(key: string, enabled: boolean): Promise<{ key: string; enabled: boolean }> {
    const response = await apiClient.post<Record<string, unknown>>(
      `/api/v1/monitor-agents/agents/${encodeURIComponent(key)}/toggle`,
      { enabled },
      { silent: true },
    );
    return unwrap<{ key: string; enabled: boolean }>(response.data);
  },

  async run(code: string, refresh = false): Promise<MonitorAgentRun> {
    const response = await apiClient.get<Record<string, unknown>>(
      `/api/v1/monitor-agents/run/${encodeURIComponent(code)}`,
      { params: refresh ? { refresh: true } : undefined, silent: true },
    );
    return unwrap<MonitorAgentRun>(response.data);
  },

  async runSingle(key: string, code: string, refresh = false): Promise<MonitorAgentDebug> {
    const response = await apiClient.get<Record<string, unknown>>(
      `/api/v1/monitor-agents/agents/${encodeURIComponent(key)}/run/${encodeURIComponent(code)}`,
      { params: refresh ? { refresh: true } : undefined, silent: true },
    );
    return unwrap<MonitorAgentDebug>(response.data);
  },
};
