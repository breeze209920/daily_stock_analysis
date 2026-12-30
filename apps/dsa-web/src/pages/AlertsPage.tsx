import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { BellRing } from 'lucide-react';
import { alertsApi } from '../api/alerts';
import type { ParsedApiError } from '../api/error';
import { getParsedApiError } from '../api/error';
import { AlertRuleForm } from '../components/alerts/AlertRuleForm';
import {
  AlertRuleList,
  type AlertRuleBusyState,
  type AlertRuleEnabledFilter,
  type AlertTypeFilter,
} from '../components/alerts/AlertRuleList';
import { AlertTriggerHistory } from '../components/alerts/AlertTriggerHistory';
import { ApiErrorAlert, AppPage, Card, Drawer, EmptyState, InlineAlert, Loading, PageHeader } from '../components/common';
import { KLineViewButton } from '../components/charts/KLineViewButton';
import type {
  AlertNotificationItem,
  AlertRuleCreateRequest,
  AlertRuleItem,
  AlertRuleTestResponse,
  AlertTriggerItem,
  AlertType,
} from '../types/alerts';
import { formatDateTime } from '../utils/format';
import { uiText } from '../i18n/translate';

const PAGE_SIZE = 20;

function enabledFilterToQuery(value: AlertRuleEnabledFilter): boolean | undefined {
  if (value === 'enabled') return true;
  if (value === 'disabled') return false;
  return undefined;
}

function alertTypeFilterToQuery(value: AlertTypeFilter): AlertType | undefined {
  return value === 'all' ? undefined : value;
}

function testVariant(result: AlertRuleTestResponse): 'success' | 'warning' | 'danger' {
  if (result.status === 'evaluation_error') return 'danger';
  return result.triggered ? 'success' : 'warning';
}

function renderTestResultMessage(result: AlertRuleTestResponse): React.ReactNode {
  const targetResults = result.targetResults ?? [];
  return (
    <div className="space-y-2">
      <div>
        {result.message}
        {' ' + uiText('auto.pages.122')}
        {result.status}
        {' ' + uiText('auto.pages.123')}
        {result.triggered ? uiText('auto.pages.124') : uiText('auto.pages.125')}
        {' ' + uiText('auto.pages.126')}
        {result.observedValue == null ? '--' : String(result.observedValue)}
      </div>
      {result.evaluatedCount != null && result.evaluatedCount > 1 ? (
        <div className="text-xs">
          {uiText('auto.components.2220')} {result.evaluatedCount} {uiText('auto.pages.127')} {result.triggeredCount ?? 0} {uiText('auto.pages.128')} {result.degradedCount ?? 0} {uiText('auto.pages.129')} {result.skippedCount ?? 0}
        </div>
      ) : null}
      {targetResults.length > 1 ? (
        <div className="grid gap-1 text-xs">
          {targetResults.slice(0, 20).map((item) => (
            <div key={`${item.target}-${item.status}`} className="flex flex-wrap justify-between gap-2">
              <span>{item.displayTarget ?? item.target}</span>
              <span>
                {item.status}
                {item.recordStatus ? ` / ${item.recordStatus}` : ''}
              </span>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

const notificationChannelLabel: Record<string, string> = {
  __cooldown__: '业务冷却',
  __cooldown_read_failed__: '冷却读取失败',
  __noise_suppressed__: '通知降噪',
  __no_channel__: '无可用渠道',
  __dispatch__: '通知调度',
  __context__: '会话渠道',
};

function formatNotificationChannel(channel: string): string {
  return notificationChannelLabel[channel] ?? channel;
}

function formatNullable(value?: string | number | null): string {
  if (value === null || value === undefined || value === '') return '--';
  return String(value);
}

function formatNotificationStatus(notification: AlertNotificationItem): string {
  if (notification.success) return '成功';
  if (notification.errorCode === 'cooldown_active') return '冷却抑制';
  if (notification.errorCode === 'cooldown_read_failed') return '冷却读取失败';
  if (notification.errorCode === 'noise_suppressed') return '降噪抑制';
  if (notification.errorCode === 'no_channel') return '无渠道';
  return '失败';
}

interface NotificationRowsProps {
  items: AlertNotificationItem[];
  dense?: boolean;
}

/** 通知尝试记录表格行（主卡片与触发历史抽屉共用，保证展示口径一致） */
function NotificationRows({ items, dense = false }: NotificationRowsProps) {
  return (
    <div className={dense ? 'overflow-x-auto' : 'overflow-x-auto'}>
      <table className={`w-full min-w-[680px] text-left text-sm ${dense ? 'text-xs' : ''}`}>
        <thead className="border-b border-border/60 text-xs uppercase text-muted-text">
          <tr>
            <th className="px-3 py-2 font-medium">{uiText('auto.pages.130')}</th>
            <th className="px-3 py-2 font-medium">{uiText('auto.components.15')}</th>
            <th className="px-3 py-2 font-medium">{uiText('auto.pages.131')}</th>
            <th className="px-3 py-2 font-medium">{uiText('auto.pages.132')}</th>
            <th className="px-3 py-2 font-medium">{uiText('auto.components.766')}</th>
            <th className="px-3 py-2 font-medium">{uiText('auto.pages.133')}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border/40">
          {items.map((notification) => (
            <tr key={notification.id}>
              <td className="px-3 py-3">{formatNotificationChannel(notification.channel)}</td>
              <td className="px-3 py-3">{formatNotificationStatus(notification)}</td>
              <td className="px-3 py-3">{notification.errorCode ?? '--'}</td>
              <td className="px-3 py-3">{notification.latencyMs == null ? '--' : `${notification.latencyMs}ms`}</td>
              <td className="px-3 py-3">{formatDateTime(notification.createdAt)}</td>
              <td className="px-3 py-3">{notification.diagnostics ?? '--'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const AlertsPage: React.FC<{ embedded?: boolean }> = ({ embedded = false }) => {
  useEffect(() => {
    document.title = '告警中心 - DSA';
  }, []);

  const [rules, setRules] = useState<AlertRuleItem[]>([]);
  const [rulesTotal, setRulesTotal] = useState(0);
  const [rulesPage, setRulesPage] = useState(1);
  const [enabledFilter, setEnabledFilter] = useState<AlertRuleEnabledFilter>('all');
  const [alertTypeFilter, setAlertTypeFilter] = useState<AlertTypeFilter>('all');
  const [rulesLoading, setRulesLoading] = useState(false);
  const [rulesError, setRulesError] = useState<ParsedApiError | null>(null);
  const [rulesLoaded, setRulesLoaded] = useState(false);

  const [triggers, setTriggers] = useState<AlertTriggerItem[]>([]);
  const [triggersLoading, setTriggersLoading] = useState(false);
  const [triggersError, setTriggersError] = useState<ParsedApiError | null>(null);

  const [notifications, setNotifications] = useState<AlertNotificationItem[]>([]);
  const [notificationsLoading, setNotificationsLoading] = useState(false);
  const [notificationsError, setNotificationsError] = useState<ParsedApiError | null>(null);

  // 触发历史 → 通知明细抽屉
  const [notificationDrawer, setNotificationDrawer] = useState<{
    trigger: AlertTriggerItem;
    items: AlertNotificationItem[];
    loading: boolean;
    error: string | null;
  } | null>(null);

  const [createLoading, setCreateLoading] = useState(false);
  const [createError, setCreateError] = useState<ParsedApiError | null>(null);
  const [createSuccess, setCreateSuccess] = useState<string | null>(null);
  const [busyRule, setBusyRule] = useState<AlertRuleBusyState | null>(null);
  const [testResult, setTestResult] = useState<AlertRuleTestResponse | null>(null);
  const rulesRequestIdRef = useRef(0);

  const loadRules = useCallback(async (pageOverride?: number) => {
    const requestId = rulesRequestIdRef.current + 1;
    rulesRequestIdRef.current = requestId;
    const isLatestRequest = () => rulesRequestIdRef.current === requestId;
    const requestedPage = pageOverride ?? rulesPage;
    const baseQuery = {
      enabled: enabledFilterToQuery(enabledFilter),
      alertType: alertTypeFilterToQuery(alertTypeFilter),
      pageSize: PAGE_SIZE,
    };
    setRulesLoading(true);
    try {
      let response = await alertsApi.listRules({ ...baseQuery, page: requestedPage });
      if (!isLatestRequest()) return null;
      const lastPage = Math.max(1, Math.ceil(response.total / PAGE_SIZE));
      if (response.items.length === 0 && response.total > 0 && requestedPage > lastPage) {
        setRulesPage(lastPage);
        response = await alertsApi.listRules({ ...baseQuery, page: lastPage });
        if (!isLatestRequest()) return null;
      } else if (pageOverride !== undefined && pageOverride !== rulesPage) {
        setRulesPage(pageOverride);
      }
      setRules(response.items);
      setRulesTotal(response.total);
      setRulesError(null);
      setRulesLoaded(true);
      return response;
    } catch (error) {
      if (!isLatestRequest()) return null;
      setRulesError(getParsedApiError(error));
      return null;
    } finally {
      if (isLatestRequest()) {
        setRulesLoading(false);
      }
    }
  }, [alertTypeFilter, enabledFilter, rulesPage]);

  const loadTriggers = useCallback(async () => {
    setTriggersLoading(true);
    try {
      const response = await alertsApi.listTriggers({ page: 1, pageSize: PAGE_SIZE });
      setTriggers(response.items);
      setTriggersError(null);
    } catch (error) {
      setTriggersError(getParsedApiError(error));
    } finally {
      setTriggersLoading(false);
    }
  }, []);

  const handleViewTriggerNotifications = useCallback(async (trigger: AlertTriggerItem) => {
    setNotificationDrawer({ trigger, items: [], loading: true, error: null });
    try {
      const response = await alertsApi.listNotifications({ triggerId: trigger.id, pageSize: 20 });
      setNotificationDrawer((prev) =>
        prev && prev.trigger.id === trigger.id ? { ...prev, items: response.items, loading: false } : prev
      );
    } catch (error) {
      setNotificationDrawer((prev) =>
        prev && prev.trigger.id === trigger.id
          ? { ...prev, loading: false, error: getParsedApiError(error).message }
          : prev
      );
    }
  }, []);

  const loadNotifications = useCallback(async () => {
    setNotificationsLoading(true);
    try {
      const response = await alertsApi.listNotifications({ page: 1, pageSize: PAGE_SIZE });
      setNotifications(response.items);
      setNotificationsError(null);
    } catch (error) {
      setNotificationsError(getParsedApiError(error));
    } finally {
      setNotificationsLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadRules();
  }, [loadRules]);

  useEffect(() => {
    if (!rulesLoaded) return;
    void loadTriggers();
    void loadNotifications();
  }, [loadNotifications, loadTriggers, rulesLoaded]);

  const handleCreateRule = async (payload: AlertRuleCreateRequest) => {
    setCreateLoading(true);
    setCreateError(null);
    setCreateSuccess(null);
    try {
      const created = await alertsApi.createRule(payload);
      setCreateSuccess(`已创建告警规则「${created.name}」`);
      await loadRules(1);
      return true;
    } catch (error) {
      setCreateError(getParsedApiError(error));
      return false;
    } finally {
      setCreateLoading(false);
    }
  };

  const handleToggleEnabled = async (rule: AlertRuleItem) => {
    setBusyRule({ id: rule.id, action: 'toggle' });
    try {
      if (rule.enabled) {
        await alertsApi.disableRule(rule.id);
      } else {
        await alertsApi.enableRule(rule.id);
      }
      await loadRules();
    } catch (error) {
      setRulesError(getParsedApiError(error));
    } finally {
      setBusyRule(null);
    }
  };

  const handleDeleteRule = async (rule: AlertRuleItem) => {
    setBusyRule({ id: rule.id, action: 'delete' });
    try {
      await alertsApi.deleteRule(rule.id);
      await loadRules();
    } catch (error) {
      setRulesError(getParsedApiError(error));
    } finally {
      setBusyRule(null);
    }
  };

  const handleTestRule = async (rule: AlertRuleItem) => {
    setBusyRule({ id: rule.id, action: 'test' });
    setTestResult(null);
    try {
      const result = await alertsApi.testRule(rule.id);
      setTestResult(result);
    } catch (error) {
      setRulesError(getParsedApiError(error));
    } finally {
      setBusyRule(null);
    }
  };

  return (
    <AppPage className="space-y-3" embedded={embedded}>
      <PageHeader
        compact={embedded}
        title={uiText('auto.pages.134')}
        description={uiText('auto.pages.135')}
      />

      {createError ? <ApiErrorAlert error={createError} onDismiss={() => setCreateError(null)} /> : null}
      {createSuccess ? (
        <InlineAlert
          title={uiText('auto.pages.136')}
          message={createSuccess}
          variant="success"
          action={(
            <button type="button" className="text-sm underline" onClick={() => setCreateSuccess(null)}>
              关闭
            </button>
          )}
        />
      ) : null}
      {rulesError ? <ApiErrorAlert error={rulesError} onDismiss={() => setRulesError(null)} /> : null}

      {/* 移动端把规则列表排在新建表单之前（手机上优先看到已有规则，较长表单后置）；
          xl 及以上仍为 左表单 / 右列表 */}
      <div className="grid items-stretch gap-4 sm:gap-5 xl:grid-cols-[380px_minmax(0,1fr)]">
        <div className="order-2 xl:order-1">
          <AlertRuleForm onSubmit={handleCreateRule} isSubmitting={createLoading} />
        </div>
        <div className="order-1 flex h-full min-h-0 flex-col gap-4 xl:order-2">
          <AlertRuleList
            className="flex h-full min-h-0 flex-col"
            rules={rules}
            total={rulesTotal}
            page={rulesPage}
            pageSize={PAGE_SIZE}
            isLoading={rulesLoading}
            enabledFilter={enabledFilter}
            alertTypeFilter={alertTypeFilter}
            onEnabledFilterChange={(value) => {
              setEnabledFilter(value);
              setRulesPage(1);
            }}
            onAlertTypeFilterChange={(value) => {
              setAlertTypeFilter(value);
              setRulesPage(1);
            }}
            onPageChange={setRulesPage}
            onToggleEnabled={(rule) => void handleToggleEnabled(rule)}
            onDelete={(rule) => void handleDeleteRule(rule)}
            onTest={(rule) => void handleTestRule(rule)}
            busyRule={busyRule}
          />
          {testResult ? (
            <InlineAlert
              title={uiText('auto.pages.137')}
              variant={testVariant(testResult)}
              message={renderTestResultMessage(testResult)}
            />
          ) : null}
        </div>
      </div>

      {triggersError ? <ApiErrorAlert error={triggersError} onDismiss={() => setTriggersError(null)} /> : null}
      <AlertTriggerHistory
        triggers={triggers}
        isLoading={triggersLoading}
        onViewNotifications={handleViewTriggerNotifications}
      />

      {notificationsError ? <ApiErrorAlert error={notificationsError} onDismiss={() => setNotificationsError(null)} /> : null}
      <Card title={uiText('auto.pages.138')} subtitle={uiText('auto.pages.139')} variant="bordered" padding="md">
        {notificationsLoading ? <Loading label={uiText('auto.pages.140')} /> : null}
        {!notificationsLoading && notifications.length === 0 ? (
          <EmptyState
            icon={<BellRing className="h-6 w-6" />}
            title={uiText('auto.pages.141')}
            description={uiText('auto.pages.142')}
          />
        ) : null}
        {!notificationsLoading && notifications.length > 0 ? (
          <NotificationRows items={notifications} />
        ) : null}
      </Card>

      {/* 触发历史 → 通知明细抽屉 */}
      <Drawer
        isOpen={!!notificationDrawer}
        onClose={() => setNotificationDrawer(null)}
        title={
          notificationDrawer
            ? `通知明细 · ${notificationDrawer.trigger.target}（触发 #${notificationDrawer.trigger.id}）`
            : uiText('auto.pages.681')
        }
      >
        {notificationDrawer ? (
          <div className="space-y-4">
            <div className="rounded-xl border border-border/50 bg-surface/40 p-3 text-xs text-secondary-text">
              <div className="flex items-center justify-between gap-2">
                <span>
                  {uiText('auto.pages.143')} {formatDateTime(notificationDrawer.trigger.triggeredAt)} {uiText('auto.pages.144')}{' '}
                  {notificationDrawer.trigger.status} {uiText('auto.pages.145')}{' '}
                  {formatNullable(notificationDrawer.trigger.observedValue)}
                </span>
                <KLineViewButton code={notificationDrawer.trigger.target} showName />
              </div>
              {notificationDrawer.trigger.reason ? (
                <div className="mt-1.5 text-muted-text">{notificationDrawer.trigger.reason}</div>
              ) : null}
            </div>
            {notificationDrawer.loading ? (
              <Loading label={uiText('auto.pages.146')} />
            ) : notificationDrawer.error ? (
              <div className="text-sm text-red-500">{notificationDrawer.error}</div>
            ) : notificationDrawer.items.length === 0 ? (
              <EmptyState
                icon={<BellRing className="h-6 w-6" />}
                title={uiText('auto.pages.147')}
                description={uiText('auto.pages.148')}
              />
            ) : (
              <NotificationRows items={notificationDrawer.items} dense />
            )}
          </div>
        ) : null}
      </Drawer>
    </AppPage>
  );
};

export default AlertsPage;
