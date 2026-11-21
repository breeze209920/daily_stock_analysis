import apiClient from './index';

export interface TrackPredictionRequest {
  code: string;
  name: string;
  predictionPrice: number;
  predictionScore: number;
  shortTermPrediction: string;
  midTermPrediction: string;
  reason: string;
  /** 选股方向标签（妖股/稳步上涨/T+0/自定义），留存时贴标 */
  screeningTag?: string;
  /** 结构化预测快照：周期预测、校准上下文和后续验证结果 */
  payload?: Record<string, unknown>;
}

export const trackedPredictionsApi = {
  addTrackedPrediction: async (data: TrackPredictionRequest) => {
    // API uses snake_case, so we convert it
    const payload = {
      code: data.code,
      name: data.name,
      prediction_price: data.predictionPrice,
      prediction_score: data.predictionScore,
      short_term_prediction: data.shortTermPrediction,
      mid_term_prediction: data.midTermPrediction,
      reason: data.reason,
      screening_tag: data.screeningTag,
      payload: data.payload,
    };
    const response = await apiClient.post('/api/v1/predictions/track/', payload);
    return response.data;
  },
  getTrackedPredictions: async (limit: number = 50) => {
    // 个股栏 / 首页卡片被动同步：失败静默，各页面自行处理错误态
    const response = await apiClient.get<any>('/api/v1/predictions/track/', { params: { limit }, silent: true });
    return Array.isArray(response.data) ? response.data : (response.data?.items || []);
  },
  deleteTrackedPrediction: async (id: number) => {
    const response = await apiClient.delete(`/api/v1/predictions/track/${id}`);
    return response.data;
  },
  verifyAll: async () => {
    const response = await apiClient.post('/api/v1/predictions/track/verify');
    return response.data;
  },
  verifyPrediction: async (id: number) => {
    const response = await apiClient.post(`/api/v1/predictions/track/${id}/verify`);
    return response.data;
  }
};
