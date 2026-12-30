import type React from 'react';
import { useCallback, useMemo, useRef, useState } from 'react';
import useSWR from 'swr';
import { RefreshCw, Rocket, Volume2, VolumeX } from 'lucide-react';
import { newStocksApi } from '../api/newStocks';
import type { ParsedApiError } from '../api/error';
import { getParsedApiError } from '../api/error';
import {
  ApiErrorAlert,
  AppPage,
  Button,
  EmptyState,
  Input,
  Loading,
  PageHeader,
  SectionCard,
  Select,
  StatCard,
  Tooltip,
  notification,
} from '../components/common';
import { NewStockNoticeBanner } from '../components/ipo/NewStockNoticeBanner';
import { NewStockReviewDrawer } from '../components/ipo/NewStockReviewDrawer';
import { NewStockStatsCards } from '../components/ipo/NewStockStatsCards';
import { NewStockTable } from '../components/ipo/NewStockTable';
import { useNewStockAlerts } from '../hooks/useNewStockAlerts';
import { useIpoStore } from '../stores/ipoStore';
import type { NewStockItem, NewStockReviewDecision, NewStockStatusFilter } from '../types/newStocks';
import { uiText } from '../i18n/translate';

const STATUS_OPTIONS = [
  { value: 'all', label: '全部' },
  { value: 'in_window', label: '无涨跌幅期内' },
  { value: 'regular', label: '已转正' },
  { value: 'review', label: '待复核' },
];

/** 刷新识别后的列表轮询节奏 */
const REFRESH_POLL_INTERVAL_MS = 2000;
const REFRESH_POLL_TIMEOUT_MS = 30000;

const sleep = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

const NewStockPage: React.FC<{ embedded?: boolean }> = ({ embedded = false }) => {
  const [statusFilter, setStatusFilter] = useState<NewStockStatusFilter>('all');
  const [keyword, setKeyword] = useState('');
  const [highlightCode, setHighlightCode] = useState<string | null>(null);
  const [activeItem, setActiveItem] = useState<NewStockItem | null>(null);
  const [reviewSubmitting, setReviewSubmitting] = useState(false);
  const [reviewError, setReviewError] = useState<ParsedApiError | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshStage, setRefreshStage] = useState('');
  const [refreshError, setRefreshError] = useState<ParsedApiError | null>(null);
  const [bannerDismissed, setBannerDismissed] = useState(false);
  const baselineUpdatedAtRef = useRef<string | null>(null);

  const { notices } = useNewStockAlerts();
  const soundEnabled = useIpoStore((state) => state.soundEnabled);
  const setPref = useIpoStore((state) => state.setPref);

  const {
    data: listData,
    error: listError,
    isLoading: listLoading,
    mutate: mutateList,
  } = useSWR(
    ['new-stocks-list', statusFilter],
    () => newStocksApi.list({ status: statusFilter, limit: 200 }),
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );

  const { data: statsData, error: statsError, mutate: mutateStats } = useSWR(
    'new-stocks-stats',
    () => newStocksApi.stats(),
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );

  const items = useMemo(() => listData?.items ?? [], [listData]);
  const stats = statsData ?? null;
  const suggestions = stats?.suggestions ?? [];
  const inWindowCount = useMemo(
    () => items.filter((item) => item.state === 'in_window').length,
    [items],
  );

  const filteredItems = useMemo(() => {
    const key = keyword.trim().toLowerCase();
    if (!key) return items;
    return items.filter(
      (item) => item.code.toLowerCase().includes(key) || item.name.toLowerCase().includes(key),
    );
  }, [items, keyword]);

  /** 刷新识别：调用 refresh()，并轮询列表直到 updatedAt 变化或超时 */
  const handleRefresh = useCallback(async () => {
    if (refreshing) return;
    setRefreshing(true);
    setRefreshError(null);
    setRefreshStage('正在扫描新股清单…');
    baselineUpdatedAtRef.current = listData?.updatedAt ?? null;
    try {
      const result = await newStocksApi.refresh();
      setRefreshStage(`已扫描 ${result.scanned} 只 · 更新 ${result.upserted} 条，正在校验多源…`);
      const deadline = Date.now() + REFRESH_POLL_TIMEOUT_MS;
      let synced = false;
      while (!synced && Date.now() < deadline) {
        await sleep(REFRESH_POLL_INTERVAL_MS);
        const next = await mutateList();
        if (next && next.updatedAt !== baselineUpdatedAtRef.current) {
          synced = true;
        }
      }
      setRefreshStage(synced ? '识别结果已更新' : '识别已发起，稍后自动同步');
      await mutateStats();
      notification.success({
        message: '新股识别已完成',
        description: `交易日 ${result.tradingDate} · 冲突 ${result.conflicts} 条`,
      });
    } catch (error) {
      setRefreshError(getParsedApiError(error));
    } finally {
      setRefreshing(false);
      setRefreshStage('');
    }
  }, [listData?.updatedAt, mutateList, mutateStats, refreshing]);

  /** 提醒条定位到对应列表行 */
  const handleLocate = useCallback((code: string) => {
    setHighlightCode(code);
    const target = document.getElementById(`new-stock-row-${code}`);
    target?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    window.setTimeout(() => setHighlightCode(null), 3000);
  }, []);

  const handleOpenReview = useCallback((item: NewStockItem) => {
    setReviewError(null);
    setActiveItem(item);
  }, []);

  const handleReviewSubmit = useCallback(async (
    decision: NewStockReviewDecision,
    listingDate?: string,
    note?: string,
  ) => {
    if (!activeItem) return;
    setReviewSubmitting(true);
    setReviewError(null);
    try {
      const updated = await newStocksApi.review(activeItem.code, { decision, listingDate, note });
      await mutateList();
      await mutateStats();
      setActiveItem(null);
      notification.success({
        message: '复核结果已保存',
        description: `${updated.name}（${updated.code}）`,
      });
    } catch (error) {
      setReviewError(getParsedApiError(error));
    } finally {
      setReviewSubmitting(false);
    }
  }, [activeItem, mutateList, mutateStats]);

  return (
    <AppPage className="space-y-3" embedded={embedded}>
      <PageHeader
        compact={embedded}
        title={uiText('auto.components.579')}
        description={uiText('auto.pages.228')}
        actions={(
          <>
            <Tooltip content={soundEnabled ? '关闭新股提示音' : '开启新股提示音'}>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setPref({ soundEnabled: !soundEnabled })}
                aria-label={soundEnabled ? '关闭新股提示音' : '开启新股提示音'}
              >
                {soundEnabled ? <Volume2 className="h-4 w-4" /> : <VolumeX className="h-4 w-4" />}
                <span>{soundEnabled ? '提示音开' : '提示音关'}</span>
              </Button>
            </Tooltip>
            <Button
              variant="primary"
              size="sm"
              isLoading={refreshing}
              loadingText={refreshStage || '识别中…'}
              onClick={() => void handleRefresh()}
            >
              <RefreshCw className="h-4 w-4" />
              刷新识别
            </Button>
          </>
        )}
      />

      {refreshError ? (
        <ApiErrorAlert error={refreshError} onDismiss={() => setRefreshError(null)} />
      ) : null}
      {listError ? <ApiErrorAlert error={getParsedApiError(listError)} /> : null}
      {statsError ? <ApiErrorAlert error={getParsedApiError(statsError)} /> : null}

      <NewStockStatsCards
        stats={stats}
        inWindowCount={inWindowCount}
      />

      {!bannerDismissed ? (
        <NewStockNoticeBanner
          notices={notices}
          onLocate={handleLocate}
          onDismiss={() => setBannerDismissed(true)}
        />
      ) : null}

      <SectionCard
        title={uiText('auto.components.584')}
        subtitle="New Stock List"
        actions={(
          <div className="flex flex-wrap items-end gap-3">
            <Select
              label="状态"
              className="w-36"
              value={statusFilter}
              onChange={(value) => setStatusFilter(value as NewStockStatusFilter)}
              options={STATUS_OPTIONS}
            />
            <Input
              label="关键字"
              className="w-44"
              value={keyword}
              placeholder="代码或名称"
              onChange={(event) => setKeyword(event.target.value)}
            />
          </div>
        )}
      >
        {listData?.updatedAt ? (
          <p className="mb-3 text-xs text-muted-text">{uiText('auto.pages.229')}{listData.updatedAt}</p>
        ) : null}

        {listLoading && !listData ? (
          <Loading label={uiText('auto.pages.230')} />
        ) : items.length === 0 ? (
          <EmptyState
            icon={<Rocket className="h-6 w-6" />}
            title={uiText('auto.pages.231')}
            description={uiText('auto.pages.232')}
          />
        ) : filteredItems.length === 0 ? (
          <EmptyState
            title={uiText('auto.pages.233')}
            description={uiText('auto.pages.234')}
          />
        ) : (
          <NewStockTable
            items={filteredItems}
            onReview={handleOpenReview}
            highlightCode={highlightCode}
          />
        )}
      </SectionCard>

      <SectionCard title={uiText('auto.pages.235')} subtitle="Accuracy">
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <StatCard label={uiText('auto.components.581')} tone="success" value={stats?.verified ?? 0} />
          <StatCard label={uiText('auto.components.582')} tone="danger" value={stats?.conflicts ?? 0} />
          <StatCard label={uiText('auto.components.583')} tone="warning" value={stats?.unverified ?? 0} />
          <StatCard label={uiText('auto.pages.236')} tone="primary" value={stats?.corrected ?? 0} />
        </div>
        <div className="mt-4">
          <h3 className="text-sm font-semibold text-foreground">{uiText('auto.pages.237')}</h3>
          {suggestions.length > 0 ? (
            <ul className="mt-2 space-y-1.5">
              {suggestions.map((suggestion, index) => (
                <li key={index} className="text-sm text-muted-text">· {suggestion}</li>
              ))}
            </ul>
          ) : (
            <p className="mt-2 text-sm text-muted-text">{uiText('auto.pages.238')}</p>
          )}
        </div>
      </SectionCard>

      {activeItem ? (
        <NewStockReviewDrawer
          key={activeItem.code}
          item={activeItem}
          submitting={reviewSubmitting}
          error={reviewError}
          onClose={() => {
            setActiveItem(null);
            setReviewError(null);
          }}
          onSubmit={handleReviewSubmit}
        />
      ) : null}
    </AppPage>
  );
};

export default NewStockPage;
