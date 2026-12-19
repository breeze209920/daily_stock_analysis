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
  // 收紧为单行：正文只留最新一条，完整列表放进 tooltip；未读条数仍是唯一计数口径。
  const latest = triggers.slice(0, 5);
  const headline = latest[0];
  const fullText = latest
    .map((item) => `${timeText(item.triggeredAt)} ${item.reason || `${item.target} 触发阈值`}`)
    .join('\n');

  return (
    <div
      role="status"
      aria-live="polite"
      className={cn(
        'flex items-center gap-x-2 gap-y-1 rounded-t-xl border-b border-danger/30 bg-danger/10 px-3 py-1',
        className,
      )}
    >
      <span className="flex shrink-0 items-center gap-1 text-xs font-semibold text-danger">
        <BellRing className="h-3.5 w-3.5" />
        {uiText('auto.components.2700')}
        <span className="rounded bg-danger/20 px-1 font-mono text-caption">{unreadAlertCount} {uiText('auto.components.2701')}</span>
      </span>
      {headline ? (
        <span className="min-w-0 flex-1 truncate text-labelToken text-secondary-text"
          data-tooltip={fullText}>
          <span className="font-mono text-caption text-muted-text">{timeText(headline.triggeredAt)}</span>{' '}
          <span className="text-foreground">{headline.reason || `${headline.target} 触发阈值`}</span>
          {latest.length > 1 ? <span className="ml-1 text-caption text-muted-text">等 {latest.length} 条</span> : null}
        </span>
      ) : null}
      <Button variant="ghost" size="xsm" onClick={markAlertsRead} title={uiText('auto.components.2702')}>
        {uiText('auto.components.31')}
      </Button>
    </div>
  );
}
