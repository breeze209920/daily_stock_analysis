import { useState, useRef, useEffect } from 'react';
import { Play, Loader2, AlertCircle, FileText, CheckCircle2 } from 'lucide-react';
import { agentApi } from '../api/agent';
import { Button, Input, InlineAlert, Badge } from '../components/common';
import { GfmMarkdown } from '../components/report/GfmMarkdown';
import { uiText } from '../i18n/translate';

interface WorkflowOption {
  id: string;
  name: string;
  description: string;
  requiresStockCode: boolean;
}

const WORKFLOWS: WorkflowOption[] = [
  {
    id: 'market_review',
    name: '大盘深度复盘',
    description: '通过多智能体协作，从大盘、板块、涨停、连板、情绪等多个维度深度分析今日市场。',
    requiresStockCode: false,
  },
  {
    id: 'stock_deep_dive',
    name: '个股深潜报告',
    description: '全方位分析单只股票，结合技术面、资金面和消息面生成详细投资研报。',
    requiresStockCode: true,
  },
];

interface StreamEvent {
  type: string;
  stage?: string;
  message?: string;
  success?: boolean;
  content?: string;
  error?: string;
  /** 事件到达前端的时间戳（毫秒），用于日志时间显示 */
  receivedAt?: number;
}

export function AgentWorkflowsPage({ embedded = false }: { embedded?: boolean } = {}) {
  const [selectedWorkflow, setSelectedWorkflow] = useState<string>('market_review');
  const [stockCode, setStockCode] = useState<string>('');
  const [isRunning, setIsRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [events, setEvents] = useState<StreamEvent[]>([]);
  const [finalReport, setFinalReport] = useState<string | null>(null);

  const eventsEndRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (eventsEndRef.current) {
      eventsEndRef.current.scrollIntoView({ behavior: 'smooth' });
    }
  }, [events, finalReport]);

  // 离开页面时中断仍在进行的 SSE 流：避免继续消费数据、以及卸载后 setState
  useEffect(() => () => {
    abortRef.current?.abort();
  }, []);

  const activeWorkflow = WORKFLOWS.find((w) => w.id === selectedWorkflow);

  const startWorkflow = async () => {
    if (!activeWorkflow) return;
    if (activeWorkflow.requiresStockCode && !stockCode.trim()) {
      setError('请输入股票代码');
      return;
    }

    abortRef.current?.abort();
    const abortController = new AbortController();
    abortRef.current = abortController;

    setIsRunning(true);
    setError(null);
    setEvents([]);
    setFinalReport(null);

    try {
      const response = await agentApi.startWorkflowStream(
        {
          workflow_name: activeWorkflow.id,
          parameters: activeWorkflow.requiresStockCode ? { stock_code: stockCode.trim() } : {},
        },
        { signal: abortController.signal }
      );

      if (!response.body) throw new Error('ReadableStream not supported in this browser.');

      const reader = response.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done || abortController.signal.aborted) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';

        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed || !trimmed.startsWith('data: ')) continue;
          
          const jsonStr = trimmed.slice(6);
          try {
            const event: StreamEvent = JSON.parse(jsonStr);
            if (event.type === 'error') {
              setError(event.message || '执行过程发生错误');
              setIsRunning(false);
              return;
            } else if (event.type === 'done') {
              if (!event.success) {
                setError(event.error || '工作流执行失败');
              } else {
                setFinalReport(event.content || '未生成报告内容');
              }
              setIsRunning(false);
              return;
            } else {
              setEvents((prev) => [...prev, { ...event, receivedAt: Date.now() }]);
            }
          } catch {
            console.error('Failed to parse SSE line:', jsonStr);
          }
        }
      }
    } catch (err: unknown) {
      if (abortController.signal.aborted) return;
      setError(err instanceof Error ? err.message : '请求工作流失败');
      setIsRunning(false);
    } finally {
      if (abortRef.current === abortController) {
        abortRef.current = null;
      }
    }
  };

  return (
    <div className={embedded ? "flex w-full flex-col space-y-4" : "mx-auto flex w-full max-w-5xl flex-col space-y-4 p-4"}>
      {embedded ? (
        <div className="flex items-center gap-2">
          <h2 className="min-w-0 truncate text-base font-semibold text-foreground">{uiText('auto.pages.112')}</h2>
        </div>
      ) : (
        <div className="flex flex-col space-y-2">
          <h1 className="text-2xl font-bold text-gray-900 dark:text-white">{uiText('auto.pages.112')}</h1>
          <p className="text-gray-500 dark:text-gray-400">{uiText('auto.pages.113')}</p>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {WORKFLOWS.map((workflow) => (
          <div
            key={workflow.id}
            onClick={() => !isRunning && setSelectedWorkflow(workflow.id)}
            className={`p-4 rounded-lg border-2 cursor-pointer transition-all ${
              selectedWorkflow === workflow.id
                ? 'border-indigo-600 bg-indigo-50 dark:bg-indigo-900/20'
                : 'border-gray-200 dark:border-gray-700 hover:border-indigo-300 dark:hover:border-indigo-700'
            } ${isRunning ? 'opacity-50 cursor-not-allowed' : ''}`}
          >
            <div className="flex items-center space-x-3 mb-2">
              <FileText className={`w-5 h-5 ${selectedWorkflow === workflow.id ? 'text-indigo-600' : 'text-gray-400'}`} />
              <h3 className="font-semibold text-gray-900 dark:text-white">{workflow.name}</h3>
            </div>
            <p className="text-sm text-gray-600 dark:text-gray-400">{workflow.description}</p>
          </div>
        ))}
      </div>

      <div className="bg-white dark:bg-gray-800 p-4 rounded-lg border border-gray-200 dark:border-gray-700 shadow-sm space-y-4">
        <h2 className="text-lg font-semibold text-gray-900 dark:text-white flex items-center">
          <Play className="w-5 h-5 mr-2 text-indigo-600" />
          {uiText('auto.components.1155')}
        </h2>
        
        {activeWorkflow?.requiresStockCode && (
          <div className="max-w-md">
            <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
              {uiText('auto.pages.114')}
            </label>
            <Input
              value={stockCode}
              onChange={(e) => setStockCode(e.target.value)}
              placeholder={uiText('auto.pages.115')}
              disabled={isRunning}
            />
          </div>
        )}

        <div className="pt-2">
          <Button
            onClick={startWorkflow}
            disabled={isRunning}
            className="w-full sm:w-auto"
          >
            {isRunning ? (
              <>
                <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                {uiText('auto.pages.116')}
              </>
            ) : (
              uiText('auto.pages.117')
            )}
          </Button>
        </div>
        
        {error && (
          <InlineAlert
            variant="danger"
            message={
              <div className="flex items-center">
                <AlertCircle className="w-4 h-4 mr-2" />
                {error}
              </div>
            }
          />
        )}
      </div>

      {(events.length > 0 || finalReport) && (
        <div className="bg-gray-50 dark:bg-gray-900 p-4 rounded-lg border border-gray-200 dark:border-gray-700 space-y-4">
          <div className="space-y-3">
            <h3 className="text-base font-semibold text-gray-900 dark:text-white flex items-center">
              <Loader2 className={`w-4 h-4 mr-2 ${isRunning ? 'animate-spin text-indigo-600' : 'text-green-600 hidden'}`} />
              {isRunning ? uiText('auto.pages.118') : uiText('auto.pages.119')}
            </h3>
            <div className="space-y-2 font-mono text-sm">
              {events.map((evt, idx) => (
                <div key={idx} className="flex items-start space-x-2 text-gray-600 dark:text-gray-400">
                  <span className="text-gray-400">[{new Date(evt.receivedAt ?? Date.now()).toLocaleTimeString()}]</span>
                  {evt.type === 'stage_start' && <Badge variant="info">{uiText('auto.pages.120')}</Badge>}
                  <span>{evt.message || `${evt.stage} ${evt.type}`}</span>
                </div>
              ))}
              <div ref={eventsEndRef} />
            </div>
          </div>

          {finalReport && (
            <div className="mt-8 pt-6 border-t border-gray-200 dark:border-gray-700">
              <h3 className="text-lg font-semibold text-gray-900 dark:text-white flex items-center mb-4">
                <CheckCircle2 className="w-5 h-5 mr-2 text-green-600" />
                {uiText('auto.pages.121')}
              </h3>
              <div className="prose prose-sm sm:prose-base dark:prose-invert max-w-none">
                <GfmMarkdown content={finalReport} />
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
