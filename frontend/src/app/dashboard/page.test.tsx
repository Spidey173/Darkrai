import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import OverviewPage from './page';

const baseStats = {
  total_events: 5,
  successful_events: 3,
  failed_events: 2,
  total_actions: 6,
  active_repositories: 1,
};

const baseQueue = {
  backend: 'redis',
  is_running: true,
  pending_events: 0,
  dlq_events: 2,
  total_enqueued: 5,
  total_processed: 3,
  total_retries: 2,
  total_dlq: 2,
};

const baseEvents = {
  events: [
    {
      id: '11111111-1111-4111-8111-111111111111',
      delivery_id: 'deliv-1',
      event_type: 'pull_request',
      action: 'opened',
      status: 'dlq',
      retry_count: 3,
      error_message: 'GitHub API timeout',
      created_at: new Date().toISOString(),
      processed_at: null,
      actions: [],
    },
  ],
  total: 1,
};

describe('OverviewPage DLQ Replay', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    // Disable WebSocket / EventSource in jsdom tests
    vi.stubGlobal('WebSocket', undefined);
    vi.stubGlobal('EventSource', undefined);
  });

  it('replays DLQ events, displays success count, and refreshes telemetry', async () => {
    const user = userEvent.setup();
    let statsFetches = 0;

    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/v1/dashboard/stats') {
        statsFetches += 1;
        return Promise.resolve({ ok: true, json: async () => baseStats });
      }
      if (url.startsWith('/api/v1/dashboard/events')) {
        return Promise.resolve({ ok: true, json: async () => baseEvents });
      }
      if (url === '/api/v1/dashboard/queue') {
        return Promise.resolve({ ok: true, json: async () => baseQueue });
      }
      if (url === '/api/v1/dashboard/logs') {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      if (url === '/api/v1/dashboard/dlq/replay' && init?.method === 'POST') {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            status: 'success',
            replayed_count: 2,
            message: 'Successfully requeued 2 dead-letter events for processing.',
          }),
        });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<OverviewPage />);

    const replayBtn = await screen.findByRole('button', { name: /Replay DLQ/i });
    await user.click(replayBtn);

    expect(
      await screen.findByText(/Successfully requeued 2 dead-letter events for processing/i)
    ).toBeInTheDocument();

    const replayCall = fetchMock.mock.calls.find(
      ([u, opts]) => u === '/api/v1/dashboard/dlq/replay' && opts?.method === 'POST'
    );
    expect(replayCall).toBeDefined();
    expect(JSON.parse(replayCall![1].body as string)).toEqual({});
    expect(statsFetches).toBeGreaterThanOrEqual(2);
  });

  it('displays error message when DLQ replay fails and prevents duplicate submissions while in-flight', async () => {
    const user = userEvent.setup();
    let resolveReplay!: (val: unknown) => void;
    const replayPromise = new Promise((resolve) => {
      resolveReplay = resolve;
    });

    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/v1/dashboard/stats') {
        return Promise.resolve({ ok: true, json: async () => baseStats });
      }
      if (url.startsWith('/api/v1/dashboard/events')) {
        return Promise.resolve({ ok: true, json: async () => baseEvents });
      }
      if (url === '/api/v1/dashboard/queue') {
        return Promise.resolve({ ok: true, json: async () => baseQueue });
      }
      if (url === '/api/v1/dashboard/logs') {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      if (url === '/api/v1/dashboard/dlq/replay' && init?.method === 'POST') {
        return replayPromise;
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<OverviewPage />);

    const replayBtn = await screen.findByRole('button', { name: /Replay DLQ/i });
    await user.click(replayBtn);

    // Button should be disabled while in-flight
    expect(screen.getByRole('button', { name: /Replaying DLQ/i })).toBeDisabled();
    // Clicking again while disabled must not trigger a second POST
    await user.click(screen.getByRole('button', { name: /Replaying DLQ/i }));

    resolveReplay({
      ok: false,
      json: async () => ({ detail: 'Queue service temporarily unavailable' }),
    });

    expect(
      await screen.findByText(/Queue service temporarily unavailable/i)
    ).toBeInTheDocument();

    const replayCalls = fetchMock.mock.calls.filter(
      ([u, opts]) => u === '/api/v1/dashboard/dlq/replay' && opts?.method === 'POST'
    );
    expect(replayCalls).toHaveLength(1);
  });

  it('submits selected event_ids when specific DLQ events are checked', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/v1/dashboard/stats') {
        return Promise.resolve({ ok: true, json: async () => baseStats });
      }
      if (url.startsWith('/api/v1/dashboard/events')) {
        return Promise.resolve({ ok: true, json: async () => baseEvents });
      }
      if (url === '/api/v1/dashboard/queue') {
        return Promise.resolve({ ok: true, json: async () => baseQueue });
      }
      if (url === '/api/v1/dashboard/logs') {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      if (url === '/api/v1/dashboard/dlq/replay' && init?.method === 'POST') {
        return Promise.resolve({
          ok: true,
          json: async () => ({ status: 'success', replayed_count: 1 }),
        });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<OverviewPage />);

    const checkbox = await screen.findByLabelText(/Select event 11111111/i);
    await user.click(checkbox);

    const replaySelectedBtn = screen.getByRole('button', { name: /Replay Selected \(1\)/i });
    await user.click(replaySelectedBtn);

    await waitFor(() => {
      const replayCall = fetchMock.mock.calls.find(
        ([u, opts]) => u === '/api/v1/dashboard/dlq/replay' && opts?.method === 'POST'
      );
      expect(replayCall).toBeDefined();
      expect(JSON.parse(replayCall![1].body as string)).toEqual({
        event_ids: ['11111111-1111-4111-8111-111111111111'],
      });
    });
  });
});
