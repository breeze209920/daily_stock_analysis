import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Collapsible } from '../Collapsible';

describe('Collapsible', () => {
  it('renders collapsed by default and expands on click', () => {
    const { container } = render(
      <Collapsible title="做T设置">
        <span>面板内容</span>
      </Collapsible>,
    );

    const wrapper = screen.getByText('面板内容').closest('.overflow-hidden')!;
    expect(wrapper).toHaveClass('max-h-0', 'opacity-0');

    fireEvent.click(screen.getByRole('button'));
    expect(wrapper).toHaveClass('max-h-[2000px]', 'opacity-100');
    expect(container.querySelector('svg')).toHaveClass('rotate-180');
  });

  it('renders open by default when defaultOpen is true', () => {
    render(
      <Collapsible title="提醒规则" defaultOpen>
        <span>默认展开</span>
      </Collapsible>,
    );

    expect(screen.getByText('默认展开').closest('.overflow-hidden')).toHaveClass('max-h-[2000px]');
  });

  it('renders optional icon and custom className', () => {
    const { container } = render(
      <Collapsible title="高级筛选" icon={<span data-testid="icon">i</span>} className="custom-cls">
        <span>内容</span>
      </Collapsible>,
    );

    expect(screen.getByTestId('icon')).toBeInTheDocument();
    expect(container.firstChild).toHaveClass('custom-cls');
  });

  it('toggles back to collapsed', () => {
    render(
      <Collapsible title="折叠面板" defaultOpen>
        <span>内容</span>
      </Collapsible>,
    );

    fireEvent.click(screen.getByRole('button'));
    expect(screen.getByText('内容').closest('.overflow-hidden')).toHaveClass('max-h-0');
  });
});
