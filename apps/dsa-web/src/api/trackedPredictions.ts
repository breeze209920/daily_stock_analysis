import apiClient from './index';

export interface TrackPredictionRequest {
  code: string;
  name: string;
  predictionPrice: number;
  predictionScore: number;
  shortTermPrediction: string;
  midTermPrediction: string;
  reason: string;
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
      reason: data.reason
    };
    const response = await apiClient.post('/api/v1/predictions/track/', payload);
    return response.data;
  },
  getTrackedPredictions: async (limit: number = 50) => {
    const response = await apiClient.get('/api/v1/predictions/track/', { params: { limit } });
    return response.data;
  },
  deleteTrackedPrediction: async (id: number) => {
    const response = await apiClient.delete(`/api/v1/predictions/track/${id}`);
    return response.data;
  },
  verifyAll: async () => {
    const response = await apiClient.post('/api/v1/predictions/track/verify');
    return response.data;
  }
};
