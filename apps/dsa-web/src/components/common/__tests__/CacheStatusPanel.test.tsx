import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { CacheStatusPanel } from '../CacheStatusPanel';

describe('CacheStatusPanel', () => {
  it('shows formatted last updated time', () => {
    render(<CacheStatusPanel lastUpdated="2026-08-04T09:30:00" />);
    expect(screen.getByText('2026-08-04 09:30:00')).toBeInTheDocument();
  });

  it('shows no cache placeholder when missing', () => {
    render(<CacheStatusPanel />);
    expect(screen.getByText('无缓存')).toBeInTheDocument();
  });

  it('disables refresh button while loading', () => {
    const onRefresh = vi.fn();
    render(<CacheStatusPanel onRefresh={onRefresh} loading />);
    const btn = screen.getByRole('button', { name: /刷新数据/ });
    expect(btn).toBeDisabled();
    fireEvent.click(btn);
    expect(onRefresh).not.toHaveBeenCalled();
  });

  it('triggers refresh when not loading', () => {
    const onRefresh = vi.fn();
    render(<CacheStatusPanel onRefresh={onRefresh} />);
    fireEvent.click(screen.getByRole('button', { name: /刷新数据/ }));
    expect(onRefresh).toHaveBeenCalled();
  });
});
