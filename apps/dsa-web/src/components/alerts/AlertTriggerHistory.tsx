import type React from 'react';
import { Activity, BellRing } from 'lucide-react';
import { Badge, Button, Card, EmptyState, Loading } from '../common';
import { KLineViewButton } from '../charts/KLineViewButton';
import type { AlertTriggerItem } from '../../types/alerts';
import { formatDateTime } from '../../utils/format';
import { getMarketPhaseSummaryLabel } from '../../utils/marketPhase';
import { buildAlertAdvice, ADVICE_TONE_CLASS } from '../../utils/alertAdvice';
import { uiText } from '../../i18n/translate';

const statusLabel: Record<string, string> = {
  triggered: '已触发',
  skipped: '已跳过',
  degraded: '降级',
  failed: '失败',
};

function statusVariant(status: string): 'success' | 'warning' | 'danger' | 'default' {
  if (status === 'triggered') return 'success';
  if (status === 'skipped' || status === 'degraded') return 'warning';
  if (status === 'failed') return 'danger';
  return 'default';
}

function formatNullable(value?: string | number | null): string {
  if (value === null || value === undefined || value === '') return '--';
  return String(value);
}

function renderPhaseQuality(trigger: AlertTriggerItem): React.ReactNode {
  const phase = getMarketPhaseSummaryLabel(trigger.marketPhaseSummary, 'zh');
  const quality = trigger.analysisContextPackOverview?.dataQuality?.level;
  const limitations = trigger.analysisContextPackOverview?.dataQuality?.limitations?.slice(0, 2) ?? [];
  if (!phase && !quality && limitations.length === 0) {
    return <span className="text-xs text-muted-text">--</span>;
  }
  return (
    <div className="space-y-1">
      {phase ? <Badge variant="default">{phase.replace(uiText('auto.components.7') + ' ', '').replace(uiText('auto.components.8'), '')}</Badge> : null}
      {quality ? <div className="text-xs text-secondary-text">{uiText('auto.components.9')}{quality}</div> : null}
      {limitations.length ? (
        <div className="max-w-[180px] text-xs text-muted-text">{limitations.join('；')}</div>
      ) : null}
    </div>
  );
}

interface AlertTriggerHistoryProps {
  triggers: AlertTriggerItem[];
  isLoading?: boolean;
  /** 查看某条触发记录对应的通知尝试明细 */
  onViewNotifications?: (trigger: AlertTriggerItem) => void;
}

export const AlertTriggerHistory: React.FC<AlertTriggerHistoryProps> = ({
  triggers,
  isLoading = false,
  onViewNotifications,
}) => {
  return (
    <Card title={uiText('auto.components.10')} subtitle={uiText('auto.components.11')} variant="bordered" padding="md">
      {isLoading ? <Loading label={uiText('auto.components.12')} /> : null}
      {!isLoading && triggers.length === 0 ? (
        <EmptyState
          icon={<Activity className="h-6 w-6" />}
          title={uiText('auto.components.13')}
          description={uiText('auto.components.14')}
        />
      ) : null}
      {!isLoading && triggers.length > 0 ? (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[980px] text-left text-sm">
            <thead className="border-b border-border/60 text-xs uppercase text-muted-text">
              <tr>
                <th className="px-3 py-2 font-medium">{uiText('auto.components.15')}</th>
                <th className="px-3 py-2 font-medium">{uiText('auto.components.16')}</th>
                <th className="px-3 py-2 font-medium">{uiText('auto.components.17')}</th>
                <th className="px-3 py-2 font-medium">{uiText('auto.components.18')}</th>
                <th className="px-3 py-2 font-medium">{uiText('auto.components.19')}</th>
                <th className="px-3 py-2 font-medium">{uiText('auto.components.20')}</th>
                <th className="px-3 py-2 font-medium">{uiText('auto.components.21')}</th>
                <th className="px-3 py-2 font-medium">{uiText('auto.components.22')}</th>
                <th className="px-3 py-2 font-medium">{uiText('auto.components.23')}</th>
                <th className="px-3 py-2 font-medium">{uiText('auto.components.24')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/40">
              {triggers.map((trigger) => (
                <tr key={trigger.id} className="align-top">
                  <td className="px-3 py-3">
                    <Badge variant={statusVariant(trigger.status)}>
                      {statusLabel[trigger.status] ?? trigger.status}
                    </Badge>
                  </td>
                  <td className="px-3 py-3">{renderPhaseQuality(trigger)}</td>
                  <td className="px-3 py-3">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-secondary-text">{trigger.target}</span>
                      <KLineViewButton code={trigger.target} showName />
                    </div>
                  </td>
                  <td className="px-3 py-3 text-secondary-text">{formatNullable(trigger.observedValue)}</td>
                  <td className="px-3 py-3 text-secondary-text">{formatNullable(trigger.threshold)}</td>
                  <td className="px-3 py-3 text-secondary-text">{formatNullable(trigger.dataSource)}</td>
                  <td className="px-3 py-3 text-xs text-secondary-text">
                    {formatDateTime(trigger.dataTimestamp ?? trigger.triggeredAt)}
                  </td>
                  <td className="px-3 py-3 text-secondary-text">
                    {trigger.reason || trigger.diagnostics || '--'}
                  </td>
                  <td className="px-3 py-3">
                    {trigger.status === 'triggered' ? (() => {
                      const advice = buildAlertAdvice(trigger);
                      if (!advice) return <span className="text-xs text-muted-text">--</span>;
                      return (
                        <div className={`max-w-[260px] rounded-lg border px-2 py-1.5 text-xs leading-snug ${ADVICE_TONE_CLASS[advice.tone]}`}>
                          <span className="font-bold">{advice.action}</span>
                          <span className="opacity-90">：{advice.advice}</span>
                        </div>
                      );
                    })() : (
                      <span className="text-xs text-muted-text">--</span>
                    )}
                  </td>
                  <td className="px-3 py-3">
                    {onViewNotifications ? (
                      <Button size="xsm" variant="outline" onClick={() => onViewNotifications(trigger)}>
                        <BellRing className="mr-1 h-3 w-3" />
                        {uiText('auto.components.24')}
                      </Button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </Card>
  );
};
