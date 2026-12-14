import { BellRing } from 'lucide-react';
import type { HoldingsOverview } from '../../hooks/useHoldingsOverview';
import { Button } from '../common/Button';
import { cn } from '../../utils/cn';
import { uiText } from '../../i18n/translate';

export interface HoldingAlertBannerProps {
  overview: HoldingsOverview;
  className?: string;
}

function timeText(raw: string | null | undefined): string {
  if (!raw) return '';
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
}

/**
 * 持仓阈值触发横幅：只展示「上次查看之后」的新触发，点「知道了」写入本地时间戳。
 * 不依赖后端已读字段，也不用 notifications 轮询，避免额外接口与跨端迁移。
 */
export function HoldingAlertBanner({ overview, className }: HoldingAlertBannerProps) {
  const { triggers, unreadAlertCount, markAlertsRead } = overview;
  if (unreadAlertCount === 0) return null;
  const latest = triggers.slice(0, 3);

  return (
    <div
      role="status"
      aria-live="polite"
      className={cn(
        'flex flex-wrap items-start gap-x-3 gap-y-1.5 rounded-t-xl border-b border-danger/30 bg-danger/10 px-3 py-2',
        className,
      )}
    >
      <span className="flex items-center gap-1 text-xs font-semibold text-danger">
        <BellRing className="h-3.5 w-3.5" />
        {uiText('auto.components.2700')}
        <span className="rounded bg-danger/20 px-1 font-mono text-caption">{unreadAlertCount} {uiText('auto.components.2701')}</span>
      </span>
      <ul className="min-w-0 flex-1 space-y-0.5 text-labelToken text-secondary-text">
        {latest.map((item) => (
          <li key={item.id} className="truncate">
            <span className="font-mono text-caption text-muted-text">{timeText(item.triggeredAt)}</span>{' '}
            <span className="text-foreground">{item.reason || `${item.target} 触发阈值`}</span>
          </li>
        ))}
      </ul>
      <Button variant="ghost" size="xsm" onClick={markAlertsRead} title={uiText('auto.components.2702')}>
        {uiText('auto.components.31')}
      </Button>
    </div>
  );
}
