/**
 * 通用 UI 组件（最小可用实现）
 *
 * 目标路径：apps/dsa-web/src/components/common.tsx / common/index.tsx（工程已存在）
 * 接入时：删除本文件，改用工程既有 Badge/Button/Modal/SectionCard/PageHeader/EmptyState。
 * 这里只实现本模块用到的 props 子集，保证类型自洽。
 */
import type React from 'react';

export function Button({
  children, onClick, variant, size, disabled,
}: {
  children: React.ReactNode;
  onClick?: () => void;
  variant?: 'default' | 'ghost';
  size?: 'sm' | 'md';
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className={
        variant === 'ghost'
          ? 'rounded-lg border border-border-strong text-secondary px-3 py-1.5 text-sm'
          : 'rounded-lg bg-primary text-bg text-sm font-semibold px-3 py-1.5 disabled:opacity-50'
      }
    >
      {children}
    </button>
  );
}

export function SectionCard({
  children, id,
}: {
  children: React.ReactNode;
  id?: string;
}) {
  return (
    <section id={id} className="rounded-xl border border-border-strong bg-panel overflow-hidden">
      {children}
    </section>
  );
}

export function PageHeader({
  title, action,
}: {
  title: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex items-center justify-between">
      <h1 className="text-lg font-bold">{title}</h1>
      {action}
    </div>
  );
}

export function EmptyState({ text }: { text: string }) {
  return <div className="text-center text-muted text-sm py-8">{text}</div>;
}

export function Modal({
  title, children, onClose,
}: {
  title: string;
  children: React.ReactNode;
  onClose: () => void;
}) {
  return (
    <div className="fixed inset-0 bg-black/70 flex items-center justify-center p-4 z-50">
      <div className="w-full max-w-md rounded-xl border border-border-strong bg-panel p-5">
        <div className="flex items-center justify-between mb-4">
          <h3 className="font-bold">{title}</h3>
          <button type="button" onClick={onClose} className="text-muted">✕</button>
        </div>
        {children}
      </div>
    </div>
  );
}

export function Badge({ children }: { children: React.ReactNode }) {
  return <span className="rounded bg-muted/15 text-secondary text-xs px-2 py-0.5">{children}</span>;
}
