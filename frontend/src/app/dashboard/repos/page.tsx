'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import {
  GitBranch,
  Settings,
  Plus,
  Loader2,
  Link2,
  Trash2,
  RefreshCw,
  X,
} from 'lucide-react';
import styles from '../../../styles/dashboard.module.css';
import { apiFetch, readApiError } from '../../../lib/api';

interface ConnectedRepo {
  id: string;
  github_repo_id: number;
  name: string;
  owner: string;
  full_name: string;
  is_active: boolean;
  webhook_id: number | null;
  has_slack_webhook?: boolean;
  slack_webhook_url?: string | null;
}

interface GitHubRepoOption {
  github_repo_id: number;
  name: string;
  owner: string;
  full_name: string;
  description: string | null;
  private: boolean;
}

const SLACK_PATH_RE = /^\/services\/T[A-Za-z0-9]+\/B[A-Za-z0-9]+\/[A-Za-z0-9_-]{8,}$/;

function validateSlackWebhookUrlInput(rawUrl: string): string | null {
  const cleaned = rawUrl.trim();
  if (!cleaned) {
    return 'Please enter a Slack incoming webhook URL.';
  }
  if (cleaned.length > 512) {
    return 'Slack webhook URL exceeds the maximum length of 512 characters.';
  }
  if (/\s/.test(cleaned)) {
    return 'Slack webhook URL must not contain whitespace.';
  }

  let parsed: URL;
  try {
    parsed = new URL(cleaned);
  } catch {
    return 'Enter a valid URL starting with https://hooks.slack.com/services/...';
  }

  if (parsed.protocol !== 'https:') {
    return 'Slack webhook URL must use HTTPS.';
  }
  if (parsed.username || parsed.password) {
    return 'Slack webhook URL must not contain embedded credentials.';
  }
  if (parsed.hostname.toLowerCase() !== 'hooks.slack.com') {
    return 'Slack webhook URL must target https://hooks.slack.com/services/...';
  }
  if (parsed.port && parsed.port !== '443') {
    return 'Slack webhook URL must use the standard HTTPS port (443).';
  }
  if (!SLACK_PATH_RE.test(parsed.pathname)) {
    return 'Slack webhook URL path must match /services/T.../B.../<token>.';
  }
  if (parsed.search || parsed.hash) {
    return 'Slack webhook URL must not contain query parameters or fragments.';
  }

  return null;
}

export default function ReposPage() {
  const [connectedRepos, setConnectedRepos] = useState<ConnectedRepo[]>([]);
  const [availableRepos, setAvailableRepos] = useState<GitHubRepoOption[]>([]);
  const [activeTab, setActiveTab] = useState<'connected' | 'add'>('connected');

  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [statusNotice, setStatusNotice] = useState<{
    type: 'success' | 'error';
    message: string;
  } | null>(null);

  const [selectedRepoIndex, setSelectedRepoIndex] = useState<number>(-1);
  const [slackWebhookUrl, setSlackWebhookUrl] = useState('');

  // Configure Slack modal state (never stores/displays existing secret URL)
  const [slackModalRepo, setSlackModalRepo] = useState<ConnectedRepo | null>(null);
  const [slackInputUrl, setSlackInputUrl] = useState('');
  const [slackModalError, setSlackModalError] = useState('');
  const [slackSubmitting, setSlackSubmitting] = useState(false);

  const fetchRepos = async () => {
    try {
      const res = await apiFetch('/api/v1/repos');
      if (res.ok) {
        const data = await res.json();
        setConnectedRepos(data);
      }
    } catch (e) {
      console.error('Failed to load connected repositories:', e);
    }
  };

  const fetchAvailableGitHubRepos = async () => {
    try {
      const res = await apiFetch('/api/v1/repos/github');
      if (res.ok) {
        const data = await res.json();
        setAvailableRepos(data);
      }
    } catch (e) {
      console.error('Failed to load GitHub repositories:', e);
    }
  };

  useEffect(() => {
    const init = async () => {
      setLoading(true);
      await fetchRepos();
      setLoading(false);
    };
    init();
  }, []);

  useEffect(() => {
    if (!slackModalRepo) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !slackSubmitting) {
        setSlackModalRepo(null);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [slackModalRepo, slackSubmitting]);

  const handleTabChange = async (tab: 'connected' | 'add') => {
    setActiveTab(tab);
    setStatusNotice(null);
    if (tab === 'add' && availableRepos.length === 0) {
      setSyncing(true);
      await fetchAvailableGitHubRepos();
      setSyncing(false);
    }
  };

  const handleConnectRepo = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    if (selectedRepoIndex < 0) {
      setErrorMsg('Please select a repository.');
      return;
    }

    const trimmedSlack = slackWebhookUrl.trim();
    if (trimmedSlack) {
      const validationErr = validateSlackWebhookUrlInput(trimmedSlack);
      if (validationErr) {
        setErrorMsg(validationErr);
        return;
      }
    }

    setErrorMsg('');
    setSubmitting(true);
    const target = availableRepos[selectedRepoIndex];

    try {
      const res = await apiFetch('/api/v1/repos/connect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          github_repo_id: target.github_repo_id,
          name: target.name,
          owner: target.owner,
          full_name: target.full_name,
          slack_webhook_url: trimmedSlack || null,
        }),
      });

      if (res.ok) {
        setSlackWebhookUrl('');
        setSelectedRepoIndex(-1);
        await fetchRepos();
        setActiveTab('connected');
        setStatusNotice({
          type: 'success',
          message: `Connected ${target.full_name}.`,
        });
      } else {
        setErrorMsg(await readApiError(res, 'Failed to connect repository.'));
      }
    } catch {
      setErrorMsg('Network error occurred.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleToggleWebhook = async (id: string, currentlyActive: boolean) => {
    const endpoint = `/api/v1/repos/${id}/${currentlyActive ? 'disable' : 'enable'}`;
    setStatusNotice(null);
    // Optimistic update
    setConnectedRepos((prev) =>
      prev.map((r) => (r.id === id ? { ...r, is_active: !currentlyActive } : r))
    );
    try {
      const res = await apiFetch(endpoint, { method: 'POST' });
      if (!res.ok) {
        setConnectedRepos((prev) =>
          prev.map((r) => (r.id === id ? { ...r, is_active: currentlyActive } : r))
        );
        setStatusNotice({
          type: 'error',
          message: await readApiError(res, 'Failed to update webhook status.'),
        });
      } else {
        await fetchRepos();
      }
    } catch {
      setConnectedRepos((prev) =>
        prev.map((r) => (r.id === id ? { ...r, is_active: currentlyActive } : r))
      );
      setStatusNotice({
        type: 'error',
        message: 'Network error while updating webhook status.',
      });
    }
  };

  const handleDisconnectRepo = async (id: string) => {
    if (!confirm('Disconnect this repository? All webhook automations will stop.')) return;
    setStatusNotice(null);
    try {
      const res = await apiFetch(`/api/v1/repos/${id}`, { method: 'DELETE' });
      if (res.ok) {
        await fetchRepos();
      } else {
        setStatusNotice({
          type: 'error',
          message: await readApiError(res, 'Failed to disconnect repository.'),
        });
      }
    } catch {
      setStatusNotice({
        type: 'error',
        message: 'Network error occurred while disconnecting repository.',
      });
    }
  };

  const openSlackModal = (repo: ConnectedRepo) => {
    setSlackModalRepo(repo);
    setSlackInputUrl('');
    setSlackModalError('');
    setStatusNotice(null);
  };

  const closeSlackModal = () => {
    if (slackSubmitting) return;
    setSlackModalRepo(null);
    setSlackInputUrl('');
    setSlackModalError('');
  };

  const submitSlackWebhookUpdate = async (newUrl: string | null) => {
    if (!slackModalRepo || slackSubmitting) return;

    if (newUrl !== null) {
      const validationErr = validateSlackWebhookUrlInput(newUrl);
      if (validationErr) {
        setSlackModalError(validationErr);
        return;
      }
    }

    const targetRepo = slackModalRepo;
    setSlackModalError('');
    setSlackSubmitting(true);

    try {
      const res = await apiFetch(`/api/v1/repos/${targetRepo.id}/slack-webhook`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          slack_webhook_url: newUrl ? newUrl.trim() : null,
        }),
      });

      if (!res.ok) {
        setSlackModalError(
          await readApiError(res, 'Failed to update Slack webhook configuration.')
        );
        return;
      }

      const updated: ConnectedRepo = await res.json();
      setConnectedRepos((prev) =>
        prev.map((r) => (r.id === updated.id ? { ...r, ...updated } : r))
      );
      setSlackModalRepo(null);
      setSlackInputUrl('');
      setStatusNotice({
        type: 'success',
        message: newUrl
          ? `Slack webhook saved for ${targetRepo.full_name}.`
          : `Slack webhook removed for ${targetRepo.full_name}.`,
      });
    } catch {
      setSlackModalError('Network error while saving Slack webhook configuration.');
    } finally {
      setSlackSubmitting(false);
    }
  };

  const handleSaveSlackWebhook = async (e: React.FormEvent) => {
    e.preventDefault();
    await submitSlackWebhookUpdate(slackInputUrl.trim());
  };

  const handleRemoveSlackWebhook = async () => {
    await submitSlackWebhookUpdate(null);
  };

  if (loading) {
    return (
      <div role="status" aria-label="Loading repositories">
        <div className={styles.pageHeader}>
          <div className={styles.pageHeaderLeft}>
            <div className={`${styles.skeletonLine}`} style={{ height: '28px', width: '160px', marginBottom: '8px' }} />
            <div className={`${styles.skeletonLine}`} style={{ height: '16px', width: '240px' }} />
          </div>
        </div>
        <div className={styles.repoGrid} style={{ padding: '0' }}>
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className={styles.skeletonCard} />
          ))}
        </div>
      </div>
    );
  }

  return (
    <div>
      {/* ── Page header ──────────────────────────── */}
      <div className={styles.pageHeader}>
        <div className={styles.pageHeaderLeft}>
          <h1 className={styles.pageTitle}>Repositories</h1>
          <p className={styles.pageSubtitle}>
            {connectedRepos.length} connected · manage webhooks and automation rules
          </p>
        </div>
        <button
          className={`${styles.btn} ${styles.btnGhost}`}
          onClick={() => handleTabChange('add')}
          aria-label="Add repository"
        >
          <Plus size={15} aria-hidden="true" />
          Add Repository
        </button>
      </div>

      {statusNotice && (
        <div
          role={statusNotice.type === 'error' ? 'alert' : 'status'}
          className={
            statusNotice.type === 'error' ? styles.alertError : styles.alertSuccess
          }
        >
          {statusNotice.message}
        </div>
      )}

      {/* ── Tabs ─────────────────────────────────── */}
      <div className={styles.tabs} role="tablist" aria-label="Repository sections">
        <button
          className={`${styles.tab} ${activeTab === 'connected' ? styles.tabActive : ''}`}
          onClick={() => handleTabChange('connected')}
          role="tab"
          aria-selected={activeTab === 'connected'}
          aria-controls="connected-panel"
          id="connected-tab"
        >
          Connected ({connectedRepos.length})
        </button>
        <button
          className={`${styles.tab} ${activeTab === 'add' ? styles.tabActive : ''}`}
          onClick={() => handleTabChange('add')}
          role="tab"
          aria-selected={activeTab === 'add'}
          aria-controls="add-panel"
          id="add-tab"
        >
          Add Repository
        </button>
      </div>

      {/* ── Connected tab ────────────────────────── */}
      <div
        id="connected-panel"
        role="tabpanel"
        aria-labelledby="connected-tab"
        hidden={activeTab !== 'connected'}
        style={{ marginTop: '20px' }}
      >
        {connectedRepos.length === 0 ? (
          <div className={styles.sectionCard}>
            <div className={styles.emptyState}>
              <div className={styles.emptyIcon} aria-hidden="true">
                <GitBranch size={28} />
              </div>
              <p className={styles.emptyTitle}>No repositories connected</p>
              <p className={styles.emptyDesc}>
                Add your first GitHub repository to start configuring webhook automation rules.
              </p>
              <button
                className={`${styles.btn} ${styles.btnPrimary}`}
                onClick={() => handleTabChange('add')}
              >
                <Plus size={15} aria-hidden="true" />
                Connect Repository
              </button>
            </div>
          </div>
        ) : (
          <div className={styles.repoGrid} style={{ padding: '0' }} role="list" aria-label="Connected repositories">
            {connectedRepos.map((repo, i) => {
              const hasSlack = Boolean(repo.has_slack_webhook || repo.slack_webhook_url);
              return (
                <article
                  key={repo.id}
                  className={styles.repoCard}
                  style={{ animationDelay: `${i * 0.05}s` }}
                  role="listitem"
                >
                  <div className={styles.repoCardTop}>
                    <h2 className={styles.repoName}>
                      <GitBranch size={16} aria-hidden="true" style={{ color: 'var(--text-ghost)', flexShrink: 0 }} />
                      {repo.name}
                    </h2>
                    <p className={styles.repoOwner}>{repo.owner}</p>
                    {hasSlack && (
                      <span className={styles.slackBadge} aria-label="Slack connected">
                        <Link2 size={11} aria-hidden="true" />
                        Slack Connected
                      </span>
                    )}
                  </div>

                  <div className={styles.repoCardDivider} aria-hidden="true" />

                  {/* Status toggle */}
                  <div className={styles.repoStatus}>
                    <div className={styles.repoStatusLabel}>
                      <span
                        className={`${styles.repoStatusText} ${
                          repo.is_active
                            ? styles.repoStatusTextActive
                            : styles.repoStatusTextInactive
                        }`}
                      >
                        {repo.is_active ? 'Monitoring Active' : 'Inactive'}
                      </span>
                      <span className={styles.repoStatusSub}>Webhook status</span>
                    </div>
                    <label className={styles.toggle} title={repo.is_active ? 'Disable webhook' : 'Enable webhook'}>
                      <input
                        type="checkbox"
                        checked={repo.is_active}
                        onChange={() => handleToggleWebhook(repo.id, repo.is_active)}
                        aria-label={`Toggle webhook for ${repo.name}`}
                      />
                      <span className={styles.toggleSlider} />
                    </label>
                  </div>

                  {/* Action buttons */}
                  <div className={styles.repoActions}>
                    <Link
                      href={`/dashboard/repos/${repo.id}/rules`}
                      className={`${styles.btn} ${styles.btnGhost}`}
                      style={{ flex: 1 }}
                      aria-label={`Manage rules for ${repo.name}`}
                    >
                      <Settings size={14} aria-hidden="true" />
                      Rules
                    </Link>
                    <button
                      type="button"
                      className={`${styles.btn} ${styles.btnGhost}`}
                      onClick={() => openSlackModal(repo)}
                      aria-label={`Configure Slack for ${repo.name}`}
                    >
                      <Link2 size={14} aria-hidden="true" />
                      Configure Slack
                    </button>
                    <button
                      type="button"
                      className={`${styles.btn} ${styles.btnDanger} ${styles.btnIconOnly}`}
                      onClick={() => handleDisconnectRepo(repo.id)}
                      aria-label={`Disconnect ${repo.name}`}
                      title="Disconnect repository"
                    >
                      <Trash2 size={14} aria-hidden="true" />
                    </button>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>

      {/* ── Add Repository tab ───────────────────── */}
      <div
        id="add-panel"
        role="tabpanel"
        aria-labelledby="add-tab"
        hidden={activeTab !== 'add'}
        style={{ marginTop: '20px' }}
      >
        <div className={`${styles.formPanel} ${styles.connectSection}`}>
          <h2 className={styles.formPanelTitle}>Connect a Repository</h2>

          {errorMsg && (
            <div className={styles.alertError} role="alert">{errorMsg}</div>
          )}

          <form onSubmit={handleConnectRepo} noValidate>
            <div className={styles.formGroup}>
              <label htmlFor="repo-select" className={styles.formLabel}>
                GitHub Repository
              </label>
              {syncing ? (
                <div style={{ display: 'flex', alignItems: 'center', gap: '10px', color: 'var(--text-muted)', fontSize: '0.875rem' }}>
                  <Loader2 size={16} style={{ animation: 'spin 0.8s linear infinite' }} aria-hidden="true" />
                  Loading your repositories…
                </div>
              ) : (
                <select
                  id="repo-select"
                  className={styles.select}
                  value={selectedRepoIndex}
                  onChange={(e) => setSelectedRepoIndex(Number(e.target.value))}
                  aria-required="true"
                >
                  <option value={-1} disabled>Select a repository…</option>
                  {availableRepos.map((repo, idx) => (
                    <option key={repo.github_repo_id} value={idx}>
                      {repo.full_name}{repo.private ? ' (Private)' : ' (Public)'}
                    </option>
                  ))}
                </select>
              )}
              {!syncing && availableRepos.length === 0 && (
                <button
                  type="button"
                  className={`${styles.btn} ${styles.btnGhost}`}
                  onClick={async () => {
                    setSyncing(true);
                    await fetchAvailableGitHubRepos();
                    setSyncing(false);
                  }}
                  style={{ width: 'fit-content' }}
                >
                  <RefreshCw size={14} aria-hidden="true" />
                  Load Repositories
                </button>
              )}
            </div>

            <div className={styles.formSectionDivider} aria-hidden="true" />
            <p className={styles.formSectionTitle}>Optional Integrations</p>

            <div className={styles.formGroup}>
              <label htmlFor="slack-url" className={styles.formLabel}>
                Slack Incoming Webhook URL
              </label>
              <input
                id="slack-url"
                type="url"
                className={styles.input}
                placeholder="https://hooks.slack.com/services/…"
                value={slackWebhookUrl}
                onChange={(e) => setSlackWebhookUrl(e.target.value)}
                autoComplete="off"
                aria-describedby="slack-url-hint"
              />
              <span id="slack-url-hint" className={styles.formHint}>
                Provide a Slack incoming webhook to enable Slack alert actions.
              </span>
            </div>

            <button
              type="submit"
              className={`${styles.btn} ${styles.btnPrimary} ${styles.btnFull} ${styles.btnLg}`}
              disabled={submitting}
              aria-busy={submitting}
            >
              {submitting ? (
                <>
                  <Loader2 size={16} style={{ animation: 'spin 0.8s linear infinite' }} aria-hidden="true" />
                  Connecting…
                </>
              ) : (
                <>
                  <Plus size={16} aria-hidden="true" />
                  Save & Enable Repository
                </>
              )}
            </button>
          </form>
        </div>
      </div>

      {/* ── Configure Slack Modal ────────────────── */}
      {slackModalRepo && (
        <div
          className={styles.modalOverlay}
          onClick={closeSlackModal}
          role="presentation"
        >
          <div
            className={styles.modalDialog}
            role="dialog"
            aria-modal="true"
            aria-labelledby="slack-modal-title"
            onClick={(e) => e.stopPropagation()}
          >
            <div className={styles.modalHeader}>
              <div>
                <h2 id="slack-modal-title" className={styles.modalTitle}>
                  Configure Slack Webhook
                </h2>
                <p className={styles.modalSubtitle}>
                  {slackModalRepo.full_name} ·{' '}
                  {slackModalRepo.has_slack_webhook
                    ? 'Webhook currently configured (stored encrypted)'
                    : 'No webhook configured'}
                </p>
              </div>
              <button
                type="button"
                className={`${styles.btn} ${styles.btnGhost} ${styles.btnIconOnly}`}
                onClick={closeSlackModal}
                disabled={slackSubmitting}
                aria-label="Close Slack configuration modal"
              >
                <X size={14} aria-hidden="true" />
              </button>
            </div>

            {slackModalError && (
              <div className={styles.alertError} role="alert">
                {slackModalError}
              </div>
            )}

            <form onSubmit={handleSaveSlackWebhook} noValidate>
              <div className={styles.formGroup}>
                <label htmlFor="modal-slack-url" className={styles.formLabel}>
                  {slackModalRepo.has_slack_webhook
                    ? 'New Slack Incoming Webhook URL'
                    : 'Slack Incoming Webhook URL'}
                </label>
                <input
                  id="modal-slack-url"
                  type="url"
                  className={styles.input}
                  placeholder="https://hooks.slack.com/services/T.../B.../..."
                  value={slackInputUrl}
                  onChange={(e) => setSlackInputUrl(e.target.value)}
                  disabled={slackSubmitting}
                  autoComplete="off"
                  aria-describedby="modal-slack-hint"
                />
                <span id="modal-slack-hint" className={styles.formHint}>
                  {slackModalRepo.has_slack_webhook
                    ? 'Existing webhook URLs are encrypted and never displayed. Enter a new URL to rotate it, or remove the integration below.'
                    : 'Must be an HTTPS hooks.slack.com incoming webhook URL.'}
                </span>
              </div>

              <div className={styles.modalFooter}>
                {(slackModalRepo.has_slack_webhook || slackModalRepo.slack_webhook_url) && (
                  <button
                    type="button"
                    className={`${styles.btn} ${styles.btnDanger}`}
                    onClick={handleRemoveSlackWebhook}
                    disabled={slackSubmitting}
                    aria-busy={slackSubmitting}
                    style={{ marginRight: 'auto' }}
                  >
                    {slackSubmitting ? 'Working…' : 'Remove Webhook'}
                  </button>
                )}
                <button
                  type="button"
                  className={`${styles.btn} ${styles.btnGhost}`}
                  onClick={closeSlackModal}
                  disabled={slackSubmitting}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className={`${styles.btn} ${styles.btnPrimary}`}
                  disabled={slackSubmitting}
                  aria-busy={slackSubmitting}
                >
                  {slackSubmitting ? (
                    <>
                      <Loader2 size={14} style={{ animation: 'spin 0.8s linear infinite' }} aria-hidden="true" />
                      Saving…
                    </>
                  ) : slackModalRepo.has_slack_webhook ? (
                    'Update Webhook'
                  ) : (
                    'Save Webhook'
                  )}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
