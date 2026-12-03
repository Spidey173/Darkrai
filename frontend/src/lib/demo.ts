export interface DemoUserProfile {
  github_username: string;
  email: string | null;
  avatar_url: string | null;
}

const DEMO_STORAGE_KEY = 'darkrai_demo_mode';

/**
 * Returns true only when read-only demo mode is explicitly enabled via
 * NEXT_PUBLIC_DEMO_MODE=true or ?demo=1 / ?demo=true query parameter.
 */
export function isDemoMode(): boolean {
  if (process.env.NEXT_PUBLIC_DEMO_MODE === 'true') {
    return true;
  }
  if (typeof window === 'undefined') {
    return false;
  }
  try {
    const params = new URLSearchParams(window.location.search);
    const param = params.get('demo');
    if (param === '1' || param === 'true') {
      sessionStorage.setItem(DEMO_STORAGE_KEY, '1');
      return true;
    }
    if (param === '0' || param === 'false') {
      sessionStorage.removeItem(DEMO_STORAGE_KEY);
      return false;
    }
    return sessionStorage.getItem(DEMO_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

export function clearDemoMode(): void {
  if (typeof window === 'undefined') return;
  try {
    sessionStorage.removeItem(DEMO_STORAGE_KEY);
  } catch {
    // ignore storage errors
  }
}

export const DEMO_USER: DemoUserProfile = {
  github_username: 'demo-viewer',
  email: 'demo@darkrai.local',
  avatar_url: null,
};

export const DEMO_STATS = {
  total_events: 14,
  successful_events: 12,
  failed_events: 2,
  total_actions: 21,
  active_repositories: 2,
};

export const DEMO_QUEUE_METRICS = {
  backend: 'redis',
  is_running: true,
  pending_events: 0,
  dlq_events: 2,
  total_enqueued: 14,
  total_processed: 12,
  total_retries: 3,
  total_dlq: 2,
};

export const DEMO_EVENTS = [
  {
    id: 'demo-evt-1',
    delivery_id: 'demo-delivery-001',
    event_type: 'pull_request',
    action: 'opened',
    status: 'completed',
    retry_count: 0,
    error_message: null,
    created_at: new Date(Date.now() - 120_000).toISOString(),
    processed_at: new Date(Date.now() - 118_000).toISOString(),
    actions: [
      {
        id: 'demo-act-1',
        action_type: 'ast_security_scan',
        status: 'success',
        details: {
          is_safe: false,
          risk_score: 40,
          findings: [
            {
              rule_id: 'AST_SEC_002_COMMAND_INJECTION',
              severity: 'CRITICAL',
              line: 42,
              message: "Subprocess invoked with 'shell=True'.",
            },
          ],
        },
        created_at: new Date(Date.now() - 119_000).toISOString(),
      },
      {
        id: 'demo-act-2',
        action_type: 'ai_pr_review',
        status: 'success',
        details: { provider: 'ast_heuristic_engine' },
        created_at: new Date(Date.now() - 118_000).toISOString(),
      },
    ],
  },
  {
    id: 'demo-evt-2',
    delivery_id: 'demo-delivery-002',
    event_type: 'issues',
    action: 'opened',
    status: 'dlq',
    retry_count: 3,
    error_message: 'Simulated demo DLQ item (writes disabled in read-only demo mode).',
    created_at: new Date(Date.now() - 600_000).toISOString(),
    processed_at: null,
    actions: [],
  },
];

export const DEMO_LOGS = [
  {
    type: 'system:demo_mode',
    level: 'INFO',
    timestamp: new Date().toISOString(),
    data: { message: 'Read-only demo mode active. Mock telemetry displayed; write actions disabled.' },
  },
  {
    type: 'ast_scan:completed',
    level: 'WARNING',
    timestamp: new Date(Date.now() - 119_000).toISOString(),
    data: { event_id: 'demo-evt-1', is_safe: false, risk_score: 40, findings: 1 },
  },
];

export const DEMO_REPOS = [
  {
    id: 'demo-repo-1',
    github_repo_id: 100001,
    name: 'payments-api',
    owner: 'demo-org',
    full_name: 'demo-org/payments-api',
    is_active: true,
    webhook_id: 9001,
    has_slack_webhook: true,
    slack_webhook_url: null,
  },
  {
    id: 'demo-repo-2',
    github_repo_id: 100002,
    name: 'ml-pipeline',
    owner: 'demo-org',
    full_name: 'demo-org/ml-pipeline',
    is_active: true,
    webhook_id: 9002,
    has_slack_webhook: false,
    slack_webhook_url: null,
  },
];

export const DEMO_RULES = [
  {
    id: 'demo-rule-1',
    name: 'PR AST Security & AI Review',
    event_type: 'pull_request',
    conditions: {
      match: 'any' as const,
      rules: [
        { field: 'ast_risk', operator: 'gt' as const, value: 20 },
        { field: 'base.ref', operator: 'in_list' as const, value: ['main', 'release'] },
      ],
    },
    actions: [
      { type: 'ast_security_scan' as const, value: '' },
      { type: 'ai_pr_review' as const, value: '' },
      { type: 'auto_label_semantic' as const, value: '' },
    ],
    is_active: true,
  },
];
