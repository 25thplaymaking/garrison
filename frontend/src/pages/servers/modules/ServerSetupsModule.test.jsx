// @vitest-environment jsdom
import React from 'react';
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import apiClient from '@/lib/apiClient';
import ServerSetupsModule, { describeValue } from './ServerSetupsModule';
import { formFromSetup } from '../ServerDashboard';

let outletContext;
vi.mock('react-router', () => ({
  useOutletContext: () => outletContext,
  useNavigate: () => vi.fn(),
}));

vi.mock('@/lib/apiClient', () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}));

const SETUPS = {
  setups: [
    {
      id: 'base', name: 'Default', description: '', is_default: true, parent_id: '', parent_name: '',
      children: ['Training'], overrides: [], value_count: 42, servers: [], error: '',
      summary: { scenario_id: '{A}Conflict', server_name: 'Ops', mod_count: 12, max_fps: 60 },
    },
    {
      id: 'train', name: 'Training', description: '', is_default: false, parent_id: 'base', parent_name: 'Default',
      children: [], value_count: 42, servers: ['panel-2'], error: '',
      overrides: [
        { path: 'config.game.scenarioId', label: 'Scenario', removed: false, value: '{B}Training' },
        { path: 'mods', label: 'Mod list', removed: false, value: [{ mod_id: 'A' }, { mod_id: 'B' }] },
      ],
      summary: { scenario_id: '{B}Training', server_name: 'Ops', mod_count: 2, max_fps: 60 },
    },
  ],
};

beforeEach(() => {
  outletContext = { server: { id: 's1', name: 'Server One' }, serverId: 's1', fetchServer: vi.fn() };
  apiClient.get.mockResolvedValue({ data: SETUPS });
  apiClient.post.mockResolvedValue({ data: SETUPS });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

test('shows what a setup changes and lets one value follow the parent again', async () => {
  render(<ServerSetupsModule />);
  expect((await screen.findAllByText('Training')).length).toBeGreaterThan(0);
  expect(screen.getAllByText('{B}Training')).toHaveLength(2);
  expect(screen.getByText('2 mods')).toBeInTheDocument();
  expect(screen.getByText(/Holds all 42 values itself/)).toBeInTheDocument();

  fireEvent.click(screen.getAllByRole('button', { name: /Use Default's/ })[0]);
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith('/setups/train/reset', { path: 'config.game.scenarioId' }));
});

test('saving sends this server and inherits from the default unless told otherwise', async () => {
  render(<ServerSetupsModule />);
  await screen.findAllByText('Training');
  fireEvent.change(screen.getByLabelText('Setup name'), { target: { value: 'Op night' } });
  fireEvent.click(screen.getByRole('button', { name: /Save setup/ }));
  await waitFor(() => expect(apiClient.post).toHaveBeenCalledWith('/setups', {
    name: 'Op night', server_id: 's1', parent_id: undefined, make_default: false,
  }));
});

test('describeValue keeps values short', () => {
  expect(describeValue({ path: 'mods', value: [1] })).toBe('1 mod');
  expect(describeValue({ path: 'x', removed: true })).toBe('removed');
  expect(describeValue({ path: 'x', value: false })).toBe('off');
  expect(describeValue({ path: 'x', value: ['1', '2'] })).toBe('1, 2');
});

test('the New Server form is prefilled from a setup', () => {
  const form = { name: 'n', max_fps: 120, startup_parameters: '', setup_id: '' };
  const next = formFromSetup(form, { id: 'train', summary: { max_fps: 60, startup_parameters: ['-a', '-b'], sat_enabled: false } });
  expect(next).toMatchObject({ name: 'n', setup_id: 'train', max_fps: 60, startup_parameters: '-a\n-b', sat_enabled: false });
  expect(formFromSetup(next, undefined).setup_id).toBe('');
});
