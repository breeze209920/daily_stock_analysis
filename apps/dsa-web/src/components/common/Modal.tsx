import type { FC, ReactNode } from 'react';
import { useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { createRoot, type Root } from 'react-dom/client';
import { uiText } from '../../i18n/translate';
import { lockAppScroll } from '../../utils/scrollRoot';
import { useFocusTrap } from '../../hooks/useFocusTrap';

export interface ModalProps {
  title?: ReactNode;
  open?: boolean;
  visible?: boolean;
  onOk?: () => void;
  onCancel?: () => void;
  confirmLoading?: boolean;
  width?: number | string;
  footer?: ReactNode;
  children?: ReactNode;
  destroyOnClose?: boolean;
  maskClosable?: boolean;
  className?: string;
  bodyClassName?: string;
  size?: 'default' | 'large';
}

export const Modal: FC<ModalProps> & { confirm?: (config: any) => void } = ({
  title,
  open,
  visible,
  onOk,
  onCancel,
  confirmLoading,
  width,
  footer,
  children,
  maskClosable = true,
  className = '',
  bodyClassName = '',
  size = 'default',
}) => {
  const isOpen = open !== undefined ? open : visible;
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const titleId = useId();
  const onCancelRef = useRef(onCancel);
  onCancelRef.current = onCancel;

  useFocusTrap(dialogRef, Boolean(isOpen));

  useEffect(() => {
    if (!isOpen) return undefined;
    const releaseScrollLock = lockAppScroll();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onCancelRef.current?.();
      }
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      releaseScrollLock();
    };
  }, [isOpen]);

  if (!isOpen) return null;

  const isLarge = size === 'large';
  const resolvedWidth = width || (isLarge ? 'min(96vw, 1440px)' : 520);

  const modal = (
    <div
      className="fixed inset-0 z-modal flex items-center justify-center overflow-hidden bg-black/60 p-2 sm:p-4"
      onClick={maskClosable ? onCancel : undefined}
    >
      <div 
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={title ? titleId : undefined}
        tabIndex={-1}
        className={`relative flex min-h-0 flex-col overflow-hidden rounded-2xl border border-border/70 bg-card text-foreground shadow-2xl outline-none ${className}`}
        style={{
          width: resolvedWidth,
          maxWidth: '96vw',
          height: isLarge ? 'min(92dvh, 920px)' : undefined,
          maxHeight: '92dvh',
        }}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex shrink-0 items-center justify-between border-b border-border/60 bg-card/95 px-4 py-3 sm:px-6 sm:py-4">
          <h3 id={title ? titleId : undefined} className="min-w-0 text-base font-semibold sm:text-lg">{title}</h3>
          <button
            onClick={onCancel}
            aria-label={uiText('auto.components.207')}
            className="ml-3 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-muted-text transition-colors hover:bg-surface hover:text-foreground focus:outline-none"
          >
            <svg className="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M6 18L18 6M6 6l12 12" />
            </svg>
          </button>
        </div>
        
        <div className={`min-h-0 flex-1 overflow-y-auto overflow-x-auto px-3 py-3 sm:px-6 sm:py-4 ${bodyClassName}`}>
          {children}
        </div>
        
        {footer !== null && (
          <div className="flex shrink-0 justify-end gap-2 border-t border-border/60 bg-surface/70 px-4 py-3 sm:px-6 sm:py-4">
            {footer !== undefined ? footer : (
              <>
                <button 
                  onClick={onCancel}
                  className="rounded-lg border border-border bg-card px-4 py-2 text-sm text-foreground transition-colors hover:bg-surface focus:outline-none"
                >
                  {uiText('auto.components.295')}
                </button>
                <button
                  onClick={onOk}
                  disabled={confirmLoading}
                  className="rounded-lg bg-primary px-4 py-2 text-sm text-primary-foreground transition-opacity hover:opacity-90 focus:outline-none disabled:opacity-50"
                >
                  {confirmLoading ? uiText('auto.components.296') : uiText('auto.components.297')}
                </button>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );

  return typeof document === 'undefined' ? modal : createPortal(modal, document.body);
};

interface ModalConfirmConfig {
  title?: ReactNode;
  content?: ReactNode;
  okText?: string;
  cancelText?: string;
  okType?: 'primary' | 'danger';
  danger?: boolean;
  maskClosable?: boolean;
  onOk?: () => void | Promise<void>;
  onCancel?: () => void;
}

/** 主题化确认弹窗：原生 window.confirm 不跟随深浅主题、按钮文案也不可控 */
const ThemedConfirm: FC<{ config: ModalConfirmConfig; onClose: () => void }> = ({ config, onClose }) => {
  const [submitting, setSubmitting] = useState(false);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const isDanger = config.danger ?? config.okType === 'danger';
  useFocusTrap(dialogRef, true);

  useEffect(() => {
    const releaseScrollLock = lockAppScroll();
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      releaseScrollLock();
    };
  }, [onClose]);

  const handleConfirm = async () => {
    if (submitting) return;
    setSubmitting(true);
    try {
      await config.onOk?.();
    } catch {
      // onOk 内部已负责错误提示，这里只保证弹窗收起
    } finally {
      onClose();
    }
  };

  return (
    <div
      className="fixed inset-0 z-confirm flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm"
      role="presentation"
      onClick={config.maskClosable === false ? undefined : onClose}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        tabIndex={-1}
        className="w-full max-w-sm rounded-2xl border border-border/70 bg-card p-5 text-foreground shadow-2xl outline-none sm:p-6"
        onClick={(event) => event.stopPropagation()}
      >
        {config.title ? (
          <h3 className="text-base font-semibold text-foreground sm:text-lg">{config.title}</h3>
        ) : null}
        {config.content ? (
          <div className="mt-2 text-sm leading-relaxed text-secondary-text">{config.content}</div>
        ) : null}
        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-border/70 px-4 py-2 text-sm font-medium text-secondary-text transition-colors hover:bg-hover hover:text-foreground"
          >
            {config.cancelText ?? uiText('auto.components.295')}
          </button>
          <button
            type="button"
            onClick={() => { void handleConfirm(); }}
            disabled={submitting}
            className={`rounded-lg px-4 py-2 text-sm font-medium transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-60 ${
              isDanger ? 'bg-red-500 text-white shadow-lg shadow-red-500/20' : 'bg-primary text-primary-foreground'
            }`}
          >
            {submitting ? uiText('auto.components.296') : (config.okText ?? uiText('auto.components.297'))}
          </button>
        </div>
      </div>
    </div>
  );
};

let confirmHost: HTMLElement | null = null;
let confirmRoot: Root | null = null;

function ensureConfirmRoot(): Root | null {
  if (typeof document === 'undefined') return null;
  if (!confirmHost?.isConnected) {
    confirmHost = document.createElement('div');
    confirmHost.setAttribute('data-modal-confirm-host', 'true');
    document.body.appendChild(confirmHost);
    confirmRoot = createRoot(confirmHost);
  }
  return confirmRoot;
}

Modal.confirm = (config: any) => {
  const root = ensureConfirmRoot();
  if (!root) {
    // 无 DOM 环境降级：保持同步确认语义
    const accepted = typeof window !== 'undefined'
      && window.confirm(`${config.title ?? ''}${config.content ? `\n${config.content}` : ''}`);
    if (accepted) void config.onOk?.();
    else config.onCancel?.();
    return;
  }
  root.render(<ThemedConfirm config={config} onClose={() => root.render(<></>)} />);
};
