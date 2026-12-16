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
        (variant === 'ghost'
          ? 'rounded-lg border border-border-strong text-secondary'
          : 'rounded-lg bg-primary text-bg font-semibold disabled:opacity-50') +
        ' ' + (size === 'sm' ? 'px-2.5 py-1 text-xs' : 'px-3 py-1.5 text-sm')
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

/** 通用表单字段（交易弹窗与新增持仓共用，消除重复实现） */
export function Field({
  label, value, onChange, placeholder, type = 'text',
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  type?: string;
}) {
  return (
    <label className="flex flex-col gap-1">
      <span className="text-xs text-secondary">{label}</span>
      <input
        className="w-full rounded-lg border border-border-strong bg-tile text-fg px-3 py-2 text-sm outline-none focus:border-primary"
        type={type}
        step="any"
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  );
}
