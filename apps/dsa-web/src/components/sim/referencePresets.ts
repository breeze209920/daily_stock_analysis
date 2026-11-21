export interface SimStrategyPreset {
  id: string;
  label: string;
  description: string;
  tone: 'success' | 'primary' | 'warning';
  strategyType: string;
  params: Record<string, number>;
  maxPositionPct: number;
  maxTotalPositionPct: number;
  stopLossPct: number;
  takeProfitPct: number;
  universeSize: number;
}

/**
 * 参考方案只提供可调整的起点，不替代用户决策。
 * 所有比例均为策略真实入参比例，界面展示时统一换算为百分比。
 */
export const SIM_STRATEGY_PRESETS: SimStrategyPreset[] = [
  {
    id: 'defensive-pullback',
    label: '稳健低位承接',
    description: '低分位回踩才买，仓位更轻，止盈更早，适合先看稳定性。',
    tone: 'success',
    strategyType: 'extreme_reversal',
    params: {
      high_pct: 0.85,
      low_pct: 0.15,
      atr_period: 14,
      atr_grid_mult: 0.8,
      entry_timing_enabled: 1,
      entry_min_score: 65,
      entry_max_day_gain_pct: 2.5,
      entry_max_percentile: 0.55,
      trailing_take_profit_enabled: 1,
      trailing_take_profit_trigger_pct: 0.06,
      trailing_take_profit_drawdown_pct: 0.03,
      max_position_pct: 0.10,
    },
    maxPositionPct: 0.10,
    maxTotalPositionPct: 0.60,
    stopLossPct: 0.05,
    takeProfitPct: 0.12,
    universeSize: 8,
  },
  {
    id: 'balanced-follow',
    label: '均衡入选跟随',
    description: '量化候选选出后等待回踩，不追高，单票与总仓位保持均衡。',
    tone: 'primary',
    strategyType: 'momentum_follow',
    params: {
      ma_period: 10,
      max_gain_pct: 4.0,
      entry_timing_enabled: 1,
      entry_min_score: 55,
      entry_max_day_gain_pct: 4.0,
      entry_max_percentile: 0.65,
      trailing_take_profit_enabled: 1,
      trailing_take_profit_trigger_pct: 0.08,
      trailing_take_profit_drawdown_pct: 0.04,
      max_position_pct: 0.15,
    },
    maxPositionPct: 0.15,
    maxTotalPositionPct: 0.80,
    stopLossPct: 0.08,
    takeProfitPct: 0.20,
    universeSize: 10,
  },
  {
    id: 'aggressive-reversal',
    label: '激进极值反转',
    description: '扩大候选与波动容忍度，仓位和止盈目标更高，回撤也会更明显。',
    tone: 'warning',
    strategyType: 'extreme_reversal',
    params: {
      high_pct: 0.75,
      low_pct: 0.25,
      atr_period: 14,
      atr_grid_mult: 1.2,
      entry_timing_enabled: 1,
      entry_min_score: 45,
      entry_max_day_gain_pct: 6.0,
      entry_max_percentile: 0.75,
      trailing_take_profit_enabled: 1,
      trailing_take_profit_trigger_pct: 0.10,
      trailing_take_profit_drawdown_pct: 0.06,
      max_position_pct: 0.20,
    },
    maxPositionPct: 0.20,
    maxTotalPositionPct: 0.90,
    stopLossPct: 0.12,
    takeProfitPct: 0.30,
    universeSize: 15,
  },
];
