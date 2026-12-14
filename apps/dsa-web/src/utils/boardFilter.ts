import { useMemo, useState } from 'react';
import { BOARD_LADDER_EXPANDED_KEY, readPersistedFlag, writePersistedFlag } from './persistedFlag';

/**
 * 打板梯队筛选的共享实现。
 * 收敛 FundManagementPanel / MarketQuantPanel 两处逐字复制的
 * 类型定义、筛选项常量、状态管理与过滤逻辑。
 */
export type BoardFilter = 'all' | 'continuous' | 'first' | 'resealed';

export const BOARD_FILTERS: Array<{ key: BoardFilter; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'continuous', label: '连板' },
  { key: 'first', label: '首板' },
  { key: 'resealed', label: '炸板回封' },
];

export interface BoardStockLike {
  boardCount: number;
  resealed?: boolean;
}

export function filterBoardStocks<T extends BoardStockLike>(stocks: T[], filter: BoardFilter): T[] {
  if (filter === 'first') return stocks.filter((s) => s.boardCount === 1);
  if (filter === 'continuous') return stocks.filter((s) => s.boardCount >= 2);
  if (filter === 'resealed') return stocks.filter((s) => s.resealed);
  return stocks;
}

/** 打板梯队的筛选状态、展开偏好与派生列表。 */
export function useBoardLadder<T extends BoardStockLike>(boardStocks: T[]) {
  const [boardFilter, setBoardFilter] = useState<BoardFilter>('all');
  const [boardExpanded, setBoardExpanded] = useState(() => readPersistedFlag(BOARD_LADDER_EXPANDED_KEY, false));
  const toggleBoardExpanded = () => {
    setBoardExpanded((prev) => {
      writePersistedFlag(BOARD_LADDER_EXPANDED_KEY, !prev);
      return !prev;
    });
  };
  const filteredBoardStocks = useMemo(
    () => filterBoardStocks(boardStocks, boardFilter),
    [boardStocks, boardFilter],
  );
  return { boardFilter, setBoardFilter, boardExpanded, toggleBoardExpanded, filteredBoardStocks };
}
