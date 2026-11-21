import type {
  MultiStockAlertConfig,
  MultiStockMonitorItem,
} from '../stores/multiStockMonitorStore';

export interface MonitorQuoteSnapshot {
  price?: number | null;
  changePct?: number | null;
  turnoverRate?: number | null;
  volumeRatio?: number | null;
  updatedAt?: string | null;
}

export type MonitorAlertType =
  | 'price_rise'
  | 'price_fall'
  | 'price_upper'
  | 'price_lower'
  | 'take_profit'
  | 'stop_loss'
  | 'turnover_range'
  | 'volume_ratio';

export interface MonitorTriggeredAlert {
  key: string;
  code: string;
  name: string;
  type: MonitorAlertType;
  severity: 'info' | 'warning' | 'critical';
  title: string;
  message: string;
  advice: string;
}

export interface MonitorAlertEvaluation {
  activeKeys: Set<string>;
  newAlerts: MonitorTriggeredAlert[];
}

const finiteNumber = (value: unknown): number | null => {
  if (value === null || value === undefined || value === '') return null;
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : null;
};

const fmtPrice = (value: number): string => value.toFixed(2);
const fmtPct = (value: number): string => `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;

export function validateMonitorAlertConfig(
  config: MultiStockAlertConfig,
  buyPrice?: number | null,
): string[] {
  const errors: string[] = [];
  const nonNegative: Array<[keyof MultiStockAlertConfig, string]> = [
    ['risePct', '上涨幅度'],
    ['fallPct', '下跌幅度'],
    ['turnoverMin', '换手率下限'],
    ['turnoverMax', '换手率上限'],
    ['volumeRatioMin', '量比下限'],
  ];
  const positive: Array<[keyof MultiStockAlertConfig, string]> = [
    ['upperPrice', '固定上破价'],
    ['lowerPrice', '固定下破价'],
    ['takeProfitPrice', '止盈线'],
    ['stopLossPrice', '止损线'],
  ];
  for (const [key, label] of nonNegative) {
    const value = finiteNumber(config[key]);
    if (config[key] != null && (value == null || value < 0)) {
      errors.push(`${label}必须是大于等于 0 的数字`);
    }
  }
  for (const [key, label] of positive) {
    const value = finiteNumber(config[key]);
    if (config[key] != null && (value == null || value <= 0)) {
      errors.push(`${label}必须是大于 0 的数字`);
    }
  }
  if (
    config.turnoverMin != null
    && config.turnoverMax != null
    && Number(config.turnoverMin) > Number(config.turnoverMax)
  ) {
    errors.push('换手率上限不能低于下限');
  }
  if (
    config.takeProfitPrice != null
    && config.stopLossPrice != null
    && Number(config.takeProfitPrice) <= Number(config.stopLossPrice)
  ) {
    errors.push('止盈线必须高于止损线');
  }
  if (buyPrice != null && Number.isFinite(buyPrice) && buyPrice > 0) {
    if (
      config.takeProfitPrice != null
      && Number(config.takeProfitPrice) <= buyPrice
    ) {
      errors.push('止盈线必须高于买入价');
    }
    if (
      config.stopLossPrice != null
      && Number(config.stopLossPrice) >= buyPrice
    ) {
      errors.push('止损线必须低于买入价');
    }
  }
  return errors;
}

function pushAlert(
  alerts: MonitorTriggeredAlert[],
  activeKeys: Set<string>,
  item: MultiStockMonitorItem,
  type: MonitorAlertType,
  severity: MonitorTriggeredAlert['severity'],
  title: string,
  message: string,
  advice: string,
) {
  const key = `${item.code}:${type}`;
  activeKeys.add(key);
  alerts.push({
    key,
    code: item.code,
    name: item.name || item.code,
    type,
    severity,
    title,
    message,
    advice,
  });
}

export function evaluateMonitorAlerts(
  items: MultiStockMonitorItem[],
  quotes: Map<string, MonitorQuoteSnapshot>,
  previouslyActive: Set<string> = new Set(),
): MonitorAlertEvaluation {
  const activeKeys = new Set<string>();
  const candidates: MonitorTriggeredAlert[] = [];

  for (const item of items) {
    const quote = quotes.get(item.code);
    const price = finiteNumber(quote?.price);
    if (price == null || price <= 0) continue;
    const changePct = finiteNumber(quote?.changePct);
    const turnover = finiteNumber(quote?.turnoverRate);
    const volumeRatio = finiteNumber(quote?.volumeRatio);
    const alerts = item.alerts;

    if (
      changePct != null
      && alerts.risePct != null
      && changePct >= alerts.risePct
    ) {
      pushAlert(
        candidates,
        activeKeys,
        item,
        'price_rise',
        'warning',
        `${item.name || item.code} 涨幅预警`,
        `当前涨幅 ${fmtPct(changePct)}，已达到 ${alerts.risePct.toFixed(2)}%。`,
        '检查是否放量滞涨；接近计划目标时可分批锁定利润。',
      );
    }
    if (
      changePct != null
      && alerts.fallPct != null
      && changePct <= -Math.abs(alerts.fallPct)
    ) {
      pushAlert(
        candidates,
        activeKeys,
        item,
        'price_fall',
        'warning',
        `${item.name || item.code} 跌幅预警`,
        `当前跌幅 ${fmtPct(changePct)}，已达到 -${Math.abs(alerts.fallPct).toFixed(2)}%。`,
        '确认下跌是否伴随放量；若接近止损线，优先执行风险控制。',
      );
    }
    if (alerts.upperPrice != null && price >= alerts.upperPrice) {
      pushAlert(
        candidates,
        activeKeys,
        item,
        'price_upper',
        'warning',
        `${item.name || item.code} 上破价格预警`,
        `现价 ${fmtPrice(price)} 已上破 ${fmtPrice(alerts.upperPrice)}。`,
        '观察突破是否有效，避免在无量冲高时追价。',
      );
    }
    if (alerts.lowerPrice != null && price <= alerts.lowerPrice) {
      pushAlert(
        candidates,
        activeKeys,
        item,
        'price_lower',
        'warning',
        `${item.name || item.code} 下破价格预警`,
        `现价 ${fmtPrice(price)} 已下破 ${fmtPrice(alerts.lowerPrice)}。`,
        '检查支撑是否失守，必要时降低仓位。',
      );
    }

    const hasBuyPrice = item.buyPrice != null && item.buyPrice > 0;
    if (hasBuyPrice && alerts.takeProfitPrice != null && price >= alerts.takeProfitPrice) {
      pushAlert(
        candidates,
        activeKeys,
        item,
        'take_profit',
        'info',
        `${item.name || item.code} 触及止盈线`,
        `现价 ${fmtPrice(price)} 已达到止盈线 ${fmtPrice(alerts.takeProfitPrice)}。`,
        '离场建议：结合量能分批止盈，至少上移止损保护已有利润。',
      );
    }
    if (hasBuyPrice && alerts.stopLossPrice != null && price <= alerts.stopLossPrice) {
      pushAlert(
        candidates,
        activeKeys,
        item,
        'stop_loss',
        'critical',
        `${item.name || item.code} 触及止损线`,
        `现价 ${fmtPrice(price)} 已跌破止损线 ${fmtPrice(alerts.stopLossPrice)}。`,
        '离场建议：优先减仓或退出，不在破位后盲目补仓。',
      );
    }

    const turnoverRangeActive =
      turnover != null
      && (alerts.turnoverMin != null || alerts.turnoverMax != null)
      && (alerts.turnoverMin == null || turnover >= alerts.turnoverMin)
      && (alerts.turnoverMax == null || turnover <= alerts.turnoverMax);
    if (turnoverRangeActive) {
      const rangeLabel =
        alerts.turnoverMin != null && alerts.turnoverMax != null
          ? `${alerts.turnoverMin.toFixed(2)}% ~ ${alerts.turnoverMax.toFixed(2)}%`
          : alerts.turnoverMin != null
            ? `≥ ${alerts.turnoverMin.toFixed(2)}%`
            : `≤ ${alerts.turnoverMax?.toFixed(2)}%`;
      pushAlert(
        candidates,
        activeKeys,
        item,
        'turnover_range',
        'warning',
        `${item.name || item.code} 换手率预警`,
        `当前换手率 ${turnover.toFixed(2)}%，命中设定区间 ${rangeLabel}。`,
        '换手放大时关注承接与抛压；若价格滞涨，应警惕分歧加剧。',
      );
    }
    if (volumeRatio != null && alerts.volumeRatioMin != null && volumeRatio >= alerts.volumeRatioMin) {
      pushAlert(
        candidates,
        activeKeys,
        item,
        'volume_ratio',
        'warning',
        `${item.name || item.code} 量比预警`,
        `当前量比 ${volumeRatio.toFixed(2)}，已达到 ${alerts.volumeRatioMin.toFixed(2)}。`,
        '量能明显放大时检查价格是否同步走强；若放量滞涨需警惕分歧。',
      );
    }
  }

  return {
    activeKeys,
    newAlerts: candidates.filter((alert) => !previouslyActive.has(alert.key)),
  };
}

export function monitorCardRisk(
  item: MultiStockMonitorItem,
  quote: MonitorQuoteSnapshot | undefined,
): { label: string; tone: 'neutral' | 'warning' | 'critical' | 'positive'; detail: string } {
  const price = finiteNumber(quote?.price);
  const changePct = finiteNumber(quote?.changePct);
  const turnover = finiteNumber(quote?.turnoverRate);
  const volumeRatio = finiteNumber(quote?.volumeRatio);
  if (price == null) {
    return { label: '等待行情', tone: 'neutral', detail: '实时行情尚未返回' };
  }
  if (item.buyPrice != null && item.alerts.stopLossPrice != null && price <= item.alerts.stopLossPrice) {
    return {
      label: '止损保护',
      tone: 'critical',
      detail: `现价已低于止损线 ${fmtPrice(item.alerts.stopLossPrice)}`,
    };
  }
  if (item.buyPrice != null && item.alerts.takeProfitPrice != null && price >= item.alerts.takeProfitPrice) {
    return {
      label: '到达止盈',
      tone: 'positive',
      detail: `现价已达到止盈线 ${fmtPrice(item.alerts.takeProfitPrice)}`,
    };
  }
  const turnoverHit =
    turnover != null
    && (item.alerts.turnoverMin != null || item.alerts.turnoverMax != null)
    && (item.alerts.turnoverMin == null || turnover >= item.alerts.turnoverMin)
    && (item.alerts.turnoverMax == null || turnover <= item.alerts.turnoverMax);
  if (turnoverHit) {
    return {
      label: '换手命中',
      tone: 'warning',
      detail: `换手率 ${turnover.toFixed(2)}%`,
    };
  }
  if (
    volumeRatio != null
    && item.alerts.volumeRatioMin != null
    && volumeRatio >= item.alerts.volumeRatioMin
  ) {
    return {
      label: '量比放大',
      tone: 'warning',
      detail: `量比 ${volumeRatio.toFixed(2)}，达到预警阈值 ${item.alerts.volumeRatioMin.toFixed(2)}`,
    };
  }
  if (changePct != null && Math.abs(changePct) >= 3) {
    return {
      label: changePct >= 0 ? '快速拉升' : '快速回落',
      tone: changePct >= 0 ? 'positive' : 'critical',
      detail: `日内涨跌 ${fmtPct(changePct)}`,
    };
  }
  if (volumeRatio != null && volumeRatio >= 2) {
    return {
      label: '成交放量',
      tone: 'warning',
      detail: `量比 ${volumeRatio.toFixed(2)}`,
    };
  }
  return { label: '运行平稳', tone: 'neutral', detail: '未触发风险条件' };
}

/** 触及今日 Kronos H/L 前后，视为「即将触及」的相对容差（0.3%） */
export const MONITOR_HL_NEAR_PCT = 0.003;

export type MonitorHlAlertTone = 'high' | 'low';

export interface MonitorHlAlert {
  /** high 对应今日 Kronos H（红色），low 对应 L（绿色） */
  tone: MonitorHlAlertTone;
  /** true 表示已触及/越过阈值，false 表示接近但尚未触及 */
  hit: boolean;
  /** 触发所对应的预测价位 */
  target: number;
}

/**
 * 依据「今日 Kronos OHLC」的 H/L 与实时价判断是否触及或接近阈值。
 * 只使用今日动态预测（intradayForecast），不混用次日固定预测。
 */
export function evaluateMonitorHlAlert(
  price: number | null | undefined,
  forecast: { high?: unknown; low?: unknown } | null | undefined,
): MonitorHlAlert | null {
  const current = finiteNumber(price);
  const high = finiteNumber(forecast?.high);
  const low = finiteNumber(forecast?.low);
  if (current == null || current <= 0) return null;
  if (high == null || low == null || high <= 0 || low <= 0 || high < low) return null;
  if (current >= high) return { tone: 'high', hit: true, target: high };
  if (current <= low) return { tone: 'low', hit: true, target: low };
  if (current >= high * (1 - MONITOR_HL_NEAR_PCT)) {
    return { tone: 'high', hit: false, target: high };
  }
  if (current <= low * (1 + MONITOR_HL_NEAR_PCT)) {
    return { tone: 'low', hit: false, target: low };
  }
  return null;
}
