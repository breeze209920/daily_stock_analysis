/**
 * 做T信号统一口径常量（单一事实源）
 *
 * 分时 K 线引擎（calcT0Signals / calcIntradayT0Signals）与盯盘矩阵快照引擎
 * （calcT0WatchlistSignal）共用本模块的格子定义与尾盘纪律，避免同屏不同卡片
 * 出现「格子百分比 / 14:40 结算时刻」口径分叉。
 */

/** 一格 = 昨收的 0.5%（百分比数值，盯盘矩阵用） */
export const T0_GRID_PCT = 0.5;

/** 一格 = 昨收的 0.5%（小数，分时 K 线引擎用） */
export const T0_GRID_FRACTION = T0_GRID_PCT / 100;

/** 尾盘纪律起点：14:40 后禁止新开 T 仓（只减不加，避免隔夜风险） */
export const SETTLEMENT_START = { hour: 14, minute: 40 } as const;

/** 尾盘纪律判定（小时/分钟） */
export function isLateSession(hour: number, minute: number): boolean {
  return hour > SETTLEMENT_START.hour || (hour === SETTLEMENT_START.hour && minute >= SETTLEMENT_START.minute);
}

/** 从 K 线时间串（含 HH:mm）判定是否处于尾盘纪律时段 */
export function isLateSessionTime(date: string): boolean {
  const m = /(\d{2}):(\d{2})/.exec(date);
  if (!m) return false;
  return isLateSession(Number(m[1]), Number(m[2]));
}

/** 按当前北京时间判定是否处于尾盘纪律时段（盯盘矩阵快照引擎用） */
export function isSettlementPhaseNow(now?: Date): boolean {
  const d = now ?? new Date();
  const beijing = new Date(d.toLocaleString('en-US', { timeZone: 'Asia/Shanghai' }));
  return isLateSession(beijing.getHours(), beijing.getMinutes());
}

/**
 * 根据个股日内振幅自适应计算网格步长（%）
 * - 低波防御标的（振幅 < 2.5%）：0.35% / 格
 * - 高波弹性标的（振幅 > 7.0%）：0.70% / 格
 * - 常规标的：0.50% / 格
 */
export function resolveAdaptiveGridPct(amplitudePct?: number): number {
  if (amplitudePct == null || amplitudePct <= 0) return T0_GRID_PCT;
  if (amplitudePct < 2.5) return 0.35;
  if (amplitudePct > 7.0) return 0.70;
  return T0_GRID_PCT;
}

