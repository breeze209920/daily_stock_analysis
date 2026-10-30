/**
 * 「甲乙分析」两栏找平的纯决策逻辑：从 2600 行级别的面板组件里抽出，
 * 便于单测直接覆盖，也避免布局策略与渲染树继续耦合。
 *
 * 这些函数不依赖 React 状态，只吃实测高度与「已试过的动作」。
 */

/** 两栏实测内容高度差超过该阈值，才开始找平。 */
export const BALANCE_THRESHOLD_PX = 72;
/** 一步调整至少要减少这么多像素的高度差，否则视为无效，宁可不改。 */
const BALANCE_MIN_GAIN_PX = 12;

/** 找平可动用的块：核心洞察收放、下下交易日左移右、最后一档纵向压缩。 */
export type ConsoleBalanceStep = 'hide' | 'show' | 'second-right' | 'compact' | 'stop';

export interface ConsoleBalanceInput {
  /** 左栏内容高度（各子块从首到末的实际跨度，不含拉伸留白） */
  leftHeight: number;
  /** 右栏内容高度 */
  rightHeight: number;
  /** 核心洞察展开态的正文高度；已收起或无法测量时传 null */
  coreInsightHeight: number | null;
  /** 「下下交易日预测」块高度 */
  secondDayHeight: number | null;
  coreInsightHidden: boolean;
  secondMovedRight: boolean;
  /** 当前已进入纵向压缩的一栏；none 表示尚未压缩 */
  compactSide: 'none' | 'left' | 'right';
  /** 本轮布局已经试过的动作，避免同一动作反复触发 */
  tried: readonly ConsoleBalanceStep[];
  threshold?: number;
}

/**
 * 决定下一步找平动作。
 *
 * 单项 72px 阈值只能判断「要不要动」，动完之后右栏往往仍高出 100px 左右：
 * 核心洞察收起只是第一步，所以这里按「预估调整后的残余高度差」挑最优动作，
 * 并且要求至少有 {@link BALANCE_MIN_GAIN_PX} 的净收益，避免为一个几乎等高的
 * 布局来回搬内容。搬动「下下交易日预测」（左→右）会让一栏减少、另一栏等量增加，
 * 因此它对高度差的影响是块高的两倍。
 */
export function decideConsoleBalanceStep(input: ConsoleBalanceInput): ConsoleBalanceStep {
  const threshold = input.threshold ?? BALANCE_THRESHOLD_PX;
  const diff = input.rightHeight - input.leftHeight;
  if (!Number.isFinite(diff) || Math.abs(diff) <= threshold) return 'stop';

  const candidates: Array<{ step: ConsoleBalanceStep; delta: number }> = [];
  const { coreInsightHeight, secondDayHeight } = input;

  if (coreInsightHeight != null && coreInsightHeight > 0) {
    // 收起让右栏变矮，展开让右栏变高
    candidates.push({ step: input.coreInsightHidden ? 'show' : 'hide', delta: input.coreInsightHidden ? coreInsightHeight : -coreInsightHeight });
  }
  if (!input.secondMovedRight && secondDayHeight != null && secondDayHeight > 0 && input.leftHeight > 0) {
    candidates.push({ step: 'second-right', delta: 2 * secondDayHeight });
  }

  let best: { step: ConsoleBalanceStep; score: number } | null = null;
  for (const candidate of candidates) {
    if (input.tried.includes(candidate.step)) continue;
    const score = Math.abs(diff + candidate.delta);
    if (Math.abs(diff) - score < BALANCE_MIN_GAIN_PX) continue;
    // 优先选「一步就能把差值压回阈值内」的动作，避免为了更小的残差去搬更重的块
    if (score <= threshold) return candidate.step;
    if (!best || score < best.score) best = { step: candidate.step, score };
  }
  if (best) return best.step;
  // 搬块也压不回阈值：最后一级是对更高的一栏做纵向压缩（只收紧间距与行高，不改字号）
  if (input.compactSide === 'none' && !input.tried.includes('compact')) return 'compact';
  return 'stop';
}

/** 压缩分两档：1 = 只收间距与行高（`.console-column--compact`），2 = 追加字号收紧（`.console-column--compact-deep`）。 */
export type ConsoleCompactLevel = 0 | 1 | 2;

/**
 * 压缩档位推进：1 档压不回阈值就升到 2 档；压完反而更差、或 2 档也没带来
 * {@link BALANCE_MIN_GAIN_PX} 的净收益，就回到 0（撤回），避免无意义地牺牲可读性。
 */
export function nextCompactLevel(input: {
  level: ConsoleCompactLevel;
  diff: number;
  baseDiff: number;
  threshold?: number;
}): ConsoleCompactLevel {
  if (input.level === 0) return 0;
  const threshold = input.threshold ?? BALANCE_THRESHOLD_PX;
  const absDiff = Math.abs(input.diff);
  const gain = input.baseDiff - absDiff;
  if (gain < 0) return 0;
  if (input.level === 1) return absDiff <= threshold ? 1 : 2;
  return gain < BALANCE_MIN_GAIN_PX ? 0 : 2;
}

/**
 * 找平最后一级（折叠）的可选块，按「信息价值从低到高」排列：先是盘中解释、风险提示，
 * 再是模型原始值，最后是四价口径对照表。决策类数字（评分、四价、策略点位）不在其中。
 */
export const BALANCE_FOLD_SELECTORS = [
  '[data-testid="kronos-intraday-range-explainer"]',
  '[data-testid="kronos-amplitude-risk-hint"]',
  '[data-testid="kronos-intraday-degraded-hint"]',
  '[data-testid="kronos-model-raw-open"]',
  '[data-testid="kronos-model-raw-close"]',
  '[data-testid="jiayi-kronos-compare"]',
] as const;

/** 从更高的一栏里挑下一个还没折叠的低价值块；全部折完返回 null。 */
export function pickBalanceFoldTarget(column: HTMLElement | null): HTMLElement | null {
  if (!column) return null;
  for (const selector of BALANCE_FOLD_SELECTORS) {
    const el = column.querySelector<HTMLElement>(selector);
    if (el && el.getAttribute('data-balance-hidden') !== 'true') return el;
  }
  return null;
}
