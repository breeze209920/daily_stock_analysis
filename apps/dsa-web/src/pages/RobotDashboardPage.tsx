import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useRobotStore } from '../stores/robotStore';
import { useT0Store } from '../stores/t0Store';
import { Bot, RefreshCw, ShieldCheck, ChevronRight, Terminal, Activity, TrendingUp, Shield, Send, Crosshair, PlaySquare, Play } from 'lucide-react';
import clsx from 'clsx';
import { motion, AnimatePresence } from 'framer-motion';
import { RobotKLineChart } from '../components/robot/RobotKLineChart';
import { Tooltip } from '../components/common';
import { GfmMarkdown } from '../components/report/GfmMarkdown';
import apiClient from '../api';
import { uiText } from '../i18n/translate';

type TaskLog = { at: string; text: string };

type RobotStock = {
  id: string;
  code: string;
  name: string;
  category_name: string;
  reason: string;
  pick_labels: string[];
  price: number | null;
  score: number | null;
  vol_ratio: number | null;
  rsi14: number | null;
  momentum5: number | null;
  momentum20: number | null;
  momentum60: number | null;
  max_drawdown_20: number | null;
  consecutive_up: number | null;
  golden_crosses: number | null;
  cot_markdown: string;
};

type RobotData = { yaogu: RobotStock[]; steady: RobotStock[]; dividend: RobotStock[] };

const EMPTY_DATA: RobotData = { yaogu: [], steady: [], dividend: [] };
const CATEGORY_KEYS = ['yaogu', 'steady', 'dividend'] as const;
const POLL_INTERVAL_MS = 15_000;

const formatNumber = (value: number | null, digits = 2) =>
  value === null || value === undefined ? '—' : value.toFixed(digits);

const formatPercent = (value: number | null) =>
  value === null || value === undefined ? '—' : `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;

const formatPlainPercent = (value: number | null) =>
  value === null || value === undefined ? '—' : `${value.toFixed(2)}%`;

export const RobotDashboardPage: React.FC = () => {
  const { 
    recommendations, setRecommendations,
    robotStatus, setRobotStatus,
    setLatestMessage
  } = useRobotStore();
  
  const [selectedStock, setSelectedStock] = useState<RobotStock | null>(null);
  const [thoughts, setThoughts] = useState<TaskLog[]>([]);
  const thoughtsEndRef = useRef<HTMLDivElement>(null);
  const pollTimerRef = useRef<number | null>(null);

  // 聊天交互相关状态
  const [chatMessages, setChatMessages] = useState<{role: 'user'|'bot', text: string}[]>([]);
  const [chatInput, setChatInput] = useState("");
  const chatEndRef = useRef<HTMLDivElement>(null);

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const appendThought = useCallback((text: string) => {
    const at = new Date().toLocaleTimeString('en-US', { hour12: false });
    setThoughts(prev => [...prev, { at, text }]);
  }, []);

  // 只读取真实扫描缓存；扫描进行中时轮询，完成后自动停止
  const loadRecommendations = useCallback(async () => {
    setRobotStatus('scanning');
    try {
      const res = await apiClient.get<{
        status?: string;
        data?: RobotData;
        message?: string;
        scanning?: boolean;
      }>('/api/v1/robot/recommendations');
      const payload = res.data;
      const data = payload.data ?? EMPTY_DATA;
      const total = CATEGORY_KEYS.reduce((sum, key) => sum + (data[key]?.length ?? 0), 0);

      setRecommendations(data);
      setLatestMessage(payload.message ?? '');

      if (payload.status === 'success' && total > 0) {
        appendThought(payload.message ?? `已加载 ${total} 只真实扫描标的`);
        stopPolling();
      } else if (payload.scanning) {
        appendThought('全市场扫描进行中（约 3-5 分钟），完成后自动刷新');
        stopPolling();
        pollTimerRef.current = window.setTimeout(() => { void loadRecommendations(); }, POLL_INTERVAL_MS);
      } else {
        appendThought(payload.message ?? '暂无真实扫描结果');
      }
    } catch {
      setLatestMessage('网络请求异常，未能读取推荐数据。');
      appendThought('加载失败：网络异常或服务不可用，请点击「重新加载」重试');
    } finally {
      setRobotStatus('idle');
    }
  }, [appendThought, setLatestMessage, setRecommendations, setRobotStatus, stopPolling]);

  useEffect(() => {
    const cached = (recommendations ?? EMPTY_DATA) as RobotData;
    const hasCached = CATEGORY_KEYS.some(key => (cached[key]?.length ?? 0) > 0);
    if (!hasCached) {
      appendThought('正在读取真实扫描缓存...');
      void loadRecommendations();
    }
    return stopPolling;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 仅挂载时拉取一次；数据回填后不应重复请求
  }, []);

  useEffect(() => {
    if (thoughtsEndRef.current) thoughtsEndRef.current.scrollIntoView({ behavior: 'smooth' });
  }, [thoughts]);

  useEffect(() => {
    if (chatEndRef.current) chatEndRef.current.scrollIntoView({ behavior: 'smooth' });
  }, [chatMessages]);

  // 当切换选中股票时，重置聊天记录，并打招呼
  useEffect(() => {
    if (selectedStock) {
      setChatMessages([{
        role: 'bot', 
        text: `您好，我是甲乙机器人。关于 **${selectedStock.name}**，您有什么想要深入了解的？（例如：大股东动向、财务排雷、同板块对比等）`
      }]);
    }
  }, [selectedStock]);

  const handleRefresh = async () => {
    setThoughts([]);
    appendThought('正在读取真实扫描缓存...');
    await loadRecommendations();
  };

  const handleStartScan = async () => {
    setRobotStatus('scanning');
    appendThought('已提交全市场扫描任务（约 3-5 分钟）...');
    try {
      const res = await apiClient.post<{ status?: string; message?: string }>('/api/v1/recommendation/refresh');
      const message = res.data?.message ?? '全市场扫描已启动';
      setLatestMessage(message);
      appendThought(message);
      stopPolling();
      pollTimerRef.current = window.setTimeout(() => { void loadRecommendations(); }, POLL_INTERVAL_MS);
    } catch {
      setLatestMessage('扫描任务提交失败，请稍后重试。');
      appendThought('扫描任务提交失败：网络异常或服务不可用');
    } finally {
      setRobotStatus('idle');
    }
  };

  const handleSendChat = async () => {
    if (!chatInput.trim()) return;
    const msg = chatInput.trim();
    setChatInput('');
    setChatMessages(prev => [...prev, { role: 'user', text: msg }]);
    // 个股语境问答尚未接入后端模型：不再编造结论，明确告知并引导到真实能力
    setChatMessages(prev => [...prev, {
      role: 'bot',
      text: `个股语境问答尚未接入后端模型，无法针对「${msg}」给出结论。请改用「全局对话」或首页「AI 研判」获取真实分析。`,
    }]);
  };

  const robotData = (recommendations ?? EMPTY_DATA) as RobotData;
  const hasData = CATEGORY_KEYS.some(key => (robotData[key]?.length ?? 0) > 0);

  const renderStockCard = (stock: RobotStock) => (
    <motion.div 
      key={stock.id}
      initial={{ opacity: 0, x: -20 }}
      animate={{ opacity: 1, x: 0 }}
      onClick={() => {
        setSelectedStock(stock);
      }}
      className={clsx(
        "p-4 rounded-xl border cursor-pointer transition-all hover:shadow-lg flex items-center justify-between group",
        selectedStock?.id === stock.id 
          ? "border-blue-500 bg-blue-50/50 dark:bg-blue-900/30" 
          : "border-slate-200/60 dark:border-slate-700/50 bg-white/60 dark:bg-slate-800/60 backdrop-blur-sm hover:border-blue-300"
      )}
    >
      <div className="min-w-0">
        <div className="flex items-center gap-2 mb-1">
          <span className="font-bold text-lg text-slate-900 dark:text-white group-hover:text-blue-600 transition-colors">{stock.name}</span>
          <span className="text-xs px-2 py-0.5 bg-slate-100 dark:bg-slate-700 text-slate-500 rounded-md font-mono">{stock.code}</span>
        </div>
        <p className="text-sm text-slate-600 dark:text-slate-400 line-clamp-2">{stock.reason || uiText('auto.pages.730')}</p>
        {stock.pick_labels.length > 0 && (
          <div className="flex flex-wrap gap-1 mt-1.5">
            {stock.pick_labels.map(label => (
              <span key={label} className="text-caption px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-700/60 text-slate-500">{label}</span>
            ))}
          </div>
        )}
      </div>
      
      <div className="flex items-center gap-5 shrink-0">
        <div className="text-center">
          <div className="text-labelToken text-slate-500 mb-0.5">{uiText('auto.pages.731')}</div>
          <div className="font-bold text-slate-800 dark:text-slate-200">{formatNumber(stock.score, 1)}</div>
        </div>
        <div className="text-center">
          <div className="text-labelToken text-slate-500 mb-0.5">{uiText('auto.components.136')}</div>
          <div className="font-bold text-slate-800 dark:text-slate-200">{formatNumber(stock.vol_ratio)}</div>
        </div>
        <div className="text-center px-3 py-1.5 bg-gradient-to-br from-slate-50 to-slate-100 dark:from-slate-800/60 dark:to-slate-800/30 rounded-lg border border-slate-200/50 dark:border-slate-700/40">
          <div className="text-caption text-slate-500 mb-0.5 flex items-center gap-1 justify-center"><ShieldCheck className="w-3 h-3"/> {uiText('auto.pages.732')}</div>
          <div className={clsx("font-black", (stock.momentum20 ?? 0) >= 0 ? "text-red-500" : "text-emerald-600 dark:text-emerald-400")}>{formatPercent(stock.momentum20)}</div>
        </div>
        <ChevronRight className="w-5 h-5 text-slate-400 group-hover:text-blue-500 transition-colors" />
      </div>
    </motion.div>
  );

  return (
    <div className="flex flex-col lg:flex-row h-auto lg:h-[calc(100vh-4rem)] bg-slate-50/50 dark:bg-[#0a0e17]">
      {/* 极左侧：任务日志（仅展示真实请求状态，不做模拟推演文案） */}
      <div className="w-full max-h-48 shrink-0 overflow-hidden lg:max-h-none lg:w-64 border-b lg:border-b-0 lg:border-r border-slate-200 dark:border-slate-800/60 bg-slate-900 text-slate-300 flex flex-col shadow-[inset_-10px_0_20px_-10px_rgba(0,0,0,0.3)]">
        <div className="p-4 border-b border-slate-800 flex items-center gap-2">
          <Terminal className="w-5 h-5 text-emerald-400" />
          <span className="font-mono font-semibold text-sm tracking-wide text-emerald-400">TASK_LOG</span>
        </div>
        <div className="flex-1 overflow-auto p-4 font-mono text-xs space-y-3">
          {thoughts.map((log, idx) => (
            <motion.div 
              key={`${log.at}-${idx}`}
              initial={{ opacity: 0, x: -10 }}
              animate={{ opacity: 1, x: 0 }}
              className="flex items-start gap-2"
            >
              <span className="text-slate-600 select-none">{`[${log.at}]`}</span>
              <span className={clsx("text-slate-300", idx === thoughts.length - 1 && robotStatus === 'scanning' && "animate-pulse text-blue-300")}>{log.text}</span>
            </motion.div>
          ))}
          {robotStatus === 'scanning' && (
            <div className="flex items-center gap-2 mt-4 text-emerald-500">
              <Activity className="w-4 h-4 animate-spin" />
              <span className="animate-pulse">{uiText('auto.pages.733')}</span>
            </div>
          )}
          <div ref={thoughtsEndRef} />
        </div>
      </div>

      {/* 主界面：核心推荐阵列 */}
      <div className={clsx("flex w-full flex-col transition-all duration-500", selectedStock ? "lg:w-[30%] lg:min-w-[400px]" : "lg:flex-1")}>
        <div className="p-6 border-b border-slate-200 dark:border-slate-800/60 flex items-center justify-between bg-white/80 dark:bg-slate-900/80 backdrop-blur-md sticky top-0 z-10">
          <div className="flex items-center gap-4">
            <div className="p-2.5 bg-gradient-to-br from-blue-500 to-indigo-600 rounded-xl shadow-lg shadow-blue-500/20">
              <Bot className="w-6 h-6 text-white" />
            </div>
            <div>
              <h1 className="text-xl font-black text-transparent bg-clip-text bg-gradient-to-r from-slate-900 to-slate-600 dark:from-white dark:to-slate-400 tracking-tight">{uiText('auto.pages.310')}</h1>
              <p className="text-xs text-slate-500 font-medium">{uiText('auto.pages.311')}</p>
            </div>
          </div>
          
          <div className="flex items-center gap-3">
            <Tooltip content={uiText('auto.pages.734')}>
              <button
                type="button"
                onClick={handleStartScan}
                disabled={robotStatus === 'scanning'}
                className="flex items-center gap-2 px-4 py-2 border border-slate-300 dark:border-slate-700 text-slate-700 dark:text-slate-200 rounded-lg text-sm font-bold hover:bg-slate-100 dark:hover:bg-slate-800 transition-all disabled:opacity-50"
              >
                <Play className="w-4 h-4" />
                {uiText('auto.pages.735')}
              </button>
            </Tooltip>
            <button 
              onClick={handleRefresh}
              disabled={robotStatus === 'scanning'}
              className="flex items-center gap-2 px-5 py-2 bg-slate-900 dark:bg-white text-white dark:text-slate-900 rounded-lg text-sm font-bold shadow-lg hover:shadow-xl hover:-translate-y-0.5 transition-all disabled:opacity-50 disabled:hover:translate-y-0"
            >
              <RefreshCw className={clsx("w-4 h-4", robotStatus === 'scanning' && 'animate-spin')} />
              {robotStatus === 'scanning' ? uiText('auto.pages.314') : uiText('auto.pages.315')}
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-auto p-6 space-y-8">
          {!hasData ? (
            robotStatus === 'scanning' ? (
              <div className="text-center py-20 text-slate-500 font-medium">{uiText('auto.pages.314')}</div>
            ) : (
              <div className="flex flex-col items-center gap-4 py-20 text-center">
                <p className="text-slate-500 font-medium">{uiText('auto.pages.316')}</p>
                <button
                  type="button"
                  onClick={handleStartScan}
                  className="flex items-center gap-2 px-5 py-2 bg-slate-900 dark:bg-white text-white dark:text-slate-900 rounded-lg text-sm font-bold shadow-lg hover:shadow-xl transition-all"
                >
                  <Play className="w-4 h-4" /> {uiText('auto.pages.736')}
                </button>
              </div>
            )
          ) : (
            <>
              {/* 分类1: 妖股突破 */}
              <section>
                <div className="flex items-center gap-2 mb-4 text-red-500">
                  <TrendingUp className="w-5 h-5" />
                  <h2 className="text-lg font-bold">{uiText('auto.pages.317')}</h2>
                </div>
                <div className="flex flex-col gap-3">
                  {robotData.yaogu.map(s => renderStockCard(s))}
                  {robotData.yaogu.length === 0 && <div className="text-sm text-slate-400 italic">{uiText('auto.pages.318')}</div>}
                </div>
              </section>

              {/* 分类2: 稳健上涨 */}
              <section>
                <div className="flex items-center gap-2 mb-4 text-amber-500">
                  <TrendingUp className="w-5 h-5" />
                  <h2 className="text-lg font-bold">{uiText('auto.pages.319')}</h2>
                </div>
                <div className="flex flex-col gap-3">
                  {robotData.steady.map(s => renderStockCard(s))}
                  {robotData.steady.length === 0 && <div className="text-sm text-slate-400 italic">{uiText('auto.pages.318')}</div>}
                </div>
              </section>

              {/* 分类3: 高股息防守 */}
              <section>
                <div className="flex items-center gap-2 mb-4 text-blue-500">
                  <Shield className="w-5 h-5" />
                  <h2 className="text-lg font-bold">{uiText('auto.pages.320')}</h2>
                </div>
                <div className="flex flex-col gap-3">
                  {robotData.dividend.map(s => renderStockCard(s))}
                  {robotData.dividend.length === 0 && <div className="text-sm text-slate-400 italic">{uiText('auto.pages.318')}</div>}
                </div>
              </section>
            </>
          )}
        </div>
      </div>

      {/* 右侧详情抽屉 - 终极进化版 */}
      <AnimatePresence>
        {selectedStock && (
          <motion.div 
            initial={{ width: 0, opacity: 0 }}
            animate={{ width: '100%', maxWidth: '900px', opacity: 1 }}
            exit={{ width: 0, opacity: 0 }}
            className="h-full flex-1 bg-white dark:bg-[#0f172a] border-l border-slate-200/60 dark:border-slate-800 shadow-2xl flex flex-col z-20"
          >
            <div className="p-4 border-b border-slate-200/60 dark:border-slate-800 flex items-center justify-between bg-slate-50 dark:bg-slate-900">
              <div>
                <h2 className="text-2xl font-black text-slate-900 dark:text-white flex items-center gap-3">
                  {selectedStock.name} 
                  <span className="text-sm font-mono px-2 py-1 bg-slate-200 dark:bg-slate-800 text-slate-600 dark:text-slate-400 rounded-lg">{selectedStock.code}</span>
                </h2>
                <div className="text-sm text-slate-500 mt-1 font-medium">{selectedStock.category_name} {uiText('auto.pages.737')}</div>
              </div>
              
              <div className="flex items-center gap-3">
                <button
                  type="button"
                  onClick={() => {
                    // 真实动作：加入首页 T+0 实时监控矩阵（与“盯盘”语义一致）
                    useT0Store.getState().ensureT0(selectedStock.code);
                    setLatestMessage(`已将 ${selectedStock.name}(${selectedStock.code}) 加入 T+0 实时监控矩阵`);
                  }}
                  className="flex items-center gap-1.5 px-4 py-2 bg-rose-50 hover:bg-rose-100 text-rose-600 dark:bg-rose-900/30 dark:hover:bg-rose-900/50 dark:text-rose-400 rounded-lg font-bold transition-all border border-rose-200 dark:border-rose-800/50 shadow-sm"
                >
                  <Crosshair className="w-4 h-4" /> {uiText('auto.pages.322')}
                </button>
                <button
                  type="button"
                  disabled
                  className="flex items-center gap-1.5 px-4 py-2 bg-indigo-600 text-white rounded-lg font-bold transition-all shadow-md shadow-indigo-500/20 disabled:opacity-60 disabled:cursor-not-allowed"
                >
                  <PlaySquare className="w-4 h-4" /> {uiText('auto.pages.323')}
                </button>
                <button 
                  onClick={() => setSelectedStock(null)}
                  className="p-2 hover:bg-slate-200 dark:hover:bg-slate-800 rounded-xl text-slate-400 hover:text-slate-600 transition-colors ml-2"
                >
                  <ChevronRight className="w-6 h-6" />
                </button>
              </div>
            </div>
            
            <div className="flex-1 overflow-hidden flex flex-col lg:flex-row">
              {/* 左半部分：图表与推演文档 */}
              <div className="w-full lg:w-[60%] max-h-[55vh] lg:max-h-none border-b lg:border-b-0 lg:border-r border-slate-200 dark:border-slate-800 flex flex-col overflow-auto bg-white dark:bg-[#0f172a]">
                
                {/* 真实日 K 线 */}
                <div className="p-4 border-b border-slate-100 dark:border-slate-800/50">
                  <h3 className="font-bold text-slate-800 dark:text-slate-200 mb-2 flex items-center gap-2"><Activity className="w-4 h-4 text-blue-500"/> {uiText('auto.pages.324')}</h3>
                  <div className="bg-slate-50 dark:bg-slate-900 rounded-xl border border-slate-200 dark:border-slate-800 overflow-hidden">
                    <RobotKLineChart stockCode={selectedStock.code} />
                  </div>
                </div>

                {/* 量化扫描指标（全部来自真实扫描结果） */}
                <div className="p-4 pb-0">
                  <h3 className="font-bold text-slate-800 dark:text-slate-200 mb-3 flex items-center gap-2"><ShieldCheck className="w-4 h-4 text-emerald-500"/> {uiText('auto.pages.325')}</h3>
                  <div className="grid grid-cols-3 gap-3">
                    {[
                      { label: '综合得分', value: formatNumber(selectedStock.score, 1) },
                      { label: '最新价', value: formatNumber(selectedStock.price) },
                      { label: '量比', value: formatNumber(selectedStock.vol_ratio) },
                      { label: 'RSI(14)', value: formatNumber(selectedStock.rsi14, 1) },
                      { label: '5 日动量', value: formatPercent(selectedStock.momentum5) },
                      { label: '20 日动量', value: formatPercent(selectedStock.momentum20) },
                      { label: '60 日动量', value: formatPercent(selectedStock.momentum60) },
                      { label: '20 日最大回撤', value: formatPlainPercent(selectedStock.max_drawdown_20) },
                      { label: '连续上涨', value: selectedStock.consecutive_up === null ? '—' : `${selectedStock.consecutive_up} 天` },
                    ].map(item => (
                      <div key={item.label} className="bg-slate-50 dark:bg-slate-900/50 p-3 rounded-lg border border-slate-100 dark:border-slate-800">
                        <div className="text-labelToken font-medium text-slate-500 mb-1">{item.label}</div>
                        <div className="text-sm font-bold text-slate-700 dark:text-slate-300">{item.value}</div>
                      </div>
                    ))}
                  </div>
                  {selectedStock.pick_labels.length > 0 && (
                    <div className="flex flex-wrap gap-1.5 mt-3">
                      {selectedStock.pick_labels.map(label => (
                        <span key={label} className="text-labelToken px-2 py-0.5 rounded bg-emerald-50 dark:bg-emerald-900/30 text-emerald-600 dark:text-emerald-400 border border-emerald-200/60 dark:border-emerald-800/40">{label}</span>
                      ))}
                    </div>
                  )}
                </div>

                {/* 思维链解析 Markdown */}
                <div className="p-4">
                  <h3 className="font-bold text-slate-800 dark:text-slate-200 mb-3 flex items-center gap-2"><Bot className="w-4 h-4 text-blue-500"/> {uiText('auto.pages.326')}</h3>
                  <div className="prose prose-sm prose-slate dark:prose-invert max-w-none prose-headings:font-bold prose-h3:text-sm prose-a:text-blue-500 bg-slate-50 dark:bg-slate-900/30 p-5 rounded-xl border border-slate-100 dark:border-slate-800 text-sm leading-relaxed">
                    <GfmMarkdown content={selectedStock.cot_markdown || uiText('auto.pages.327')} />
                  </div>
                </div>
              </div>

              {/* 右半部分：个股交互拷问区 */}
              <div className="w-full lg:w-[40%] flex flex-col bg-slate-50 dark:bg-[#0a0e17]">
                <div className="p-3 border-b border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 flex justify-between items-center">
                  <h3 className="font-bold text-sm text-slate-800 dark:text-slate-200 flex items-center gap-2"><Terminal className="w-4 h-4 text-indigo-500"/> {uiText('auto.pages.328')}</h3>
                </div>
                
                <div className="flex-1 overflow-auto p-4 space-y-4">
                  {chatMessages.map((msg, i) => (
                    <motion.div
                      key={`${msg.role}-${i}`}
                      initial={{ opacity: 0, y: 10 }}
                      animate={{ opacity: 1, y: 0 }}
                      className={clsx(
                        "flex flex-col max-w-[90%]", 
                        msg.role === 'user' ? "ml-auto items-end" : "items-start"
                      )}
                    >
                      <span className="text-caption text-slate-400 mb-1 ml-1">{msg.role === 'user' ? uiText('auto.pages.329') : uiText('auto.pages.330')}</span>
                      <div className={clsx(
                        "p-3 rounded-2xl text-sm shadow-sm",
                        msg.role === 'user' 
                          ? "bg-indigo-600 text-white rounded-tr-sm" 
                          : "bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200 border border-slate-200 dark:border-slate-700 rounded-tl-sm"
                      )}>
                        <div className="prose prose-sm dark:prose-invert">
                          <GfmMarkdown content={msg.text} />
                        </div>
                      </div>
                    </motion.div>
                  ))}
                  <div ref={chatEndRef} />
                </div>
                
                <div className="p-3 bg-white dark:bg-slate-900 border-t border-slate-200 dark:border-slate-800">
                  <div className="relative flex items-center">
                    <input 
                      type="text"
                      value={chatInput}
                      onChange={(e) => setChatInput(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && handleSendChat()}
                      placeholder={`对 ${selectedStock.name} 进行深度提问...`}
                      className="w-full bg-slate-100 dark:bg-slate-800 border-none rounded-xl py-2.5 pl-4 pr-12 text-sm text-slate-900 dark:text-slate-100 focus:ring-2 focus:ring-indigo-500"
                    />
                    <button 
                      onClick={handleSendChat}
                      disabled={!chatInput.trim()}
                      className="absolute right-2 p-1.5 bg-indigo-600 hover:bg-indigo-700 disabled:bg-slate-400 text-white rounded-lg transition-colors"
                    >
                      <Send className="w-4 h-4" />
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
};
