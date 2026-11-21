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
