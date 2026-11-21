/**
 * 分类「实时势力」聚合：把行业热力图的当日涨跌，按分类口径折算成
 * 平均涨跌 / 涨跌家数 / 领涨标的。
 *
 * 背景（2026-10-11）：分类筛选条上的 🔥/⚖/📉/🚀 一直是**静态默认值**
 * （`DEFAULT_CATEGORY_TRENDS` 里写死），跟当天行情无关；而分类浮窗早就有
 * 「平均涨跌 / 涨跌家数 / 板块领涨标的」的渲染，却从来没喂过数据。
 * 这里把行业热力图（`/market-review/industry-heatmap`，含 change_pct /
 * up_count / down_count / leader）折算成 `CategoryInsightItem`，一处数据
 * 同时驱动 chip 上的涨跌徽标与浮窗明细。
 *
 * A 股口径：**红涨绿跌**（配色见 `momentumTextClass`）。
 */

import type { CategoryInsightItem, StockCategoryItem, StrongStockItem } from '../types/stockCategory';
import type { IndustryHeatmapItem } from '../api/industryHeatmap';

export type MomentumTone = 'up' | 'down' | 'flat';

/** A 股配色：红=涨、绿=跌（与欧美相反，切勿用 emerald/rose 那套）。 */
export const MOMENTUM_TONE_TEXT: Record<MomentumTone, string> = {
  up: 'text-danger',
  down: 'text-success',
  flat: 'text-muted-text',
};

/** chip 上的涨跌徽标底色（同样红涨绿跌）。 */
export const MOMENTUM_TONE_BADGE: Record<MomentumTone, string> = {
  up: 'border-danger/30 bg-danger/10 text-danger',
  down: 'border-success/30 bg-success/10 text-success',
  flat: 'border-border/50 bg-surface/60 text-muted-text',
};

export function momentumTone(changePct: number | null | undefined): MomentumTone {
  if (typeof changePct !== 'number' || !Number.isFinite(changePct)) return 'flat';
  if (changePct > 0) return 'up';
  if (changePct < 0) return 'down';
  return 'flat';
}

/** 带符号百分比：`+2.10%` / `-0.80%` / `0.00%`。 */
export function formatSignedPct(changePct: number | null | undefined, digits = 2): string {
  if (typeof changePct !== 'number' || !Number.isFinite(changePct)) return '--';
  const value = changePct.toFixed(digits);
  return changePct > 0 ? `+${value}%` : `${value}%`;
}

/**
 * 分类 → 行业名关键词。分类自带 `keywords`（后台规则库），这里只补一层
 * 「分类名 → 常见行业名」的兜底，两者一起做包含匹配；行业名命中任一关键词即计入该分类。
 *
 * ⚠️ 2026-10-11 实测校准：热力图取的是 Mongo ``stock_agent.stock_basic.industry``，
 * 实际是**证监会行业大类全称**（86 个，如「计算机、通信和其他电子设备制造业」
 * 「化学原料和化学制品制造业」「资本市场服务」「畜牧业」），不是东财/申万的短名。
 * 旧别名按「元器件 / 软件开发 / 白酒 / 专用机械」写，导致「能源化工」匹配不到化学原料、
 * 「农业」匹配不到畜牧业/渔业、「金融」匹配不到资本市场服务。下表按真实名单重写。
 * 刻意不放「设备」「材料」「服务业」这类会把无关板块卷进来的过宽词。
 */
const CATEGORY_INDUSTRY_ALIASES: Record<string, string[]> = {
  tech: ['计算机、通信和其他电子设备制造业', '仪器仪表制造业', '其他制造业'],
  computer: ['软件和信息技术服务业', '互联网和相关服务'],
  comm: ['电信、广播电视和卫星传输服务', '计算机、通信和其他电子设备制造业'],
  consumer: ['酒、饮料和精制茶制造业', '食品制造业', '农副食品加工业', '批发业', '零售业', '住宿业', '餐饮业', '纺织服装、服饰业', '纺织业', '家具制造业', '皮革、毛皮、羽毛及其制品和制鞋业', '文教、工美、体育和娱乐用品制造业', '造纸和纸制品业', '印刷和记录媒介复制业'],
  finance: ['货币金融服务', '资本市场服务', '保险业', '其他金融业'],
  energy: ['石油和天然气开采业', '石油、煤炭及其他燃料加工业', '化学原料和化学制品制造业', '化学纤维制造业', '煤炭开采和洗选业', '电力、热力生产和供应业', '燃气生产和供应业', '水的生产和供应业', '电气机械和器材制造业', '有色金属冶炼和压延加工业', '有色金属矿采选业', '黑色金属冶炼和压延加工业', '黑色金属矿采选业', '非金属矿物制品业', '非金属矿采选业', '开采专业及辅助性活动', '开采辅助活动', '废弃资源综合利用业'],
  manufacturing: ['专用设备制造业', '通用设备制造业', '汽车制造业', '铁路、船舶、航空航天和其他运输设备制造业', '金属制品业', '金属制品、机械和设备修理业', '橡胶和塑料制品业', '木材加工和木、竹、藤、棕、草制品业'],
  medical: ['医药制造业', '卫生', '社会工作'],
  construct: ['房屋建筑业', '土木工程建筑业', '建筑装饰、装修和其他建筑业', '建筑安装业', '房地产业', '公共设施管理业', '水利管理业', '生态保护和环境治理业'],
  agri: ['农业', '林业', '畜牧业', '渔业', '农、林、牧、渔专业及辅助性活动', '农副食品加工业'],
};

function matchTokens(category: StockCategoryItem): string[] {
  const raw = [
    category.name,
    ...(Array.isArray(category.keywords) ? category.keywords : []),
    ...(CATEGORY_INDUSTRY_ALIASES[category.code] ?? []),
  ];
  return Array.from(
    new Set(
      raw
        .map((token) => String(token ?? '').trim())
        // 单字关键词（如「酒」）命中面太宽，只用长度 >= 2 的词
        .filter((token) => token.length >= 2),
    ),
  );
}

function industryMatches(tokens: string[], industryName: string): boolean {
  const name = String(industryName ?? '').trim();
  if (!name) return false;
  return tokens.some((token) => name.includes(token) || token.includes(name));
}

/**
 * 用行业热力图折算各分类的当日势力。
 *
 * 聚合口径：平均涨跌按行业成分股数（memberCount）加权，涨跌家数直接求和，
 * 领涨标的取该分类内涨幅最高的行业龙头。匹配不到任何行业的分类不产出条目
 * （前端据此回退到静态标签），避免编造行情。
 */
export function buildCategoryInsights(
  categories: readonly StockCategoryItem[],
  industries: readonly IndustryHeatmapItem[],
): CategoryInsightItem[] {
  const safeCategories = Array.isArray(categories) ? categories : [];
  const safeIndustries = (Array.isArray(industries) ? industries : []).filter(
    (item) => item && typeof item.name === 'string' && Number.isFinite(Number(item.changePct)),
  );
  if (!safeCategories.length || !safeIndustries.length) return [];

  const insights: CategoryInsightItem[] = [];

  for (const category of safeCategories) {
    if (!category?.code) continue;
    const tokens = matchTokens(category);
    if (!tokens.length) continue;
    const matched = safeIndustries.filter((item) => industryMatches(tokens, item.name));
    if (!matched.length) continue;

    let weightSum = 0;
    let weightedChange = 0;
    let upCount = 0;
    let downCount = 0;
    let stockCount = 0;
    let bestLeader: { code: string; name: string; changePct: number } | null = null;
    let worstLaggard: { code: string; name: string; changePct: number } | null = null;

    for (const item of matched) {
      const weight = Math.max(1, Number(item.memberCount) || 0);
      weightSum += weight;
      weightedChange += Number(item.changePct) * weight;
      upCount += Number(item.upCount) || 0;
      downCount += Number(item.downCount) || 0;
      stockCount += Number(item.memberCount) || 0;
      // 代表标的取「该分类内最强的龙头」与「最弱的落后股」，不局限在最热的那一个行业里
      const leader = item.leader;
      if (leader && Number.isFinite(Number(leader.changePct))
        && (!bestLeader || Number(leader.changePct) > Number(bestLeader.changePct))) {
        bestLeader = { code: leader.code, name: leader.name, changePct: Number(leader.changePct) };
      }
      const laggard = item.laggard;
      if (laggard && Number.isFinite(Number(laggard.changePct))
        && (!worstLaggard || Number(laggard.changePct) < Number(worstLaggard.changePct))) {
        worstLaggard = { code: laggard.code, name: laggard.name, changePct: Number(laggard.changePct) };
      }
    }

    const avgChangePct = weightSum > 0 ? Number((weightedChange / weightSum).toFixed(2)) : 0;
    const strongStocks: StrongStockItem[] = [];
    if (bestLeader) {
      strongStocks.push({ code: bestLeader.code, name: bestLeader.name, change_pct: bestLeader.changePct });
    }
    if (worstLaggard && worstLaggard.code !== bestLeader?.code) {
      strongStocks.push({ code: worstLaggard.code, name: worstLaggard.name, change_pct: worstLaggard.changePct });
    }

    insights.push({
      category_code: category.code,
      category_name: category.name,
      category_color: category.color,
      category_icon: category.icon ?? null,
      stock_count: stockCount,
      avg_change_pct: avgChangePct,
      up_count: upCount,
      down_count: downCount,
      strong_stocks: strongStocks,
      matched_industries: [...matched]
        .sort((a, b) => Number(b.changePct) - Number(a.changePct))
        .slice(0, 8)
        .map((item) => ({
          name: item.name,
          change_pct: Number(item.changePct),
          member_count: Number(item.memberCount) || 0,
        })),
    });
  }

  return insights;
}
