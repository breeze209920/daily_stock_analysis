/**
 * positionRiskHistory — 持仓风险历史对比与市场趋势分析（纯函数）
 *
 * 数据来源：后端日 K 线（KLineBar[]），无网络请求、无副作用。
 *
 * 功能：
 * 1. 历史类似案例对比：统计该股历史上出现「单日跌幅 ≤ 当前浮亏幅度」的
 *    恐慌日数量，以及这些案例后 5 个交易日的平均涨跌幅与上涨概率；
 * 2. 历史极端统计：最大单日跌幅、最大回撤；
 * 3. 市场趋势：近 5/20 日涨跌与趋势评级（供市场风险指数参考）。
 */

import type { KLineBar } from '../api/kline';
import type { PreMarketSectorGroup } from '../api/preMarket';

export interface RiskCaseStats {
  /** 类似案例样本数（历史上单日跌幅达到/超过当前幅度的交易日数量） */
  sampleCount: number;
  /** 案例后 5 个交易日累计涨跌幅均值（%） */
  forwardAvgPct: number | null;
  /** 案例后 5 个交易日累计涨跌幅为正的比例（0-1） */
  forwardWinRate: number | null;
  /** 样本不足时是否使用了放宽阈值（-5%） */
  usedFallbackThreshold: boolean;
}

export interface RiskHistoryResult extends RiskCaseStats {
  /** 历史最大单日跌幅（%） */
  maxSingleDayDrop: number | null;
  /** 历史最大回撤（%） */
  maxDrawdown: number | null;
}

export interface MarketTrendResult {
  pct5d: number | null;
  pct20d: number | null;
  /** 趋势评级 1（强势上行）~ 5（深度下行） */
  trendLevel: 1 | 2 | 3 | 4 | 5;
  trendLabel: string;
}

/** 当日涨跌幅（优先 pctChg 字段，缺失时用相邻收盘价计算） */
function dailyPct(bars: KLineBar[], i: number): number | null {
  const bar = bars[i];
  if (bar == null) return null;
  if (bar.pctChg != null && Number.isFinite(bar.pctChg)) return bar.pctChg;
  const prevClose = i > 0 ? bars[i - 1]?.close : undefined;
  const close = bar.close;
  if (!prevClose || !close || prevClose <= 0 || close <= 0) return null;
  return ((close - prevClose) / prevClose) * 100;
}

/** 历史类似案例对比 + 极端统计 */
export function analyzeRiskHistory(bars: KLineBar[], currentLossPct: number): RiskHistoryResult {
  const closes = bars.map((b) => b.close).filter((c): c is number => c != null && c > 0);
  const result: RiskHistoryResult = {
    sampleCount: 0,
    forwardAvgPct: null,
    forwardWinRate: null,
    usedFallbackThreshold: false,
    maxSingleDayDrop: null,
    maxDrawdown: null,
  };
  if (bars.length < 5) return result;

  // 历史最大单日跌幅
  let maxDrop: number | null = null;
  for (let i = 1; i < bars.length; i += 1) {
    const pct = dailyPct(bars, i);
    if (pct != null && (maxDrop == null || pct < maxDrop)) maxDrop = pct;
  }
  result.maxSingleDayDrop = maxDrop != null ? Number(maxDrop.toFixed(2)) : null;

  // 历史最大回撤（收盘价序列）
  let peak = -Infinity;
  let maxDrawdown: number | null = null;
  for (const c of closes) {
    if (c > peak) peak = c;
    const dd = peak > 0 ? ((c - peak) / peak) * 100 : 0;
    if (maxDrawdown == null || dd < maxDrawdown) maxDrawdown = dd;
  }
  result.maxDrawdown = maxDrawdown != null ? Number(maxDrawdown.toFixed(2)) : null;

  // 类似案例：单日跌幅 ≤ 当前浮亏幅度（样本不足时放宽到 -5%）
  const FORWARD_WINDOW = 5;
  const FALLBACK_THRESHOLD = -5;
  let threshold = currentLossPct;
  let usedFallback = false;

  const collect = (th: number): number[] => {
    const cases: number[] = [];
    for (let i = 1; i < bars.length - FORWARD_WINDOW; i += 1) {
      const pct = dailyPct(bars, i);
      if (pct == null || pct > th) continue;
      const start = bars[i].close;
      const end = bars[i + FORWARD_WINDOW].close;
      if (start == null || end == null || start <= 0) continue;
      cases.push(((end - start) / start) * 100);
    }
    return cases;
  };

  let cases = collect(threshold);
  if (cases.length < 3) {
    const fallbackCases = collect(FALLBACK_THRESHOLD);
    if (fallbackCases.length > cases.length) {
      cases = fallbackCases;
      usedFallback = true;
      threshold = FALLBACK_THRESHOLD;
    }
  }

  if (cases.length > 0) {
    const avg = cases.reduce((s, v) => s + v, 0) / cases.length;
    const win = cases.filter((v) => v > 0).length / cases.length;
    result.sampleCount = cases.length;
    result.forwardAvgPct = Number(avg.toFixed(2));
    result.forwardWinRate = Number((win * 100).toFixed(0));
    result.usedFallbackThreshold = usedFallback;
  }

  return result;
}

/** 市场趋势：近 5/20 日涨跌与评级（供市场风险指数参考） */
export function analyzeMarketTrend(bars: KLineBar[]): MarketTrendResult {
  const closes = bars.map((b) => b.close).filter((c): c is number => c != null && c > 0);
  const pct = (offset: number): number | null => {
    if (closes.length < offset + 1) return null;
    const base = closes[closes.length - 1 - offset];
    const last = closes[closes.length - 1];
    if (base <= 0) return null;
    return ((last - base) / base) * 100;
  };

  const pct5d = pct(5);
  const pct20d = pct(20);

  let trendLevel: MarketTrendResult['trendLevel'] = 3;
  let trendLabel = '震荡';
  if (pct5d != null && pct20d != null) {
    if (pct5d <= -3 || pct20d <= -5) {
      trendLevel = 5;
      trendLabel = '深度下行';
    } else if (pct5d <= -1.5 || pct20d <= -2.5) {
      trendLevel = 4;
      trendLabel = '走弱';
    } else if (pct5d >= 2 && pct20d >= 3) {
      trendLevel = 1;
      trendLabel = '强势上行';
    } else if (pct5d >= 1 || pct20d >= 2) {
      trendLevel = 2;
      trendLabel = '温和上行';
    }
  } else if (pct5d != null && pct5d <= -1.5) {
    trendLevel = 4;
    trendLabel = '走弱';
  }

  return {
    pct5d: pct5d != null ? Number(pct5d.toFixed(2)) : null,
    pct20d: pct20d != null ? Number(pct20d.toFixed(2)) : null,
    trendLevel,
    trendLabel,
  };
}

// ────────────────────────────────────────────────────────────────────────────
// 个股行业精确匹配（后端 risk/history 返回 industries ↔ 开盘前板块研判）
// ────────────────────────────────────────────────────────────────────────────


export interface MatchedSectorBoard {
  name: string;
  direction: 'up' | 'down' | 'flat';
  directionLabel: string;
  changePct: number;
  matchedIndustry: string;
  /** 命中方式：exact / contains / alias / none */
  matchType: 'exact' | 'contains' | 'alias' | 'none';
}

/** 行业别名（与后端 risk_history_service 保持一致）：白酒→酿酒 */
const INDUSTRY_ALIASES: Record<string, string> = { 白酒: '酿酒' };

/** 归一化板块名：去 Ⅰ/Ⅱ/Ⅲ 级别后缀、去 行业/板块/概念 后缀、去空白 */
export function normalizeIndustryName(name: string): string {
  let n = String(name ?? '').trim();
  for (const suffix of ['Ⅰ', 'Ⅱ', 'Ⅲ', '行业', '板块', '概念']) {
    if (n.endsWith(suffix)) n = n.slice(0, -suffix.length);
  }
  return n.replace(/\s+/g, '');
}

/** 匹配键：归一化 + 别名统一 */
export function industryMatchKey(name: string): string {
  const key = normalizeIndustryName(name);
  return INDUSTRY_ALIASES[key] ?? key;
}

/**
 * 将个股行业（后端返回）与开盘前板块研判 sector_groups 匹配，
 * 返回命中的板块（含命中方式），供「行业风险预警」高亮展示。
 */
export function matchStockSector(
  industries: string[],
  sectorGroups: PreMarketSectorGroup[],
): MatchedSectorBoard[] {
  if (!industries?.length || !sectorGroups?.length) return [];
  // 每个行业保留「原始归一化键」与「别名规范键」：先精确、再别名、再包含
  const industryKeys = industries.map((n) => {
    const raw = normalizeIndustryName(n);
    return { raw, alias: INDUSTRY_ALIASES[raw] ?? raw };
  });
  const matched: MatchedSectorBoard[] = [];

  for (const group of sectorGroups) {
    if (group.key !== 'industry' && group.key !== 'concept') continue;
    for (const board of [...(group.top ?? []), ...(group.bottom ?? [])]) {
      const boardRaw = normalizeIndustryName(board.name);
      const boardAlias = INDUSTRY_ALIASES[boardRaw] ?? boardRaw;
      let matchType: MatchedSectorBoard['matchType'] = 'none';
      let matchedIndustry = '';

      for (let i = 0; i < industryKeys.length; i += 1) {
        const { raw, alias } = industryKeys[i];
        if (!raw || !boardRaw) continue;
        if (raw === boardRaw) {
          matchType = 'exact';
          matchedIndustry = industries[i];
          break;
        }
        if (alias === boardAlias) {
          matchType = 'alias';
          matchedIndustry = industries[i];
          break;
        }
        if (raw.includes(boardRaw) || boardRaw.includes(raw)) {
          matchType = 'contains';
          matchedIndustry = industries[i];
          break;
        }
      }
      if (matchType !== 'none') {
        matched.push({
          name: board.name,
          direction: board.direction,
          directionLabel: board.direction_label,
          changePct: board.change_pct,
          matchedIndustry,
          matchType,
        });
      }
    }
  }
  return matched;
}
