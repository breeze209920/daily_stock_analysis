import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ProfessionalWorkspace } from '../ProfessionalWorkspace';

describe('ProfessionalWorkspace', () => {
  it('renders workspace shell and children', () => {
    render(<ProfessionalWorkspace><span>回测内容</span></ProfessionalWorkspace>);
    expect(screen.getByText('专业量化工作区')).toBeInTheDocument();
    expect(screen.getByText('回测内容')).toBeInTheDocument();
    expect(screen.getByText('保存布局模板 (Alt+S)')).toBeInTheDocument();
  });

  it('responds to alt+r and alt+s hotkeys', () => {
    const logSpy = vi.spyOn(console, 'log').mockImplementation(() => {});
    render(<ProfessionalWorkspace />);

    fireEvent.keyDown(window, { altKey: true, key: 'r' });
    fireEvent.keyDown(window, { altKey: true, key: 's' });

    expect(logSpy).toHaveBeenCalledWith('Shortcut triggered: Run Backtest');
    expect(logSpy).toHaveBeenCalledWith('Shortcut triggered: Save Template');
    logSpy.mockRestore();
  });
});
