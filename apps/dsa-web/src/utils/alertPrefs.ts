/**
 * alertPrefs — 提醒个性化设置（本地持久化）
 *
 * 支持：
 * 1. 按类型开关提醒（入场/止盈/止损/闪崩/放量急拉/放量急杀/目标价/大盘警报）；
 * 2. 调整同类型提醒的冷却时间（1-60 分钟，默认 10 分钟），避免重复轰炸。
 */

export type AlertTypeKey =
  | 'entry'    // 入场机会
  | 'profit'   // 止盈
  | 'loss'     // 止损
  | 'crash'    // 闪崩/大盘暴跌
  | 'surge'    // 放量急拉
  | 'plunge'   // 放量急杀
  | 'target'   // 目标价
  | 'market';  // 大盘系统风险

export interface AlertPrefs {
  enabled: Record<AlertTypeKey, boolean>;
  /** 同类型提醒冷却时间（分钟） */
  cooldownMinutes: number;
  /** 全局止损预警线（负数，百分比，默认 -5.0） */
  stopLossPct: number;
}

export const DEFAULT_ALERT_PREFS: AlertPrefs = {
  enabled: {
    entry: true,
    profit: true,
    loss: true,
    crash: true,
    surge: true,
    plunge: true,
    target: true,
    market: true,
  },
  cooldownMinutes: 10,
  stopLossPct: -5.0,
};

const STORAGE_KEY = 'dsa_alert_prefs';

export function loadAlertPrefs(): AlertPrefs {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return { ...DEFAULT_ALERT_PREFS, enabled: { ...DEFAULT_ALERT_PREFS.enabled } };
    const parsed = JSON.parse(raw) as Partial<AlertPrefs>;
    const enabled = {
      ...DEFAULT_ALERT_PREFS.enabled,
      ...(parsed.enabled && typeof parsed.enabled === 'object' ? parsed.enabled : {}),
    };
    const cooldown = Number(parsed.cooldownMinutes);
    let stopLoss = Number(parsed.stopLossPct);
    if (!Number.isFinite(stopLoss) || stopLoss > 0) {
      stopLoss = DEFAULT_ALERT_PREFS.stopLossPct;
    }

    return {
      enabled,
      cooldownMinutes: Number.isFinite(cooldown) && cooldown >= 1 && cooldown <= 60
        ? Math.round(cooldown)
        : DEFAULT_ALERT_PREFS.cooldownMinutes,
      stopLossPct: stopLoss,
    };
  } catch {
    return { ...DEFAULT_ALERT_PREFS, enabled: { ...DEFAULT_ALERT_PREFS.enabled } };
  }
}

export function saveAlertPrefs(prefs: AlertPrefs): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
  } catch { /* ignore */ }
}

export const ALERT_TYPE_LABELS: Record<AlertTypeKey, string> = {
  entry: '入场机会提醒',
  profit: '止盈提醒',
  loss: '止损提醒',
  crash: '闪崩警报',
  surge: '放量急拉提醒',
  plunge: '放量急杀提醒',
  target: '目标价提醒',
  market: '大盘系统风险警报',
};
