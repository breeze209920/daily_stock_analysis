import type React from 'react';
import {
  CheckCircle2,
  Clock3,
  FileCheck2,
  History,
  RotateCcw,
  XCircle,
} from 'lucide-react';
import type { SimOrder } from '../../types/sim';
import { formatDateTime } from '../../utils/format';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import { cn } from '../../utils/cn';
import { pnlClass } from './shared';
import { uiText } from '../../i18n/translate';

export interface SimOrderReceiptProps {
  order: SimOrder | null;
  onClose: () => void;
  onViewOrders?: () => void;
  onContinue?: () => void;
}

const money = (value: number | null | undefined): string =>
  typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    : '--';

const STATUS_META: Record<string, { label: string; tone: string; icon: React.ReactNode }> = {
  filled: { label: '全部成交', tone: 'text-success', icon: <CheckCircle2 className="h-5 w-5" /> },
  partially_filled: { label: '部分成交', tone: 'text-primary', icon: <Clock3 className="h-5 w-5" /> },
  pending: { label: '等待撮合', tone: 'text-warning', icon: <Clock3 className="h-5 w-5" /> },
  cancelled: { label: '已撤单', tone: 'text-muted-text', icon: <RotateCcw className="h-5 w-5" /> },
  rejected: { label: '委托被拒绝', tone: 'text-danger', icon: <XCircle className="h-5 w-5" /> },
};

const Field: React.FC<{ label: string; value: React.ReactNode; tone?: string }> = ({
  label,
  value,
  tone = '',
}) => (
  <div className="min-w-0 rounded-md border border-border/50 bg-background/35 px-2.5 py-2">
    <div className="truncate text-caption text-muted-text">{label}</div>
    <div className={cn('mt-0.5 truncate font-mono text-sm font-semibold tabular-nums text-foreground', tone)}>
      {value}
    </div>
  </div>
);

export const SimOrderReceipt: React.FC<SimOrderReceiptProps> = ({
  order,
  onClose,
  onViewOrders,
  onContinue,
}) => {
  if (!order) return null;
  const status = STATUS_META[order.status] ?? {
    label: order.status,
    tone: 'text-secondary-text',
    icon: <FileCheck2 className="h-5 w-5" />,
  };
  const filledQuantity = order.quantityFilled || (order.status === 'filled' ? order.quantity : 0);
  const fillPrice = order.avgFillPrice || (order.status === 'filled' ? order.referencePrice : 0);
  const notional = fillPrice > 0 && filledQuantity > 0
    ? fillPrice * filledQuantity
    : order.quantity * (order.limitPrice || order.referencePrice || 0);
  const isFilled = order.status === 'filled' || order.status === 'partially_filled';
  const isBuy = order.side === 'buy';

  return (
    <Modal
      open
      title={uiText('auto.components.2340')}
      width={620}
      onCancel={onClose}
      footer={
        <>
          {onContinue ? (
            <Button variant="ghost" onClick={onContinue}>
              继续交易
            </Button>
          ) : null}
          {onViewOrders ? (
            <Button variant="secondary" onClick={onViewOrders}>
              <History className="h-4 w-4" />
              查看委托
            </Button>
          ) : null}
          <Button variant="primary" onClick={onClose}>
            完成
          </Button>
        </>
      }
    >
      <div data-testid="sim-order-receipt" data-order-status={order.status}>
        <div className="flex items-start gap-3 rounded-lg border border-border/60 bg-background/35 px-3 py-3">
          <span className={cn('mt-0.5 shrink-0', status.tone)}>{status.icon}</span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
              <h4 className={cn('text-base font-semibold', status.tone)}>{status.label}</h4>
              <span
                className={cn(
                  'rounded px-1.5 py-0.5 text-caption font-semibold',
                  isBuy ? 'bg-red-500/10 text-red-500' : 'bg-emerald-500/10 text-emerald-500',
                )}
              >
                {isBuy ? uiText('auto.components.721') : uiText('auto.components.722')}
              </span>
              <span className="text-sm font-semibold text-foreground">
                {order.name || order.symbol}
              </span>
              <span className="font-mono text-xs text-muted-text">{order.symbol}</span>
            </div>
            <p className="mt-1 text-xs text-secondary-text">
              {order.status === 'filled'
                ? `已按 ${money(fillPrice)} 元成交 ${filledQuantity} 股`
                : order.status === 'partially_filled'
                  ? `已成交 ${filledQuantity} / ${order.quantity} 股，剩余部分继续等待`
                  : order.status === 'pending'
                    ? `${order.orderType === 'limit' ? uiText('auto.components.2341') : uiText('auto.components.2342')}委托已进入撮合队列`
                    : order.errorMessage || order.reason || uiText('auto.components.2343')}
            </p>
          </div>
          <span className="shrink-0 font-mono text-caption text-muted-text">#{order.id}</span>
        </div>

        <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
          <Field label={uiText('auto.components.2344')} value={order.limitPrice > 0 ? money(order.limitPrice) : '市价'} />
          <Field
            label={isFilled ? uiText('auto.components.2604') : uiText('auto.components.2605')}
            value={money(isFilled ? fillPrice : order.referencePrice)}
            tone={isFilled ? 'text-foreground' : 'text-secondary-text'}
          />
          <Field label={uiText('auto.components.2345')} value={`${filledQuantity} / ${order.quantity} 股`} />
          <Field label={isFilled ? uiText('auto.components.2606') : uiText('auto.components.2371')} value={`${money(notional)} 元`} />
          <Field label={uiText('auto.components.1698')} value={`${money(order.fee)} 元`} />
          <Field
            label={uiText('auto.components.697')}
            value={`${order.realizedPnl > 0 ? '+' : ''}${money(order.realizedPnl)} 元`}
            tone={pnlClass(order.realizedPnl)}
          />
        </div>

        <div className="mt-4">
          <div className="mb-2 text-xs font-semibold text-foreground">{uiText('auto.components.2346')}</div>
          <div className="space-y-0">
            <div className="flex gap-2.5">
              <div className="flex flex-col items-center">
                <span className="flex h-6 w-6 items-center justify-center rounded-full bg-primary/10 text-primary ring-1 ring-primary/25">
                  <FileCheck2 className="h-3.5 w-3.5" />
                </span>
                <span className="my-0.5 h-6 w-px bg-border/70" />
              </div>
              <div className="pb-2">
                <div className="text-xs font-medium text-foreground">{uiText('auto.components.2347')}</div>
                <div className="mt-0.5 font-mono text-caption text-muted-text">
                  {formatDateTime(order.createdAt)} {uiText('auto.components.2348')} {order.source === 'auto' ? uiText('auto.components.672') : order.source === 'follow' ? uiText('auto.components.2349') : uiText('auto.components.2350')}
                </div>
              </div>
            </div>
            <div className="flex gap-2.5">
              <div className="flex flex-col items-center">
                <span
                  className={cn(
                    'flex h-6 w-6 items-center justify-center rounded-full ring-1',
                    isFilled
                      ? 'bg-success/10 text-success ring-success/25'
                      : order.status === 'rejected'
                        ? 'bg-danger/10 text-danger ring-danger/25'
                        : 'bg-warning/10 text-warning ring-warning/25',
                  )}
                >
                  {order.status === 'rejected' ? (
                    <XCircle className="h-3.5 w-3.5" />
                  ) : isFilled ? (
                    <CheckCircle2 className="h-3.5 w-3.5" />
                  ) : (
                    <Clock3 className="h-3.5 w-3.5" />
                  )}
                </span>
                {isFilled ? <span className="my-0.5 h-6 w-px bg-border/70" /> : null}
              </div>
              <div className="pb-2">
                <div
                  className={cn(
                    'text-xs font-medium',
                    isFilled ? 'text-success' : order.status === 'rejected' ? 'text-danger' : 'text-warning',
                  )}
                >
                  {isFilled ? uiText('auto.components.2351') : order.status === 'rejected' ? uiText('auto.components.2352') : uiText('auto.components.2353')}
                </div>
                <div className="mt-0.5 font-mono text-caption text-muted-text">
                  {order.filledAt ? formatDateTime(order.filledAt) : order.errorMessage || uiText('auto.components.2354')}
                </div>
              </div>
            </div>
            {isFilled ? (
              <div className="flex gap-2.5">
                <span className="flex h-6 w-6 items-center justify-center rounded-full bg-cyan/10 text-cyan ring-1 ring-cyan/25">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                </span>
                <div>
                  <div className="text-xs font-medium text-foreground">{uiText('auto.components.2355')}</div>
                  <div className="mt-0.5 text-caption text-muted-text">
                    {uiText('auto.components.2356')}
                  </div>
                </div>
              </div>
            ) : null}
          </div>
        </div>
      </div>
    </Modal>
  );
};

export default SimOrderReceipt;
