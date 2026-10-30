import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import { ToolsPage } from '../ToolsPage';

vi.mock('../tools/toolRegistry', async () => {
  const React = await import('react');
  const Playbook = () => React.createElement('div', null, 'Playbook stub');
  const Alerts = () => React.createElement('div', null, 'Alerts stub');
  const items = [
    { key: 'playbook', path: '/playbook', label: '操盘手册', hint: 'playbook', Component: Playbook },
    { key: 'alerts', path: '/alerts', label: '告警', hint: 'alerts', Component: Alerts },
  ];
  return {
    TOOL_GROUPS: [{ domain: '复盘研究', items }],
    ALL_TOOLS: items,
  };
});

const LocationProbe = () => {
  const location = useLocation();
  return <output data-testid="location">{location.pathname}{location.search}</output>;
};

describe('ToolsPage', () => {
  it('uses the URL as the active tool state and keeps browser history semantics', () => {
    render(
      <MemoryRouter initialEntries={['/tools?tool=alerts']}>
        <ToolsPage />
        <LocationProbe />
      </MemoryRouter>,
    );

    expect(screen.getByText('Alerts stub')).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent('/tools?tool=alerts');

    fireEvent.click(screen.getByRole('button', { name: '操盘手册' }));
    expect(screen.getByText('Playbook stub')).toBeInTheDocument();
    expect(screen.getByTestId('location')).toHaveTextContent('/tools?tool=playbook');
  });

  it('falls back to the first tool for an unknown tool key', () => {
    render(
      <MemoryRouter initialEntries={['/tools?tool=unknown']}>
        <ToolsPage />
      </MemoryRouter>,
    );

    expect(screen.getByText('Playbook stub')).toBeInTheDocument();
  });
});
