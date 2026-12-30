import React, { useEffect, useRef, useState } from 'react';
import useSWR, { mutate } from 'swr';
import { notification } from './Message';
import { useNavigate } from 'react-router-dom';
import { trackedPredictionsApi } from '../../api/trackedPredictions';
import { screeningApi, screeningDirectionLabel } from '../../api/screening';
import { sendNotification } from '../../utils/notificationUtils';
import { normalizeStockCode } from '../../utils/stockCode';
import { uiText } from '../../i18n/translate';
import { palette } from '../../theme/tokens';

/** 通知内「一键留存」按钮：自持状态，幂等补录未跟踪的精选池，并同步首页卡片缓存 */
const ScreeningTrackButton: React.FC<{ finalStocks: any[]; direction?: string | null }> = ({ finalStocks, direction }) => {
  const [status, setStatus] = useState<'idle' | 'tracking' | 'done'>('idle');
  const [count, setCount] = useState(0);

  const handleTrack = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (status !== 'idle') return;
    setStatus('tracking');
    try {
      const tracked = await trackedPredictionsApi.getTrackedPredictions();
      const trackedCodes = new Set(
        (Array.isArray(tracked) ? tracked : []).map((item: any) => item.code ? normalizeStockCode(item.code) : '').filter(Boolean),
      );
      const untracked = finalStocks.filter((s) => !trackedCodes.has(normalizeStockCode(s.code)));
      await Promise.all(
        untracked.map(async (stock) => {
          await trackedPredictionsApi.addTrackedPrediction({
            code: stock.code,
            name: stock.name || stock.code,
            predictionPrice: stock.price || 0,
            predictionScore: stock.score || 0,
            shortTermPrediction: stock.short_term || '',
            midTermPrediction: stock.mid_term || '',
            reason: stock.reason || stock.advice || '',
            screeningTag: screeningDirectionLabel(direction),
          });
        }),
      );
      setStatus('done');
      setCount(untracked.length);
      // 同步首页「最新选股成果」卡片的留存状态
      await mutate('/api/v1/predictions/track');
    } catch (err) {
      console.error('Track screening stocks from notification failed', err);
      setStatus('idle');
    }
  };

  return (
    <button
      type="button"
      onClick={(e) => void handleTrack(e)}
      disabled={status !== 'idle'}
      style={{
        padding: '4px 12px',
        borderRadius: 8,
        fontSize: 12,
        border: '1px solid rgba(16,185,129,0.4)',
        color: palette('green-05'),
        background: 'rgba(16,185,129,0.1)',
        cursor: status === 'idle' ? 'pointer' : 'default',
      }}
    >
      {status === 'tracking' ? uiText('auto.components.209') : status === 'done' ? `已留存 ${count} 只` : uiText('auto.components.210')}
    </button>
  );
};

export const GlobalTaskWatcher: React.FC = () => {
  // 与首页「最新选股成果」卡片共用同一数据源；走 apiClient 以复用超时/静默/401 阈值处理
  const { data } = useSWR('/api/v1/screening/tasks/latest', screeningApi.getLatestTask, {
    refreshInterval: 5000,
    revalidateOnFocus: false,
    shouldRetryOnError: false
  });
  
  const prevStatusRef = useRef<string | null>(null);
  const prevTaskIdRef = useRef<string | null>(null);
  const navigate = useNavigate();
  
  useEffect(() => {
    if (!data) return;
    
    const currentStatus = data.status;
    const currentTaskId = data._id;
    
    if (prevTaskIdRef.current === currentTaskId) {
      if (prevStatusRef.current === 'processing' && (currentStatus === 'completed' || currentStatus === 'failed' || currentStatus === 'stopped')) {
        // State changed from processing to finished!
        const finalStocks: any[] = Array.isArray(data.final_stocks) ? data.final_stocks : [];
        const stockCount = finalStocks.length;
        // 后端 result 为字符串摘要，股票数量只能以 final_stocks 数组为准
        let title = '筛选任务结束';
        let desc = '您的选股任务已完成，请前往筛选页面查看。';
        let type: 'success' | 'error' | 'warning' | 'info' = 'info';
        
        if (currentStatus === 'completed') {
            title = '🎉 筛选任务已完成';
            const topNames = finalStocks
              .slice(0, 3)
              .map((s) => (s.name ? `${s.name}${typeof s.score === 'number' ? `（${s.score.toFixed(1)}分）` : ''}` : s.code))
              .join('、');
            desc = stockCount > 0
              ? `本次深度筛选共为您挖掘出 ${stockCount} 只个股，其中高分优选：${topNames}。点击查看完整结果。`
              : `本次深度筛选成功跑完，共为您挖掘出 ${stockCount} 只符合条件的个股。`;
            type = 'success';
        } else if (currentStatus === 'failed') {
            title = '❌ 筛选任务失败';
            desc = `任务执行过程中出现异常：${data.error || '未知错误'}`;
            type = 'error';
        } else if (currentStatus === 'stopped') {
            title = '⏹️ 筛选已停止';
            desc = '您手动终止了选股任务。';
            type = 'warning';
        }

        const noticeKey = `screening-task-${currentTaskId}`;
        
        // Show in-app floating notification
        notification[type]({
            key: noticeKey,
            message: title,
            description: desc,
            placement: 'topRight',
            duration: 8,
            style: { cursor: 'pointer' },
            onClick: () => {
                navigate(currentStatus === 'completed' ? '/' : '/screening');
            },
            btn: (
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      notification.destroy(noticeKey);
                      navigate('/screening');
                    }}
                    style={{
                      padding: '4px 12px',
                      borderRadius: 8,
                      fontSize: 12,
                      border: '1px solid rgba(168,85,247,0.4)',
                      color: palette('violet-09'),
                      background: 'rgba(168,85,247,0.1)',
                      cursor: 'pointer',
                    }}
                  >
                    {uiText('auto.components.211')}
                  </button>
                  {currentStatus === 'completed' && stockCount > 0 ? (
                    <>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          notification.destroy(noticeKey);
                          navigate('/');
                        }}
                        style={{
                          padding: '4px 12px',
                          borderRadius: 8,
                          fontSize: 12,
                          border: '1px solid rgba(255,255,255,0.15)',
                          color: 'rgba(255,255,255,0.85)',
                          background: 'transparent',
                          cursor: 'pointer',
                        }}
                      >
                        {uiText('auto.components.212')}
                      </button>
                      <button
                        type="button"
                      />
                      <ScreeningTrackButton finalStocks={finalStocks} direction={data.direction} />
                    </>
                  ) : null}
                </div>
            ),
        });
        
        // OS level notification
        if (currentStatus === 'completed') {
            sendNotification(title, desc);
        }
      }
    }
    
    prevTaskIdRef.current = currentTaskId;
    prevStatusRef.current = currentStatus;
    
  }, [data, navigate]);

  return null;
};
