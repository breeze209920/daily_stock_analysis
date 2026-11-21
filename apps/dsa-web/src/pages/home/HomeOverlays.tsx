import React, { lazy, Suspense, useEffect, useState, type ComponentProps } from 'react';
import { Drawer } from '../../components/common/Drawer';
import type { useUiLanguage } from '../../contexts/UiLanguageContext';
import type { AnalysisReport, ReportLanguage, TaskInfo } from '../../types/analysis';
import type { RunFlowSnapshotSource } from '../../types/runFlow';
import { ReportMarkdownDrawer } from './lazyHomePanels';

type Translate = ReturnType<typeof useUiLanguage>['t'];

const RunFlowPanel = lazy(() =>
  import('../../components/run-flow').then((m) => ({ default: m.RunFlowPanel })));
const TaskDrawer = lazy(() =>
  import('../../components/tasks').then((m) => ({ default: m.TaskDrawer })));

export type RunFlowDrawerState =
  | { open: false }
  | { open: true; source: RunFlowSnapshotSource; title: string };

type TaskDrawerProps = ComponentProps<typeof TaskDrawer>;

export interface HomeOverlaysProps {
  selectedReport: AnalysisReport | null;
  reportLanguage: ReportLanguage;
  markdownDrawerOpen: boolean;
  onCloseMarkdownDrawer: () => void;
  runFlowDrawer: RunFlowDrawerState;
  onCloseRunFlowDrawer: () => void;
  isTaskDrawerOpen: boolean;
  onCloseTaskDrawer: () => void;
  tasks: TaskInfo[];
  onOpenTaskRunFlow: TaskDrawerProps['onOpenRunFlow'];
  onCancelTask: TaskDrawerProps['onCancelTask'];
  onRefreshTasks: TaskDrawerProps['onRefreshTasks'];
  t: Translate;
}

/** Lazily mounts the task drawer on first open, then keeps it mounted. */
const TaskDrawerOverlay: React.FC<{
  isOpen: boolean;
  onClose: () => void;
  tasks: TaskInfo[];
  onOpenRunFlow: TaskDrawerProps['onOpenRunFlow'];
  onCancelTask: TaskDrawerProps['onCancelTask'];
  onRefreshTasks: TaskDrawerProps['onRefreshTasks'];
}> = ({ isOpen, ...props }) => {
  const [mounted, setMounted] = useState(isOpen);

  useEffect(() => {
    if (isOpen && !mounted) {
      setMounted(true);
    }
  }, [isOpen, mounted]);

  if (!mounted) return null;

  return (
    <Suspense fallback={null}>
      <TaskDrawer isOpen={isOpen} {...props} />
    </Suspense>
  );
};

/**
 * Secondary surfaces for the homepage. Keeping drawers and the floating T+0
 * navigator here ensures the initial workspace does not statically import the
 * heavy run-flow and task-management module graphs.
 */
export const HomeOverlays: React.FC<HomeOverlaysProps> = ({
  selectedReport,
  reportLanguage,
  markdownDrawerOpen,
  onCloseMarkdownDrawer,
  runFlowDrawer,
  onCloseRunFlowDrawer,
  isTaskDrawerOpen,
  onCloseTaskDrawer,
  tasks,
  onOpenTaskRunFlow,
  onCancelTask,
  onRefreshTasks,
  t,
}) => (
  <>
    {markdownDrawerOpen && selectedReport?.meta.id ? (
      <ReportMarkdownDrawer
        key={selectedReport.meta.id}
        recordId={selectedReport.meta.id}
        stockName={selectedReport.meta.stockName || ''}
        stockCode={selectedReport.meta.stockCode}
        reportLanguage={reportLanguage}
        onClose={onCloseMarkdownDrawer}
      />
    ) : null}

    {runFlowDrawer.open ? (
      <Drawer
        isOpen
        onClose={onCloseRunFlowDrawer}
        title={t('runFlow.drawerTitle')}
        width="max-w-[96vw]"
        zIndex={80}
      >
        <Suspense fallback={null}>
          <RunFlowPanel
            key={`${runFlowDrawer.source.type}-${runFlowDrawer.source.type === 'task' ? runFlowDrawer.source.taskId : runFlowDrawer.source.recordId}`}
            source={runFlowDrawer.source}
            title={runFlowDrawer.title}
          />
        </Suspense>
      </Drawer>
    ) : null}

    <TaskDrawerOverlay
      isOpen={isTaskDrawerOpen}
      onClose={onCloseTaskDrawer}
      tasks={tasks}
      onOpenRunFlow={onOpenTaskRunFlow}
      onCancelTask={onCancelTask}
      onRefreshTasks={onRefreshTasks}
    />

  </>
);
