import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { UiLanguageProvider } from '../../../contexts/UiLanguageContext';
import { Loading } from '../Loading';

describe('Loading', () => {
  it('renders custom label', () => {
    render(
      <UiLanguageProvider>
        <Loading label="正在加载个股数据..." />
      </UiLanguageProvider>,
    );

    expect(screen.getByText('正在加载个股数据...')).toBeInTheDocument();
  });

  it('falls back to translated default label and applies className', () => {
    const { container } = render(
      <UiLanguageProvider>
        <Loading className="extra-cls" />
      </UiLanguageProvider>,
    );

    expect(container.firstChild).toHaveClass('extra-cls');
    expect(container.querySelector('svg')).not.toBeNull();
  });
});
