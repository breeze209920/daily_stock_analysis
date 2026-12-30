import React, { useState, useEffect, useRef, useCallback, useMemo } from 'react';
import { API_BASE_URL } from '../utils/constants';
import { refreshPlatformSession } from '../api';
import type { ScreeningPrompt, ScreeningTaskStatus, ScreeningTaskSummary } from '../api/screening';
import { screeningApi, screeningDirectionLabel } from '../api/screening';
import { TrackedPredictionsPanel } from '../components/dashboard/TrackedPredictionsPanel';
import { weatherApi } from '../api/weather';
import { trackedPredictionsApi } from '../api/trackedPredictions';
import { notification } from '../components/common/Message';
import { AnchoredPortal } from '../components/common/AnchoredPortal';
import { formatLocalDateTime } from '../utils/format';
import {
  Play, PlusCircle, CheckCircle2, AlertCircle, RefreshCw, X,
  Trash2, Edit, Pause, FastForward, Square, Download, Upload,
  Copy, ChevronDown, Sparkles, Clock, TrendingUp, FileJson, Bookmark, BookmarkCheck, ArrowUp, ArrowDown, SlidersHorizontal
} from 'lucide-react';
import { motion, AnimatePresence } from 'framer-motion';
import { useMarketColor } from '../hooks';
import useSWR, { mutate } from 'swr';
import { fetchEventSource } from '@microsoft/fetch-event-source';
import { uiText } from '../i18n/translate';

const StockKLineDrawer = React.lazy(() =>
  import('../components/charts/StockKLineDrawer').then((module) => ({
    default: module.StockKLineDrawer,
  })));

// 这里必须是后端 llm_manager 能识别的 LiteLLM 路由名：
// model_type 会被原样传给 llm_manager.chat(model=...)，
// 之前列出的 kronos-mini / kronos / gemini-* / deepseek-chat 都不是当前渠道里的
// 有效路由，选中后必然报「LLM Provider NOT provided」。
const MODEL_OPTIONS = [
  { value: 'auto', label: '系统默认（自动分配）' },
  { value: 'deepseek/deepseek-v4-flash', label: 'DeepSeek V4 Flash（快速）' },
  { value: 'deepseek/deepseek-v4-pro', label: 'DeepSeek V4 Pro（深度）' },
];

/** 策略方向总纲快捷模板：一键填充可量化筛选指令（与总纲参数保持一致） */
const SCREENING_DIRECTION_TEMPLATES = [
  {
    key: 'yaogu',
    label: '妖股',
    prefix: '妖股方向',
    emoji: '🚀',
    template:
      '妖股方向。涨停概率评估：连板高度≥2（优选≥4）、首板时间10:30前优先、封单金额/流通市值≥1%、近3日炸板≤1次、近60日涨停≥3次、板块内身位前2；市场情绪：涨停家数≥50、连板晋级率≥40%、昨日涨停股今日溢价≥2%；技术面：量比≥1.5、换手率5%~25%、高开0~7%；风控：只做龙头/卡位，跌破分时均价或当日-5%止损，单票仓位≤10%。',
  },
  {
    key: 'steady',
    label: '稳步上涨',
    prefix: '稳步上涨方向',
    emoji: '📈',
    template:
      '稳步上涨方向。上涨空间：未来3~5个交易日预期上涨空间3%~5%（空间不足3%或超过6%防追高均剔除），确定性/稳定性优先于弹性；「稳步」波动范围：单日涨跌幅≤6%、区间最大回撤≤3%、收盘必须站稳MA5、单日跌幅≥-2%的天数累计≤1；技术面：MA5/MA10/MA20多头排列且MA5上行角度≥15°、上涨放量缩量回调、MACD金叉或DIF在零轴上方、RSI 45~70；可靠性：近20日无连续大阴线破位、主力资金无明显净流出；风控：跌破MA10或回撤超3%即剔除、高位放巨量滞涨剔除，单票仓位≤20%。',
  },
  {
    key: 'dragon_catch',
    label: '绝密三招擒龙',
    prefix: '首板定龙头·绝密三招擒龙方向',
    emoji: '🐲',
    template:
      '首板定龙头·绝密三招擒龙方向。基础五步严格筛选：①价格≤35元（保证弹性剔除高价股）；②流通市值≤200亿（偏好游资合力剔除大盘机构股）；③股性近半年涨停≥3次（必须具备涨停基因）；④排除一年内≥4连板（防范前期涨幅透支与上方套牢盘）；⑤所属板块必须有梯队共振支撑（剔除孤立板）。精选绝密三招：①涨停时间：排除一字板，优先早盘9:30~10:30快速放量大阳线首封；②封板质量：剔除反复炸板（炸板次数>1一票否决），选一次封死且抛压小标的；③盘口强度：首板封单金额/成交额≥10%，精选最强Top 3。次日策略：竞价换手达前日10%~15%抢筹，开盘高开放量试仓1成，即将封死涨停板加仓（总仓位≤3成），炸板未回封次日坚决止损。',
  },
  {
    key: 't0',
    label: 'T+0',
    prefix: 'T+0日内交易方向',
    emoji: '⚡',
    template:
      'T+0日内交易方向。日内振幅≥3%（理想≥5%）且有清晰分时高低点结构；流动性：近20日日均成交额≥5亿元、量比≥1.2、换手率2%~20%；交易活跃度：分时量能连续、VWAP偏离±1.5%内为可做区间；信号：上升回踩做正T、下降反抽做反T、震荡区间高抛低吸；风控：正T止损跌破低吸价-0.8%、反T止损突破高抛价+0.8%、无明确信号严禁做T。',
  },
];

const STATUS_MAP: Record<string, { label: string; color: string }> = {
  pending:    { label: '排队等待中', color: 'text-yellow-400' },
  processing: { label: '正在深度筛选', color: 'text-primary' },
  paused:     { label: '已暂停', color: 'text-warning' },
  completed:  { label: '筛选完成', color: 'text-emerald-400' },
  stopped:    { label: '已停止', color: 'text-orange-400' },
  failed:     { label: '任务失败', color: 'text-red-400' },
};

const csvEscape = (value: unknown): string => {
  const text = value == null ? '' : String(value);
  return `"${text.replace(/"/g, '""')}"`;
};

export const AgentScreeningPanel: React.FC = () => {
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null);
  const [taskStatus, setTaskStatus] = useState<ScreeningTaskStatus | null>(null);
  const [polling, setPolling] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedModel, setSelectedModel] = useState('auto');
  const [showModelPicker, setShowModelPicker] = useState(false);
  const modelPickerAnchorRef = useRef<HTMLButtonElement | null>(null);
  const [actionError, setActionError] = useState<string>('');
  const [actionNotice, setActionNotice] = useState<string>('');
  // 用户自定义股价筛选区间（元），空字符串表示不限
  const [priceMinInput, setPriceMinInput] = useState('');
  const [priceMaxInput, setPriceMaxInput] = useState('');
  // 用户自定义筛选指令（自由文本，最高优先级硬约束，如方向指定/行业/市值/题材等）
  const [customInstructions, setCustomInstructions] = useState('');
  const [instructionsCopied, setInstructionsCopied] = useState(false);
  const copyInstructionsTimerRef = useRef<number | null>(null);
  // 筛选完成后自动留存精选池到个股栏（本地持久化）
  const AUTO_TRACK_KEY = 'dsa.screening.autoTrackEnabled.v1';
  const [autoTrackEnabled, setAutoTrackEnabled] = useState<boolean>(() => {
    try {
      const val = window.localStorage.getItem(AUTO_TRACK_KEY);
      return val === null ? true : val === '1';
    } catch {
      return true;
    }
  });
  const autoTrackTriggeredRef = useRef<string | null>(null);
  const liveCompletionRef = useRef(false);

  // 回归准确度评估相关的状态
  const [evaluationResult, setEvaluationResult] = useState<any>(null);
  const [evaluating, setEvaluating] = useState(false);
  const [evalError, setEvalError] = useState<string>('');

  const [completedTaskId, setCompletedTaskId] = useState<string | null>(null);

  // 任务历史
  const [taskHistory, setTaskHistory] = useState<ScreeningTaskSummary[]>([]);
  const [taskHistoryLoading, setTaskHistoryLoading] = useState(false);
  const [taskHistoryError, setTaskHistoryError] = useState('');

  // Modal state
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [editingPrompt, setEditingPrompt] = useState<Partial<ScreeningPrompt> | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { getMarketColor, getMarketSign } = useMarketColor();
  
  // K-Line Drawer state
  const [selectedKLineStock, setSelectedKLineStock] = useState<{code: string; name: string} | null>(null);

  // 留存最后一次的筛选结果
  const [lastFinalStocks, setLastFinalStocks] = useState<any[] | null>(() => {
    try {
      const saved = localStorage.getItem('last_screening_results');
      return saved ? JSON.parse(saved) : null;
    } catch {
      return null;
    }
  });

  useEffect(() => {
    // 页面加载时获取最新的筛选任务状态，实现控制台持久化
    screeningApi.getLatestTask().then(task => {
      if (task.status === 'pending' || task.status === 'processing') {
        setActiveTaskId(task._id);
      } else if (task.status === 'completed' || task.status === 'failed') {
        setTaskStatus(task as any);
        if (task.status === 'completed') {
          setCompletedTaskId(task._id);
          // 如果该任务之前已经评估过，从 task 属性还原 evaluation 数据
          if ((task as any).evaluation) {
            setEvaluationResult({
              summary: (task as any).evaluation,
              evaluated_stocks: (task as any).evaluated_stocks
            });
          }
        }
        if (task.final_stocks) {
          setLastFinalStocks(task.final_stocks as any);
        }
      }
    }).catch(err => {
      console.log('No recent task found or failed to fetch', err);
    });
  }, []);

  useEffect(() => {
    if (taskStatus?.status === 'completed' && taskStatus.final_stocks) {
      setLastFinalStocks(taskStatus.final_stocks);
      try {
        localStorage.setItem('last_screening_results', JSON.stringify(taskStatus.final_stocks));
      } catch (e) {
        console.error('Failed to save screening results', e);
      }
    }
  }, [taskStatus]);

  const loadTaskHistory = useCallback(async () => {
    setTaskHistoryLoading(true);
    setTaskHistoryError('');
    try {
      const res = await screeningApi.listTasks(20);
      setTaskHistory(res.tasks || []);
    } catch (err) {
      setTaskHistoryError(err instanceof Error ? err.message : '加载任务历史失败');
    } finally {
      setTaskHistoryLoading(false);
    }
  }, []);

  useEffect(() => {
    loadTaskHistory();
  }, [loadTaskHistory]);

  const refreshScreeningData = useCallback(() => {
    loadTaskHistory();
    mutate('/api/v1/screening/stats');
  }, [loadTaskHistory]);

  const handleViewTask = async (taskId: string) => {
    try {
      setActionError('');
      setTaskStatus(null);
      const detail = await screeningApi.getTaskStatus(taskId);
      setTaskStatus(detail as any);
      setEvaluationResult(null);
      if (detail.status === 'completed') {
        setCompletedTaskId(detail._id);
        if (detail.final_stocks) {
          setLastFinalStocks(detail.final_stocks as any);
        }
        if ((detail as any).evaluation) {
          setEvaluationResult({
            summary: (detail as any).evaluation,
            evaluated_stocks: (detail as any).evaluated_stocks
          });
        }
      }
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '加载任务详情失败');
    }
  };

  const handleDeleteTask = async (taskId: string) => {
    if (!confirm('确定删除该筛选任务记录？')) return;
    try {
      await screeningApi.deleteTask(taskId);
      setTaskHistory(prev => prev.filter(t => t._id !== taskId));
      if (taskStatus?._id === taskId) {
        setTaskStatus(null);
      }
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '删除任务失败');
    }
  };

  // SWR hooks for data fetching
  const { data: prompts = [], error: promptsError, isLoading: promptsLoading } = useSWR(
    '/api/v1/screening/prompts',
    screeningApi.getPrompts,
    { revalidateOnFocus: false, dedupingInterval: 60000 }
  );

  const { data: weather } = useSWR(
    '/api/v1/weather/current',
    weatherApi.getCurrentWeather,
    { revalidateOnFocus: false, dedupingInterval: 60000 }
  );

  const loading = promptsLoading;
  // 分开显示：提示词加载失败才说提示词，操作类错误原样显示，不再一律张冠李戴成
  // 「加载提示词失败」（之前任何 actionError 都会被渲染成这句，误导排查方向）。
  const displayError = actionError
    || (promptsError ? (promptsError instanceof Error ? promptsError.message : '加载提示词失败') : '');

  const { data: rawTracked = [], mutate: mutateTracked } = useSWR(
    '/api/v1/predictions/track',
    () => trackedPredictionsApi.getTrackedPredictions(),
    { revalidateOnFocus: false, dedupingInterval: 30000 }
  );

  const trackedStocks = React.useMemo(() => {
    const map: Record<string, any> = {};
    rawTracked.forEach((item: any) => {
      map[item.code] = item;
    });
    return map;
  }, [rawTracked]);

  // 筛选绩效总览：由后端聚合接口计算，避免全量拉取历史任务
  const { data: screeningStatsData } = useSWR(
    '/api/v1/screening/stats',
    screeningApi.getStats,
    { revalidateOnFocus: false, dedupingInterval: 30000 }
  );
  const screeningStats = useMemo(() => {
    const d = screeningStatsData;
    if (!d || d.status !== 'success' || !d.evaluated_count) return null;
    return {
      count: d.evaluated_count,
      avgWin1d: d.avg_win_rate_1d ?? 0,
      avgWin3d: d.avg_win_rate_3d ?? 0,
      avgRet3d: d.avg_return_3d ?? 0,
      bestWin3d: d.best_task?.win_rate_3d ?? 0,
      bestDate: d.best_task?.created_at ? String(d.best_task.created_at) : '',
      recent: d.recent_win_rate_3d ?? [],
      weatherBuckets: d.weather_buckets ?? [],
    };
  }, [screeningStatsData]);

  const setTrackedStocks = (updater: any) => {
    // A shim for toggleTrackStock to update the local SWR cache optimistically
    if (typeof updater === 'function') {
      const nextMap = updater(trackedStocks);
      mutateTracked(Object.values(nextMap), false);
    }
  };

  const toggleTrackStock = async (stock: any) => {
    try {
      if (trackedStocks[stock.code]) {
        const tracked: any = trackedStocks[stock.code];
        if (tracked?.id) {
          await trackedPredictionsApi.deleteTrackedPrediction(tracked.id);
        }
        setTrackedStocks((prev: any) => {
          const next = { ...prev };
          delete next[stock.code];
          return next;
        });
      } else {
        // Track the stock using backend API
        const payload = {
          code: stock.code,
          name: stock.name || '',
          predictionPrice: stock.price || 0,
          predictionScore: stock.score || 0,
          shortTermPrediction: stock.shortTermPrediction || '',
          midTermPrediction: stock.midTermPrediction || '',
          reason: stock.reason || '',
          screeningTag: screeningDirectionLabel(taskStatus?.direction)
        };
        const record = await trackedPredictionsApi.addTrackedPrediction(payload);
        
        setTrackedStocks((prev: any) => ({
          ...prev,
          [stock.code]: record
        }));
      }
    } catch (err) {
      console.error('Failed to toggle tracked stock', err);
    }
  };

  const [isTrackingAll, setIsTrackingAll] = useState(false);
  const [analyzingBatch, setAnalyzingBatch] = useState(false);

  const handleTrackAll = async () => {
    const finalStocks = taskStatus?.final_stocks || lastFinalStocks || [];
    const safeFinalStocks = Array.isArray(finalStocks) ? finalStocks : [];
    if (!safeFinalStocks.length) return;
    
    const untrackedStocks = safeFinalStocks.filter((s: any) => !trackedStocks[s.code]);
    if (!untrackedStocks.length) return;

    try {
      setIsTrackingAll(true);
      const newRecords: Record<string, any> = {};
      
      // We can do this concurrently
      await Promise.all(untrackedStocks.map(async (stock: any) => {
        const payload = {
          code: stock.code,
          name: stock.name || '',
          predictionPrice: stock.price || 0,
          predictionScore: stock.score || 0,
          shortTermPrediction: stock.shortTermPrediction || stock.short_term || '',
          midTermPrediction: stock.midTermPrediction || stock.mid_term || '',
          reason: stock.reason || stock.advice || '',
          screeningTag: screeningDirectionLabel(taskStatus?.direction)
        };
        const record = await trackedPredictionsApi.addTrackedPrediction(payload);
        newRecords[stock.code] = record;
      }));

      setTrackedStocks((prev: any) => ({
        ...prev,
        ...newRecords
      }));
    } catch (err) {
      console.error('Failed to track all stocks', err);
      setActionError(err instanceof Error ? err.message : '一键留存失败');
    } finally {
      setIsTrackingAll(false);
    }
  };

  const handleBatchAnalysis = async () => {
    const finalStocks = taskStatus?.final_stocks || lastFinalStocks || [];
    const safeFinalStocks = Array.isArray(finalStocks) ? finalStocks : [];
    if (!safeFinalStocks.length) {
      setActionError('当前没有可分析的筛选结果');
      return;
    }
    // 批量接口上限 50，这里限制前 10 只高分标的，避免过度消耗算力
    const targets = safeFinalStocks.slice(0, 10);
    setAnalyzingBatch(true);
    setActionError('');
    try {
      const { analysisApi } = await import('../api/analysis');
      await analysisApi.analyzeAsync({
        stockCodes: targets.map(s => s.code),
        analysisPhase: 'auto',
        notify: true,
      });
      setActionNotice(`已提交 ${targets.length} 只标的的深度分析，完成后可在个股栏 / 报告页查看`);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '批量深度分析提交失败');
    } finally {
      setAnalyzingBatch(false);
    }
  };

  const autoTrackFinalStocks = useCallback(async (finalStocks: any[]) => {
    const safeFinalStocks = Array.isArray(finalStocks) ? finalStocks : [];
    if (!safeFinalStocks.length) return;

    const untrackedStocks = safeFinalStocks.filter((s: any) => !trackedStocks[s.code]);
    if (!untrackedStocks.length) return;

    try {
      await Promise.all(untrackedStocks.map(async (stock: any) => {
        const payload = {
          code: stock.code,
          name: stock.name || '',
          predictionPrice: stock.price || 0,
          predictionScore: stock.score || 0,
          shortTermPrediction: stock.short_term || '',
          midTermPrediction: stock.mid_term || '',
          reason: stock.reason || stock.advice || '',
          screeningTag: screeningDirectionLabel(taskStatus?.direction)
        };
        await trackedPredictionsApi.addTrackedPrediction(payload);
      }));
      mutateTracked();
      setActionNotice(`已自动留存 ${untrackedStocks.length} 只标的到个股栏`);
    } catch (err) {
      console.error('Auto track screening results failed', err);
      setActionNotice('自动留存部分失败，请点击「一键加入个股栏」重试');
    }
  }, [trackedStocks, mutateTracked, taskStatus?.direction]);

  // 筛选完成后自动留存精选池（幂等：只补录未跟踪的标的）
  // 不再要求「本页亲眼看到完成」：任务完成后才打开页面/刷新也会补录，避免部署重启、
  // 切页导致留存丢失。幂等由 trackedStocks 过滤 + autoTrackTriggeredRef 保证。
  useEffect(() => {
    if (
      taskStatus?.status === 'completed' &&
      autoTrackEnabled &&
      taskStatus.final_stocks?.length
    ) {
      if (autoTrackTriggeredRef.current !== taskStatus._id) {
        autoTrackTriggeredRef.current = taskStatus._id;
        autoTrackFinalStocks(taskStatus.final_stocks);
      }
    }
  }, [taskStatus, autoTrackEnabled, autoTrackFinalStocks]);

  // 操作提示自动消失
  useEffect(() => {
    if (!actionNotice) return;
    const timer = setTimeout(() => setActionNotice(''), 5000);
    return () => clearTimeout(timer);
  }, [actionNotice]);

  // 任务进入终态后自动刷新历史列表（延迟等待后端结果落库）
  const lastTerminalStatusRef = useRef<string | null>(null);
  useEffect(() => {
    const status = taskStatus?.status ?? null;
    if (status && (status === 'completed' || status === 'failed' || status === 'stopped') && lastTerminalStatusRef.current !== status) {
      lastTerminalStatusRef.current = status;
      const timer = setTimeout(() => { refreshScreeningData(); }, 1500);
      return () => clearTimeout(timer);
    }
    if (!status) {
      lastTerminalStatusRef.current = null;
    }
  }, [taskStatus, refreshScreeningData]);

  const fetchPrompts = () => {
    mutate('/api/v1/screening/prompts');
  };

  useEffect(() => {
    if (!activeTaskId) return;

    setPolling(true);
    let retryCount = 0;
    const MAX_RETRIES = 5;
    // 鉴权恢复（刷新会话）尝试上限：用尽后停止重连，交由全局鉴权流程引导登录
    const MAX_AUTH_RECOVERIES = 1;
    let authRecoveryCount = 0;
    let abortController: AbortController | null = null;
    // 任务进入终态后置位：避免服务端正常结束流（onclose）时再触发重连
    let terminated = false;
    // SSE 重试耗尽后降级为轮询：服务重启期间旧进程仍接受连接但线程池已关闭，
    // 会连续抛 "cannot schedule new futures after shutdown"，长连接必然失败；
    // 而任务本身仍在后端继续执行，降级轮询可自动恢复，无需用户刷新页面。
    let pollTimer: number | null = null;
    let retryTimer: number | null = null;
    let pollFailures = 0;
    const POLL_INTERVAL_MS = 3000;
    const MAX_POLL_FAILURES = 10;
    let disposed = false;

    const stopAll = () => {
      abortController?.abort();
      abortController = null;
      if (pollTimer !== null) { clearTimeout(pollTimer); pollTimer = null; }
      if (retryTimer !== null) { clearTimeout(retryTimer); retryTimer = null; }
    };

    // 终态统一处理：SSE 与轮询两条路径共用，保证行为一致
    const handleTerminal = (data: ScreeningTaskStatus) => {
      terminated = true;
      setTaskStatus(data);
      stopAll();
      setPolling(false);
      setActiveTaskId(null);
      if (data.status === 'completed') {
        liveCompletionRef.current = true;
        setCompletedTaskId(data._id);
        // 重置之前的评测数据，确保使用新任务进行评测
        setEvaluationResult(null);
      }
    };

    const poll = async () => {
      if (disposed) return;
      try {
        const data = await screeningApi.getTaskStatus(activeTaskId);
        if (disposed) return;
        pollFailures = 0;
        // 服务恢复后自动清除降级提示，用户无需刷新
        setActionError('');
        if (data.status === 'completed' || data.status === 'failed' || data.status === 'stopped') {
          handleTerminal(data);
          return;
        }
        setTaskStatus(data);
      } catch {
        if (disposed) return;
        pollFailures++;
        if (pollFailures >= MAX_POLL_FAILURES) {
          setActionError('任务状态连接持续失败，请确认服务是否正常运行（任务可能仍在后台继续）');
          setPolling(false);
          return;
        }
      }
      pollTimer = window.setTimeout(poll, POLL_INTERVAL_MS);
    };

    // 退避重试耗尽后降级轮询（终态或已销毁时不再触发）
    const scheduleRetryOrPoll = () => {
      if (disposed || terminated) return;
      if (retryCount < MAX_RETRIES) {
        retryCount++;
        // 指数退避重试: 1s, 2s, 4s...
        const delay = Math.min(1000 * Math.pow(2, retryCount - 1), 8000);
        retryTimer = window.setTimeout(connect, delay);
      } else {
        setActionError('实时连接中断，已自动切换为轮询（任务仍在后台继续）');
        poll();
      }
    };

    const connect = () => {
      if (disposed || terminated) return;
      const baseUrl = API_BASE_URL || '';
      const controller = new AbortController();
      abortController = controller;
      let authFailed = false;

      void fetchEventSource(`${baseUrl}/api/v1/screening/tasks/${activeTaskId}/stream`, {
        method: 'GET',
        headers: { Accept: 'text/event-stream' },
        signal: controller.signal,
        // 页签隐藏时保持连接，避免误判断流（与 useTaskStream 一致）
        openWhenHidden: true,
        async onopen(response) {
          if (response.ok && response.headers.get('content-type')?.includes('text/event-stream')) {
            // 连接健康：重置鉴权恢复计数，允许后续再次会话失时效恢复一次
            authRecoveryCount = 0;
            return;
          }
          if (response.status === 401 || response.status === 403) {
            authFailed = true;
          }
          throw new Error(`SSE connection failed: ${response.status}`);
        },
        onmessage(msg) {
          // 服务端首帧 padding 注释会产生空消息，直接忽略
          if (!msg.data) return;
          if (msg.event === 'error') {
            // 服务端明确报错（如任务不存在）属确定性故障：立即停止跟踪，不再重试
            console.warn('[Screening] SSE server error event', msg.data);
            let detail = msg.data;
            try {
              detail = (JSON.parse(msg.data) as { error?: string })?.error ?? msg.data;
            } catch {
              // 解析失败则保留原始文本
            }
            terminated = true;
            stopAll();
            setPolling(false);
            setActionError(`任务状态推送失败：${detail}`);
            return;
          }
          try {
            const data = JSON.parse(msg.data) as ScreeningTaskStatus;
            setTaskStatus(data);
            // stopped 和 failed 都属于终止状态
            if (data.status === 'completed' || data.status === 'failed' || data.status === 'stopped') {
              handleTerminal(data);
            }
          } catch (err) {
            console.error('Failed to parse SSE data', err);
          }
        },
        onclose() {
          // 服务端正常结束流（终态 break）：非终态时按既有策略重连
          if (abortController === controller) abortController = null;
          scheduleRetryOrPoll();
        },
        onerror(err) {
          if (abortController === controller) abortController = null;
          if (authFailed) {
            authFailed = false;
            stopAll();
            setPolling(false);
            if (authRecoveryCount >= MAX_AUTH_RECOVERIES) {
              // 刷新会话后仍被判未授权：停止重连，由全局鉴权流程引导重新登录
              setActionError('登录状态已失效，请重新登录');
              throw err;
            }
            authRecoveryCount++;
            // 尝试刷新会话后重连；刷新失败时 AuthProvider 会驱动路由跳登录
            void refreshPlatformSession().then((recovered) => {
              if (recovered && !disposed && !terminated) {
                setPolling(true);
                connect();
              }
            });
            // 抛出以阻止 fetchEventSource 内置重试
            throw err;
          }
          // Chrome 扩展消息通道关闭或网络波动可能触发此回调，先小重试几次；
          // 重试耗尽后不再要求用户刷新页面，而是降级轮询继续跟踪任务。
          console.warn('[Screening] SSE error, will retry if task still active', err);
          scheduleRetryOrPoll();
          // 抛出以阻止 fetchEventSource 内置重试，改由本组件的退避/降级策略接管
          throw err;
        },
      }).catch(() => {
        // onopen/onerror 已处理重连与降级，这里吞掉 reject 避免未捕获的 Promise 异常
      });
    };

    connect();

    return () => {
      disposed = true;
      stopAll();
    };
  }, [activeTaskId]);

  const handleStartScreening = async () => {
    if (submitting || polling || loading) return;
    try {
      setSubmitting(true);
      liveCompletionRef.current = false;
      autoTrackTriggeredRef.current = null;
      setActionError('');
      setTaskStatus(null);
      const safePrompts = Array.isArray(prompts) ? prompts : [];
      const activeIds = safePrompts.filter(p => p.is_active).map(p => p._id);
      if (activeIds.length === 0) { setActionError('请至少启用一条提示词再开始筛选'); return; }
      const priceMin = priceMinInput.trim() === '' ? null : Number(priceMinInput);
      const priceMax = priceMaxInput.trim() === '' ? null : Number(priceMaxInput);
      if ((priceMin !== null && (!Number.isFinite(priceMin) || priceMin < 0)) ||
          (priceMax !== null && (!Number.isFinite(priceMax) || priceMax < 0))) {
        setActionError('价格筛选条件必须是非负数字，请检查输入');
        return;
      }
      if (priceMin !== null && priceMax !== null && priceMin > priceMax) {
        setActionError('价格下限不能大于价格上限，请检查输入');
        return;
      }
      const activeDirection = SCREENING_DIRECTION_TEMPLATES.find((d) =>
        customInstructions.trim().startsWith(d.prefix),
      )?.key;
      const { task_id } = await screeningApi.execute(
        activeIds,
        selectedModel,
        weather ? { status: weather.status, description: weather.description } : undefined,
        priceMin,
        priceMax,
        customInstructions.trim() === '' ? null : customInstructions,
        activeDirection ?? null,
      );
      setActiveTaskId(task_id);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '启动筛选失败，请检查网络');
    } finally {
      setSubmitting(false);
    }
  };

  const handleEvaluateTask = async () => {
    const targetId = completedTaskId || taskStatus?._id;
    if (!targetId) {
      setEvalError('未找到已完成的筛选任务，无法评估');
      return;
    }
    
    setEvaluating(true);
    setEvalError('');
    try {
      const res = await screeningApi.evaluateTask(targetId);
      if (res.status === 'success') {
        setEvaluationResult(res);
        refreshScreeningData();

      } else if (res.status === 'pending_data' || res.status === 'no_data') {
        setEvalError(res.message);
      } else {
        setEvalError('评估未就绪: ' + (res.message || '未知状态'));
      }
    } catch (err) {
      setEvalError(err instanceof Error ? err.message : '获取准确性评估结果失败');
    } finally {
      setEvaluating(false);
    }
  };

  const handleCopyInstructions = async () => {
    const text = taskStatus?.custom_instructions;
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      setInstructionsCopied(true);
      if (copyInstructionsTimerRef.current !== null) {
        window.clearTimeout(copyInstructionsTimerRef.current);
      }
      copyInstructionsTimerRef.current = window.setTimeout(() => setInstructionsCopied(false), 1600);
    } catch {
      // 剪贴板不可用时静默降级，不影响详情展示
    }
  };

  const handleSavePrompt = async () => {
    if (!editingPrompt?.name || !editingPrompt?.content) { setActionError('名称和内容不能为空'); return; }
    try {
      if (editingPrompt._id) {
        await screeningApi.updatePrompt(editingPrompt._id, editingPrompt);
      } else {
        await screeningApi.createPrompt(editingPrompt);
      }
      setIsModalOpen(false);
      fetchPrompts();
    } catch (err) { setActionError(err instanceof Error ? err.message : '保存失败'); }
  };

  const handleDeletePrompt = async (id: string) => {
    if (!confirm('确定删除此自定义提示词？')) return;
    try { await screeningApi.deletePrompt(id); fetchPrompts(); }
    catch (err) { setActionError(err instanceof Error ? err.message : '删除失败'); }
  };

  const handleToggleActive = async (prompt: ScreeningPrompt) => {
    try { await screeningApi.updatePrompt(prompt._id, { is_active: !prompt.is_active }); fetchPrompts(); }
    catch (err) { setActionError(err instanceof Error ? err.message : '切换失败'); }
  };

  const handleMovePrompt = async (idx: number, direction: -1 | 1) => {
    const current = filteredPrompts[idx];
    const target = filteredPrompts[idx + direction];
    if (!current || !target) return;
    
    const safePrompts = Array.isArray(prompts) ? prompts : [];
    const newOrder = [...safePrompts];
    const currentGlobalIdx = safePrompts.findIndex(p => p._id === current._id);
    const targetGlobalIdx = safePrompts.findIndex(p => p._id === target._id);
    
    if (currentGlobalIdx === -1 || targetGlobalIdx === -1) return;
    
    // Swap in the global array to maintain correct relative orders for all
    const temp = newOrder[currentGlobalIdx];
    newOrder[currentGlobalIdx] = newOrder[targetGlobalIdx];
    newOrder[targetGlobalIdx] = temp;
    
    try {
      const promptIds = newOrder.map(p => p._id);
      await screeningApi.reorderPrompts(promptIds);
      fetchPrompts();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '调整顺序失败');
    }
  };


  const handleControlTask = async (action: 'pause' | 'resume' | 'skip' | 'stop') => {
    if (!activeTaskId) return;
    try { await screeningApi.controlTask(activeTaskId, action); }
    catch (err) { setActionError(err instanceof Error ? err.message : `操作失败: ${action}`); }
  };

  const handleExportPrompts = () => {
    const blob = new Blob([JSON.stringify(prompts, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a'); a.href = url;
    a.download = `prompts_${new Date().toISOString().split('T')[0]}.json`;
    document.body.appendChild(a); a.click(); document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const handleExportResults = () => {
    if (!taskStatus?.final_stocks) return;
    const header = ['代码', '名称', '综合评分', '星级', '当前股价', '涨跌幅', '核心风险', '投资建议', '短期预测', '中期预测', '长期预测', '分析依据'];
    const rows = taskStatus.final_stocks.map(s => [
      s.code,
      s.name || s.code,
      s.score,
      s.stars ?? '',
      s.price ?? '',
      s.change_pct != null ? `${s.change_pct}%` : '',
      s.risk ?? '',
      s.advice ?? '',
      s.short_term ?? '',
      s.mid_term ?? '',
      s.long_term ?? '',
      s.reason ?? '',
    ].map(csvEscape));
    const csv = [header.map(csvEscape), ...rows].map(r => r.join(',')).join('\n');
    const blob = new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a'); a.href = url;
    a.download = `选股结果_${new Date().toISOString().split('T')[0]}.csv`;
    document.body.appendChild(a); a.click(); document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const handleImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]; if (!file) return;
    const reader = new FileReader();
    reader.onload = async (ev) => {
      try {
        const imported = JSON.parse(ev.target?.result as string);
        if (Array.isArray(imported)) {
          for (const item of imported) {
            if (!item.is_system) await screeningApi.createPrompt({ name: item.name, content: item.content, category: item.category || 'custom', sort_order: item.sort_order || 0 });
          }
          fetchPrompts();
        }
      } catch { setActionError('文件格式不正确，请导入合法 JSON'); }
    };
    reader.readAsText(file);
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  const safePrompts = Array.isArray(prompts) ? prompts : [];
  const activeCount = safePrompts.filter(p => p.is_active).length;
  const filteredPrompts = safePrompts.filter(p => p.name.includes(searchQuery) || p.content.includes(searchQuery));

  // Progress calculation
  const progressPct = taskStatus
    ? taskStatus.status === 'completed' ? 100
    : taskStatus.status === 'pending' ? 5
    : taskStatus.steps
      ? Math.min(95, 10 + Math.round((taskStatus.steps.length / Math.max(taskStatus.prompt_count || 5, 1)) * 75))
      : 10
    : 0;

  return (
    <div className="grid grid-cols-1 lg:grid-cols-3 gap-3 h-auto lg:h-full min-h-[600px]">
      {/* ── 左侧：提示词面板 ── */}
      <div className="lg:col-span-1 border border-border/50 bg-card rounded-2xl flex flex-col overflow-hidden shadow-sm h-[400px] lg:h-auto">
        {/* Header */}
        <div className="p-4 border-b border-border/50 bg-surface/30">
          <div className="flex justify-between items-center mb-3">
            <h3 className="font-semibold text-foreground text-sm">{uiText('auto.pages.1')}</h3>
            <div className="flex gap-1.5">
              <input type="file" accept=".json" className="hidden" ref={fileInputRef} onChange={handleImport} />
              <button onClick={handleExportPrompts} disabled={polling} aria-label={uiText('auto.pages.2')}
                className="h-7 w-7 rounded-lg border border-border/50 flex items-center justify-center text-secondary-text hover:text-foreground hover:border-border transition-colors disabled:opacity-40">
                <Download className="h-3.5 w-3.5" />
              </button>
              <button onClick={() => fileInputRef.current?.click()} disabled={polling} aria-label={uiText('auto.pages.3')}
                className="h-7 w-7 rounded-lg border border-border/50 flex items-center justify-center text-secondary-text hover:text-foreground hover:border-border transition-colors disabled:opacity-40">
                <Upload className="h-3.5 w-3.5" />
              </button>
              <button
                onClick={() => { setEditingPrompt({ name: '', content: '', category: 'custom', is_active: true }); setIsModalOpen(true); }}
                disabled={polling}
                className="h-7 px-2.5 rounded-lg bg-primary/10 border border-primary/30 flex items-center gap-1 text-primary text-xs font-medium hover:bg-primary/20 transition-colors disabled:opacity-40">
                <PlusCircle className="h-3.5 w-3.5" /> {uiText('auto.components.1703')}
              </button>
            </div>
          </div>
          <input
            type="text" placeholder={uiText('auto.pages.4')}
            value={searchQuery} onChange={e => setSearchQuery(e.target.value)}
            className="w-full bg-background border border-border/50 rounded-lg px-3 py-1.5 text-xs focus:outline-none focus:border-primary/60 placeholder:text-muted-text"
          />
        </div>

        {/* Prompt List */}
        <div className="flex-1 overflow-y-auto p-3 space-y-2">
          {loading ? (
            <div className="space-y-2">
              {[1, 2, 3, 4, 5].map((i) => (
                <div key={i} className="p-3 rounded-xl border border-border/20 bg-surface/10 animate-pulse">
                  <div className="flex justify-between items-start gap-2">
                    <div className="flex items-center gap-2 w-full">
                      <div className="w-5 h-5 rounded-full bg-border/40 flex-shrink-0" />
                      <div className="h-4 bg-border/40 rounded w-1/3" />
                    </div>
                    <div className="flex gap-1.5 items-center">
                      <div className="w-8 h-4 rounded-full bg-border/40" />
                      <div className="w-3 h-3 rounded-full bg-border/40" />
                      <div className="w-3 h-3 rounded-full bg-border/40" />
                    </div>
                  </div>
                </div>
              ))}
            </div>
          ) : filteredPrompts.length === 0 ? (
            <div className="text-center py-10 text-muted-text text-sm">{uiText('auto.pages.5')}</div>
          ) : filteredPrompts.map((prompt, idx) => (
            <motion.div layout key={prompt._id}
              className={`p-3 rounded-xl border transition-all cursor-default ${prompt.is_active ? 'border-primary/40 bg-primary/5' : 'border-border/40 bg-surface/10 opacity-55'}`}>
              <div className="flex justify-between items-start gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <span className={`flex-shrink-0 flex items-center justify-center w-5 h-5 rounded-full text-caption font-bold ${prompt.is_active ? 'bg-primary/20 text-primary' : 'bg-surface text-muted-text'}`}>
                    {idx + 1}
                  </span>
                  <h4 className="font-medium text-xs text-foreground truncate">{prompt.name}</h4>
                </div>
                <div className="flex-shrink-0 flex gap-1.5 items-center">
                  {idx > 0 && (
                    <button onClick={() => handleMovePrompt(idx, -1)} disabled={polling} title={uiText('auto.pages.6')}
                      className="text-muted-text hover:text-primary transition-colors disabled:opacity-40">
                      <ArrowUp className="w-3.5 h-3.5" />
                    </button>
                  )}
                  {idx < filteredPrompts.length - 1 && (
                    <button onClick={() => handleMovePrompt(idx, 1)} disabled={polling} title={uiText('auto.pages.7')}
                      className="text-muted-text hover:text-primary transition-colors disabled:opacity-40">
                      <ArrowDown className="w-3.5 h-3.5" />
                    </button>
                  )}
                  <button
                    onClick={() => handleToggleActive(prompt)} disabled={polling}
                    className={`w-8 h-4 rounded-full transition-colors relative ${prompt.is_active ? 'bg-primary' : 'bg-border'} disabled:opacity-40`}>
                    <span className={`absolute top-0.5 w-3 h-3 rounded-full bg-white shadow transition-all ${prompt.is_active ? 'left-4' : 'left-0.5'}`} />
                  </button>
                  <button onClick={() => { setEditingPrompt({ ...prompt, _id: undefined, name: prompt.name + ' (副本)' }); setIsModalOpen(true); }}
                    disabled={polling} title={uiText('auto.pages.8')} className="text-muted-text hover:text-emerald-400 transition-colors disabled:opacity-40">
                    <Copy className="w-3.5 h-3.5" />
                  </button>
                  <button onClick={() => { setEditingPrompt(prompt); setIsModalOpen(true); }}
                    disabled={polling} title={uiText('auto.components.1865')} className="text-muted-text hover:text-primary transition-colors disabled:opacity-40">
                    <Edit className="w-3.5 h-3.5" />
                  </button>
                  {!prompt.is_system && (
                    <button onClick={() => handleDeletePrompt(prompt._id)}
                      disabled={polling} title={uiText('auto.components.1284')} className="text-muted-text hover:text-red-400 transition-colors disabled:opacity-40">
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              </div>
              <p className="text-labelToken text-secondary-text line-clamp-2 mt-1.5 ml-7 leading-relaxed">{prompt.content}</p>
              {prompt.is_system && (
                <span className="mt-1.5 ml-7 inline-block text-caption px-1.5 py-0.5 rounded bg-surface/80 text-muted-text border border-border/40">{uiText('auto.pages.9')}</span>
              )}
            </motion.div>
          ))}
        </div>

        {/* Footer stats */}
        <div className="p-3 border-t border-border/50 bg-surface/20 flex justify-between items-center">
          <span className="text-xs text-muted-text">{activeCount} / {prompts.length} {uiText('auto.pages.10')}</span>
          <div className="flex gap-1">
            {Array.from({ length: Math.min(prompts.length, 8) }).map((_, i) => (
              <div key={i} className={`h-1.5 w-1.5 rounded-full ${i < activeCount ? 'bg-primary' : 'bg-border'}`} />
            ))}
          </div>
        </div>
      </div>

      {/* ── 右侧：执行区域 ── */}
      <div className="lg:col-span-2 flex flex-col gap-4">
        {/* Tracked Predictions Panel - God's Eye */}
        <TrackedPredictionsPanel />

        {/* 控制台 */}
        <div className="rounded-2xl border border-border/50 bg-card p-3.5 shadow-sm md:p-5">
          <div className="mb-4 flex flex-wrap items-start justify-between gap-2 md:mb-5 md:gap-4">
            <div>
              <h2 className="text-base font-bold text-foreground flex items-center gap-2">
                <Sparkles className="h-4 w-4 text-primary" /> {uiText('auto.pages.11')}
              </h2>
              <p className="text-xs text-secondary-text mt-1">
                {uiText('auto.pages.12')}
              </p>
            </div>

            <div className="flex flex-wrap gap-2 items-center">
              {/* 模型选择器 */}
              {!polling && (
                <div className="relative">
                  <button
                    ref={modelPickerAnchorRef}
                    onClick={() => setShowModelPicker(!showModelPicker)}
                    aria-haspopup="listbox"
                    aria-expanded={showModelPicker}
                    className="h-9 px-3 rounded-xl border border-border/60 bg-surface/50 flex items-center gap-1.5 text-xs text-secondary-text hover:border-primary/50 hover:text-foreground transition-colors">
                    <span className="max-w-[120px] truncate">{MODEL_OPTIONS.find(m => m.value === selectedModel)?.label}</span>
                    <ChevronDown className="h-3.5 w-3.5 flex-shrink-0" />
                  </button>
                  {/* portal 到 body：卡片 overflow:hidden 会裁剪绝对定位选择器 */}
                  <AnchoredPortal
                    open={showModelPicker}
                    anchorRef={modelPickerAnchorRef}
                    align="right"
                    offset={4}
                    className="z-dropdown w-52 overflow-hidden rounded-xl border border-border bg-card shadow-xl"
                  >
                    <div role="listbox">
                      {MODEL_OPTIONS.map(m => (
                        <button key={m.value} role="option" aria-selected={selectedModel === m.value} onClick={() => { setSelectedModel(m.value); setShowModelPicker(false); }}
                          className={`w-full text-left px-3 py-2 text-xs hover:bg-surface/80 transition-colors ${selectedModel === m.value ? 'text-primary bg-primary/5' : 'text-secondary-text'}`}>
                          {m.label}
                        </button>
                      ))}
                    </div>
                  </AnchoredPortal>
                </div>
              )}

              {/* 控制按钮 */}
              {taskStatus?.status === 'processing' || taskStatus?.status === 'paused' ? (
                <>
                  {taskStatus.status === 'processing' ? (
                    <button onClick={() => handleControlTask('pause')}
                      className="h-9 px-3 rounded-xl border border-yellow-500/50 text-yellow-400 text-xs flex items-center gap-1.5 hover:bg-yellow-500/10 transition-colors">
                      <Pause className="h-3.5 w-3.5" /> {uiText('auto.components.784')}
                    </button>
                  ) : (
                    <button onClick={() => handleControlTask('resume')}
                      className="h-9 px-3 rounded-xl border border-emerald-500/50 text-emerald-400 text-xs flex items-center gap-1.5 hover:bg-emerald-500/10 transition-colors">
                      <Play className="h-3.5 w-3.5" /> {uiText('auto.components.783')}
                    </button>
                  )}
                  <button onClick={() => handleControlTask('skip')}
                    className="h-9 px-3 rounded-xl border border-cyan-500/50 text-cyan-400 text-xs flex items-center gap-1.5 hover:bg-cyan-500/10 transition-colors">
                    <FastForward className="h-3.5 w-3.5" /> {uiText('auto.components.1552')}
                  </button>
                  <button onClick={() => handleControlTask('stop')}
                    className="h-9 px-3 rounded-xl border border-red-500/50 text-red-400 text-xs flex items-center gap-1.5 hover:bg-red-500/10 transition-colors">
                    <Square className="h-3.5 w-3.5" /> {uiText('auto.pages.13')}
                  </button>
                </>
              ) : (
                <button onClick={handleStartScreening} disabled={submitting || polling || loading || activeCount === 0}
                  className="h-9 px-5 rounded-xl bg-primary text-primary-foreground text-sm font-medium flex items-center gap-2 hover:bg-primary/90 transition-colors disabled:opacity-40 disabled:cursor-not-allowed shadow-lg shadow-primary/20">
                  <Play className="h-4 w-4" />
                  {polling ? uiText('auto.pages.14') : uiText('auto.pages.15')}
                </button>
              )}
            </div>
          </div>

          {/* 用户自定义价格筛选条件 */}
          <div className="mb-3 flex flex-wrap items-center gap-2.5 rounded-xl border border-border/50 bg-surface/30 px-3 py-2 md:mb-4 md:gap-3 md:px-4 md:py-3">
            <div className="flex items-center gap-1.5 text-xs text-secondary-text">
              <TrendingUp className="h-3.5 w-3.5 text-primary" />
              <span>{uiText('auto.pages.16')}</span>
            </div>
            <div className="flex items-center gap-2">
              <input
                type="number"
                min="0"
                step="0.01"
                placeholder={uiText('auto.pages.17')}
                value={priceMinInput}
                onChange={(e) => setPriceMinInput(e.target.value)}
                disabled={polling}
                className="w-24 h-8 rounded-lg bg-surface border border-border/60 px-2.5 text-xs text-foreground focus:outline-none focus:border-primary/60 disabled:opacity-40"
              />
              <span className="text-muted-text text-xs">~</span>
              <input
                type="number"
                min="0"
                step="0.01"
                placeholder={uiText('auto.pages.18')}
                value={priceMaxInput}
                onChange={(e) => setPriceMaxInput(e.target.value)}
                disabled={polling}
                className="w-24 h-8 rounded-lg bg-surface border border-border/60 px-2.5 text-xs text-foreground focus:outline-none focus:border-primary/60 disabled:opacity-40"
              />
            </div>
            {(priceMinInput !== '' || priceMaxInput !== '') && (
              <button
                onClick={() => { setPriceMinInput(''); setPriceMaxInput(''); }}
                disabled={polling}
                className="flex items-center gap-1 text-labelToken text-muted-text hover:text-red-400 transition-colors disabled:opacity-40"
              >
                <X className="h-3 w-3" /> {uiText('auto.components.1991')}
              </button>
            )}
            <span className="text-labelToken text-muted-text ml-auto">
              {uiText('auto.pages.19')}
            </span>
          </div>

          {/* 用户自定义筛选指令（对接「策略方向总纲」D 方向） */}
          <div className="mb-3 rounded-xl border border-border/50 bg-surface/30 px-3 py-2 md:mb-4 md:px-4 md:py-3">
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex items-center gap-1.5 text-xs text-secondary-text">
                <FileJson className="h-3.5 w-3.5 text-amber-400" />
                <span>{uiText('auto.pages.20')}</span>
                <span className="px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-400 text-caption ring-1 ring-amber-500/25">{uiText('auto.pages.21')}</span>
              </div>
              {customInstructions !== '' && (
                <button
                  onClick={() => setCustomInstructions('')}
                  disabled={polling}
                  className="flex items-center gap-1 text-labelToken text-muted-text hover:text-red-400 transition-colors disabled:opacity-40"
                >
                  <X className="h-3 w-3" /> {uiText('auto.components.1991')}
                </button>
              )}
              <span className="text-labelToken text-muted-text ml-auto">
                {uiText('auto.pages.22')}
              </span>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <span className="text-caption text-muted-text">{uiText('auto.pages.23')}</span>
              {SCREENING_DIRECTION_TEMPLATES.map((d) => {
                const active = customInstructions.trim().startsWith(d.prefix);
                return (
                  <button
                    key={d.key}
                    type="button"
                    disabled={polling}
                    onClick={() => setCustomInstructions(active ? '' : d.template)}
                    aria-pressed={active}
                    className={`flex items-center gap-1 rounded-lg px-2 py-1 text-labelToken font-medium transition-colors disabled:opacity-40 ${
                      active
                        ? 'bg-amber-500/15 text-amber-400 ring-1 ring-amber-500/40'
                        : 'bg-surface/70 text-secondary-text ring-1 ring-border/50 hover:border-primary/40 hover:text-primary'
                    }`}
                  >
                    <span aria-hidden="true">{d.emoji}</span>
                    {d.label}
                  </button>
                );
              })}
            </div>
            <textarea
              value={customInstructions}
              onChange={(e) => setCustomInstructions(e.target.value)}
              disabled={polling}
              rows={2}
              maxLength={2000}
              placeholder={uiText('auto.pages.24')}
              className="mt-2 w-full h-[3.4rem] rounded-lg bg-surface border border-border/60 px-3 py-2 text-xs text-foreground resize-y focus:outline-none focus:border-primary/60 disabled:opacity-40"
            />

            {/* 首板定龙头 · 绝密三招擒龙战法可选条件组件 */}
            <div className="mt-2.5 p-2.5 rounded-lg bg-card/60 border border-amber-500/25 space-y-2">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-1.5 font-bold text-xs text-amber-500">
                  <span>{uiText('auto.pages.25')}</span>
                </div>
                <button
                  type="button"
                  disabled={polling}
                  onClick={() => {
                    const tpl = SCREENING_DIRECTION_TEMPLATES.find((t) => t.key === 'dragon_catch')?.template || '';
                    setCustomInstructions(tpl);
                  }}
                  className="text-captionHalfToken font-medium text-amber-400 hover:text-amber-300 underline transition-colors"
                >
                  {uiText('auto.pages.26')}
                </button>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-labelToken text-secondary-text">
                {[
                  uiText('auto.pages.27'),
                  uiText('auto.pages.28'),
                  uiText('auto.pages.29'),
                  uiText('auto.pages.30'),
                  uiText('auto.pages.31'),
                  uiText('auto.pages.32'),
                  uiText('auto.pages.33'),
                  uiText('auto.pages.34'),
                ].map((label) => (
                  <div key={label} className="flex items-center gap-1.5">
                    <span aria-hidden="true" className="text-amber-500">✓</span>
                    <span>{label}</span>
                  </div>
                ))}
              </div>
            </div>
          </div>

          {/* 自动留存开关 */}
          <div className="mb-3 flex flex-wrap items-center gap-2.5 rounded-xl border border-border/50 bg-surface/30 px-3 py-2 md:mb-4 md:gap-3 md:px-4 md:py-3">
            <label className="flex items-center gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={autoTrackEnabled}
                onChange={(e) => {
                  setAutoTrackEnabled(e.target.checked);
                  try {
                    window.localStorage.setItem(AUTO_TRACK_KEY, e.target.checked ? '1' : '0');
                  } catch {
                    // localStorage 不可用时静默忽略
                  }
                }}
                disabled={polling}
                className="w-4 h-4 rounded accent-primary"
              />
              <span className="text-xs text-secondary-text">
                {uiText('auto.pages.35')}<span className="text-primary">{uiText('auto.pages.36')}</span>{uiText('auto.pages.37')}
              </span>
            </label>
            <span className="text-labelToken text-muted-text ml-auto">{uiText('auto.pages.38')}</span>
          </div>

          {/* 操作提示 */}
          {actionNotice && (
            <div className="mb-4 flex items-start gap-2 p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 text-xs">
              <CheckCircle2 className="h-4 w-4 flex-shrink-0 mt-0.5" />
              <div className="flex-1">{actionNotice}</div>
              <button onClick={() => setActionNotice('')} className="flex-shrink-0"><X className="h-3.5 w-3.5" /></button>
            </div>
          )}

          {/* 错误提示 */}
          {displayError && (
            <div className="mb-4 flex items-start gap-2 p-3 rounded-xl bg-red-500/10 border border-red-500/30 text-red-400 text-xs">
              <AlertCircle className="h-4 w-4 flex-shrink-0 mt-0.5" />
              <div className="flex-1">{displayError}</div>
              <button onClick={() => setActionError('')} className="flex-shrink-0"><X className="h-3.5 w-3.5" /></button>
            </div>
          )}

          {/* 进度区域 */}
          <AnimatePresence>
            {taskStatus && (
              <motion.div initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}
                className="bg-surface/40 rounded-xl p-4 border border-border/30">

                {/* 状态行 */}
                <div className="flex flex-col mb-3 gap-1">
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      {taskStatus.status === 'processing' && <RefreshCw className="h-4 w-4 animate-spin text-primary" />}
                      {taskStatus.status === 'pending'    && <Clock className="h-4 w-4 animate-pulse text-yellow-400" />}
                      {taskStatus.status === 'completed'  && <CheckCircle2 className="h-4 w-4 text-emerald-400" />}
                      {taskStatus.status === 'failed'     && <AlertCircle className="h-4 w-4 text-red-400" />}
                      {taskStatus.status === 'stopped'    && <Square className="h-4 w-4 text-orange-400" />}
                      {taskStatus.status === 'paused'     && <Pause className="h-4 w-4 text-yellow-400" />}
                      <span className={`text-sm font-semibold ${STATUS_MAP[taskStatus.status]?.color ?? 'text-foreground'}`}>
                        {STATUS_MAP[taskStatus.status]?.label ?? taskStatus.status}
                      </span>
                      {taskStatus.status === 'processing' && (
                        <span className="text-xs text-muted-text">
                          {(taskStatus.steps?.length ?? 0)} / {taskStatus.prompt_count ?? '?'} {uiText('auto.components.501')}
                        </span>
                      )}
                    </div>
                    <span className="text-xs font-mono text-muted-text">{progressPct}%</span>
                  </div>
                  {taskStatus.message && (
                    <div className="text-xs text-secondary-text animate-pulse">
                      {taskStatus.message}
                    </div>
                  )}
                </div>

                {/* 进度条 */}
                <div className="w-full h-1.5 bg-border/40 rounded-full overflow-hidden mb-4">
                  <motion.div
                    className={`h-full rounded-full ${taskStatus.status === 'completed' ? 'bg-emerald-400' : taskStatus.status === 'failed' ? 'bg-red-400' : 'bg-primary'}`}
                    initial={{ width: 0 }}
                    animate={{ width: `${progressPct}%` }}
                    transition={{ duration: 0.5 }}
                  />
                </div>

                {/* 步骤列表 */}
                {(taskStatus.steps?.length ?? 0) > 0 && (
                  <div className="space-y-1.5">
                    {taskStatus.steps?.map((step, i) => (
                      <div key={i} className="flex justify-between items-center text-xs px-3 py-2 rounded-lg bg-card/60 border border-border/30">
                        <div className="flex items-center gap-2">
                          {step.error ? (
                            <AlertCircle className="h-3 w-3 text-red-400 flex-shrink-0" />
                          ) : (
                            <CheckCircle2 className="h-3 w-3 text-emerald-400 flex-shrink-0" />
                          )}
                          <span className="text-secondary-text">
                            <span className="text-muted-text mr-1">{uiText('auto.pages.39')}{i + 1}{uiText('auto.components.501')}</span>
                            {step.prompt_name}
                          </span>
                        </div>
                        <span className="text-muted-text font-mono flex-shrink-0 ml-2">
                          {(step.duration_seconds ?? 0).toFixed(1)}s
                        </span>
                      </div>
                    ))}
                  </div>
                )}

                {/* 错误详情 */}
                {taskStatus.error && (
                  <div className="mt-3 text-xs text-red-400 bg-red-500/10 border border-red-500/20 p-3 rounded-lg leading-relaxed">
                    {taskStatus.error}
                  </div>
                )}

                {/* 数据底座：AI 筛选所依据的真实量化池与热点 */}
                {taskStatus.data_context && (taskStatus.data_context.stock_count > 0 || (taskStatus.data_context.hotspots?.length || 0) > 0) && (
                  <div className="mt-3 rounded-lg border border-border/30 bg-card/40 p-3">
                    <div className="flex items-center gap-2 mb-2">
                      <span className="text-labelToken font-semibold text-secondary-text">{uiText('auto.pages.40')}</span>
                      <span className="text-caption px-1.5 py-0.5 rounded bg-primary/10 text-primary border border-primary/20">
                        {taskStatus.data_context.source === 'hot_stocks' ? uiText('auto.pages.41') : taskStatus.data_context.source === 'alphasift' ? uiText('auto.pages.42') : uiText('auto.pages.43')}
                      </span>
                      <span className="text-caption text-muted-text">
                        {uiText('auto.pages.44')} {taskStatus.data_context.stock_count} {uiText('auto.pages.45')} {taskStatus.data_context.hotspot_count || 0} {uiText('auto.components.901')}
                      </span>
                    </div>
                    {(taskStatus.data_context.top_stocks?.length || 0) > 0 && (
                      <div className="flex flex-wrap gap-1.5 mb-2">
                        {taskStatus.data_context.top_stocks.slice(0, 10).map((s: any, i: number) => (
                          <span key={`${s.code}-${i}`} className="text-caption px-1.5 py-0.5 rounded bg-surface border border-border/40 text-secondary-text">
                            {s.name || s.code} <span className="text-muted-text">{(s.score ?? 0).toFixed(1)}</span>
                          </span>
                        ))}
                      </div>
                    )}
                    {(taskStatus.data_context.hotspots?.length || 0) > 0 && (
                      <div className="space-y-1">
                        {taskStatus.data_context.hotspots.slice(0, 5).map((h: any, i: number) => (
                          <div key={i} className="text-caption text-secondary-text leading-relaxed">
                            <span className="text-primary">#{h.topic}</span> {h.summary}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {/* 完成/失败/停止后重置 */}
                {(taskStatus.status === 'completed' || taskStatus.status === 'failed' || taskStatus.status === 'stopped') && (
                  <button onClick={() => { setTaskStatus(null); setActionError(''); }}
                    className="mt-3 text-xs text-muted-text hover:text-secondary-text flex items-center gap-1 transition-colors">
                    <RefreshCw className="h-3 w-3" /> {uiText('auto.pages.46')}
                  </button>
                )}
              </motion.div>
            )}
          </AnimatePresence>

          {/* 无任务时提示 */}
          {!taskStatus && !polling && (
            <div className="border border-dashed border-border/40 rounded-xl p-6 text-center">
              <TrendingUp className="h-8 w-8 text-muted-text/50 mx-auto mb-2" />
              <p className="text-sm text-muted-text">
                {activeCount === 0 ? uiText('auto.pages.47') : `已选 ${activeCount} 条提示词，点击「开始筛选」启动 AI 多维分析`}
              </p>
            </div>
          )}
        </div>

        {/* 最终结果面板 */}
        <AnimatePresence>
          {((taskStatus?.status === 'completed' && taskStatus?.final_stocks) || (!taskStatus && lastFinalStocks)) && (
            <motion.div initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }}
              className="border border-emerald-500/30 bg-card rounded-2xl p-5 shadow-lg relative overflow-hidden">
              <div className="absolute inset-0 bg-gradient-to-br from-emerald-500/5 via-transparent to-transparent pointer-events-none" />

              <div className="flex items-center justify-between mb-4 relative z-10">
                <h3 className="text-base font-bold text-emerald-400 flex items-center gap-2">
                  <CheckCircle2 className="h-5 w-5" />
                  {uiText('auto.pages.48')} <span className="text-sm font-normal text-muted-text">({(taskStatus?.final_stocks || lastFinalStocks)?.length || 0} {uiText('auto.pages.49')}</span>
                </h3>
                <div className="flex items-center gap-2">
                  <button onClick={handleEvaluateTask} disabled={evaluating || (!completedTaskId && !taskStatus?._id)}
                    className="h-8 px-3 rounded-lg border border-amber-500/40 text-amber-400 text-xs flex items-center gap-1.5 hover:bg-amber-500/10 transition-colors disabled:opacity-40">
                    {evaluating ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />} 
                    {uiText('auto.pages.50')}
                  </button>
                  <button onClick={handleTrackAll} disabled={isTrackingAll}
                    className="h-8 px-3 rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-500 text-xs flex items-center gap-1.5 hover:bg-amber-500/20 transition-colors disabled:opacity-50">
                    {isTrackingAll ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <BookmarkCheck className="h-3.5 w-3.5" />} 
                    {uiText('auto.pages.51')}
                  </button>
                  <button onClick={handleBatchAnalysis} disabled={analyzingBatch || !((taskStatus?.final_stocks || lastFinalStocks)?.length)}
                    className="h-8 px-3 rounded-lg border border-cyan-500/40 text-cyan-400 text-xs flex items-center gap-1.5 hover:bg-cyan-500/10 transition-colors disabled:opacity-50">
                    {analyzingBatch ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                    {uiText('auto.components.866')}
                  </button>
                  <button onClick={handleExportResults}
                    className="h-8 px-3 rounded-lg border border-emerald-500/40 text-emerald-400 text-xs flex items-center gap-1.5 hover:bg-emerald-500/10 transition-colors">
                    <FileJson className="h-3.5 w-3.5" /> {uiText('auto.components.314')}
                  </button>
                </div>
              </div>

              {/* 本次筛选方向（留存到个股栏时自动贴标） */}
              {taskStatus?.direction && (
                <div className="mb-4 px-4 py-3 rounded-xl border border-amber-500/20 bg-amber-500/5 text-xs text-secondary-text flex items-center gap-2 relative z-10">
                  <Sparkles className="h-4 w-4 shrink-0 text-amber-400" />
                  <span>
                    {uiText('auto.pages.52')}
                    <span className="font-semibold text-amber-400">{screeningDirectionLabel(taskStatus.direction)}</span>
                    <span className="ml-1 text-muted-text">{uiText('auto.pages.53')}</span>
                  </span>
                </div>
              )}

              {/* 已应用的价格筛选条件 */}
              {(taskStatus?.price_min != null || taskStatus?.price_max != null) && (
                <div className="mb-4 px-4 py-3 rounded-xl border border-primary/20 bg-primary/5 text-xs text-secondary-text flex items-center gap-2 relative z-10">
                  <SlidersHorizontal className="h-4 w-4 shrink-0 text-primary" />
                  <span>
                    {uiText('auto.pages.54')}
                    {taskStatus?.price_min != null && <span className="font-semibold text-foreground"> ≥ {taskStatus.price_min} {uiText('auto.components.263')}</span>}
                    {taskStatus?.price_min != null && taskStatus?.price_max != null && <span> {uiText('auto.pages.55')} </span>}
                    {taskStatus?.price_max != null && <span className="font-semibold text-foreground"> ≤ {taskStatus.price_max} {uiText('auto.components.263')}</span>}
                    {uiText('auto.pages.56')}
                  </span>
                </div>
              )}

              {/* 已应用的自定义筛选指令 */}
              {taskStatus?.custom_instructions && (
                <div className="mb-4 px-4 py-3 rounded-xl border border-amber-500/20 bg-amber-500/5 text-xs text-secondary-text relative z-10">
                  <div className="flex items-center gap-2">
                    <FileJson className="h-4 w-4 shrink-0 text-amber-400" />
                    <span className="font-medium text-amber-400">{uiText('auto.pages.57')}</span>
                    <button
                      type="button"
                      onClick={handleCopyInstructions}
                      aria-label={uiText('auto.pages.58')}
                      className="ml-auto flex items-center gap-1 rounded-md px-1.5 py-0.5 text-caption text-muted-text hover:text-amber-400 transition-colors"
                    >
                      {instructionsCopied ? <CheckCircle2 className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
                      {instructionsCopied ? uiText('auto.pages.59') : uiText('auto.pages.8')}
                    </button>
                  </div>
                  <p className="mt-1.5 whitespace-pre-wrap break-words text-foreground/90 pl-6">
                    {taskStatus.custom_instructions}
                  </p>
                </div>
              )}

              {/* 准确性回归评估看板 */}
              {evalError && (
                <div className="mb-4 px-4 py-3 rounded-xl border border-yellow-500/20 bg-yellow-500/5 text-yellow-500/80 text-xs flex items-center gap-2 relative z-10">
                  <AlertCircle className="h-4 w-4 shrink-0 text-yellow-500" />
                  <span>{evalError}</span>
                </div>
              )}

              {evaluationResult?.summary && (
                <div className="mb-4 bg-surface/50 border border-border/50 rounded-xl p-4 relative z-10">
                  <div className="flex justify-between items-center mb-3">
                    <h4 className="text-xs font-bold text-amber-400 flex items-center gap-1.5">
                      {uiText('auto.pages.60')}
                    </h4>
                    <span className="text-caption text-muted-text">
                      {uiText('auto.pages.61')}{formatLocalDateTime(evaluationResult.summary.evaluated_at)}
                    </span>
                  </div>

                  <div className="grid grid-cols-1 md:grid-cols-4 gap-3 mb-3">
                    <div className="bg-background/40 border border-border/30 rounded-lg p-2.5 text-center">
                      <span className="text-caption text-muted-text block mb-1">{uiText('auto.pages.62')}</span>
                      <span className="text-xs font-semibold text-foreground">
                        {evaluationResult.summary.win_rate_1d}% / <span className="text-red-400">{evaluationResult.summary.win_rate_3d}%</span> / {evaluationResult.summary.win_rate_5d}%
                      </span>
                    </div>
                    <div className="bg-background/40 border border-border/30 rounded-lg p-2.5 text-center">
                      <span className="text-caption text-muted-text block mb-1">{uiText('auto.pages.63')}</span>
                      <span className="text-xs font-semibold text-red-400">
                        {evaluationResult.summary.avg_return_1d >= 0 ? '+' : ''}{evaluationResult.summary.avg_return_1d}% / 
                        {evaluationResult.summary.avg_return_3d >= 0 ? '+' : ''}{evaluationResult.summary.avg_return_3d}% / 
                        {evaluationResult.summary.avg_return_5d >= 0 ? '+' : ''}{evaluationResult.summary.avg_return_5d}%
                      </span>
                    </div>
                    <div className="bg-background/40 border border-border/30 rounded-lg p-2.5 text-center">
                      <span className="text-caption text-muted-text block mb-1">{uiText('auto.pages.64')}</span>
                      <span className="text-xs font-semibold text-emerald-400">
                        {evaluationResult.summary.avg_max_drawdown}% <span className="text-caption text-muted-text font-normal">/ {evaluationResult.summary.valid_stocks_count}{uiText('auto.components.292')}</span>
                      </span>
                    </div>
                    <div className="bg-background/40 border border-border/30 rounded-lg p-2.5 text-center">
                      <span className="text-caption text-muted-text block mb-1">{uiText('auto.pages.65')}</span>
                      <span className="text-xs font-semibold text-amber-400">
                        {evaluationResult.summary.score_return_correlation}
                      </span>
                    </div>
                  </div>

                  <div className="flex flex-col md:flex-row gap-3">
                    {evaluationResult.summary.best_performer && (
                      <div className="flex-1 bg-red-500/5 border border-red-500/10 rounded-lg px-3 py-2 flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <span className="text-microToken bg-red-500/20 text-red-400 px-1.5 py-0.5 rounded font-medium">{uiText('auto.pages.66')}</span>
                          <span className="text-xs font-bold text-foreground">{evaluationResult.summary.best_performer.name}</span>
                          <span className="text-microToken font-mono text-muted-text">{evaluationResult.summary.best_performer.code}</span>
                        </div>
                        <span className="text-xs font-bold text-red-400">+{evaluationResult.summary.best_performer.return_3d.toFixed(2)}%</span>
                      </div>
                    )}
                    {evaluationResult.summary.worst_performer && (
                      <div className="flex-1 bg-emerald-500/5 border border-emerald-500/10 rounded-lg px-3 py-2 flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <span className="text-microToken bg-emerald-500/20 text-emerald-400 px-1.5 py-0.5 rounded font-medium">{uiText('auto.pages.67')}</span>
                          <span className="text-xs font-bold text-foreground">{evaluationResult.summary.worst_performer.name}</span>
                          <span className="text-microToken font-mono text-muted-text">{evaluationResult.summary.worst_performer.code}</span>
                        </div>
                        <span className="text-xs font-bold text-emerald-400">{evaluationResult.summary.worst_performer.return_3d.toFixed(2)}%</span>
                      </div>
                    )}
                  </div>

                  <p className="text-caption text-muted-text mt-2 leading-relaxed">
                    {uiText('auto.pages.68')} <span className="font-bold text-foreground">{evaluationResult.summary.score_return_correlation}</span>。
                    {evaluationResult.summary.score_return_correlation > 0.3 
                      ? ' ' + uiText('auto.pages.69') 
                      : evaluationResult.summary.score_return_correlation > 0 
                      ? ' ' + uiText('auto.pages.70') 
                      : ' ' + uiText('auto.pages.71')}
                  </p>
                </div>
              )}

              {(() => {
                const appliedWeather = taskStatus?.weather ?? weather;
                if (!appliedWeather) return null;
                return (
                <div className={`mb-4 px-4 py-3 rounded-xl border items-start gap-3 hidden md:flex ${appliedWeather.status === 'sunny' || appliedWeather.status === 'cloudy' ? 'bg-amber-500/10 border-amber-500/20' : 'bg-blue-500/10 border-blue-500/20'}`}>
                  <div className="text-xl leading-none">
                    {appliedWeather.status === 'sunny' ? '☀️' : appliedWeather.status === 'cloudy' ? '⛅' : appliedWeather.status === 'rain' ? '🌧️' : '⛈️'}
                  </div>
                  <div className="flex-1">
                    <div className="text-sm font-bold text-foreground mb-0.5">{uiText('auto.pages.72')}</div>
                    <div className="text-xs text-secondary-text leading-relaxed">
                      {uiText('auto.pages.73')}{appliedWeather.status === 'sunny' ? uiText('auto.pages.74') : appliedWeather.status === 'cloudy' ? uiText('auto.pages.75') : appliedWeather.status === 'rain' ? uiText('auto.pages.76') : uiText('auto.pages.77')}{uiText('auto.pages.78')}{appliedWeather.description}{uiText('auto.pages.79')}
                    </div>
                  </div>
                </div>
                );
              })()}

              <div className="flex flex-col gap-3 relative z-10">
                {(taskStatus?.final_stocks || lastFinalStocks || []).length === 0 ? (
                  <div className="text-center py-10 text-muted-text bg-surface/20 rounded-xl border border-dashed border-border/50">
                    <p>{uiText('auto.pages.80')}</p>
                    <p className="text-xs mt-2">{uiText('auto.pages.81')}</p>
                  </div>
                ) : (taskStatus?.final_stocks || lastFinalStocks || []).map((stock: any, i: number) => {
                  const scoreColor = stock.score >= 80 ? 'text-emerald-400' : stock.score >= 60 ? 'text-yellow-400' : 'text-muted-text';
                  const changeColor = getMarketColor(stock.change_pct);
                  const changeSign = getMarketSign(stock.change_pct);
                  const stars = stock.stars || Math.max(1, Math.min(5, Math.round(stock.score / 20)));
                  
                  return (
                    <div 
                      key={stock.code || i} 
                      className="bg-surface/40 rounded-xl border border-border/50 p-4 hover:bg-surface/80 transition-colors group cursor-pointer relative"
                      onClick={() => setSelectedKLineStock({ code: stock.code, name: stock.name || '' })}
                    >
                      <div className="flex flex-col md:flex-row gap-4 md:gap-6 pr-0 md:pr-4">
                        
                        {/* 左侧：股票基本信息 */}
                        <div className="flex justify-between md:flex-col md:w-36 shrink-0">
                          <div>
                            <div className="font-bold text-foreground text-lg group-hover:text-primary transition-colors flex items-center gap-2">
                              {stock.name || stock.code || '—'}
                              <div className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
                                <button
                                  onClick={() => toggleTrackStock(stock)}
                                  className={`p-1 rounded-md transition-colors flex items-center justify-center ${trackedStocks[stock.code] ? 'bg-amber-500/10 text-amber-400' : 'bg-surface/80 text-muted-text hover:bg-surface hover:text-secondary-text border border-border/50'}`}
                                  title={trackedStocks[stock.code] ? uiText('auto.components.863') : uiText('auto.pages.679')}
                                >
                                  {trackedStocks[stock.code] ? <BookmarkCheck className="h-3.5 w-3.5" /> : <Bookmark className="h-3.5 w-3.5" />}
                                </button>
                                <button
                                  onClick={async () => {
                                    try {
                                      const { analysisApi } = await import('../api/analysis');
                                      await analysisApi.analyzeAsync({ stockCode: stock.code, analysisPhase: 'auto' });
                                      notification.success(`${stock.name || stock.code} 已提交深度分析，稍后请在个股栏查看回测`);
                                    } catch(err) {
                                      notification.error(`提交深度分析失败: ${err instanceof Error ? err.message : String(err)}`);
                                    }
                                  }}
                                  className="p-1 rounded-md transition-colors flex items-center justify-center bg-primary/10 text-primary border border-primary/20 hover:bg-primary/20"
                                  title={uiText('auto.pages.82')}
                                >
                                  <Sparkles className="h-3.5 w-3.5" />
                                </button>
                              </div>
                            </div>
                            <div className="text-xs font-mono text-muted-text mt-0.5">{stock.code}</div>
                          </div>
                          <div className="text-right md:text-left mt-0 md:mt-3">
                            <div className="font-mono text-lg font-medium text-foreground leading-none">
                              {stock.price ? stock.price.toFixed(2) : '—'}
                            </div>
                            <div className={`font-mono text-sm font-semibold mt-1 ${changeColor}`}>
                              {stock.change_pct ? `${changeSign}${stock.change_pct.toFixed(2)}%` : '—'}
                            </div>
                          </div>
                        </div>

                        {/* 中左侧：评分和星级 */}
                        <div className="flex items-center md:items-start justify-between md:flex-col md:w-24 shrink-0 border-t border-border/30 pt-3 md:pt-0 md:border-0">
                          <div className={`text-sm font-bold ${scoreColor}`}>{uiText('auto.components.1962')} {stock.score}</div>
                          <div className="flex gap-0.5 text-yellow-400 mt-0 md:mt-1.5">
                            {Array.from({ length: 5 }).map((_, idx) => (
                              <svg key={idx} className={`w-3.5 h-3.5 ${idx < stars ? 'fill-current' : 'text-border/50 fill-current'}`} viewBox="0 0 20 20">
                                <path d="M9.049 2.927c.3-.921 1.603-.921 1.902 0l1.07 3.292a1 1 0 00.95.69h3.462c.969 0 1.371 1.24.588 1.81l-2.8 2.034a1 1 0 00-.364 1.118l1.07 3.292c.3.921-.755 1.688-1.54 1.118l-2.8-2.034a1 1 0 00-1.175 0l-2.8 2.034c-.784.57-1.838-.197-1.539-1.118l1.07-3.292a1 1 0 00-.364-1.118L2.98 8.72c-.783-.57-.38-1.81.588-1.81h3.461a1 1 0 00.951-.69l1.07-3.292z" />
                              </svg>
                            ))}
                          </div>
                        </div>

                        {/* 右侧：预测与建议 */}
                        <div className="flex-1 flex flex-col gap-2 border-t border-border/30 pt-3 md:pt-0 md:border-0">
                          <div className="grid grid-cols-3 gap-3">
                            <div className="bg-surface/60 rounded-lg p-2.5 border border-border/30">
                              <span className="text-caption text-muted-text block mb-1">{uiText('auto.pages.83')}</span>
                              <span className="text-xs text-foreground leading-relaxed">{stock.short_term || uiText('auto.pages.84')}</span>
                            </div>
                            <div className="bg-surface/60 rounded-lg p-2.5 border border-border/30">
                              <span className="text-caption text-muted-text block mb-1">{uiText('auto.pages.85')}</span>
                              <span className="text-xs text-foreground leading-relaxed">{stock.mid_term || uiText('auto.pages.84')}</span>
                            </div>
                            <div className="bg-surface/60 rounded-lg p-2.5 border border-border/30">
                              <span className="text-caption text-muted-text block mb-1">{uiText('auto.pages.86')}</span>
                              <span className="text-xs text-foreground leading-relaxed">{stock.long_term || uiText('auto.pages.84')}</span>
                            </div>
                          </div>
                          
                          <div className="bg-surface/60 rounded-lg p-2.5 border border-border/30">
                            <span className="text-caption text-muted-text block mb-1">{uiText('auto.pages.87')}</span>
                            <span className="text-xs text-red-400/90 leading-relaxed">{stock.risk || uiText('auto.pages.84')}</span>
                          </div>
                          
                          <div className="flex gap-2 items-start mt-1 bg-primary/5 rounded-lg p-2.5 border border-primary/10">
                            <span className="shrink-0 px-1.5 py-0.5 rounded text-caption bg-primary/20 text-primary border border-primary/30 font-medium">{uiText('auto.pages.88')}</span>
                            <span className="text-xs text-secondary-text leading-relaxed">{stock.advice || stock.reason}</span>
                          </div>
                        </div>
                      </div>

                    </div>
                  );
                })}
              </div>
            </motion.div>
          )}
        </AnimatePresence>

        {/* 任务历史 */}
        <div className="border border-border/50 bg-card rounded-2xl p-4 shadow-sm">
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-sm font-bold text-foreground flex items-center gap-2">
              <Clock className="h-4 w-4 text-primary" /> {uiText('auto.pages.89')}
              <span className="text-labelToken font-normal text-muted-text">{uiText('auto.pages.90')}</span>
            </h3>
            <button onClick={refreshScreeningData} disabled={taskHistoryLoading}
              className="flex items-center gap-1 text-labelToken text-muted-text hover:text-primary transition-colors disabled:opacity-40">
              <RefreshCw className={`h-3 w-3 ${taskHistoryLoading ? 'animate-spin' : ''}`} /> {uiText('auto.components.547')}
            </button>
          </div>

          {taskHistoryError && (
            <div className="text-labelToken text-red-400 mb-2">{taskHistoryError}</div>
          )}

          {/* 绩效总览 */}
          {screeningStats && (
            <div className="mb-3 rounded-lg border border-border/30 bg-surface/20 p-3">
              <div className="grid grid-cols-2 md:grid-cols-4 gap-2 mb-2">
                <div className="rounded-lg bg-card/60 border border-border/30 px-3 py-2">
                  <div className="text-caption text-muted-text">{uiText('auto.pages.91')}</div>
                  <div className="text-sm font-bold text-foreground">{screeningStats.count}</div>
                </div>
                <div className="rounded-lg bg-card/60 border border-border/30 px-3 py-2">
                  <div className="text-caption text-muted-text">{uiText('auto.pages.92')}</div>
                  <div className="text-sm font-bold text-foreground">{screeningStats.avgWin1d.toFixed(1)}%</div>
                </div>
                <div className="rounded-lg bg-card/60 border border-border/30 px-3 py-2">
                  <div className="text-caption text-muted-text">{uiText('auto.pages.93')}</div>
                  <div className="text-sm font-bold text-emerald-400">{screeningStats.avgWin3d.toFixed(1)}%</div>
                </div>
                <div className="rounded-lg bg-card/60 border border-border/30 px-3 py-2">
                  <div className="text-caption text-muted-text">{uiText('auto.pages.94')}</div>
                  <div className={`text-sm font-bold ${screeningStats.avgRet3d >= 0 ? 'text-red-400' : 'text-emerald-400'}`}>
                    {screeningStats.avgRet3d > 0 ? '+' : ''}{screeningStats.avgRet3d.toFixed(2)}%
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-3">
                <div className="text-caption text-muted-text shrink-0">
                  {uiText('auto.pages.95')} <span className="text-primary font-semibold">{screeningStats.bestWin3d}%</span>
                  {screeningStats.bestDate && (
                    <span className="block text-microToken text-muted-text mt-0.5">{new Date(screeningStats.bestDate).toLocaleDateString('zh-CN')}</span>
                  )}
                </div>
                <div className="flex items-end gap-1 h-10 flex-1" aria-label={uiText('auto.pages.96')}>
                  {screeningStats.recent.map((v: number, i: number) => (
                    <div key={i}
                      className={`flex-1 rounded-t ${v >= 50 ? 'bg-emerald-400/70' : 'bg-red-400/50'}`}
                      style={{ height: `${Math.max(4, Math.min(100, v))}%` }}
                      aria-label={`${v.toFixed(1)}%`}
                    />
                  ))}
                </div>
              </div>
              {screeningStats.weatherBuckets.length > 0 && (
                <div className="mt-2 pt-2 border-t border-border/30">
                  <div className="text-caption text-muted-text mb-1.5">{uiText('auto.pages.97')}</div>
                  <div className="flex flex-wrap gap-2">
                    {screeningStats.weatherBuckets.map((b) => (
                      <div key={b.status} className="flex items-center gap-1.5 rounded-lg bg-card/60 border border-border/30 px-2 py-1 text-caption">
                        <span>{b.label}</span>
                        <span className="text-muted-text">({b.count}{uiText('auto.pages.98')}</span>
                        <span className={`font-semibold ${b.win3d >= 50 ? 'text-emerald-400' : 'text-red-400'}`}>{b.win3d.toFixed(1)}%</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {taskHistory.length === 0 ? (
            !taskHistoryLoading && (
              <div className="text-center py-6 text-muted-text text-xs border border-dashed border-border/40 rounded-lg">
                {uiText('auto.pages.99')}
              </div>
            )
          ) : (
            <div className="space-y-2">
              {taskHistory.slice(0, 20).map((t) => (
                <div key={t._id} className="flex items-center gap-3 rounded-lg border border-border/30 bg-surface/20 px-3 py-2">
                  <span className={`w-2 h-2 rounded-full shrink-0 ${t.status === 'completed' ? 'bg-emerald-400' : t.status === 'failed' ? 'bg-red-400' : t.status === 'stopped' ? 'bg-orange-400' : t.status === 'paused' ? 'bg-yellow-400' : t.status === 'processing' || t.status === 'pending' ? 'bg-primary animate-pulse' : 'bg-border'}`} />
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2">
                      <span className={`text-xs font-medium ${t.status === 'completed' ? 'text-emerald-400' : t.status === 'failed' ? 'text-red-400' : 'text-secondary-text'}`}>
                        {STATUS_MAP[t.status]?.label ?? t.status}
                      </span>
                      {t.evaluation?.valid_stocks_count ? (
                        <span className="text-caption px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 font-normal" aria-label={uiText('auto.pages.100')}>
                          {uiText('auto.pages.101')} {t.evaluation.win_rate_3d}{uiText('auto.pages.102')} {t.evaluation.avg_return_3d}%
                        </span>
                      ) : null}
                      <span className="text-caption text-muted-text font-mono">
                        {t.created_at ? formatLocalDateTime(t.created_at, { locale: 'zh-CN', hour12: false }) : ''}
                      </span>
                      {t.weather?.status && (
                        <span className="text-caption text-muted-text" aria-label={t.weather.description || ''}>
                          {t.weather.status === 'sunny' ? '☀️' : t.weather.status === 'cloudy' ? '⛅' : t.weather.status === 'rain' ? '🌧️' : '⛈️'}
                        </span>
                      )}
                    </div>
                    <div className="text-caption text-muted-text truncate mt-0.5">
                      {t.prompt_count ? `${t.prompt_count} 条提示词 · ` : ''}
                      {t.final_stock_count != null ? `${t.final_stock_count} 只标的 · ` : ''}
                      {t.price_min != null || t.price_max != null
                        ? `股价 ${t.price_min ?? uiText('auto.pages.103')} ~ ${t.price_max ?? uiText('auto.pages.103')} 元`
                        : uiText('auto.pages.104')}
                      {t.market_snapshot?.up_count != null && (
                        <>
                          {' · '}{uiText('auto.components.806')} {t.market_snapshot.up_count} {uiText('auto.components.822')} {t.market_snapshot.down_count ?? 0}
                        </>
                      )}
                    </div>
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    <button onClick={() => handleViewTask(t._id)}
                      className="h-7 px-2.5 rounded-lg border border-border/50 text-labelToken text-secondary-text hover:text-primary hover:border-primary/40 transition-colors">
                      {uiText('auto.components.2240')}
                    </button>
                    <button onClick={() => handleDeleteTask(t._id)}
                      disabled={['pending', 'processing', 'paused'].includes(t.status)}
                      className="h-7 px-2.5 rounded-lg border border-border/50 text-labelToken text-muted-text hover:text-red-400 hover:border-red-400/40 transition-colors disabled:opacity-40"
                      title={['pending', 'processing', 'paused'].includes(t.status) ? uiText('auto.pages.680') : uiText('auto.components.1719')}>
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
      
      {/* ── K线图抽屉 ── */}
      {selectedKLineStock ? (
        <React.Suspense fallback={null}>
          <StockKLineDrawer
            isOpen
            onClose={() => setSelectedKLineStock(null)}
            stockCode={selectedKLineStock.code || null}
            stockName={selectedKLineStock.name || null}
          />
        </React.Suspense>
      ) : null}


      {/* ── 编辑弹窗 ── */}
      <AnimatePresence>
        {isModalOpen && editingPrompt && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}
            className="fixed inset-0 z-modal flex items-center justify-center bg-background/80 backdrop-blur-sm p-4">
            <motion.div initial={{ scale: 0.95, y: 10 }} animate={{ scale: 1, y: 0 }} exit={{ scale: 0.95, y: 10 }}
              className="bg-card border border-border rounded-2xl shadow-2xl w-full max-w-lg p-6">
              <div className="flex justify-between items-center mb-5">
                <h3 className="text-base font-bold">{editingPrompt._id ? uiText('auto.pages.105') : uiText('auto.pages.106')}</h3>
                <button onClick={() => setIsModalOpen(false)} className="text-muted-text hover:text-foreground"><X className="w-5 h-5" /></button>
              </div>
              <div className="space-y-4">
                <div>
                  <label className="block text-xs font-medium text-secondary-text mb-1.5">{uiText('auto.pages.107')}</label>
                  <input type="text"
                    className="w-full bg-surface border border-border rounded-xl px-3 py-2 text-sm focus:outline-none focus:border-primary/60"
                    value={editingPrompt.name ?? ''} onChange={e => setEditingPrompt({ ...editingPrompt, name: e.target.value })}
                    disabled={editingPrompt.is_system} placeholder={uiText('auto.pages.108')} />
                </div>
                <div>
                  <label className="block text-xs font-medium text-secondary-text mb-1.5">{uiText('auto.pages.109')}</label>
                  <textarea
                    className="w-full bg-surface border border-border rounded-xl px-3 py-2.5 text-sm h-36 resize-none focus:outline-none focus:border-primary/60 leading-relaxed"
                    value={editingPrompt.content ?? ''} onChange={e => setEditingPrompt({ ...editingPrompt, content: e.target.value })}
                    placeholder={uiText('auto.pages.110')} />
                </div>
                <div className="flex justify-between items-center pt-2">
                  <label className="flex items-center gap-2 cursor-pointer">
                    <input type="checkbox" checked={editingPrompt.is_active ?? true}
                      onChange={e => setEditingPrompt({ ...editingPrompt, is_active: e.target.checked })}
                      className="w-4 h-4 rounded" />
                    <span className="text-sm text-secondary-text">{uiText('auto.pages.111')}</span>
                  </label>
                  <div className="flex gap-2">
                    <button onClick={() => setIsModalOpen(false)} className="h-9 px-4 rounded-xl border border-border text-sm text-secondary-text hover:text-foreground transition-colors">{uiText('auto.components.295')}</button>
                    <button onClick={handleSavePrompt} className="h-9 px-4 rounded-xl bg-primary text-primary-foreground text-sm font-medium hover:bg-primary/90 transition-colors">{uiText('auto.components.1862')}</button>
                  </div>
                </div>
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
};
