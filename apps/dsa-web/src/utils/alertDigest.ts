import type { AlertLogItem, AlertLogType } from '../stores/alertLogStore';

/**
 * 预警严重度分级：用于页眉提醒的频率治理。
 * - critical：亏损 / 闪崩 / 急杀 / LH 即将到达，需要立即处理；
 * - warning：止盈、入场、目标价、买卖与放量急拉等需要关注；
 * - info：LH 接近与一般交易信号，作为提示即可。
 */
export type AlertSeverity = 'critical' | 'warning' | 'info';

export const ALERT_SEVERITY_BY_TYPE: Record<AlertLogType, AlertSeverity> = {
  loss: 'critical',
  crash: 'critical',
  plunge: 'critical',
  lh_imminent: 'critical',
  entry: 'warning',
  profit: 'warning',
  surge: 'warning',
  target: 'warning',
  buy: 'warning',
  sell: 'warning',
  signal: 'info',
  lh_near: 'info',
};

export const ALERT_SEVERITY_LABEL: Record<AlertSeverity, string> = {
  critical: '严重',
  warning: '关注',
  info: '提示',
};

const SEVERITY_RANK: Record<AlertSeverity, number> = {
  critical: 0,
  warning: 1,
  info: 2,
};

export interface AlertSeveritySummary {
  critical: number;
  warning: number;
  info: number;
}

export const severityOfAlert = (type: AlertLogType): AlertSeverity =>
  ALERT_SEVERITY_BY_TYPE[type] ?? 'info';

/** 统计各严重度的原始日志条数（用于折叠态的摘要）。 */
export const summarizeAlertSeverities = (logs: AlertLogItem[]): AlertSeveritySummary => {
  const summary: AlertSeveritySummary = { critical: 0, warning: 0, info: 0 };
  logs.forEach((log) => {
    summary[severityOfAlert(log.type)] += 1;
  });
  return summary;
};

export interface AlertDigestGroup {
  /** 合并键：同一只股票 + 同一提醒类型 */
  key: string;
  /** 最新一条日志（保留原始对象，点击仍可打开该股控制台） */
  log: AlertLogItem;
  severity: AlertSeverity;
  /** 被合并的同类日志条数（≥1） */
  count: number;
}

/**
 * 按「股票 + 类型」合并重复提醒，再按严重度排序。
 * 输入默认最新在前；合并后保留最新一条的文案与时间，同严重度维持原有先后顺序。
 */
export const buildAlertDigest = (logs: AlertLogItem[]): AlertDigestGroup[] => {
  const order = new Map<string, number>();
  const groups = new Map<string, AlertDigestGroup>();

  logs.forEach((log, index) => {
    const key = `${log.code}:${log.type}`;
    const existing = groups.get(key);
    if (existing) {
      existing.count += 1;
      return;
    }
    order.set(key, index);
    groups.set(key, {
      key,
      log,
      severity: severityOfAlert(log.type),
      count: 1,
    });
  });

  return [...groups.values()].sort((left, right) => {
    const diff = SEVERITY_RANK[left.severity] - SEVERITY_RANK[right.severity];
    if (diff !== 0) return diff;
    return (order.get(left.key) ?? 0) - (order.get(right.key) ?? 0);
  });
};
