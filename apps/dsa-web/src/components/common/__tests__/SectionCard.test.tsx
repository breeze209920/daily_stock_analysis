import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { SectionCard } from '../SectionCard';

describe('SectionCard', () => {
  it('renders title and children', () => {
    render(
      <SectionCard title="个股价值评估">
        <span>评估内容</span>
      </SectionCard>,
    );

    expect(screen.getByRole('heading', { name: '个股价值评估' })).toBeInTheDocument();
    expect(screen.getByText('评估内容')).toBeInTheDocument();
  });

  it('renders subtitle and actions', () => {
    render(
      <SectionCard title="筛选任务" subtitle="近期任务" actions={<button type="button">刷新</button>}>
        <span>body</span>
      </SectionCard>,
    );

    expect(screen.getByText('近期任务')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '刷新' })).toBeInTheDocument();
  });

  it('applies custom className', () => {
    const { container } = render(
      <SectionCard title="标题" className="custom-cls">
        <span>body</span>
      </SectionCard>,
    );

    expect(container.firstChild).toHaveClass('custom-cls');
  });
});
