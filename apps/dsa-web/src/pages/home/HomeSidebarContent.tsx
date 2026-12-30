import type React from 'react';
import { lazy, Suspense } from 'react';
import { ApiErrorAlert } from '../../components/common/ApiErrorAlert';
import { ErrorBoundary } from '../../components/common/ErrorBoundary';
import type { ParsedApiError } from '../../api/error';
import type { AnalysisReport, ConsoleTarget, StockBarItem, TaskInfo } from './homeTypes';

const SHOW_SIDEBAR_TASK_PANEL = false;
const StockBar = lazy(() =>
  import('../../components/history/StockBar').then((module) => ({ default: module.StockBar })));
const AuthorizationCapsule = lazy(() =>
  import('../../components/tasks').then((module) => ({ default: module.AuthorizationCapsule })));
const MembershipNotice = lazy(() =>
  import('../../components/tasks').then((module) => ({ default: module.MembershipNotice })));
const TaskPanel = lazy(() =>
  import('../../components/tasks').then((module) => ({ default: module.TaskPanel })));

export interface HomeSidebarContentProps {
  activeTasks: TaskInfo[];
  authorizationEnabled: boolean;
  deleteStockError: ParsedApiError | null;
  handleCancelTask: (taskId: string) => Promise<void>;
  handleDeleteStock: (stockCode: string) => Promise<void>;
  handleHistoryItemClick: (recordId: number) => void;
  handleImportPoolNewer: (stockCode: string) => void;
  handleReanalyzeStockBarItem: (stockCode: string, stockName: string) => void;
  handleSubmitAnalysis: (
    stockCode?: string,
    stockName?: string,
    selectionSource?: 'manual' | 'autocomplete' | 'import' | 'image',
  ) => void;
  isLoadingStockBar: boolean;
  isDeletingStock: boolean;
  items: StockBarItem[];
  onBrowseStock: (stockCode: string) => void;
  /** 「当前查看」置顶卡点击：一键回到中控台（只滚动定位，不重新拉报告） */
  onReturnConsole: () => void;
  /** 「最近查看」标题行点击：打开该股中控台 */
  onSelectRecentStock: (code: string, name?: string) => void;
  onOpenTaskRunFlow: (task: TaskInfo) => void;
  pendingConsoleTarget: ConsoleTarget | null;
  selectedReport: AnalysisReport | null;
  taskProgressByCode: Map<string, number>;
}

/**
 * Visible stock rail for the homepage. It remains a layout-level component so
 * the first screen keeps its original structure and data behavior.
 */
export const HomeSidebarContent: React.FC<HomeSidebarContentProps> = ({
  activeTasks,
  authorizationEnabled,
  deleteStockError,
  handleCancelTask,
  handleDeleteStock,
  handleHistoryItemClick,
  handleImportPoolNewer,
  handleReanalyzeStockBarItem,
  handleSubmitAnalysis,
  isLoadingStockBar,
  isDeletingStock,
  items,
  onBrowseStock,
  onReturnConsole,
  onSelectRecentStock,
  onOpenTaskRunFlow,
  pendingConsoleTarget,
  selectedReport,
  taskProgressByCode,
}) => (
  <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-hidden">
    {deleteStockError ? (
      <div className="px-2">
        <ApiErrorAlert error={deleteStockError} />
      </div>
    ) : null}
    {SHOW_SIDEBAR_TASK_PANEL ? (
      <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">任务面板加载失败</div>}>
        <Suspense fallback={null}>
          <div className="task-panel-container shrink-0">
            <TaskPanel
              tasks={activeTasks}
              authorization={authorizationEnabled ? <AuthorizationCapsule /> : undefined}
              emptyState={<MembershipNotice />}
              onOpenRunFlow={onOpenTaskRunFlow}
              onCancelTask={handleCancelTask}
            />
          </div>
        </Suspense>
      </ErrorBoundary>
    ) : null}
    <ErrorBoundary fallback={<div className="p-4 text-center text-danger text-sm">股票列表加载失败</div>}>
      <Suspense
        fallback={(
          <div
            role="status"
            aria-label="股票列表加载中"
            className="min-h-0 flex-1 animate-pulse rounded-xl border border-border/45 bg-background/25"
          />
        )}
      >
        <StockBar
          items={items}
          isLoading={isLoadingStockBar}
          selectedStockCode={selectedReport?.meta.stockCode}
          selectedRecordId={selectedReport?.meta.id}
          pendingRecordId={pendingConsoleTarget?.recordId}
          pendingStockCode={pendingConsoleTarget?.code}
          onItemClick={handleHistoryItemClick}
          onDeleteStock={handleDeleteStock}
          onReanalyzeStock={handleReanalyzeStockBarItem}
          onAddStock={(code, name, source) => handleSubmitAnalysis(code, name ?? '', source ?? 'manual')}
          onOpenStockConsole={onBrowseStock}
          onReturnConsole={onReturnConsole}
          onSelectRecentStock={onSelectRecentStock}
          onImportPoolNewer={handleImportPoolNewer}
          taskProgressByCode={taskProgressByCode}
          isDeleting={isDeletingStock}
          className="flex-1 overflow-hidden min-h-0"
        />
      </Suspense>
    </ErrorBoundary>
  </div>
);
