import apiClient from './index';
import { toCamelCase } from './utils';
import type { AnalysisReport, MarketPhaseSummary } from '../types/analysis';

/**
 * 公共池报告：**任何账户跑过的分析都能被其它账户直接打开**（跨用户共享）。
 *
 * 背景（2026-10-16 用户诉求）：分析历史按用户分库，别人跑过的报告本账户看不到，
 * 点开个股只能重新提交任务 → 用户看到"正在分析 / 等待"。现在点开先查这里：
 * 有就直接渲染（不等待、不弹进度），旧了再在后台静默刷新。
 */
export interface PoolAnalysisResponse {
  available: boolean;
  code?: string;
  name?: string;
  /** 池行 id（个股栏里的条目 id 就取它的相反数） */
  poolId?: number | null;
  generatedAt?: string | null;
  ageSeconds?: number | null;
  /** 超过保鲜期（默认 12h）：仍可直接看，但建议后台刷新 */
  stale?: boolean;
  source?: string;
  model?: string;
  report?: AnalysisReport | null;
  message?: string;
}

export interface PoolAnalysisStats {
  total: number;
  fresh24h: number;
  newestAt?: string | null;
  oldestAt?: string | null;
  maxAgeHours?: number;
  /** 池内**去后缀去重**后的只数（同一只票可能既有裸码行又有 `000333.SZ` 行） */
  distinctTotal?: number;
  /** 其中**属于本次台账样本**的只数（覆盖率分子） */
  matchedTotal?: number;
  /** 池里有、但不在本次台账样本里的只数 */
  outsideSample?: number;
  /** 台账样本总数（覆盖率分母） */
  universeSize?: number;
  /** 覆盖率（%）= matchedTotal / universeSize（分子分母同源，去后缀去重后算） */
  coveragePct?: number | null;
  /** 最近"点开却没有"的票数（下一跳预热优先补它们） */
  recentMisses?: number;
  /** 这一跳的补池预算：谁在占 worker、池子还能占几个 */
  queue?: {
    maxWorkers?: number;
    poolCap?: number;
    poolPending?: number;
    poolProcessing?: number;
    userPending?: number;
    userProcessing?: number;
    budget?: number;
    reason?: string | null;
  } | null;
  /** 写回失败可见性：窗口内条数 + 最近一次的原因/记录（以前只在日志里） */
  writeback?: {
    windowHours?: number;
    failedInWindow?: number;
    failedAllTime?: number;
    lastFailureAt?: string | null;
    lastFailureReason?: string | null;
    lastFailureCode?: string | null;
    lastFailureRecord?: number | null;
  } | null;
}

/** 公共池条目（个股栏用）：形状与 `historyApi.getStockBarList()` 的 items 对齐 */
export interface PoolBarItem {
  /** 负数：池行 id 的相反数（历史记录主键恒为正，天然分区） */
  id: number;
  poolId: number;
  stockCode: string;
  stockName?: string;
  reportType?: string;
  sentimentScore?: number | null;
  operationAdvice?: string | null;
  action?: string | null;
  actionLabel?: string | null;
  analysisCount: number;
  lastAnalysisTime?: string | null;
  modelUsed?: string;
  /** 市场阶段（与 /history/stocks 的卡面字段对齐） */
  marketPhaseSummary?: MarketPhaseSummary | null;
  poolSource?: string | null;
}

export interface PoolBarListResponse {
  total: number;
  items: PoolBarItem[];
}

/** 一键把池里那份落成本账户历史的结果 */
export interface PoolImportResult {
  ok: boolean;
  code?: string;
  /** 本账户新落下的（或已存在的）那条分析历史 id */
  recordId?: number;
  poolId?: number | null;
  poolGeneratedAt?: string | null;
}

export const poolAnalysisApi = {
  /** 取公共池里这只票的报告（无则 available=false） */
  async get(code: string): Promise<PoolAnalysisResponse> {
    const { data } = await apiClient.get<Record<string, unknown>>('/api/v1/pool/analysis', {
      params: { code },
      silent: true,
    });
    return toCamelCase<PoolAnalysisResponse>(data);
  },

  /** 池覆盖情况（预热进度） */
  async stats(): Promise<PoolAnalysisStats> {
    const { data } = await apiClient.get<Record<string, unknown>>('/api/v1/pool/analysis/stats', { silent: true });
    return toCamelCase<PoolAnalysisStats>(data);
  },

  /**
   * 池里的个股列表（最新在前）——个股栏把池报告并进列表时用。
   *
   * `viewedCodes` 是第二路来源：本账户看过的池报告，池子长大后它们会掉出"最新 N 只"
   * 窗口，一起带上才能"既看到最新的、又保住看过的"（2026-10-17 用户诉求 ④）。
   */
  async list(limit = 120, viewedCodes: string[] = []): Promise<PoolBarListResponse> {
    const codes = viewedCodes.map((code) => code.trim()).filter(Boolean).slice(0, 60);
    const { data } = await apiClient.get<Record<string, unknown>>('/api/v1/pool/analysis/list', {
      params: codes.length ? { limit, codes: codes.join(',') } : { limit },
      silent: true,
    });
    const parsed = toCamelCase<PoolBarListResponse>(data);
    return { total: parsed.total ?? 0, items: parsed.items ?? [] };
  },

  /**
   * 把池里那份报告**照搬**成本账户的一条历史（2026-10-17 用户诉求 ①）。
   *
   * 口径：不烧模型、秒回；之后它和本账户自己跑出来的记录一模一样（能看诊断、能删、能进个股栏）。
   * 想要本账户自己的**新**报告，仍然走「重新分析」（那条才烧模型）。幂等：同一份池报告重复导入返回同一条。
   */
  async importToAccount(code: string): Promise<PoolImportResult> {
    const { data } = await apiClient.post<Record<string, unknown>>('/api/v1/pool/analysis/import', null, {
      params: { code },
    });
    return toCamelCase<PoolImportResult>(data);
  },
};
