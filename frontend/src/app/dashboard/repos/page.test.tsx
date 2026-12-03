import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import ReposPage from './page';

vi.mock('next/link', () => ({
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

const sampleRepo = {
  id: 'repo-1',
  github_repo_id: 101,
  name: 'darkrai-demo',
  owner: 'spidey',
  full_name: 'spidey/darkrai-demo',
  is_active: true,
  webhook_id: 555,
  has_slack_webhook: false,
};

describe('ReposPage Slack configuration UX and CSRF headers', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('adds and removes a Slack webhook on an existing repository card using PATCH and X-Requested-With', async () => {
    const user = userEvent.setup();
    let currentRepo = { ...sampleRepo };

    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/v1/repos' && (!init?.method || init.method === 'GET')) {
        return Promise.resolve({ ok: true, json: async () => [currentRepo] });
      }
      if (url === '/api/v1/repos/repo-1/slack-webhook' && init?.method === 'PATCH') {
        const body = JSON.parse(init.body as string);
        currentRepo = {
          ...currentRepo,
          has_slack_webhook: Boolean(body.slack_webhook_url),
        };
        return Promise.resolve({ ok: true, json: async () => currentRepo });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<ReposPage />);

    const configBtn = await screen.findByRole('button', {
      name: /Configure Slack for darkrai-demo/i,
    });
    await user.click(configBtn);

    const dialog = screen.getByRole('dialog');
    const urlInput = within(dialog).getByLabelText(/Slack Incoming Webhook URL/i);
    await user.type(urlInput, 'https://example.com/bad');
    await user.click(within(dialog).getByRole('button', { name: /Save Webhook/i }));

    expect(
      await within(dialog).findByText(/must target https:\/\/hooks\.slack\.com/i)
    ).toBeInTheDocument();

    const validUrl = 'https://hooks.slack.com/services/T0001/B0002/SECRETKEY123';
    await user.clear(urlInput);
    await user.type(urlInput, validUrl);
    await user.click(within(dialog).getByRole('button', { name: /Save Webhook/i }));

    const successMsg = await screen.findByText(/Slack webhook saved for spidey\/darkrai-demo/i);
    expect(successMsg).toBeInTheDocument();
    expect(successMsg.textContent).not.toContain('SECRETKEY123');
    expect(await screen.findByLabelText('Slack connected')).toBeInTheDocument();

    const patchCall = fetchMock.mock.calls.find(
      ([u, opts]) => u === '/api/v1/repos/repo-1/slack-webhook' && opts?.method === 'PATCH'
    );
    expect(patchCall).toBeDefined();
    expect((patchCall![1].headers as Record<string, string>)['X-Requested-With']).toBe(
      'XMLHttpRequest'
    );

    // Re-open modal and remove webhook
    await user.click(screen.getByRole('button', { name: /Configure Slack for darkrai-demo/i }));
    await user.click(screen.getByRole('button', { name: /Remove Webhook/i }));

    expect(
      await screen.findByText(/Slack webhook removed for spidey\/darkrai-demo/i)
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByLabelText('Slack connected')).not.toBeInTheDocument();
    });
  });

  it('prevents duplicate submissions and displays backend error messages while configuring Slack', async () => {
    const user = userEvent.setup();
    let resolvePatch!: (val: unknown) => void;
    const patchPromise = new Promise((resolve) => {
      resolvePatch = resolve;
    });

    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/v1/repos') {
        return Promise.resolve({ ok: true, json: async () => [sampleRepo] });
      }
      if (url === '/api/v1/repos/repo-1/slack-webhook' && init?.method === 'PATCH') {
        return patchPromise;
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<ReposPage />);

    await user.click(
      await screen.findByRole('button', { name: /Configure Slack for darkrai-demo/i })
    );
    const dialog = screen.getByRole('dialog');
    await user.type(
      within(dialog).getByLabelText(/Slack Incoming Webhook URL/i),
      'https://hooks.slack.com/services/T123/B456/ABCDEFGH12'
    );

    const saveBtn = within(dialog).getByRole('button', { name: /Save Webhook/i });
    await user.click(saveBtn);

    const savingBtn = within(dialog).getByRole('button', { name: /Saving/i });
    expect(savingBtn).toBeDisabled();
    await user.click(savingBtn);

    resolvePatch({
      ok: false,
      status: 422,
      json: async () => ({ detail: 'Slack webhook validation rejected by server' }),
    });

    expect(
      await screen.findByText(/Slack webhook validation rejected by server/i)
    ).toBeInTheDocument();

    const patchCalls = fetchMock.mock.calls.filter(
      ([u, opts]) => u === '/api/v1/repos/repo-1/slack-webhook' && opts?.method === 'PATCH'
    );
    expect(patchCalls).toHaveLength(1);
  });

  it('opens ConfirmModal instead of window.confirm when disconnecting a repository', async () => {
    const user = userEvent.setup();
    let repos = [{ ...sampleRepo }];

    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/v1/repos' && (!init?.method || init.method === 'GET')) {
        return Promise.resolve({ ok: true, json: async () => repos });
      }
      if (url === '/api/v1/repos/repo-1' && init?.method === 'DELETE') {
        repos = [];
        return Promise.resolve({ ok: true, json: async () => ({}) });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<ReposPage />);
    await screen.findByText('darkrai-demo');

    await user.click(screen.getByRole('button', { name: /Disconnect darkrai-demo/i }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText(/Disconnect Repository/i)).toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: /^Disconnect$/i }));

    expect(await screen.findByText(/Disconnected spidey\/darkrai-demo/i)).toBeInTheDocument();
    const deleteCall = fetchMock.mock.calls.find(
      ([u, opts]) => u === '/api/v1/repos/repo-1' && opts?.method === 'DELETE'
    );
    expect(deleteCall).toBeDefined();
  });
});
