import React, { useEffect, useState, useRef } from 'react';
import { useRobotStore } from '../stores/robotStore';
import { useT0Store } from '../stores/t0Store';
import { Bot, RefreshCw, Zap, Clock, ShieldCheck, ChevronRight, Terminal, Activity, TrendingUp, TrendingDown, Shield, Send, Crosshair, PlaySquare } from 'lucide-react';
import clsx from 'clsx';
import { motion, AnimatePresence } from 'framer-motion';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { RobotKLineChart } from '../components/robot/RobotKLineChart';
import apiClient from '../api';
import { uiText } from '../i18n/translate';

type TaskLog = { at: string; text: string };

export const RobotDashboardPage: React.FC = () => {
  const { 
    isRealtimeMode, setRealtimeMode, 
    recommendations, setRecommendations,
    robotStatus, setRobotStatus,
    setLatestMessage
  } = useRobotStore();
  
  const [selectedStock, setSelectedStock] = useState<any>(null);
  const [selectedCategory, setSelectedCategory] = useState<string>('breakout');
  const [thoughts, setThoughts] = useState<TaskLog[]>([]);
  const thoughtsEndRef = useRef<HTMLDivElement>(null);

  // 聊天交互相关状态
  const [chatMessages, setChatMessages] = useState<{role: 'user'|'bot', text: string}[]>([]);
  const [chatInput, setChatInput] = useState("");
  const chatEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!recommendations || recommendations.length === 0 || !recommendations.breakout) {
      handleRefresh();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 仅挂载时兜底拉取；监听 recommendations/handleRefresh 会因数据回填触发重复请求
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

  const appendThought = (text: string) => {
    const at = new Date().toLocaleTimeString('en-US', { hour12: false });
    setThoughts(prev => [...prev, { at, text }]);
  };

  const handleRefresh = async () => {
    setRobotStatus('scanning');
    setThoughts([]);
    appendThought(isRealtimeMode ? '开始请求实时推荐数据...' : '开始读取缓存推荐数据...');
    setLatestMessage(isRealtimeMode ? '正在全盘执行 AI 深度巡逻...' : '正在从缓存读取推荐池...');

    try {
      const res = await apiClient.get<{
        status?: string;
        data?: any;
        message?: string;
      }>(`/api/v1/robot/recommendations?is_realtime=${isRealtimeMode}`);
      const data = res.data;

      if (data.status === 'success') {
        setRecommendations(data.data);
        setLatestMessage(data.message ?? '');
        const total = ['breakout', 'oversold', 'defensive'].reduce(
          (sum, key) => sum + (Array.isArray(data.data?.[key]) ? data.data[key].length : 0),
          0,
        );
        appendThought(`推荐数据已更新，共 ${total} 只标的`);
      } else {
        const message = data.message || '获取推荐数据失败。';
        setLatestMessage(message);
        appendThought(`加载失败：${message}`);
      }
    } catch {
      setLatestMessage('网络请求异常，无法获取数据。');
      appendThought('加载失败：网络异常或服务不可用，请点击「重新加载」重试');
    } finally {
      setRobotStatus('idle');
    }
  };

  const handleToggleMode = async (mode: boolean) => {
    setRealtimeMode(mode);
    try {
      await apiClient.post('/api/v1/robot/toggle-realtime', { is_realtime: mode });
    } catch (e) {
      console.error('Failed to toggle realtime mode', e);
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

  const renderStockCard = (stock: any, categoryId: string) => (
    <motion.div 
      key={stock.id}
      initial={{ opacity: 0, x: -20 }}
      animate={{ opacity: 1, x: 0 }}
      onClick={() => {
        setSelectedCategory(categoryId);
        setSelectedStock(stock);
      }}
      className={clsx(
        "p-4 rounded-xl border cursor-pointer transition-all hover:shadow-lg flex items-center justify-between group",
        selectedStock?.id === stock.id 
          ? "border-blue-500 bg-blue-50/50 dark:bg-blue-900/30" 
          : "border-slate-200/60 dark:border-slate-700/50 bg-white/60 dark:bg-slate-800/60 backdrop-blur-sm hover:border-blue-300"
      )}
    >
      <div>
        <div className="flex items-center gap-2 mb-1">
          <span className="font-bold text-lg text-slate-900 dark:text-white group-hover:text-blue-600 transition-colors">{stock.name}</span>
          <span className="text-xs px-2 py-0.5 bg-slate-100 dark:bg-slate-700 text-slate-500 rounded-md font-mono">{stock.code}</span>
        </div>
        <p className="text-sm text-slate-600 dark:text-slate-400">{stock.reason}</p>
      </div>
      
      <div className="flex items-center gap-6">
        <div className="text-center">
          <div className="text-[11px] text-slate-500 mb-0.5">{uiText('auto.pages.307')}</div>
          <div className="font-bold text-red-500">{stock.p3}%</div>
        </div>
        <div className="text-center">
          <div className="text-[11px] text-slate-500 mb-0.5">{uiText('auto.pages.308')}</div>
          <div className="font-bold text-red-500">{stock.p5}%</div>
        </div>
        <div className="text-center px-3 py-1.5 bg-gradient-to-br from-green-50 to-emerald-100 dark:from-green-900/30 dark:to-emerald-900/20 rounded-lg border border-green-200/50 dark:border-green-800/30">
          <div className="text-[10px] text-emerald-600 dark:text-emerald-400 mb-0.5 flex items-center gap-1 justify-center"><ShieldCheck className="w-3 h-3"/> {uiText('auto.pages.309')}</div>
          <div className="font-black text-emerald-700 dark:text-emerald-400">{stock.acc}%</div>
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
              <span className="animate-pulse">请求中...</span>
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
          
          <div className="flex items-center gap-5">
            <div className="flex items-center gap-1.5 p-1 bg-slate-100/80 dark:bg-slate-800/80 backdrop-blur rounded-lg border border-slate-200/50 dark:border-slate-700/50">
              <button 
                onClick={() => handleToggleMode(false)}
                className={clsx("px-3 py-1.5 rounded-md text-xs font-semibold transition-all duration-300", !isRealtimeMode ? "bg-white dark:bg-slate-700 shadow-sm text-slate-900 dark:text-white" : "text-slate-500 hover:text-slate-700 dark:hover:text-slate-300")}
              >
                <Clock className="w-3.5 h-3.5 inline mr-1.5 mb-0.5" /> {uiText('auto.pages.312')}
              </button>
              <button 
                onClick={() => handleToggleMode(true)}
                className={clsx("px-3 py-1.5 rounded-md text-xs font-semibold transition-all duration-300", isRealtimeMode ? "bg-gradient-to-r from-blue-500 to-indigo-500 text-white shadow-md shadow-blue-500/20" : "text-slate-500 hover:text-slate-700 dark:hover:text-slate-300")}
              >
                <Zap className="w-3.5 h-3.5 inline mr-1.5 mb-0.5" /> {uiText('auto.pages.313')}
              </button>
            </div>
            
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
          {!recommendations?.breakout && robotStatus !== 'scanning' ? (
            <div className="text-center py-20 text-slate-500 font-medium">{uiText('auto.pages.316')}</div>
          ) : (
            <>
              {/* 分类1: 强势突破 */}
              <section>
                <div className="flex items-center gap-2 mb-4 text-red-500">
                  <TrendingUp className="w-5 h-5" />
                  <h2 className="text-lg font-bold">{uiText('auto.pages.317')}</h2>
                </div>
                <div className="flex flex-col gap-3">
                  {recommendations?.breakout?.map((s:any) => renderStockCard(s, 'breakout'))}
                  {recommendations?.breakout?.length === 0 && <div className="text-sm text-slate-400 italic">{uiText('auto.pages.318')}</div>}
                </div>
              </section>

              {/* 分类2: 超跌反弹 */}
              <section>
                <div className="flex items-center gap-2 mb-4 text-amber-500">
                  <TrendingDown className="w-5 h-5" />
                  <h2 className="text-lg font-bold">{uiText('auto.pages.319')}</h2>
                </div>
                <div className="flex flex-col gap-3">
                  {recommendations?.oversold?.map((s:any) => renderStockCard(s, 'oversold'))}
                  {recommendations?.oversold?.length === 0 && <div className="text-sm text-slate-400 italic">{uiText('auto.pages.318')}</div>}
                </div>
              </section>

              {/* 分类3: 稳健防守 */}
              <section>
                <div className="flex items-center gap-2 mb-4 text-blue-500">
                  <Shield className="w-5 h-5" />
                  <h2 className="text-lg font-bold">{uiText('auto.pages.320')}</h2>
                </div>
                <div className="flex flex-col gap-3">
                  {recommendations?.defensive?.map((s:any) => renderStockCard(s, 'defensive'))}
                  {recommendations?.defensive?.length === 0 && <div className="text-sm text-slate-400 italic">{uiText('auto.pages.318')}</div>}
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
                <div className="text-sm text-slate-500 mt-1 font-medium">{selectedStock.category_name}{uiText('auto.pages.321')}</div>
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
                
                {/* 动态 K 线信号图 */}
                <div className="p-4 border-b border-slate-100 dark:border-slate-800/50">
                  <h3 className="font-bold text-slate-800 dark:text-slate-200 mb-2 flex items-center gap-2"><Activity className="w-4 h-4 text-blue-500"/> {uiText('auto.pages.324')}</h3>
                  <div className="bg-slate-50 dark:bg-slate-900 rounded-xl border border-slate-200 dark:border-slate-800 overflow-hidden">
                    {/* 这个图表会根据不同的分类产生不同的形态，并在最后打上信号点 */}
                    <RobotKLineChart category={selectedCategory} />
                  </div>
                </div>

                {/* 多维评分条 (模拟雷达) */}
                <div className="p-4 pb-0">
                  <h3 className="font-bold text-slate-800 dark:text-slate-200 mb-3 flex items-center gap-2"><ShieldCheck className="w-4 h-4 text-emerald-500"/> {uiText('auto.pages.325')}</h3>
                  <div className="grid grid-cols-3 gap-4">
                    {[
                      { label: '资金流动', score: selectedStock.scores?.money_flow || 85, color: 'bg-blue-500' },
                      { label: '技术形态', score: selectedStock.scores?.technical || 78, color: 'bg-indigo-500' },
                      { label: '基本面', score: selectedStock.scores?.fundamental || 92, color: 'bg-emerald-500' },
                    ].map(item => (
                      <div key={item.label} className="bg-slate-50 dark:bg-slate-900/50 p-3 rounded-lg border border-slate-100 dark:border-slate-800">
                        <div className="flex justify-between text-[11px] font-medium text-slate-500 mb-2">
                          <span>{item.label}</span>
                          <span className="text-slate-700 dark:text-slate-300 font-bold">{item.score}</span>
                        </div>
                        <div className="h-1.5 w-full bg-slate-200 dark:bg-slate-800 rounded-full overflow-hidden">
                          <motion.div 
                            initial={{ width: 0 }}
                            animate={{ width: `${item.score}%` }}
                            transition={{ duration: 1, delay: 0.2, ease: "easeOut" }}
                            className={clsx("h-full rounded-full", item.color)}
                          />
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                {/* 思维链解析 Markdown */}
                <div className="p-4">
                  <h3 className="font-bold text-slate-800 dark:text-slate-200 mb-3 flex items-center gap-2"><Bot className="w-4 h-4 text-blue-500"/> {uiText('auto.pages.326')}</h3>
                  <div className="prose prose-sm prose-slate dark:prose-invert max-w-none prose-headings:font-bold prose-h3:text-sm prose-a:text-blue-500 bg-slate-50 dark:bg-slate-900/30 p-5 rounded-xl border border-slate-100 dark:border-slate-800 text-sm leading-relaxed">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>
                      {selectedStock.cot_markdown || uiText('auto.pages.327')}
                    </ReactMarkdown>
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
                      key={i} 
                      initial={{ opacity: 0, y: 10 }}
                      animate={{ opacity: 1, y: 0 }}
                      className={clsx(
                        "flex flex-col max-w-[90%]", 
                        msg.role === 'user' ? "ml-auto items-end" : "items-start"
                      )}
                    >
                      <span className="text-[10px] text-slate-400 mb-1 ml-1">{msg.role === 'user' ? uiText('auto.pages.329') : uiText('auto.pages.330')}</span>
                      <div className={clsx(
                        "p-3 rounded-2xl text-sm shadow-sm",
                        msg.role === 'user' 
                          ? "bg-indigo-600 text-white rounded-tr-sm" 
                          : "bg-white dark:bg-slate-800 text-slate-700 dark:text-slate-200 border border-slate-200 dark:border-slate-700 rounded-tl-sm"
                      )}>
                        <div className="prose prose-sm dark:prose-invert">
                          <ReactMarkdown>
                            {msg.text}
                          </ReactMarkdown>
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
