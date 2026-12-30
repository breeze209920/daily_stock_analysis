/** localStorage 布尔开关：无 DOM / 读写失败时回退默认值，避免污染渲染。 */
export const readPersistedFlag = (key: string, fallback: boolean): boolean => {
  if (typeof window === 'undefined') return fallback;
  try {
    const raw = window.localStorage.getItem(key);
    return raw === null ? fallback : raw === 'true';
  } catch {
    return fallback;
  }
};

export const writePersistedFlag = (key: string, value: boolean): void => {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(key, String(value));
  } catch {
    /* localStorage 不可用时忽略 */
  }
};

/** 「打板个股（全量涨停梯队）」列表是否展开：量化雷达与模拟盘共用同一偏好。 */
export const BOARD_LADDER_EXPANDED_KEY = 'dsa_board_ladder_expanded';

/**
 * 全局「预警弹窗」总开关（默认弹出）。
 * 关闭后所有带 `alert: true` 标记的预警浮窗（四价 LH、入场 / 离场风控、目标价、
 * 交易信号、新股提醒、后台预警通知）统一由 AppMessage 拦截，不再弹出；
 * 预警日志仍照常写入全局 store 并在页眉预警条展示。
 * 键名沿用历史的 `dsa_lh_alert_popup_enabled`：该开关最初只控 LH 浮窗，
 * 沿用旧键可避免已关闭开关的用户升级后被重置为开启。
 */
export const ALERT_POPUP_ENABLED_KEY = 'dsa_lh_alert_popup_enabled';

export const readAlertPopupEnabled = (): boolean =>
  readPersistedFlag(ALERT_POPUP_ENABLED_KEY, true);

export const writeAlertPopupEnabled = (value: boolean): void =>
  writePersistedFlag(ALERT_POPUP_ENABLED_KEY, value);

/** 关闭预警弹窗总开关时广播：自绘浮窗（如 PriceAlertWatcher 智能提醒）监听后立即清空现存卡片。 */
export const ALERT_POPUPS_CLEARED_EVENT = 'dsa:alert-popups-cleared';

/** @deprecated 语义已扩展为全部预警弹窗，请使用 readAlertPopupEnabled。 */
export const LH_ALERT_POPUP_KEY = ALERT_POPUP_ENABLED_KEY;
/** @deprecated 请使用 readAlertPopupEnabled。 */
export const readLhAlertPopupEnabled = readAlertPopupEnabled;
/** @deprecated 请使用 writeAlertPopupEnabled。 */
export const writeLhAlertPopupEnabled = writeAlertPopupEnabled;

/**
 * 四价强弱榜面板内容顺序：true = 先看榜单（持仓汇总 / 候选池 / 临时持仓排在榜后），false = 先看持仓。
 * 默认先看榜单，避免持仓表把默认页签的榜单挤出首屏。
 */
export const FOUR_PRICE_RANK_FIRST_KEY = 'dsa_four_price_rank_first';

export const readFourPriceRankFirst = (): boolean =>
  readPersistedFlag(FOUR_PRICE_RANK_FIRST_KEY, true);

export const writeFourPriceRankFirst = (value: boolean): void =>
  writePersistedFlag(FOUR_PRICE_RANK_FIRST_KEY, value);

/** 页眉「预警日志滚动条」是否展开（默认折叠为严重度摘要，localStorage 记忆；与浮窗开关互不影响）。 */
export const HEADER_LOG_VISIBLE_KEY = 'dsa_header_alert_log_visible';

export const readHeaderLogVisible = (): boolean =>
  readPersistedFlag(HEADER_LOG_VISIBLE_KEY, false);

export const writeHeaderLogVisible = (value: boolean): void =>
  writePersistedFlag(HEADER_LOG_VISIBLE_KEY, value);
