import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import RulesPage from './page';

const pushMock = vi.fn();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: pushMock }),
  useParams: () => ({ id: 'repo-123' }),
}));

describe('RulesPage', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    pushMock.mockReset();
  });

  it('renders all 6 supported backend rule actions and submits a valid payload', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/v1/repos/repo-123/rules' && (!init || !init.method || init.method === 'GET')) {
        return Promise.resolve({
          ok: true,
          json: async () => [],
        });
      }
      if (url === '/api/v1/repos/repo-123/rules' && init?.method === 'POST') {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            id: 'rule-new',
            name: 'PR Security & AI Pipeline',
            event_type: 'pull_request',
            conditions: {},
            actions: [
              { type: 'ast_security_scan', value: '' },
              { type: 'ai_pr_review', value: '' },
              { type: 'auto_label_semantic', value: '' },
            ],
            is_active: true,
          }),
        });
      }
      return Promise.resolve({ ok: true, json: async () => [] });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<RulesPage />);

    // Wait for form to render
    await screen.findByLabelText(/Rule Name/i);

    // Verify all 6 backend actions are exposed
    expect(screen.getByLabelText(/Run Python AST Security Scan/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Run AI Pull Request Review/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Auto-Label Semantically/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Apply Label to Issue \/ PR/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Post Comment/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Send Slack Notification/i)).toBeInTheDocument();

    // Fill out a pull_request rule with match-all and the 3 headline actions
    await user.type(screen.getByLabelText(/Rule Name/i), 'PR Security & AI Pipeline');
    await user.selectOptions(screen.getByLabelText(/Event Source/i), 'pull_request');
    await user.click(screen.getByLabelText(/Match all pull request events/i));
    await user.click(screen.getByLabelText(/Run Python AST Security Scan/i));
    await user.click(screen.getByLabelText(/Run AI Pull Request Review/i));
    await user.click(screen.getByLabelText(/Auto-Label Semantically/i));

    await user.click(screen.getByRole('button', { name: /Save Rule/i }));

    await waitFor(() => {
      const postCall = fetchMock.mock.calls.find(
        ([u, opts]) => u === '/api/v1/repos/repo-123/rules' && opts?.method === 'POST'
      );
      expect(postCall).toBeDefined();
      const body = JSON.parse(postCall![1].body as string);
      expect(body).toEqual({
        name: 'PR Security & AI Pipeline',
        event_type: 'pull_request',
        conditions: {},
        actions: [
          { type: 'ast_security_scan', value: '' },
          { type: 'ai_pr_review', value: '' },
          { type: 'auto_label_semantic', value: '' },
        ],
      });
    });
  });

  it('validates required action parameters before submitting', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => [],
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<RulesPage />);
    await screen.findByLabelText(/Rule Name/i);

    await user.type(screen.getByLabelText(/Rule Name/i), 'Label Rule');
    await user.type(screen.getByLabelText(/If Title Contains Keyword/i), 'bug');
    await user.click(screen.getByLabelText(/Apply Label to Issue \/ PR/i));

    const labelInput = screen.getByLabelText(/Label text/i);
    await user.clear(labelInput);

    await user.click(screen.getByRole('button', { name: /Save Rule/i }));

    expect(
      await screen.findByText(/Label name is required when "Apply Label" is enabled/i)
    ).toBeInTheDocument();

    const postCalls = fetchMock.mock.calls.filter(([, opts]) => opts?.method === 'POST');
    expect(postCalls).toHaveLength(0);
  });

  it('loads an existing rule into edit mode and submits PUT on update', async () => {
    const user = userEvent.setup();
    const existingRule = {
      id: 'rule-existing-1',
      name: 'Existing AST Rule',
      event_type: 'pull_request',
      conditions: {},
      actions: [{ type: 'ast_security_scan', value: '' }],
      is_active: true,
    };

    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/v1/repos/repo-123/rules') {
        return Promise.resolve({ ok: true, json: async () => [existingRule] });
      }
      if (url === '/api/v1/rules/rule-existing-1' && init?.method === 'PUT') {
        return Promise.resolve({ ok: true, json: async () => existingRule });
      }
      return Promise.resolve({ ok: true, json: async () => [] });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<RulesPage />);
    await screen.findByText('Existing AST Rule');

    await user.click(screen.getByRole('button', { name: /Edit rule "Existing AST Rule"/i }));

    expect(screen.getByDisplayValue('Existing AST Rule')).toBeInTheDocument();
    await user.click(screen.getByLabelText(/Run AI Pull Request Review/i));
    await user.click(screen.getByRole('button', { name: /Update Rule/i }));

    await waitFor(() => {
      const putCall = fetchMock.mock.calls.find(
        ([u, opts]) => u === '/api/v1/rules/rule-existing-1' && opts?.method === 'PUT'
      );
      expect(putCall).toBeDefined();
      const body = JSON.parse(putCall![1].body as string);
      expect(body.actions).toEqual([
        { type: 'ast_security_scan', value: '' },
        { type: 'ai_pr_review', value: '' },
      ]);
    });
  });
});
