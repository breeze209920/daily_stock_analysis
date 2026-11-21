import { useEffect, useState, type ReactNode } from 'react';
import { Tooltip } from '../../components/common';

/**
 * CSS-collapsed panel boundary. Children are mounted only after first exposure
 * and then retained, preserving form/scroll state without paying initial cost.
 */
export const ModuleCollapse: React.FC<{
  name: string;
  visible: boolean;
  children: ReactNode;
}> = ({ name, visible, children }) => {
  const [mounted, setMounted] = useState(visible);

  useEffect(() => {
    if (visible && !mounted) {
      setMounted(true);
    }
  }, [visible, mounted]);

  return (
    <div
      data-testid={`module-collapse-${name}`}
      data-visible={visible ? 'true' : 'false'}
      aria-hidden={!visible}
      className={`grid transition-[grid-template-rows,opacity] duration-300 ease-in-out ${
        visible ? 'grid-rows-[1fr] opacity-100' : 'grid-rows-[0fr] opacity-0'
      }`}
    >
      <div className="min-h-0 overflow-hidden">{mounted ? children : null}</div>
    </div>
  );
};

/** Compact icon action used by the report console title bar. */
export const ConsoleIconAction: React.FC<{
  label: string;
  children: ReactNode;
  onClick: () => void;
  disabled?: boolean;
  active?: boolean;
  loading?: boolean;
}> = ({
  label,
  children,
  onClick,
  disabled = false,
  active = false,
  loading = false,
}) => (
  <Tooltip content={label}>
    <button
      type="button"
      aria-label={label}
      disabled={disabled}
      onClick={onClick}
      className={`flex h-7 w-7 items-center justify-center rounded-md transition-colors ${
        active
          ? 'bg-primary/15 text-primary'
          : 'text-muted-text hover:bg-hover hover:text-foreground'
      } disabled:cursor-not-allowed disabled:opacity-40`}
    >
      {loading ? (
        <span
          className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-t-transparent"
          aria-hidden="true"
        />
      ) : children}
    </button>
  </Tooltip>
);

export const formatPoolAge = (iso?: string | null): string => {
  if (!iso) return '刚刚';
  const at = new Date(iso).getTime();
  if (Number.isNaN(at)) return '刚刚';
  const minutes = Math.max(0, Math.round((Date.now() - at) / 60000));
  if (minutes < 1) return '刚刚';
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  return `${Math.round(hours / 24)} 天前`;
};
