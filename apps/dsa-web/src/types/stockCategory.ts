export interface StockCategoryItem {
  id?: number;
  code: string;
  name: string;
  color: string;
  icon?: string | null;
  description?: string | null;
  keywords: string[];
  priority: number;
  sort_order: number;
  is_system: boolean;
  is_active: boolean;
  stock_count: number;
  created_at?: string;
  updated_at?: string;
}

export interface StockCategoryTag {
  stock_code: string;
  stock_name?: string | null;
  category_code: string;
  category_name: string;
  category_color: string;
  category_icon?: string | null;
  source: 'auto' | 'manual' | string;
  confidence: number;
  reason?: string | null;
  concept_tags?: string[];
  custom_tags?: string[];
  trend_status?: 'leading_bull' | 'moderate_bull' | 'neutral_divergent' | 'moderate_bear' | 'defensive_bear' | string;
  trend_label?: string;
  trend_direction?: 'up' | 'down' | 'flat' | string;
  trend_reason?: string;
  momentum_score?: number;
}

export interface CategoryTrendItem {
  category_code: string;
  momentum_score: number;
  trend_status: string;
  trend_label: string;
  trend_direction: 'up' | 'down' | 'flat';
  trend_reason: string;
}

export interface CategoryTrendsResponse {
  trends: Record<string, CategoryTrendItem>;
}

export interface StockCategoryMappingItem extends StockCategoryTag {
  id?: number;
  industry?: string | null;
  business_summary?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface BatchStockCategoryTagsResponse {
  tags: Record<string, StockCategoryTag>;
}

export interface ListMappingsResponse {
  items: StockCategoryMappingItem[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface CreateStockCategoryRequest {
  code: string;
  name: string;
  color: string;
  icon?: string;
  description?: string;
  keywords: string[];
  priority?: number;
  sort_order?: number;
  is_active?: boolean;
}

export interface UpdateStockCategoryRequest {
  name?: string;
  color?: string;
  icon?: string;
  description?: string;
  keywords?: string[];
  priority?: number;
  sort_order?: number;
  is_active?: boolean;
}

export interface ManualStockCategoryRequest {
  stock_code: string;
  category_code: string;
  stock_name?: string;
  reason?: string;
}

export interface UpdateCustomTagsRequest {
  stock_code: string;
  custom_tags: string[];
}

export interface BatchUpdateCustomTagsRequest {
  stock_codes: string[];
  tags_to_add?: string[];
  tags_to_remove?: string[];
  replace_tags?: string[];
}

export interface BatchUpdateCategoryRequest {
  stock_codes: string[];
  category_code: string;
  reason?: string;
}

export interface RulePlaygroundRequest {
  stock_code?: string;
  stock_name?: string;
  industry?: string;
  business_summary?: string;
  concepts?: string[];
}

export interface RulePlaygroundResponse {
  category_code: string;
  category_name: string;
  category_color: string;
  confidence: number;
  reason: string;
  concept_tags: string[];
  scores: Record<string, number>;
  reasons: Record<string, string[]>;
}

export interface StrongStockItem {
  code: string;
  name: string;
  change_pct: number;
}

export interface CategoryInsightItem {
  category_code: string;
  category_name: string;
  category_color: string;
  category_icon?: string | null;
  stock_count: number;
  avg_change_pct: number;
  up_count: number;
  down_count: number;
  strong_stocks: StrongStockItem[];
  /**
   * 该分类命中的行业明细（与「行业热力图」同一份数据）。
   * 用于把分类的加权涨跌与势力图里的方块逐条对上，避免两处口径各说各话。
   */
  matched_industries?: Array<{ name: string; change_pct: number; member_count: number }>;
}

export interface CategoryInsightsResponse {
  insights: CategoryInsightItem[];
}
