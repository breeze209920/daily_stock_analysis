/** 新股自动识别与提醒系统 —— 与后端 `/api/v1/new-stocks` 契约对齐的 TS 类型定义 */

/** 新股所处阶段：仍在无涨跌幅限制期内 / 已转正（无涨跌幅期按板块不同） */
export type NewStockState = 'in_window' | 'regular';

/** 上市板块：主板 / 创业板 / 科创板 / 北交所 */
export type NewStockBoard = 'main' | 'gem' | 'star' | 'bse';

/** 人工复核状态 */
export type NewStockReviewStatus = 'none' | 'pending' | 'confirmed' | 'rejected';

/** 列表筛选状态（后端 status 查询参数） */
export type NewStockStatusFilter = 'all' | 'in_window' | 'regular' | 'review';

/** 提醒类型：窗口倒数第 1 天 / 窗口最后一天 / 已转正 */
export type NewStockNoticeType = 'window_t_minus_1' | 'window_last_day' | 'promoted';

export type NewStockNoticeSeverity = 'warning' | 'info';

/** 复核决策：通过 / 驳回 / 修正上市日 */
export type NewStockReviewDecision = 'confirm' | 'reject' | 'correct';

/** 单一数据源取值 */
export interface NewStockSourceValue {
  key: string;
  label: string;
  value: string | null;
  ok: boolean;
}

/** 首个交易日证据（K 线校验） */
export interface NewStockEvidence {
  firstBar: string | null;
  barsCount: number | null;
  ipoDate: string | null;
}

/** 单只新股识别结果 */
export interface NewStockItem {
  code: string;
  name: string;
  listingDate: string | null;
  /** 上市板块 */
  board: NewStockBoard;
  /** 板块中文名（主板 / 创业板 / 科创板 / 北交所） */
  boardLabel: string;
  /** 上市后无涨跌幅限制的交易日数（主板 0 / 创业板·科创板 5 / 北交所 1） */
  noLimitTradingDays: number;
  /** 无涨跌幅期结束后的涨跌幅限制（主板 10 / 创业板·科创板 20 / 北交所 30） */
  afterLimitPct: number;
  firstTradingDate: string | null;
  regularStartDate: string | null;
  tradingDaysElapsed: number;
  /** 距无涨跌幅期结束还剩几个交易日（主板恒为 0） */
  remainingWindowDays: number;
  state: NewStockState;
  /** 后端按板块生成的板块感知状态文案，前端直接展示 */
  stateLabel: string;
  verified: boolean;
  verifiedBy: 'exchange' | 'multi_source' | null;
  conflict: boolean;
  conflictDetail: string | null;
  reviewStatus: NewStockReviewStatus;
  reviewNote: string | null;
  reviewedAt: string | null;
  lastComputedAt: string;
  sources: NewStockSourceValue[];
  evidence: NewStockEvidence;
}

/** `GET /list` 数据体 */
export interface NewStockListResponse {
  items: NewStockItem[];
  updatedAt: string | null;
  /** 兼容字段：后端固定返回 5，不再视为所有板块的统一窗口 */
  windowTradingDays: number;
}

/** `GET /list` 查询参数 */
export interface NewStockListParams {
  status?: NewStockStatusFilter;
  limit?: number;
}

/** `POST /refresh` 数据体 */
export interface NewStockRefreshResult {
  scanned: number;
  upserted: number;
  conflicts: number;
  verified: number;
  durationMs: number;
  tradingDate: string;
}

/** 单条到期提醒 */
export interface NewStockNotice {
  key: string;
  code: string;
  name: string;
  noticeType: NewStockNoticeType;
  title: string;
  message: string;
  severity: NewStockNoticeSeverity;
}

/** `GET /alerts/today` 数据体 */
export interface NewStockAlertsResponse {
  tradingDate: string;
  notices: NewStockNotice[];
}

/** `GET /stats` 数据体 */
export interface NewStockStats {
  total: number;
  verified: number;
  conflicts: number;
  unverified: number;
  reviewed: number;
  corrected: number;
  accuracyPct: number;
  windowDays: number;
  generatedAt: string;
  suggestions: string[];
}

/** `POST /{code}/review` 请求体 */
export interface NewStockReviewPayload {
  decision: NewStockReviewDecision;
  listingDate?: string;
  note?: string;
}

/** 后端统一响应外壳 */
export interface ApiEnvelope<T> {
  success: boolean;
  data: T;
}
