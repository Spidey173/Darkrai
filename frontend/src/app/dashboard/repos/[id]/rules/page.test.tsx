import { render, screen, waitFor, within } from '@testing-library/react';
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

    await screen.findByLabelText(/Rule Name/i);

    expect(screen.getByLabelText(/Run Python AST Security Scan/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Run AI Pull Request Review/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Auto-Label Semantically/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Apply Label to Issue \/ PR/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Post Comment/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/Send Slack Notification/i)).toBeInTheDocument();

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

  it('supports creating compound advanced rules with ast_risk, regex_match, in_list, and is_false', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/v1/repos/repo-123/rules' && init?.method === 'POST') {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            id: 'rule-adv-1',
            name: 'High Risk PR Gate',
            event_type: 'pull_request',
            conditions: {
              match: 'any',
              rules: [
                { field: 'ast_risk', operator: 'gt', value: 70 },
                { field: 'title', operator: 'regex_match', value: '^hotfix:' },
                { field: 'base.ref', operator: 'in_list', value: ['main', 'release'] },
                { field: 'is_safe', operator: 'is_false' },
              ],
            },
            actions: [{ type: 'ast_security_scan', value: '' }],
            is_active: true,
          }),
        });
      }
      return Promise.resolve({ ok: true, json: async () => [] });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<RulesPage />);
    await screen.findByLabelText(/Rule Name/i);

    await user.type(screen.getByLabelText(/Rule Name/i), 'High Risk PR Gate');
    await user.selectOptions(screen.getByLabelText(/Event Source/i), 'pull_request');
    await user.click(screen.getByLabelText(/Use Advanced Conditions/i));

    // Condition 1 defaults to ast_risk gt 50 -> change value to 70
    const val1 = screen.getByLabelText(/Condition 1 value/i);
    await user.clear(val1);
    await user.type(val1, '70');

    // Add Condition 2: title regex_match ^hotfix:
    await user.click(screen.getByRole('button', { name: /Add Condition/i }));
    await user.selectOptions(screen.getByLabelText(/Compound Match Logic/i), 'any');
    await user.selectOptions(screen.getByLabelText(/Condition 2 field/i), 'title');
    await user.selectOptions(screen.getByLabelText(/Condition 2 operator/i), 'regex_match');
    await user.type(screen.getByLabelText(/Condition 2 value/i), '^hotfix:');

    // Add Condition 3: base.ref in_list main, release
    await user.click(screen.getByRole('button', { name: /Add Condition/i }));
    await user.selectOptions(screen.getByLabelText(/Condition 3 field/i), 'base.ref');
    await user.selectOptions(screen.getByLabelText(/Condition 3 operator/i), 'in_list');
    await user.type(screen.getByLabelText(/Condition 3 value/i), 'main, release');

    // Add Condition 4: is_safe is_false (no value input rendered)
    await user.click(screen.getByRole('button', { name: /Add Condition/i }));
    await user.selectOptions(screen.getByLabelText(/Condition 4 field/i), 'is_safe');
    await user.selectOptions(screen.getByLabelText(/Condition 4 operator/i), 'is_false');
    expect(screen.queryByLabelText(/Condition 4 value/i)).not.toBeInTheDocument();

    await user.click(screen.getByLabelText(/Run Python AST Security Scan/i));
    await user.click(screen.getByRole('button', { name: /Save Rule/i }));

    await waitFor(() => {
      const postCall = fetchMock.mock.calls.find(
        ([u, opts]) => u === '/api/v1/repos/repo-123/rules' && opts?.method === 'POST'
      );
      expect(postCall).toBeDefined();
      const body = JSON.parse(postCall![1].body as string);
      expect(body.conditions).toEqual({
        match: 'any',
        rules: [
          { field: 'ast_risk', operator: 'gt', value: 70 },
          { field: 'title', operator: 'regex_match', value: '^hotfix:' },
          { field: 'base.ref', operator: 'in_list', value: ['main', 'release'] },
          { field: 'is_safe', operator: 'is_false' },
        ],
      });
    });
  });

  it('rejects invalid regex patterns client-side in advanced mode', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => [] });
    vi.stubGlobal('fetch', fetchMock);

    render(<RulesPage />);
    await screen.findByLabelText(/Rule Name/i);

    await user.type(screen.getByLabelText(/Rule Name/i), 'Bad Regex Rule');
    await user.click(screen.getByLabelText(/Use Advanced Conditions/i));
    await user.selectOptions(screen.getByLabelText(/Condition 1 field/i), 'title');
    await user.selectOptions(screen.getByLabelText(/Condition 1 operator/i), 'regex_match');
    const val1 = screen.getByLabelText(/Condition 1 value/i);
    await user.clear(val1);
    await user.type(val1, '[[unclosed');
    await user.click(screen.getByLabelText(/Run Python AST Security Scan/i));

    await user.click(screen.getByRole('button', { name: /Save Rule/i }));

    expect(
      await screen.findByText(/invalid regular expression syntax/i)
    ).toBeInTheDocument();

    const postCalls = fetchMock.mock.calls.filter(([, opts]) => opts?.method === 'POST');
    expect(postCalls).toHaveLength(0);
  });

  it('loads an existing compound rule into edit mode and submits PUT on update', async () => {
    const user = userEvent.setup();
    const existingRule = {
      id: 'rule-existing-1',
      name: 'Existing Compound Rule',
      event_type: 'pull_request',
      conditions: {
        match: 'all',
        rules: [
          { field: 'ast_risk', operator: 'gte', value: 30 },
          { field: 'user.login', operator: 'in_list', value: ['alice', 'bob'] },
        ],
      },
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
    await screen.findByText('Existing Compound Rule');

    await user.click(screen.getByRole('button', { name: /Edit rule "Existing Compound Rule"/i }));

    expect(screen.getByDisplayValue('Existing Compound Rule')).toBeInTheDocument();
    expect(screen.getByDisplayValue('30')).toBeInTheDocument();
    expect(screen.getByDisplayValue('alice, bob')).toBeInTheDocument();

    await user.click(screen.getByLabelText(/Run AI Pull Request Review/i));
    await user.click(screen.getByRole('button', { name: /Update Rule/i }));

    await waitFor(() => {
      const putCall = fetchMock.mock.calls.find(
        ([u, opts]) => u === '/api/v1/rules/rule-existing-1' && opts?.method === 'PUT'
      );
      expect(putCall).toBeDefined();
      const body = JSON.parse(putCall![1].body as string);
      expect(body.conditions).toEqual(existingRule.conditions);
      expect(body.actions).toEqual([
        { type: 'ast_security_scan', value: '' },
        { type: 'ai_pr_review', value: '' },
      ]);
    });
  });

  it('opens ConfirmModal instead of window.confirm when deleting a rule', async () => {
    const user = userEvent.setup();
    const existingRule = {
      id: 'rule-del-1',
      name: 'Rule To Delete',
      event_type: 'issues',
      conditions: {},
      actions: [{ type: 'add_label', value: 'bug' }],
      is_active: true,
    };

    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/v1/repos/repo-123/rules') {
        return Promise.resolve({ ok: true, json: async () => [existingRule] });
      }
      if (url === '/api/v1/rules/rule-del-1' && init?.method === 'DELETE') {
        return Promise.resolve({ ok: true, json: async () => ({}) });
      }
      return Promise.resolve({ ok: true, json: async () => [] });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<RulesPage />);
    await screen.findByText('Rule To Delete');

    await user.click(screen.getByRole('button', { name: /Delete rule "Rule To Delete"/i }));
    const dialog = screen.getByRole('dialog');
    expect(dialog).toHaveTextContent(/Delete Automation Rule/i);

    await user.click(within(dialog).getByRole('button', { name: /Delete Rule/i }));

    await waitFor(() => {
      expect(screen.queryByText('Rule To Delete')).not.toBeInTheDocument();
    });
    const deleteCall = fetchMock.mock.calls.find(
      ([u, opts]) => u === '/api/v1/rules/rule-del-1' && opts?.method === 'DELETE'
    );
    expect(deleteCall).toBeDefined();
  });
});
