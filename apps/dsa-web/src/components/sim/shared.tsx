import type React from 'react';
import { createPortal } from 'react-dom';
import type { LucideIcon } from 'lucide-react';
import { cn } from '../../utils/cn';
import { Tag } from '../common/Tag';
import { uiText } from '../../i18n/translate';

/** 主题一致的弹窗（ConfirmDialog 只接受字符串 message，表单类弹窗用这个）。 */
export const SimDialog: React.FC<{
  open: boolean;
  title: string;
  children: React.ReactNode;
  footer?: React.ReactNode;
  width?: number;
  onCancel: () => void;
}> = ({ open, title, children, footer, width = 520, onCancel }) => {
  if (!open) return null;
  const dialog = (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm"
      onClick={onCancel}
    >
      <div
        className="max-h-[90vh] w-full overflow-y-auto rounded-xl border border-border/70 bg-elevated p-6 shadow-2xl"
        style={{ maxWidth: width }}
        onClick={(event) => event.stopPropagation()}
      >
        <h3 className="mb-4 text-lg font-medium text-foreground">{title}</h3>
        <div className="text-sm text-secondary-text">{children}</div>
        {footer !== null ? <div className="mt-6 flex justify-end gap-3">{footer}</div> : null}
      </div>
    </div>
  );
  return createPortal(dialog, document.body);
};

/** 盈亏 / 涨跌的颜色（A 股口径：红涨绿跌）。 */
export const pnlClass = (value: number | null | undefined): string => {
  if (value === null || value === undefined || Number.isNaN(value) || value === 0) {
    return 'text-secondary-text';
  }
  return value > 0 ? 'text-danger' : 'text-success';
};

/** 委托 / 成交方向标签。 */
export const SideTag: React.FC<{ side: string }> = ({ side }) => (
  <Tag color={side === 'buy' ? 'red' : 'green'}>{side === 'buy' ? uiText('auto.components.721') : uiText('auto.components.722')}</Tag>
);

const ORDER_STATUS_LABEL: Record<string, string> = {
  pending: '挂单中',
  partially_filled: '部分成交',
  filled: '已成交',
  cancelled: '已撤单',
  rejected: '已拒单',
};

const ORDER_STATUS_COLOR: Record<string, string> = {
  pending: 'warning',
  partially_filled: 'processing',
  filled: 'success',
  cancelled: 'default',
  rejected: 'error',
};

export const OrderStatusTag: React.FC<{ status: string }> = ({ status }) => (
  <Tag color={ORDER_STATUS_COLOR[status] ?? 'default'}>
    {ORDER_STATUS_LABEL[status] ?? status}
  </Tag>
);

export const SourceTag: React.FC<{ source: string }> = ({ source }) => (
  <Tag color={source === 'auto' ? 'purple' : 'blue'}>{source === 'auto' ? uiText('auto.components.511') : uiText('auto.components.2388')}</Tag>
);

const CASH_EVENT_LABEL: Record<string, string> = {
  deposit: '入金',
  withdraw: '出金',
  freeze: '买入冻结',
  unfreeze: '冻结释放',
  buy: '买入',
  undo_buy: '撤销建仓',
  sell: '卖出',
  fee: '费用',
  adjust: '调整',
};

export const cashEventLabel = (eventType: string): string => CASH_EVENT_LABEL[eventType] ?? eventType;

type SimMetricTone = 'default' | 'primary' | 'success' | 'warning' | 'danger';

const metricToneClass: Record<SimMetricTone, string> = {
  default: 'text-foreground',
  primary: 'text-cyan',
  success: 'text-success',
  warning: 'text-warning',
  danger: 'text-danger',
};

export interface SimMetric {
  label: string;
  value: React.ReactNode;
  hint?: React.ReactNode;
  tone?: SimMetricTone;
}

/**
 * 紧凑指标条：一个边框容器承载一组指标，避免多个 StatCard 产生重复阴影和过大留白。
 */
export const SimMetricStrip: React.FC<{
  metrics: SimMetric[];
  columns?: 'two' | 'three' | 'four';
  className?: string;
}> = ({ metrics, columns = 'four', className = '' }) => {
  const columnClass = {
    two: 'lg:grid-cols-2',
    three: 'lg:grid-cols-3',
    four: 'lg:grid-cols-4',
  }[columns];

  return (
    <div
      className={cn(
        'grid grid-cols-2 overflow-hidden rounded-lg border border-border/60 bg-card/72',
        columnClass,
        '[&>*]:border-t [&>*]:border-border/50 [&>*:nth-child(2n)]:border-l',
        'lg:[&>*]:border-l lg:[&>*]:border-t-0 lg:[&>*:first-child]:border-l-0',
        className,
      )}
    >
      {metrics.map((metric) => (
        <div key={metric.label} className="min-w-0 bg-background/24 px-3 py-2.5">
          <div className="truncate text-labelToken text-muted-text">{metric.label}</div>
          <div
            className={cn(
              'mt-1 truncate font-mono text-sm font-semibold tabular-nums sm:text-base',
              metricToneClass[metric.tone ?? 'default'],
            )}
          >
            {metric.value}
          </div>
          {metric.hint ? (
            <div className="mt-0.5 truncate text-caption text-muted-text">{metric.hint}</div>
          ) : null}
        </div>
      ))}
    </div>
  );
};

/**
 * 模拟交易工作台区块：标题、说明、操作和内容保持同一节奏，不使用嵌套卡片。
 */
export const SimSection: React.FC<{
  title: string;
  subtitle?: string;
  icon?: LucideIcon;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  bodyClassName?: string;
  tone?: 'default' | 'primary' | 'warning' | 'danger';
}> = ({
  title,
  subtitle,
  icon: Icon,
  actions,
  children,
  className = '',
  bodyClassName = '',
  tone = 'default',
}) => {
  const iconToneClass = {
    default: 'bg-muted/45 text-secondary-text',
    primary: 'bg-cyan/10 text-cyan ring-cyan/20',
    warning: 'bg-warning/10 text-warning ring-warning/20',
    danger: 'bg-danger/10 text-danger ring-danger/20',
  }[tone];

  return (
    <section className={cn('overflow-hidden rounded-lg border border-border/60 bg-card/72', className)}>
      <header className="flex flex-col gap-3 border-b border-border/50 px-3 py-3 sm:flex-row sm:items-center sm:justify-between sm:px-4">
        <div className="flex min-w-0 items-start gap-3">
          {Icon ? (
            <span className={cn('mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-md ring-1', iconToneClass)}>
              <Icon className="h-4 w-4" />
            </span>
          ) : null}
          <div className="min-w-0">
            <h2 className="text-sm font-semibold text-foreground sm:text-base">{title}</h2>
            {subtitle ? <p className="mt-0.5 text-xs leading-5 text-secondary-text">{subtitle}</p> : null}
          </div>
        </div>
        {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
      </header>
      <div className={cn('p-3 sm:p-4', bodyClassName)}>{children}</div>
    </section>
  );
};

export interface SimSegmentItem<T extends string> {
  value: T;
  label: string;
  count?: number;
  icon?: LucideIcon;
}

export const SimSegmentedControl = <T extends string>({
  items,
  value,
  onChange,
  label,
  className = '',
}: {
  items: SimSegmentItem<T>[];
  value: T;
  onChange: (value: T) => void;
  label: string;
  className?: string;
}) => (
  <div
    role="tablist"
    aria-label={label}
    className={cn(
      'flex max-w-full gap-1 overflow-x-auto rounded-lg border border-border/60 bg-background/38 p-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden',
      className,
    )}
  >
    {items.map((item) => {
      const selected = item.value === value;
      const Icon = item.icon;
      return (
        <button
          key={item.value}
          type="button"
          role="tab"
          aria-selected={selected}
          onClick={() => onChange(item.value)}
          className={cn(
            'inline-flex min-w-max items-center justify-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors',
            selected
              ? 'bg-card text-foreground shadow-sm ring-1 ring-border/70'
              : 'text-secondary-text hover:bg-hover/55 hover:text-foreground',
          )}
        >
          {Icon ? <Icon className="h-3.5 w-3.5" /> : null}
          <span>{item.label}</span>
          {item.count !== undefined ? (
            <span className={cn('font-mono text-caption tabular-nums', selected ? 'text-cyan' : 'text-muted-text')}>
              {item.count}
            </span>
          ) : null}
        </button>
      );
    })}
  </div>
);

/** 轻量表格：统一表头样式与空态。 */
export const DataTable: React.FC<{
  head: string[];
  children: React.ReactNode;
  empty?: string;
  isEmpty?: boolean;
  className?: string;
  minWidthClass?: string;
}> = ({
  head,
  children,
  empty = '暂无数据',
  isEmpty = false,
  className = '',
  minWidthClass = 'min-w-[680px]',
}) => (
  <div className={cn('overflow-x-auto rounded-lg border border-border/60', className)}>
    <table className={cn('w-full border-collapse text-xs sm:text-sm', minWidthClass)}>
      <thead>
        <tr className="bg-muted/38 text-left text-labelToken tracking-normal text-secondary-text">
          {head.map((item) => (
            <th key={item} className="whitespace-nowrap px-3 py-2 font-medium">
              {item}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {isEmpty ? (
          <tr>
            <td colSpan={head.length} className="px-3 py-9 text-center text-secondary-text">
              {empty}
            </td>
          </tr>
        ) : (
          children
        )}
      </tbody>
    </table>
  </div>
);

export const Row: React.FC<{ children: React.ReactNode; className?: string }> = ({
  children,
  className = '',
}) => (
  <tr className={cn('border-t border-border/40 transition-colors hover:bg-hover/35', className)}>
    {children}
  </tr>
);

export const Cell: React.FC<{ children: React.ReactNode; className?: string }> = ({
  children,
  className = '',
}) => <td className={cn('whitespace-nowrap px-3 py-2.5 tabular-nums', className)}>{children}</td>;
