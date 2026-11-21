import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import NotFoundPage from '../NotFoundPage';

const navigate = vi.fn();

vi.mock('react-router-dom', () => ({
  useNavigate: () => navigate,
}));

describe('NotFoundPage', () => {
  it('sets page title and renders 404 content', () => {
    render(<NotFoundPage />);
    expect(document.title).toBe('页面未找到 - DSA');
    expect(screen.getByText('页面未找到')).toBeInTheDocument();
  });

  it('navigates home on button click', () => {
    render(<NotFoundPage />);
    fireEvent.click(screen.getByRole('button', { name: '返回首页' }));
    expect(navigate).toHaveBeenCalledWith('/');
  });
});
