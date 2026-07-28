import React, { useState, useEffect, useRef } from 'react';
import type { ScreeningPrompt, ScreeningTaskStatus } from '../api/screening';
import { screeningApi } from '../api/screening';
import { systemConfigApi } from '../api/systemConfig';
import { useStockPoolStore } from '../stores';
import { TrackedPredictionsPanel } from '../components/dashboard/TrackedPredictionsPanel';
import { weatherApi } from '../api/weather';
import { trackedPredictionsApi } from '../api/trackedPredictions';
import {
  Play, PlusCircle, CheckCircle2, AlertCircle, RefreshCw, X,
  Trash2, Edit, Pause, FastForward, Square, Download, Upload,
  Copy, ChevronDown, Sparkles, Clock, TrendingUp, FileJson, Bookmark, BookmarkCheck, ArrowUp, ArrowDown
} from 'lucide-react';
import { motion, AnimatePresence } from 'framer-motion';
import { useMarketColor } from '../hooks';
import { StockKLineDrawer } from '../components/charts/StockKLineDrawer';
import useSWR, { mutate } from 'swr';

const MODEL_OPTIONS = [
  { value: 'auto', label: '系统默认（自动分配）' },
  { value: 'kronos-mini', label: 'Kronos Mini（快速）' },
  { value: 'kronos', label: 'Kronos（标准）' },
  { value: 'gemini-2.5-flash', label: 'Gemini Flash（均衡）' },
  { value: 'gemini-2.5-pro', label: 'Gemini Pro（深度）' },
  { value: 'deepseek-chat', label: 'DeepSeek Chat' },
];

const STATUS_MAP: Record<string, { label: string; color: string }> = {
  pending:    { label: '排队等待中', color: 'text-yellow-400' },
  processing: { label: '正在深度筛选', color: 'text-primary' },
  paused:     { label: '已暂停', color: 'text-warning' },
  completed:  { label: '筛选完成', color: 'text-emerald-400' },
  failed:     { label: '任务失败', color: 'text-red-400' },
};

export const AgentScreeningPanel: React.FC = () => {
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null);
  const [taskStatus, setTaskStatus] = useState<ScreeningTaskStatus | null>(null);
  const [polling, setPolling] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedModel, setSelectedModel] = useState('auto');
  const [showModelPicker, setShowModelPicker] = useState(false);
  const [actionError, setActionError] = useState<string>('');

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
    } catch (e) {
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

  // SWR hooks for data fetching
  const { data: prompts = [], error: promptsError, isLoading: promptsLoading } = useSWR(
    '/api/v1/agent/screening/prompts',
    screeningApi.getPrompts,
    { revalidateOnFocus: false, dedupingInterval: 60000 }
  );

  const { data: weather } = useSWR(
    '/api/v1/weather/current',
    weatherApi.getCurrentWeather,
    { revalidateOnFocus: false, dedupingInterval: 60000 }
  );

  const loading = promptsLoading;
  const displayError = actionError || promptsError ? (promptsError instanceof Error ? promptsError.message : '加载提示词失败') : '';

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
        // Optimistic UI for un-tracking is currently not supported by backend deletion,
        // but we can remove it locally for now.
        setTrackedStocks((prev: any) => {
          const next = { ...prev };
          delete next[stock.code];
          return next;
        });
        try { await systemConfigApi.removeFromWatchlist(stock.code); } catch(e) {}
      } else {
        // Track the stock using backend API
        const payload = {
          code: stock.code,
          name: stock.name || '',
          predictionPrice: stock.price || 0,
          predictionScore: stock.score || 0,
          shortTermPrediction: stock.shortTermPrediction || '',
          midTermPrediction: stock.midTermPrediction || '',
          reason: stock.reason || ''
        };
        const record = await trackedPredictionsApi.addTrackedPrediction(payload);
        try { 
          await systemConfigApi.addToWatchlist(stock.code); 
          useStockPoolStore.getState().refreshStockBar();
        } catch(e) {}
        setTrackedStocks((prev: any) => ({
          ...prev,
          [stock.code]: record
        }));
        try { 
          await systemConfigApi.addToWatchlist(stock.code); 
          useStockPoolStore.getState().refreshStockBar();
        } catch(e) {}
      }
    } catch (err) {
      console.error('Failed to toggle tracked stock', err);
    }
  };

  const [isTrackingAll, setIsTrackingAll] = useState(false);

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
          reason: stock.reason || stock.advice || ''
        };
        const record = await trackedPredictionsApi.addTrackedPrediction(payload);
        try { 
          await systemConfigApi.addToWatchlist(stock.code); 
          useStockPoolStore.getState().refreshStockBar();
        } catch(e) {}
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

  const fetchPrompts = () => {
    mutate('/api/v1/agent/screening/prompts');
  };

  useEffect(() => {
    if (!activeTaskId) return;

    setPolling(true);
    const eventSource = new EventSource(`/api/v1/screening/tasks/${activeTaskId}/stream`);
    
    eventSource.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        setTaskStatus(data);
        if (data.status === 'completed' || data.status === 'failed' || data.status === 'stopped') {
          eventSource.close();
          setPolling(false);
          setActiveTaskId(null);
        }
      } catch (err) {
        console.error('Failed to parse SSE data', err);
      }
    };

    eventSource.onerror = () => {
      console.error('SSE connection error');
      eventSource.close();
      setActionError('任务流式连接已断开，请刷新页面重试');
      setPolling(false);
      setActiveTaskId(null);
    };

    return () => {
      eventSource.close();
    };
  }, [activeTaskId]);

  const handleStartScreening = async () => {
    try {
      setActionError('');
      setTaskStatus(null);
      const safePrompts = Array.isArray(prompts) ? prompts : [];
      const activeIds = safePrompts.filter(p => p.is_active).map(p => p._id);
      if (activeIds.length === 0) { setActionError('请至少启用一条提示词再开始筛选'); return; }
      const { task_id } = await screeningApi.execute(activeIds, selectedModel);
      setActiveTaskId(task_id);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '启动筛选失败，请检查网络');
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
    const csv = ['代码,名称,综合评分,星级,当前股价,涨跌幅,核心风险,投资建议,短期预测,中期预测,长期预测,分析依据', ...taskStatus.final_stocks.map(s =>
      `${s.code},${s.name},${s.score},${s.stars || ''},${s.price || ''},${s.change_pct ? s.change_pct + '%' : ''},"${(s.risk || '').replace(/"/g, '""')}","${(s.advice || '').replace(/"/g, '""')}","${(s.short_term || '').replace(/"/g, '""')}","${(s.mid_term || '').replace(/"/g, '""')}","${(s.long_term || '').replace(/"/g, '""')}","${(s.reason || '').replace(/"/g, '""')}"`
    )].join('\n');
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
    <div className="grid grid-cols-1 lg:grid-cols-3 gap-5 h-auto lg:h-full min-h-[600px]">
      {/* ── 左侧：提示词面板 ── */}
      <div className="lg:col-span-1 border border-border/50 bg-card rounded-2xl flex flex-col overflow-hidden shadow-sm h-[400px] lg:h-auto">
        {/* Header */}
        <div className="p-4 border-b border-border/50 bg-surface/30">
          <div className="flex justify-between items-center mb-3">
            <h3 className="font-semibold text-foreground text-sm">筛选流编排</h3>
            <div className="flex gap-1.5">
              <input type="file" accept=".json" className="hidden" ref={fileInputRef} onChange={handleImport} />
              <button onClick={handleExportPrompts} disabled={polling} title="导出配置"
                className="h-7 w-7 rounded-lg border border-border/50 flex items-center justify-center text-secondary-text hover:text-foreground hover:border-border transition-colors disabled:opacity-40">
                <Download className="h-3.5 w-3.5" />
              </button>
              <button onClick={() => fileInputRef.current?.click()} disabled={polling} title="导入配置"
                className="h-7 w-7 rounded-lg border border-border/50 flex items-center justify-center text-secondary-text hover:text-foreground hover:border-border transition-colors disabled:opacity-40">
                <Upload className="h-3.5 w-3.5" />
              </button>
              <button
                onClick={() => { setEditingPrompt({ name: '', content: '', category: 'custom', is_active: true }); setIsModalOpen(true); }}
                disabled={polling}
                className="h-7 px-2.5 rounded-lg bg-primary/10 border border-primary/30 flex items-center gap-1 text-primary text-xs font-medium hover:bg-primary/20 transition-colors disabled:opacity-40">
                <PlusCircle className="h-3.5 w-3.5" /> 新建
              </button>
            </div>
          </div>
          <input
            type="text" placeholder="搜索提示词..."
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
            <div className="text-center py-10 text-muted-text text-sm">暂无提示词</div>
          ) : filteredPrompts.map((prompt, idx) => (
            <motion.div layout key={prompt._id}
              className={`p-3 rounded-xl border transition-all cursor-default ${prompt.is_active ? 'border-primary/40 bg-primary/5' : 'border-border/40 bg-surface/10 opacity-55'}`}>
              <div className="flex justify-between items-start gap-2">
                <div className="flex items-center gap-2 min-w-0">
                  <span className={`flex-shrink-0 flex items-center justify-center w-5 h-5 rounded-full text-[10px] font-bold ${prompt.is_active ? 'bg-primary/20 text-primary' : 'bg-surface text-muted-text'}`}>
                    {idx + 1}
                  </span>
                  <h4 className="font-medium text-xs text-foreground truncate">{prompt.name}</h4>
                </div>
                <div className="flex-shrink-0 flex gap-1.5 items-center">
                  {idx > 0 && (
                    <button onClick={() => handleMovePrompt(idx, -1)} disabled={polling} title="上移"
                      className="text-muted-text hover:text-primary transition-colors disabled:opacity-40">
                      <ArrowUp className="w-3.5 h-3.5" />
                    </button>
                  )}
                  {idx < filteredPrompts.length - 1 && (
                    <button onClick={() => handleMovePrompt(idx, 1)} disabled={polling} title="下移"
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
                    disabled={polling} title="复制" className="text-muted-text hover:text-emerald-400 transition-colors disabled:opacity-40">
                    <Copy className="w-3.5 h-3.5" />
                  </button>
                  <button onClick={() => { setEditingPrompt(prompt); setIsModalOpen(true); }}
                    disabled={polling} title="编辑" className="text-muted-text hover:text-primary transition-colors disabled:opacity-40">
                    <Edit className="w-3.5 h-3.5" />
                  </button>
                  {!prompt.is_system && (
                    <button onClick={() => handleDeletePrompt(prompt._id)}
                      disabled={polling} title="删除" className="text-muted-text hover:text-red-400 transition-colors disabled:opacity-40">
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              </div>
              <p className="text-[11px] text-secondary-text line-clamp-2 mt-1.5 ml-7 leading-relaxed">{prompt.content}</p>
              {prompt.is_system && (
                <span className="mt-1.5 ml-7 inline-block text-[10px] px-1.5 py-0.5 rounded bg-surface/80 text-muted-text border border-border/40">系统预设</span>
              )}
            </motion.div>
          ))}
        </div>

        {/* Footer stats */}
        <div className="p-3 border-t border-border/50 bg-surface/20 flex justify-between items-center">
          <span className="text-xs text-muted-text">{activeCount} / {prompts.length} 条已启用</span>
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
        <div className="border border-border/50 bg-card rounded-2xl p-5 shadow-sm">
          <div className="flex flex-wrap items-start justify-between gap-4 mb-5">
            <div>
              <h2 className="text-base font-bold text-foreground flex items-center gap-2">
                <Sparkles className="h-4 w-4 text-primary" /> 执行控制台
              </h2>
              <p className="text-xs text-secondary-text mt-1">
                引擎将严格按照左侧启用的提示词顺序，多轮漏斗式筛选 A 股票池。
              </p>
            </div>

            <div className="flex flex-wrap gap-2 items-center">
              {/* 模型选择器 */}
              {!polling && (
                <div className="relative">
                  <button onClick={() => setShowModelPicker(!showModelPicker)}
                    className="h-9 px-3 rounded-xl border border-border/60 bg-surface/50 flex items-center gap-1.5 text-xs text-secondary-text hover:border-primary/50 hover:text-foreground transition-colors">
                    <span className="max-w-[120px] truncate">{MODEL_OPTIONS.find(m => m.value === selectedModel)?.label}</span>
                    <ChevronDown className="h-3.5 w-3.5 flex-shrink-0" />
                  </button>
                  <AnimatePresence>
                    {showModelPicker && (
                      <motion.div initial={{ opacity: 0, y: -5 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -5 }}
                        className="absolute right-0 top-10 z-50 bg-card border border-border rounded-xl shadow-xl overflow-hidden w-52">
                        {MODEL_OPTIONS.map(m => (
                          <button key={m.value} onClick={() => { setSelectedModel(m.value); setShowModelPicker(false); }}
                            className={`w-full text-left px-3 py-2 text-xs hover:bg-surface/80 transition-colors ${selectedModel === m.value ? 'text-primary bg-primary/5' : 'text-secondary-text'}`}>
                            {m.label}
                          </button>
                        ))}
                      </motion.div>
                    )}
                  </AnimatePresence>
                </div>
              )}

              {/* 控制按钮 */}
              {taskStatus?.status === 'processing' || taskStatus?.status === 'paused' ? (
                <>
                  {taskStatus.status === 'processing' ? (
                    <button onClick={() => handleControlTask('pause')}
                      className="h-9 px-3 rounded-xl border border-yellow-500/50 text-yellow-400 text-xs flex items-center gap-1.5 hover:bg-yellow-500/10 transition-colors">
                      <Pause className="h-3.5 w-3.5" /> 暂停
                    </button>
                  ) : (
                    <button onClick={() => handleControlTask('resume')}
                      className="h-9 px-3 rounded-xl border border-emerald-500/50 text-emerald-400 text-xs flex items-center gap-1.5 hover:bg-emerald-500/10 transition-colors">
                      <Play className="h-3.5 w-3.5" /> 继续
                    </button>
                  )}
                  <button onClick={() => handleControlTask('skip')}
                    className="h-9 px-3 rounded-xl border border-cyan-500/50 text-cyan-400 text-xs flex items-center gap-1.5 hover:bg-cyan-500/10 transition-colors">
                    <FastForward className="h-3.5 w-3.5" /> 跳过
                  </button>
                  <button onClick={() => handleControlTask('stop')}
                    className="h-9 px-3 rounded-xl border border-red-500/50 text-red-400 text-xs flex items-center gap-1.5 hover:bg-red-500/10 transition-colors">
                    <Square className="h-3.5 w-3.5" /> 停止
                  </button>
                </>
              ) : (
                <button onClick={handleStartScreening} disabled={polling || loading || activeCount === 0}
                  className="h-9 px-5 rounded-xl bg-primary text-primary-foreground text-sm font-medium flex items-center gap-2 hover:bg-primary/90 transition-colors disabled:opacity-40 disabled:cursor-not-allowed shadow-lg shadow-primary/20">
                  <Play className="h-4 w-4" />
                  {polling ? '排队中...' : '开始筛选'}
                </button>
              )}
            </div>
          </div>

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
                      {taskStatus.status === 'paused'     && <Pause className="h-4 w-4 text-yellow-400" />}
                      <span className={`text-sm font-semibold ${STATUS_MAP[taskStatus.status]?.color ?? 'text-foreground'}`}>
                        {STATUS_MAP[taskStatus.status]?.label ?? taskStatus.status}
                      </span>
                      {taskStatus.status === 'processing' && (
                        <span className="text-xs text-muted-text">
                          {taskStatus.steps.length} / {taskStatus.prompt_count ?? '?'} 步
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
                {taskStatus.steps.length > 0 && (
                  <div className="space-y-1.5">
                    {taskStatus.steps.map((step, i) => (
                      <div key={i} className="flex justify-between items-center text-xs px-3 py-2 rounded-lg bg-card/60 border border-border/30">
                        <div className="flex items-center gap-2">
                          {step.error ? (
                            <AlertCircle className="h-3 w-3 text-red-400 flex-shrink-0" />
                          ) : (
                            <CheckCircle2 className="h-3 w-3 text-emerald-400 flex-shrink-0" />
                          )}
                          <span className="text-secondary-text">
                            <span className="text-muted-text mr-1">第{i + 1}步</span>
                            {step.prompt_name}
                          </span>
                        </div>
                        <span className="text-muted-text font-mono flex-shrink-0 ml-2">
                          {step.duration_seconds.toFixed(1)}s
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

                {/* 完成后重置 */}
                {(taskStatus.status === 'completed' || taskStatus.status === 'failed') && (
                  <button onClick={() => { setTaskStatus(null); setActionError(''); }}
                    className="mt-3 text-xs text-muted-text hover:text-secondary-text flex items-center gap-1 transition-colors">
                    <RefreshCw className="h-3 w-3" /> 清除状态，重新筛选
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
                {activeCount === 0 ? '请先在左侧启用至少一条提示词' : `已选 ${activeCount} 条提示词，点击「开始筛选」启动 AI 多维分析`}
              </p>
            </div>
          )}
        </div>

        {/* 最终结果面板 */}
        <AnimatePresence>
          {((taskStatus?.status === 'completed' && (taskStatus?.final_stocks?.length ?? 0) > 0) || (!taskStatus && lastFinalStocks && lastFinalStocks.length > 0)) && (
            <motion.div initial={{ opacity: 0, y: 20 }} animate={{ opacity: 1, y: 0 }}
              className="border border-emerald-500/30 bg-card rounded-2xl p-5 shadow-lg relative overflow-hidden">
              <div className="absolute inset-0 bg-gradient-to-br from-emerald-500/5 via-transparent to-transparent pointer-events-none" />

              <div className="flex items-center justify-between mb-4 relative z-10">
                <h3 className="text-base font-bold text-emerald-400 flex items-center gap-2">
                  <CheckCircle2 className="h-5 w-5" />
                  精选股票池 <span className="text-sm font-normal text-muted-text">({(taskStatus?.final_stocks || lastFinalStocks)?.length} 只)</span>
                </h3>
                <div className="flex items-center gap-2">
                  <button onClick={handleTrackAll} disabled={isTrackingAll}
                    className="h-8 px-3 rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-500 text-xs flex items-center gap-1.5 hover:bg-amber-500/20 transition-colors disabled:opacity-50">
                    {isTrackingAll ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <BookmarkCheck className="h-3.5 w-3.5" />} 
                    一键加入个股栏
                  </button>
                  <button onClick={handleExportResults}
                    className="h-8 px-3 rounded-lg border border-emerald-500/40 text-emerald-400 text-xs flex items-center gap-1.5 hover:bg-emerald-500/10 transition-colors">
                    <FileJson className="h-3.5 w-3.5" /> 导出 CSV
                  </button>
                </div>
              </div>

              {weather && (
                <div className={`mb-4 px-4 py-3 rounded-xl border items-start gap-3 hidden md:flex ${weather.status === 'sunny' || weather.status === 'cloudy' ? 'bg-amber-500/10 border-amber-500/20' : 'bg-blue-500/10 border-blue-500/20'}`}>
                  <div className="text-xl leading-none">
                    {weather.status === 'sunny' ? '☀️' : weather.status === 'cloudy' ? '⛅' : weather.status === 'rain' ? '🌧️' : '⛈️'}
                  </div>
                  <div className="flex-1">
                    <div className="text-sm font-bold text-foreground mb-0.5">当前大盘气候系数已应用</div>
                    <div className="text-xs text-secondary-text leading-relaxed">
                      系统检测到当前大盘处于「{weather.status === 'sunny' ? '晴天' : weather.status === 'cloudy' ? '多云' : weather.status === 'rain' ? '雨天' : '暴风雨'}」状态（{weather.description}）。以下个股的预测与评级已自动叠加气候防御系数修正。
                    </div>
                  </div>
                </div>
              )}

              <div className="flex flex-col gap-3 relative z-10">
                {(taskStatus?.final_stocks || lastFinalStocks || []).map((stock: any, i: number) => {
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
                              {stock.name || '—'}
                              <div className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
                                <button
                                  onClick={() => toggleTrackStock(stock)}
                                  className={`p-1 rounded-md transition-colors flex items-center justify-center ${trackedStocks[stock.code] ? 'bg-amber-500/10 text-amber-400' : 'bg-surface/80 text-muted-text hover:bg-surface hover:text-secondary-text border border-border/50'}`}
                                  title={trackedStocks[stock.code] ? '已留存' : '留存跟踪'}
                                >
                                  {trackedStocks[stock.code] ? <BookmarkCheck className="h-3.5 w-3.5" /> : <Bookmark className="h-3.5 w-3.5" />}
                                </button>
                                <button
                                  onClick={async () => {
                                    try {
                                      const { analysisApi } = await import('../api/analysis');
                                      await analysisApi.analyzeAsync({ stockCode: stock.code, analysisPhase: 'auto' });
                                      alert(`${stock.name || stock.code} 已提交深度分析，稍后请在个股栏查看回测`);
                                    } catch(err) {
                                      alert(`加入个股栏失败: ${err instanceof Error ? err.message : String(err)}`);
                                    }
                                  }}
                                  className="p-1 rounded-md transition-colors flex items-center justify-center bg-primary/10 text-primary border border-primary/20 hover:bg-primary/20"
                                  title="加入个股栏进行深度分析与回测"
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
                          <div className={`text-sm font-bold ${scoreColor}`}>综合评分 {stock.score}</div>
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
                          <div className="grid grid-cols-2 gap-3">
                            <div className="bg-surface/60 rounded-lg p-2.5 border border-border/30">
                              <span className="text-[10px] text-muted-text block mb-1">短期预测 (1-3月)</span>
                              <span className="text-xs text-foreground leading-relaxed">{stock.short_term || '暂无数据'}</span>
                            </div>
                            <div className="bg-surface/60 rounded-lg p-2.5 border border-border/30">
                              <span className="text-[10px] text-muted-text block mb-1">中期预测 (3-6月)</span>
                              <span className="text-xs text-foreground leading-relaxed">{stock.mid_term || '暂无数据'}</span>
                            </div>
                          </div>
                          
                          <div className="bg-surface/60 rounded-lg p-2.5 border border-border/30">
                            <span className="text-[10px] text-muted-text block mb-1">核心风险</span>
                            <span className="text-xs text-red-400/90 leading-relaxed">{stock.risk || '暂无数据'}</span>
                          </div>
                          
                          <div className="flex gap-2 items-start mt-1 bg-primary/5 rounded-lg p-2.5 border border-primary/10">
                            <span className="shrink-0 px-1.5 py-0.5 rounded text-[10px] bg-primary/20 text-primary border border-primary/30 font-medium">投资建议</span>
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
      </div>
      
      {/* ── K线图抽屉 ── */}
      <StockKLineDrawer 
        isOpen={!!selectedKLineStock} 
        onClose={() => setSelectedKLineStock(null)}
        stockCode={selectedKLineStock?.code || null}
        stockName={selectedKLineStock?.name || null}
      />


      {/* ── 编辑弹窗 ── */}
      <AnimatePresence>
        {isModalOpen && editingPrompt && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}
            className="fixed inset-0 z-50 flex items-center justify-center bg-background/80 backdrop-blur-sm p-4">
            <motion.div initial={{ scale: 0.95, y: 10 }} animate={{ scale: 1, y: 0 }} exit={{ scale: 0.95, y: 10 }}
              className="bg-card border border-border rounded-2xl shadow-2xl w-full max-w-lg p-6">
              <div className="flex justify-between items-center mb-5">
                <h3 className="text-base font-bold">{editingPrompt._id ? '编辑提示词' : '新建自定义提示词'}</h3>
                <button onClick={() => setIsModalOpen(false)} className="text-muted-text hover:text-foreground"><X className="w-5 h-5" /></button>
              </div>
              <div className="space-y-4">
                <div>
                  <label className="block text-xs font-medium text-secondary-text mb-1.5">策略名称</label>
                  <input type="text"
                    className="w-full bg-surface border border-border rounded-xl px-3 py-2 text-sm focus:outline-none focus:border-primary/60"
                    value={editingPrompt.name ?? ''} onChange={e => setEditingPrompt({ ...editingPrompt, name: e.target.value })}
                    disabled={editingPrompt.is_system} placeholder="例如：高成长动量策略" />
                </div>
                <div>
                  <label className="block text-xs font-medium text-secondary-text mb-1.5">筛选指令（AI 提示词）</label>
                  <textarea
                    className="w-full bg-surface border border-border rounded-xl px-3 py-2.5 text-sm h-36 resize-none focus:outline-none focus:border-primary/60 leading-relaxed"
                    value={editingPrompt.content ?? ''} onChange={e => setEditingPrompt({ ...editingPrompt, content: e.target.value })}
                    placeholder="请筛选出近3年净利润年均增速 > 25%，ROE > 15%，且市盈率低于行业均值的 A 股..." />
                </div>
                <div className="flex justify-between items-center pt-2">
                  <label className="flex items-center gap-2 cursor-pointer">
                    <input type="checkbox" checked={editingPrompt.is_active ?? true}
                      onChange={e => setEditingPrompt({ ...editingPrompt, is_active: e.target.checked })}
                      className="w-4 h-4 rounded" />
                    <span className="text-sm text-secondary-text">立即启用</span>
                  </label>
                  <div className="flex gap-2">
                    <button onClick={() => setIsModalOpen(false)} className="h-9 px-4 rounded-xl border border-border text-sm text-secondary-text hover:text-foreground transition-colors">取消</button>
                    <button onClick={handleSavePrompt} className="h-9 px-4 rounded-xl bg-primary text-primary-foreground text-sm font-medium hover:bg-primary/90 transition-colors">保存</button>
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
