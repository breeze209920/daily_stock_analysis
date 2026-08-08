import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Toolbar } from '../Toolbar';

describe('Toolbar', () => {
  it('renders left and right slots', () => {
    render(
      <Toolbar left={<span>左侧操作</span>} right={<button type="button">导出</button>} />,
    );

    expect(screen.getByText('左侧操作')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '导出' })).toBeInTheDocument();
  });

  it('renders empty slots and custom className', () => {
    const { container } = render(<Toolbar className="custom-cls" />);

    expect(container.firstChild).toHaveClass('glass-panel');
    expect(container.firstChild).toHaveClass('custom-cls');
  });
});
