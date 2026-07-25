import axios from 'axios';
import { API_BASE_URL } from '../utils/constants';
import { attachParsedApiError } from './error';
import { useGlobalAlertStore } from '../stores/globalAlertStore';

const apiClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 90000, // 弱网/高延迟环境下 30s 偏短，提升至 90s；考虑到后端 API 有多数据源 fallback 耗时较长
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
});

apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    // 处理网络请求本身异常（如断网、被拦截器阻断等情况导致 response 不存在）或超时
    if (!error.response || error.code === 'ECONNABORTED' || error.code === 'ERR_NETWORK') {
      const store = useGlobalAlertStore.getState();
      
      // 捕获请求配置，用于重试
      const config = error.config;
      const retryCallback = config ? () => {
        return apiClient.request(config);
      } : undefined;
      
      if (!(error.config as Record<string, unknown>)?.silent) {
        store.showAlert('network_error', retryCallback);
      }
      attachParsedApiError(error);
      return Promise.reject(error);
    }

    const isSilent = (error.config as Record<string, unknown>)?.silent;

    if (error.response?.status === 401 && !isSilent) {
      const store = useGlobalAlertStore.getState();
      const errType = error.response.data?.error;
      
      if (errType === 'no_token') {
        store.showAlert('no_token');
      } else {
        store.showAlert('token_expired');
      }
      
      // 停止自动重定向，将其交给弹窗组件内处理
    } else if (error.response?.status === 402 && !isSilent) {
      useGlobalAlertStore.getState().showAlert('payment_required');
    } else if ((error.response?.status === 502 || error.response?.status === 503) && !isSilent) {
      const config = error.config;
      const retryCallback = config ? () => apiClient.request(config) : undefined;
      useGlobalAlertStore.getState().showAlert('gateway_error', retryCallback);
    }
    attachParsedApiError(error);
    return Promise.reject(error);
  }
);

export default apiClient;
