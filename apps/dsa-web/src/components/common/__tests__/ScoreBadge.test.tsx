import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ScoreBadge } from '../ScoreBadge';

describe('ScoreBadge', () => {
  it('renders compact rating with A-share tone source', () => {
    render(<ScoreBadge rating="A" compact />);
    const badge = screen.getByText('A');
    expect(badge.className).toContain('border-danger/40');
    expect(badge.className).toContain('text-danger');
  });

  it('renders full rating with label', () => {
    render(<ScoreBadge rating="D" label="偏弱" />);
    expect(screen.getByText('D · 偏弱')).toBeInTheDocument();
  });

  it('returns null for non-rating full badge', () => {
    const { container } = render(<ScoreBadge rating={null} label="—" />);
    expect(container.firstChild).toBeNull();
  });
});
