import { useState, useEffect } from 'react';

export type CapitalScale = 'SMALL' | 'MEDIUM' | 'LARGE' | 'WHALE';

export interface CapitalStrategyConfig {
  /** 资金体量标识 */
  scale: CapitalScale;
  /** 单票最大仓位上限（百分比 0-100） */
  maxPositionPct: number;
  /** T+0 建议单笔投入比例（占总仓位的百分比） */
  t0BatchPct: number;
  /** 动态止损的 ATR 乘数 */
  stopLossAtrMultiplier: number;
  /** 名称描述 */
  label: string;
}

export const DEFAULT_STRATEGIES: Record<CapitalScale, CapitalStrategyConfig> = {
  SMALL: {
    scale: 'SMALL',
    label: '小资金 (2万 - 10万)',
    maxPositionPct: 100, // 集中火力
    t0BatchPct: 50,      // 半仓做T
    stopLossAtrMultiplier: 1.5, // 止损收窄
  },
  MEDIUM: {
    scale: 'MEDIUM',
    label: '中等资金 (10万 - 50万)',
    maxPositionPct: 40,  // 分散 3-5 只
    t0BatchPct: 30,      // 1/3 仓位做T
    stopLossAtrMultiplier: 2.0, // 标准止损
  },
  LARGE: {
    scale: 'LARGE',
    label: '大额资金 (50万 - 100万)',
    maxPositionPct: 20,  // 严格控制单票上限
    t0BatchPct: 20,      // 1/5 仓位做T
    stopLossAtrMultiplier: 2.5, // 偏波段，防守更宽
  },
  WHALE: {
    scale: 'WHALE',
    label: '超大额资金 (100万+)',
    maxPositionPct: 15,  // 大类资产配置
    t0BatchPct: 10,      // 小幅网格
    stopLossAtrMultiplier: 3.0, // 网格扛波幅
  },
};

const STORAGE_KEY = 'dsa_capital_strategy';

export function useCapitalStrategy() {
  const [strategy, setStrategy] = useState<CapitalStrategyConfig>(() => {
    try {
      const stored = localStorage.getItem(STORAGE_KEY);
      if (stored) {
        return JSON.parse(stored) as CapitalStrategyConfig;
      }
    } catch (e) {
      console.error('Failed to parse stored capital strategy', e);
    }
    return DEFAULT_STRATEGIES.MEDIUM; // 默认中等资金
  });

  const saveStrategy = (newStrategy: CapitalStrategyConfig) => {
    setStrategy(newStrategy);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(newStrategy));
      // Dispatch custom event so other components can sync
      window.dispatchEvent(new CustomEvent('capital_strategy_changed', { detail: newStrategy }));
    } catch (e) {
      console.error('Failed to save capital strategy', e);
    }
  };

  useEffect(() => {
    const handleStorageChange = (e: StorageEvent) => {
      if (e.key === STORAGE_KEY && e.newValue) {
        try {
          setStrategy(JSON.parse(e.newValue) as CapitalStrategyConfig);
        } catch {
          // Ignore
        }
      }
    };
    const handleCustomChange = (e: Event) => {
      const customEvent = e as CustomEvent<CapitalStrategyConfig>;
      setStrategy(customEvent.detail);
    };

    window.addEventListener('storage', handleStorageChange);
    window.addEventListener('capital_strategy_changed', handleCustomChange);
    return () => {
      window.removeEventListener('storage', handleStorageChange);
      window.removeEventListener('capital_strategy_changed', handleCustomChange);
    };
  }, []);

  return {
    strategy,
    saveStrategy,
    DEFAULT_STRATEGIES,
  };
}
