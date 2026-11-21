import apiClient from './index';
import type {
  BatchUpdateCategoryRequest,
  BatchUpdateCustomTagsRequest,
  CategoryInsightsResponse,
  CreateStockCategoryRequest,
  ListMappingsResponse,
  ManualStockCategoryRequest,
  RulePlaygroundRequest,
  RulePlaygroundResponse,
  StockCategoryItem,
  StockCategoryMappingItem,
  StockCategoryTag,
  UpdateStockCategoryRequest,
  CategoryTrendItem,
} from '../types/stockCategory';

export const stockCategoryApi = {
  /** 获取所有分类体系 */
  getCategories: async (activeOnly = true): Promise<StockCategoryItem[]> => {
    try {
      const res = await apiClient.get<any>('/api/v1/stock-categories/categories', {
        params: { active_only: activeOnly },
      });
      const data = res.data;
      if (Array.isArray(data)) return data;
      if (data && Array.isArray(data.data)) return data.data;
      if (data && Array.isArray(data.categories)) return data.categories;
      if (data && Array.isArray(data.items)) return data.items;
      return [];
    } catch {
      return [];
    }
  },

  /** 获取单个分类详情 */
  getCategory: async (code: string): Promise<StockCategoryItem> => {
    const res = await apiClient.get<StockCategoryItem>(`/api/v1/stock-categories/categories/${code}`);
    return res.data;
  },

  /** 新建分类 */
  createCategory: async (data: CreateStockCategoryRequest): Promise<StockCategoryItem> => {
    const res = await apiClient.post<StockCategoryItem>('/api/v1/stock-categories/categories', data);
    return res.data;
  },

  /** 更新分类 */
  updateCategory: async (code: string, data: UpdateStockCategoryRequest): Promise<StockCategoryItem> => {
    const res = await apiClient.put<StockCategoryItem>(`/api/v1/stock-categories/categories/${code}`, data);
    return res.data;
  },

  /** 删除分类 */
  deleteCategory: async (code: string): Promise<{ success: boolean; message: string }> => {
    const res = await apiClient.delete<{ success: boolean; message: string }>(`/api/v1/stock-categories/categories/${code}`);
    return res.data;
  },

  /** 批量获取股票类别标签 */
  getBatchTags: async (stockCodes: string[]): Promise<Record<string, StockCategoryTag>> => {
    if (!stockCodes || !Array.isArray(stockCodes) || !stockCodes.length) return {};
    try {
      const res = await apiClient.post<any>('/api/v1/stock-categories/mappings/batch-tags', {
        stock_codes: stockCodes,
      });
      const data = res.data;
      if (data && typeof data.tags === 'object' && data.tags !== null) return data.tags;
      if (data && typeof data === 'object') return data;
      return {};
    } catch {
      return {};
    }
  },

  /** 获取各板块基于大盘与全球市场的涨跌态势与标签 */
  getCategoryTrends: async (): Promise<Record<string, CategoryTrendItem>> => {
    try {
      const res = await apiClient.get<any>('/api/v1/stock-categories/trends');
      const data = res.data;
      if (data && typeof data.trends === 'object' && data.trends !== null) return data.trends;
      if (data && typeof data === 'object') return data;
      return {};
    } catch {
      return {};
    }
  },

  /** 分页获取股票映射列表 */
  listMappings: async (params?: {
    category_code?: string;
    source?: string;
    search?: string;
    page?: number;
    page_size?: number;
  }): Promise<ListMappingsResponse> => {
    const res = await apiClient.get<ListMappingsResponse>('/api/v1/stock-categories/mappings', { params });
    return res.data;
  },

  /** 获取单个股票分类信息 */
  getStockMapping: async (stockCode: string): Promise<StockCategoryMappingItem> => {
    const res = await apiClient.get<StockCategoryMappingItem>(`/api/v1/stock-categories/mappings/${encodeURIComponent(stockCode)}`);
    return res.data;
  },

  /** 手动指定/修改股票分类 */
  setManualCategory: async (data: ManualStockCategoryRequest): Promise<StockCategoryTag> => {
    const res = await apiClient.post<StockCategoryTag>('/api/v1/stock-categories/mappings/manual', data);
    return res.data;
  },

  /** 更新单只股票的自定义个性化标签 */
  updateCustomTags: async (stockCode: string, customTags: string[]): Promise<StockCategoryTag> => {
    const res = await apiClient.post<StockCategoryTag>('/api/v1/stock-categories/mappings/custom-tags', {
      stock_code: stockCode,
      custom_tags: customTags,
    });
    return res.data;
  },

  /** 批量更新股票自定义标签 */
  batchUpdateCustomTags: async (data: BatchUpdateCustomTagsRequest): Promise<{ success: boolean; updated_count: number; message: string }> => {
    const res = await apiClient.post<{ success: boolean; updated_count: number; message: string }>('/api/v1/stock-categories/mappings/batch-custom-tags', data);
    return res.data;
  },

  /** 批量修改股票主分类 */
  batchUpdateCategory: async (data: BatchUpdateCategoryRequest): Promise<{ success: boolean; updated_count: number; message: string }> => {
    const res = await apiClient.post<{ success: boolean; updated_count: number; message: string }>('/api/v1/stock-categories/mappings/batch-category', data);
    return res.data;
  },

  /** 规则测试沙盒 */
  testRulePlayground: async (data: RulePlaygroundRequest): Promise<RulePlaygroundResponse> => {
    const res = await apiClient.post<RulePlaygroundResponse>('/api/v1/stock-categories/rules/test-playground', data);
    return res.data;
  },

  /** 获取分类实时行情概览与雷达 */
  getCategoryInsights: async (): Promise<CategoryInsightsResponse> => {
    const res = await apiClient.get<CategoryInsightsResponse>('/api/v1/stock-categories/insights');
    return res.data;
  },

  /** 批量执行分类判定 */
  batchClassify: async (stockCodes: string[], overwriteManual = false): Promise<StockCategoryTag[]> => {
    const res = await apiClient.post<StockCategoryTag[]>('/api/v1/stock-categories/classify/batch', {
      stock_codes: stockCodes,
      overwrite_manual: overwriteManual,
    });
    return res.data;
  },

  /** 一键全量同步分类信息 */
  autoSync: async (overwriteManual = false): Promise<{ total_synced: number; message: string }> => {
    const res = await apiClient.post<{ total_synced: number; message: string }>('/api/v1/stock-categories/auto-sync', null, {
      params: { overwrite_manual: overwriteManual },
    });
    return res.data;
  },

  /** 导出分类数据 */
  exportData: async (format: 'json' | 'csv' = 'json'): Promise<Blob> => {
    const res = await apiClient.get('/api/v1/stock-categories/export', {
      params: { format },
      responseType: 'blob',
    });
    return res.data;
  },

  /** 导入分类数据 */
  importData: async (
    rawData: string,
    format: 'json' | 'csv' = 'json',
    overwriteManual = false,
  ): Promise<{ success: boolean; message: string; imported_categories: number; imported_mappings: number }> => {
    const res = await apiClient.post('/api/v1/stock-categories/import', {
      raw_data: rawData,
      import_format: format,
      overwrite_manual: overwriteManual,
    });
    return res.data;
  },
};
