import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ExperimentalBadge } from '../ExperimentalBadge';

describe('ExperimentalBadge', () => {
  it('renders default version and medium risk', () => {
    render(<ExperimentalBadge />);
    expect(screen.getByText(/Beta/)).toBeInTheDocument();
    expect(screen.getByText(/风险: MEDIUM/)).toBeInTheDocument();
  });

  it('renders custom version and high risk', () => {
    render(<ExperimentalBadge version="v2.1" riskLevel="high" tooltip="高风险策略" />);
    expect(screen.getByText(/v2.1/)).toBeInTheDocument();
    expect(screen.getByText(/风险: HIGH/)).toBeInTheDocument();
  });
});
