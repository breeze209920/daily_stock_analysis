/**
 * 持仓打通模块 · 类型定义
 *
 * 目标路径：apps/dsa-web/src/types/holdings.ts
 * 说明：真实持仓账本前端类型。字段口径与后端 /api/v1/holdings/list 对齐。
 */

/** 持仓账本来源：决定平仓/增仓走哪个弹窗与哪张账本 */
export type HoldingSource = 'portfolioBacked' | 'pendingImport';

/** 单只真实持仓 */
export interface RealHolding {
  /** 展示序号（当日强度名次或录入序） */
  rank: string;
  code: string;
  name: string;
  /** 每股成本（元） */
  cost: number;
  /** 现价（元） */
  price: number;
  /** 持仓数量（股） */
  qty: number;
  /** 今日涨跌幅（百分数，如 -4.90 表示 -4.90%） */
  todayPct: number;
  /** 账本来源 */
  source: HoldingSource;
  /** 关联的真实持仓 id（portfolioBacked 用） */
  realTradeId?: number | null;
  /** 关联的锁定持仓 code（pendingImport 用） */
  lockedCode?: string | null;
  /** 「持有不动」标记 */
  held?: boolean;

  /** —— 四价预测（来自现有 HLC 预测能力）—— */
  predCostPct?: number;
  predNextPct?: number;
  predO?: number;
  predH?: number;
  predL?: number;
  predC?: number;
  confLabel?: string;
  confPct?: number;
  /** 风控状态色：涨/跌/需手动 → 对应左沿色条 */
  riskState?: 'up' | 'down' | 'manual';

  /** —— 持仓判断 —— */
  judge?: string;
  pool?: string;
  plan?: string;
  stop?: string;
  target?: string;
}

/** 账户资金汇总，与持仓面板统计条一致 */
export interface FundSummary {
  totalFund: number;
  cash: number;
  realized: number;
}

/** /api/v1/holdings/list 响应 */
export interface HoldingsListResponse {
  items: RealHolding[];
  fund: FundSummary;
}

/** 交易动作 */
export type TradeKind = 'close' | 't' | 'add';

/** 成交请求体 */
export interface TradeRequest {
  code: string;
  kind: TradeKind;
  source: HoldingSource;
  /** 平仓/买入价（元/股） */
  price: number;
  /** 数量（股）。做T为参与做T的数量 */
  qty: number;
  /** 做T买回价（元/股），仅 kind==='t' 使用 */
  buyBackPrice?: number;
  /** portfolio 关联 id / locked code，供后端定位账本 */
  realTradeId?: number | null;
  lockedCode?: string | null;
}

/** 交易弹窗统一 props 契约（两个账本弹窗共用，避免各自定义） */
export interface TradeDialogProps {
  code: string;
  title: string;
  mode: TradeKind;
  price: number;
  qty: number;
  cost: number;
  onCancel: () => void;
  onConfirm: (payload: {
    price: number;
    qty: number;
    buyBackPrice?: number;
  }) => void | Promise<void>;
}
