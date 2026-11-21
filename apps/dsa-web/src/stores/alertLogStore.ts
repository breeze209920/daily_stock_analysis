/**
 * 「今日风控预警日志」全局 store
 *
 * 背景：
 *   该日志原先只是 StockBar 组件内部的 useState，只有个股栏自己能写入；
 *   主页新增的「资金管理」模块无法向同一份日志追加记录。这里把它提升为全局 store，
 *   让「个股栏盯盘（StockBar）」与「资金管理（FundManagementPanel）」共写同一份日志，
 *   满足需求：「所有交易信号和操作记录自动同步至今日预警日志」。
 *
 * 说明：
 *   - 日志仍是会话内内存态（刷新页面即清空），保持与原有行为一致，未引入后端存储；
 *   - 单条结构在原字段基础上**新增可选字段**（价格/数量/盈亏），旧调用方传 4 个参数即可，
 *     不破坏 StockBar 现有逻辑。
 */
import { create } from 'zustand';

/**
 * 日志类型：前 7 个为原有类型（个股栏盯盘用），后 3 个为资金管理模块新增；
 * `lh_near` / `lh_imminent` 为预测四价高低点（LH）分级预警。
 */
export type AlertLogType =
  | 'entry'
  | 'profit'
  | 'loss'
  | 'crash'
  | 'surge'
  | 'plunge'
  | 'target'
  | 'buy'
  | 'sell'
  | 'signal'
  | 'lh_near'
  | 'lh_imminent';

export interface AlertLogItem {
  id: string;
  code: string;
  name: string;
  type: AlertLogType;
  message: string;
  /** 时间戳（本地 HH:mm:ss） */
  time: string;
  /** [资金管理] 触发/成交价格 */
  price?: number;
  /** [资金管理] 数量（股） */
  quantity?: number;
  /** [资金管理] 该笔盈亏金额 */
  pnl?: number;
  /** [资金管理] 该笔盈亏百分比 */
  pnlPct?: number;
  /** [资金管理] 操作类型文案（买入 / 卖出 / 信号） */
  action?: string;
}

/** 资金管理模块追加日志时可携带的补充字段。 */
export interface AlertLogExtra {
  price?: number;
  quantity?: number;
  pnl?: number;
  pnlPct?: number;
  action?: string;
}

/** 日志上限：原实现为 20，资金管理会写入更多交易记录，放宽到 60 条。 */
const MAX_LOGS = 60;

interface AlertLogState {
  logs: AlertLogItem[];
  /** 追加一条日志（头部插入）。签名与原 StockBar.addAlertLog 兼容。 */
  addLog: (
    code: string,
    name: string,
    type: AlertLogType,
    message: string,
    extra?: AlertLogExtra,
  ) => void;
  /** 清空今日日志 */
  clearLogs: () => void;
}

const nowHms = () =>
  new Date().toLocaleTimeString('zh-CN', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });

export const useAlertLogStore = create<AlertLogState>((set) => ({
  logs: [],
  addLog: (code, name, type, message, extra) =>
    set((state) => {
      const entry: AlertLogItem = {
        id: `${code}_${type}_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
        code,
        name,
        type,
        message,
        time: nowHms(),
        ...extra,
      };
      return { logs: [entry, ...state.logs].slice(0, MAX_LOGS) };
    }),
  clearLogs: () => set({ logs: [] }),
}));
