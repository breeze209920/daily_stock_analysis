import type { StockCategoryTag, StockCategoryItem } from '../types/stockCategory';

/**
 * 安全清洗分类或行业名称（去除 {'name': '乳品', 'code': 'BK0436'} 等原始字典/JSON 字符串）
 */
export function cleanCategoryOrIndustryName(raw: any, fallback = ''): string {
  if (!raw) return fallback;
  if (typeof raw === 'object') {
    return raw.name || raw.label || raw.title || fallback;
  }
  const str = String(raw).trim();
  if (str.startsWith('{') && (str.includes('name') || str.includes('label'))) {
    try {
      const parsed = JSON.parse(str.replace(/'/g, '"'));
      if (parsed && typeof parsed === 'object') {
        return parsed.name || parsed.label || parsed.title || fallback;
      }
    } catch {
      const match = str.match(/['"](?:name|label)['"]\s*:\s*['"]([^'"]+)['"]/);
      if (match && match[1]) {
        return match[1];
      }
    }
  }
  return str.replace(/^['"]+|['"]+$/g, '') || fallback;
}

// 常见行业与板块分类颜色映射
const INDUSTRY_COLOR_MAP: Record<string, { code: string; name: string; color: string }> = {
  // 科技与半导体
  '半导体': { code: 'tech', name: '半导体芯片', color: '#8B5CF6' },
  '芯片': { code: 'tech', name: '半导体芯片', color: '#8B5CF6' },
  '电子': { code: 'tech', name: '消费电子', color: '#8B5CF6' },
  '消费电子': { code: 'tech', name: '消费电子', color: '#8B5CF6' },
  '计算机': { code: 'computer', name: '计算机软件', color: '#3B82F6' },
  '软件开发': { code: 'computer', name: '软件开发', color: '#3B82F6' },
  '人工智能': { code: 'computer', name: '人工智能', color: '#3B82F6' },
  '互联网': { code: 'computer', name: '互联网科技', color: '#3B82F6' },
  '通信': { code: 'comm', name: '通信设备', color: '#06B6D4' },
  '光模块': { code: 'comm', name: '光通信', color: '#06B6D4' },
  // 金融
  '银行': { code: 'finance', name: '银行金融', color: '#EAB308' },
  '证券': { code: 'finance', name: '证券券商', color: '#EAB308' },
  '保险': { code: 'finance', name: '保险金融', color: '#EAB308' },
  '金融': { code: 'finance', name: '金融服务', color: '#EAB308' },
  // 消费与食品
  '白酒': { code: 'consumer', name: '白酒消费', color: '#F97316' },
  '食品': { code: 'consumer', name: '食品饮料', color: '#F97316' },
  '饮料': { code: 'consumer', name: '食品饮料', color: '#F97316' },
  '乳品': { code: 'consumer', name: '乳品食品', color: '#F97316' },
  '休闲食品': { code: 'consumer', name: '休闲食品', color: '#F97316' },
  '家电': { code: 'consumer', name: '家用电器', color: '#F97316' },
  '旅游': { code: 'consumer', name: '旅游酒店', color: '#F97316' },
  // 医药
  '医药': { code: 'medical', name: '医药生物', color: '#EC4899' },
  '生物': { code: 'medical', name: '生物制品', color: '#EC4899' },
  '中药': { code: 'medical', name: '中药健康', color: '#EC4899' },
  '医疗器械': { code: 'medical', name: '医疗器械', color: '#EC4899' },
  // 能源与资源
  '电力': { code: 'energy', name: '电力公用', color: '#10B981' },
  '新能源': { code: 'energy', name: '新能源光伏', color: '#10B981' },
  '光伏': { code: 'energy', name: '光伏设备', color: '#10B981' },
  '电池': { code: 'energy', name: '锂电新能源', color: '#10B981' },
  '煤炭': { code: 'energy', name: '煤炭采选', color: '#84CC16' },
  '石油': { code: 'energy', name: '石油石化', color: '#84CC16' },
  '有色': { code: 'energy', name: '有色金属', color: '#14B8A6' },
  '黄金': { code: 'energy', name: '黄金贵金属', color: '#F59E0B' },
  // 制造与装备
  '汽车': { code: 'manufacturing', name: '汽车整车', color: '#6366F1' },
  '汽车零部件': { code: 'manufacturing', name: '汽车零部件', color: '#6366F1' },
  '机械': { code: 'manufacturing', name: '高端制造', color: '#6366F1' },
  '军工': { code: 'manufacturing', name: '国防军工', color: '#EF4444' },
  '电网设备': { code: 'manufacturing', name: '电网设备', color: '#6366F1' },
  '专用设备': { code: 'manufacturing', name: '智能装备', color: '#6366F1' },
  '机器人': { code: 'manufacturing', name: '机器人装备', color: '#8B5CF6' },
};

/**
 * 根据股票名称与代码特征智能推断板块分类
 */
export function inferCategoryFromStock(code = '', name = '', industry = ''): { categoryCode: string; categoryName: string; categoryColor: string } {
  const cleanName = cleanCategoryOrIndustryName(name, code);
  const cleanInd = cleanCategoryOrIndustryName(industry, '');
  // 行情源的名称常带空格（如「五 粮 液」），匹配前先去掉空白，避免名称规则全部失效
  const matchName = cleanName.replace(/\s+/g, '');
  const combined = `${matchName} ${cleanInd}`.trim();

  // 1. 优先命中行业字典
  for (const [key, meta] of Object.entries(INDUSTRY_COLOR_MAP)) {
    if (combined.includes(key)) {
      return {
        categoryCode: meta.code,
        categoryName: cleanInd || meta.name,
        categoryColor: meta.color,
      };
    }
  }

  // 2. 名称高频关键词推断
  if (/酒|茅台|五粮液|泸州|汾酒|古井|洋河/.test(matchName)) {
    return { categoryCode: 'consumer', categoryName: '白酒消费', categoryColor: '#F97316' };
  }
  if (/药|生物|医|健康|胶囊|制剂|基因/.test(matchName)) {
    return { categoryCode: 'medical', categoryName: '医药生物', categoryColor: '#EC4899' };
  }
  if (/银|工行|建行|农行|中行|招商|平安/.test(matchName)) {
    return { categoryCode: 'finance', categoryName: '银行金融', categoryColor: '#EAB308' };
  }
  if (/券|证券|中信|华泰|海通|广发|国泰/.test(matchName)) {
    return { categoryCode: 'finance', categoryName: '证券券商', categoryColor: '#EAB308' };
  }
  if (/芯|微|半导体|海光|中芯|兆易|北方华创|寒武纪/.test(matchName)) {
    return { categoryCode: 'tech', categoryName: '芯片半导体', categoryColor: '#8B5CF6' };
  }
  if (/电|电力|电网|海兴|国电|长江|华能|特变/.test(matchName)) {
    return { categoryCode: 'energy', categoryName: '电力装备', categoryColor: '#10B981' };
  }
  if (/车|汽|比亚迪|长安|长城|赛力斯|江淮/.test(matchName)) {
    return { categoryCode: 'manufacturing', categoryName: '汽车制造', categoryColor: '#6366F1' };
  }
  if (/光伏|隆基|通威|阳光|晶澳|晶科/.test(matchName)) {
    return { categoryCode: 'energy', categoryName: '光伏新能源', categoryColor: '#10B981' };
  }
  if (/锂|宁德|亿纬|赣锋|天齐/.test(matchName)) {
    return { categoryCode: 'energy', categoryName: '锂电新能源', categoryColor: '#10B981' };
  }
  if (/金|银|铜|铝|有色|紫金|洛阳|天山/.test(matchName)) {
    return { categoryCode: 'energy', categoryName: '资源有色', categoryColor: '#14B8A6' };
  }

  // 3. 代码特征推断
  const upperCode = code.toUpperCase();
  if (upperCode.startsWith('688')) {
    return { categoryCode: 'tech', categoryName: '科创科技', categoryColor: '#8B5CF6' };
  }
  if (upperCode.startsWith('300') || upperCode.startsWith('301')) {
    return { categoryCode: 'manufacturing', categoryName: '创业制造', categoryColor: '#6366F1' };
  }
  if (upperCode.startsWith('HK')) {
    return { categoryCode: 'consumer', categoryName: '港股精选', categoryColor: '#06B6D4' };
  }
  if (/^[A-Z]{1,5}$/.test(upperCode)) {
    return { categoryCode: 'tech', categoryName: '美股资产', categoryColor: '#3B82F6' };
  }

  // 默认兜底：保持「未分类」，不再伪装成科技
  return {
    categoryCode: 'uncategorized',
    categoryName: '未分类',
    categoryColor: '#6B7280',
  };
}

export const DEFAULT_CATEGORY_TRENDS: Record<
  string,
  { trend_label: string; trend_status: string; trend_direction: 'up' | 'down' | 'flat'; trend_reason: string; momentum_score: number }
> = {
  tech: { trend_label: '🔥 强势领涨', trend_status: 'leading_bull', trend_direction: 'up', trend_reason: '美股纳指与亚太半导体共振拉动', momentum_score: 1.2 },
  computer: { trend_label: '🔥 强势领涨', trend_status: 'leading_bull', trend_direction: 'up', trend_reason: 'AI算力与科技巨头映射催化', momentum_score: 1.1 },
  comm: { trend_label: '🚀 震荡偏多', trend_status: 'moderate_bull', trend_direction: 'up', trend_reason: '全球光通信与算力网络需求提振', momentum_score: 0.6 },
  consumer: { trend_label: '🚀 震荡偏多', trend_status: 'moderate_bull', trend_direction: 'up', trend_reason: '大盘蓝筹托底与内需预期稳步回暖', momentum_score: 0.5 },
  finance: { trend_label: '⚖️ 震荡分化', trend_status: 'neutral_divergent', trend_direction: 'flat', trend_reason: '外资与权重结构性对冲', momentum_score: 0.1 },
  energy: { trend_label: '🚀 震荡偏多', trend_status: 'moderate_bull', trend_direction: 'up', trend_reason: '大宗商品原油黄金周期支撑', momentum_score: 0.7 },
  manufacturing: { trend_label: '🚀 震荡偏多', trend_status: 'moderate_bull', trend_direction: 'up', trend_reason: '工业母机与亚太制造链稳健', momentum_score: 0.6 },
  medical: { trend_label: '⚖️ 震荡分化', trend_status: 'neutral_divergent', trend_direction: 'flat', trend_reason: '医药防御属性与估值修复博弈', momentum_score: 0.0 },
  construct: { trend_label: '📉 承压整理', trend_status: 'moderate_bear', trend_direction: 'down', trend_reason: '基建地产偏弱震荡', momentum_score: -0.5 },
  agri: { trend_label: '⚖️ 震荡分化', trend_status: 'neutral_divergent', trend_direction: 'flat', trend_reason: '农产品大宗相对平稳', momentum_score: 0.0 },
  uncategorized: { trend_label: '⚖️ 待归类', trend_status: 'neutral_divergent', trend_direction: 'flat', trend_reason: '未取到行业/主营特征，等待补全后再判定板块态势', momentum_score: 0.0 },
};

interface ResolveCategoryOptions {
  stockCode: string;
  stockName?: string;
  industry?: string;
  categoryTag?: StockCategoryTag | null;
  categories?: StockCategoryItem[];
  trendMap?: Record<string, { trend_label: string; trend_status: string; trend_direction: 'up' | 'down' | 'flat'; trend_reason: string; momentum_score?: number }>;
}

/**
 * 统一板块分类解析器：100% 确保返回结构完整且带涨跌态势标签的 StockCategoryTag
 */
export function resolveStockCategoryTag({
  stockCode,
  stockName = '',
  industry = '',
  categoryTag = null,
  categories = [],
  trendMap = {},
}: ResolveCategoryOptions): StockCategoryTag {
  const cleanName = cleanCategoryOrIndustryName(stockName, stockCode);
  const cleanInd = cleanCategoryOrIndustryName(industry, '');

  // 1. 如果已有有效 categoryTag
  if (categoryTag && categoryTag.category_code) {
    const cCode = categoryTag.category_code;
    const matchedSystemCat = categories.find((c) => c.code === cCode);
    const dynamicTrend = trendMap[cCode] || DEFAULT_CATEGORY_TRENDS[cCode] || DEFAULT_CATEGORY_TRENDS.uncategorized;

    return {
      stock_code: stockCode,
      stock_name: cleanName || categoryTag.stock_name || stockCode,
      category_code: cCode,
      category_name: cleanCategoryOrIndustryName(categoryTag.category_name) || matchedSystemCat?.name || cCode,
      category_color: categoryTag.category_color || matchedSystemCat?.color || '#8B5CF6',
      source: categoryTag.source || 'auto',
      confidence: categoryTag.confidence ?? 1.0,
      reason: categoryTag.reason || '系统分类',
      concept_tags: categoryTag.concept_tags || [],
      custom_tags: categoryTag.custom_tags || [],
      trend_label: categoryTag.trend_label || dynamicTrend.trend_label,
      trend_status: categoryTag.trend_status || dynamicTrend.trend_status,
      trend_direction: categoryTag.trend_direction || dynamicTrend.trend_direction,
      trend_reason: categoryTag.trend_reason || dynamicTrend.trend_reason,
      momentum_score: categoryTag.momentum_score ?? dynamicTrend.momentum_score ?? 0.8,
    };
  }

  // 2. 根据行业与名称规则智能推断
  const inferred = inferCategoryFromStock(stockCode, cleanName, cleanInd);
  const cCode = inferred.categoryCode;
  const matchedCat = categories.find((c) => c.code === cCode);
  const dynamicTrend = trendMap[cCode] || DEFAULT_CATEGORY_TRENDS[cCode] || DEFAULT_CATEGORY_TRENDS.uncategorized;

  return {
    stock_code: stockCode,
    stock_name: cleanName || stockCode,
    category_code: cCode,
    category_name: cleanInd || matchedCat?.name || inferred.categoryName,
    category_color: matchedCat?.color || inferred.categoryColor,
    source: 'auto',
    confidence: cCode === 'uncategorized' ? 0.0 : 0.85,
    reason: cCode === 'uncategorized'
      ? '未取到行业/主营特征，暂不归类'
      : (cleanInd ? `所属行业【${cleanInd}】` : '智能多维规则推断'),
    concept_tags: cleanInd ? [cleanInd] : [],
    custom_tags: [],
    trend_label: dynamicTrend.trend_label,
    trend_status: dynamicTrend.trend_status,
    trend_direction: dynamicTrend.trend_direction,
    trend_reason: dynamicTrend.trend_reason,
    momentum_score: dynamicTrend.momentum_score ?? 0.8,
  };
}
