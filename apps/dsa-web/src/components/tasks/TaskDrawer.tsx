import React, { useEffect } from 'react';
import { motion, AnimatePresence } from 'motion/react';
import { X, RefreshCw, Layers, CheckCircle2 } from 'lucide-react';
import type { TaskInfo } from '../../types/analysis';
import { TaskPanel } from './TaskPanel';
import { AuthorizationCapsule } from './AuthorizationCapsule';
import { MembershipNotice } from './MembershipNotice';

interface TaskDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  tasks: TaskInfo[];
  onOpenRunFlow?: (task: TaskInfo) => void;
  onCancelTask?: (taskId: string) => void;
  onRefreshTasks?: () => void;
}

export const TaskDrawer: React.FC<TaskDrawerProps> = ({
  isOpen,
  onClose,
  tasks,
  onOpenRunFlow,
  onCancelTask,
  onRefreshTasks,
}) => {


  // ESC 键关闭
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && isOpen) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  const activeTasks = tasks.filter(
    (item) => item.status === 'pending' || item.status === 'processing' || item.status === 'cancel_requested'
  );
  const completedTasks = tasks.filter(
    (item) => item.status === 'completed' || item.status === 'failed' || item.status === 'cancelled'
  );

  return (
    <AnimatePresence>
      {isOpen && (
        <div className="fixed inset-0 z-50 overflow-hidden">
          {/* 背景遮罩 */}
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            onClick={onClose}
            className="absolute inset-0 bg-black/50 backdrop-blur-sm transition-opacity"
            aria-hidden="true"
          />

          <div className="fixed inset-y-0 right-0 max-w-full flex pl-10">
            <motion.div
              initial={{ x: '100%' }}
              animate={{ x: 0 }}
              exit={{ x: '100%' }}
              transition={{ type: 'spring', damping: 28, stiffness: 300 }}
              className="w-screen max-w-md bg-card/95 backdrop-blur-xl border-l border-border/40 shadow-2xl flex flex-col"
            >
              {/* 头部 */}
              <div className="px-4 py-3.5 border-b border-border/30 flex items-center justify-between bg-surface/40">
                <div className="flex items-center gap-2">
                  <div className="p-1.5 rounded-lg bg-primary/10 text-primary">
                    <Layers className="w-4 h-4" />
                  </div>
                  <div>
                    <h2 className="text-sm font-bold text-foreground">任务控制面板</h2>
                    <p className="text-[11px] text-muted-text">
                      {activeTasks.length > 0
                        ? `${activeTasks.length} 个任务运行处理中`
                        : '暂无进行中的分析任务'}
                    </p>
                  </div>
                </div>

                <div className="flex items-center gap-1.5">
                  {onRefreshTasks && (
                    <button
                      type="button"
                      onClick={onRefreshTasks}
                      aria-label="刷新任务"
                      className="p-1.5 rounded-lg text-muted-text hover:text-foreground hover:bg-surface transition-colors"
                    >
                      <RefreshCw className="w-4 h-4" />
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={onClose}
                    aria-label="关闭面板"
                    className="p-1.5 rounded-lg text-muted-text hover:text-foreground hover:bg-surface transition-colors"
                  >
                    <X className="w-4 h-4" />
                  </button>
                </div>
              </div>

              {/* 内容滚动区 */}
              <div className="flex-1 overflow-y-auto p-4 space-y-4">
                <AuthorizationCapsule />

                {activeTasks.length > 0 ? (
                  <div>
                    <div className="flex items-center justify-between mb-2">
                      <span className="text-xs font-semibold text-foreground flex items-center gap-1.5">
                        <span className="w-2 h-2 rounded-full bg-cyan animate-pulse" />
                        当前活跃任务 ({activeTasks.length})
                      </span>
                    </div>
                    <TaskPanel
                      tasks={tasks}
                      visible={true}
                      onOpenRunFlow={onOpenRunFlow}
                      onCancelTask={onCancelTask}
                    />
                  </div>
                ) : (
                  <div className="p-8 text-center rounded-2xl border border-dashed border-border/40 bg-surface/20 flex flex-col items-center justify-center gap-2.5">
                    <div className="w-10 h-10 rounded-full bg-emerald-500/10 text-emerald-400 flex items-center justify-center">
                      <CheckCircle2 className="w-5 h-5" />
                    </div>
                    <span className="text-xs font-bold text-foreground">队列处于空闲就绪状态</span>
                    <p className="text-[11px] text-muted-text max-w-xs leading-relaxed">
                      可在上方天气雷达精选池、个股栏或搜索栏中选择股票点击“加入分析”，系统将自动在此实时排队并推演生成量化与 AI 研判。
                    </p>
                    <MembershipNotice fallbackText="" />
                  </div>
                )}

                {/* 历史任务列表概览 */}
                {completedTasks.length > 0 && (
                  <div className="pt-2 border-t border-border/20">
                    <span className="text-xs font-semibold text-muted-text mb-2 block">
                      最近已结束任务 ({completedTasks.slice(0, 5).length})
                    </span>
                    <div className="space-y-1.5">
                      {completedTasks.slice(0, 5).map((task) => (
                        <div
                          key={task.taskId}
                          className="flex items-center justify-between p-2 rounded-xl bg-surface/30 border border-border/20 text-xs"
                        >
                          <div className="flex items-center gap-2 min-w-0">
                            <span className="font-medium text-foreground truncate">{task.stockName || task.stockCode}</span>
                            <span className="text-[10px] text-muted-text font-mono">{task.stockCode}</span>
                          </div>
                          <span
                            className={`text-[10px] px-1.5 py-0.5 rounded font-medium border ${
                              task.status === 'completed'
                                ? 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20'
                                : 'bg-muted/30 text-muted-text border-border/30'
                            }`}
                          >
                            {task.status === 'completed' ? '已完成' : task.status === 'cancelled' ? '已取消' : '失败'}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              {/* 底部操作条 */}
              <div className="p-3 border-t border-border/30 bg-surface/40 flex items-center justify-between text-xs text-muted-text">
                <span className="text-[11px]">任务自动与调度器保持 3s 实时心跳同步</span>
                <button
                  type="button"
                  onClick={onClose}
                  className="px-3 py-1 rounded-lg bg-surface border border-border/40 text-foreground hover:bg-hover transition-colors font-medium text-xs"
                >
                  关闭
                </button>
              </div>
            </motion.div>
          </div>
        </div>
      )}
    </AnimatePresence>
  );
};

export default TaskDrawer;
