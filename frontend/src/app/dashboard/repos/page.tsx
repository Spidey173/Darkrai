'use client';

import { useEffect, useState, useCallback } from 'react';
import Link from 'next/link';
import {
  GitBranch,
  Settings,
  Plus,
  Loader2,
  Link2,
  Trash2,
  RefreshCw,
} from 'lucide-react';
import styles from '../../../styles/dashboard.module.css';
import repoStyles from '../../../styles/repos.module.css';
import { apiFetch, readApiError } from '../../../lib/api';
import { DEMO_REPOS, isDemoMode } from '../../../lib/demo';
import { validateSlackWebhookUrlInput } from '../../../lib/validation';
import SlackConfigModal from '../../../components/SlackConfigModal';
import ConfirmModal from '../../../components/ConfirmModal';

interface ConnectedRepo {
  id: string;
  github_repo_id: number;
  name: string;
  owner: string;
  full_name: string;
  is_active: boolean;
  webhook_id: number | null;
  has_slack_webhook?: boolean;
}

interface GitHubRepoOption {
  github_repo_id: number;
  name: string;
  owner: string;
  full_name: string;
  description: string | null;
  private: boolean;
}

export default function ReposPage() {
  const [connectedRepos, setConnectedRepos] = useState<ConnectedRepo[]>([]);
  const [availableRepos, setAvailableRepos] = useState<GitHubRepoOption[]>([]);
  const [activeTab, setActiveTab] = useState<'connected' | 'add'>('connected');
  const [demoActive, setDemoActive] = useState(false);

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
  const [repoToDisconnect, setRepoToDisconnect] = useState<ConnectedRepo | null>(null);
  const [disconnecting, setDisconnecting] = useState(false);

  const fetchRepos = useCallback(async () => {
    if (isDemoMode()) {
      setDemoActive(true);
      setConnectedRepos(DEMO_REPOS);
      return;
    }
    try {
      const res = await apiFetch('/api/v1/repos');
      if (res.ok) {
        const data = await res.json();
        setConnectedRepos(data);
      }
    } catch (e) {
      console.error('Failed to load connected repositories:', e);
    }
  }, []);

  const fetchAvailableGitHubRepos = async () => {
    if (demoActive) return;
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
  }, [fetchRepos]);

  const handleTabChange = async (tab: 'connected' | 'add') => {
    setActiveTab(tab);
    setStatusNotice(null);
    if (tab === 'add' && availableRepos.length === 0 && !demoActive) {
      setSyncing(true);
      await fetchAvailableGitHubRepos();
      setSyncing(false);
    }
  };

  const handleConnectRepo = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting || demoActive) return;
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
    if (demoActive) return;
    const endpoint = `/api/v1/repos/${id}/${currentlyActive ? 'disable' : 'enable'}`;
    setStatusNotice(null);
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

  const confirmDisconnectRepo = async () => {
    if (demoActive || !repoToDisconnect || disconnecting) return;
    const targetRepo = repoToDisconnect;
    setDisconnecting(true);
    setStatusNotice(null);
    try {
      const res = await apiFetch(`/api/v1/repos/${targetRepo.id}`, { method: 'DELETE' });
      if (res.ok) {
        setRepoToDisconnect(null);
        await fetchRepos();
        setStatusNotice({
          type: 'success',
          message: `Disconnected ${targetRepo.full_name}.`,
        });
      } else {
        setRepoToDisconnect(null);
        setStatusNotice({
          type: 'error',
          message: await readApiError(res, 'Failed to disconnect repository.'),
        });
      }
    } catch {
      setRepoToDisconnect(null);
      setStatusNotice({
        type: 'error',
        message: 'Network error occurred while disconnecting repository.',
      });
    } finally {
      setDisconnecting(false);
    }
  };

  const openSlackModal = (repo: ConnectedRepo) => {
    if (demoActive) return;
    setSlackModalRepo(repo);
    setSlackInputUrl('');
    setSlackModalError('');
    setStatusNotice(null);
  };

  const closeSlackModal = useCallback(() => {
    if (slackSubmitting) return;
    setSlackModalRepo(null);
    setSlackInputUrl('');
    setSlackModalError('');
  }, [slackSubmitting]);

  const submitSlackWebhookUpdate = async (newUrl: string | null) => {
    if (!slackModalRepo || slackSubmitting || demoActive) return;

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
            <div className={styles.skeletonLine} style={{ height: '28px', width: '160px', marginBottom: '8px' }} />
            <div className={styles.skeletonLine} style={{ height: '16px', width: '240px' }} />
          </div>
        </div>
        <div className={repoStyles.repoGrid} style={{ padding: '0' }}>
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className={styles.skeletonCard} />
          ))}
        </div>
      </div>
    );
  }

  return (
    <div>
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
          disabled={demoActive}
          title={demoActive ? 'Disabled in read-only demo mode' : 'Add repository'}
          aria-label="Add repository"
        >
          <Plus size={15} aria-hidden="true" />
          Add Repository
        </button>
      </div>

      {statusNotice && (
        <div
          role={statusNotice.type === 'error' ? 'alert' : 'status'}
          className={statusNotice.type === 'error' ? styles.alertError : styles.alertSuccess}
        >
          {statusNotice.message}
        </div>
      )}

      <div className={repoStyles.tabs} role="tablist" aria-label="Repository sections">
        <button
          className={`${repoStyles.tab} ${activeTab === 'connected' ? repoStyles.tabActive : ''}`}
          onClick={() => handleTabChange('connected')}
          role="tab"
          aria-selected={activeTab === 'connected'}
          aria-controls="connected-panel"
          id="connected-tab"
        >
          Connected ({connectedRepos.length})
        </button>
        <button
          className={`${repoStyles.tab} ${activeTab === 'add' ? repoStyles.tabActive : ''}`}
          onClick={() => handleTabChange('add')}
          disabled={demoActive}
          role="tab"
          aria-selected={activeTab === 'add'}
          aria-controls="add-panel"
          id="add-tab"
        >
          Add Repository
        </button>
      </div>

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
                disabled={demoActive}
              >
                <Plus size={15} aria-hidden="true" />
                Connect Repository
              </button>
            </div>
          </div>
        ) : (
          <div className={repoStyles.repoGrid} style={{ padding: '0' }} role="list" aria-label="Connected repositories">
            {connectedRepos.map((repo, i) => {
              const hasSlack = Boolean(repo.has_slack_webhook);
              return (
                <article
                  key={repo.id}
                  className={repoStyles.repoCard}
                  style={{ animationDelay: `${i * 0.05}s` }}
                  role="listitem"
                >
                  <div className={repoStyles.repoCardTop}>
                    <h2 className={repoStyles.repoName}>
                      <GitBranch size={16} aria-hidden="true" style={{ color: 'var(--text-ghost)', flexShrink: 0 }} />
                      {repo.name}
                    </h2>
                    <p className={repoStyles.repoOwner}>{repo.owner}</p>
                    {hasSlack && (
                      <span className={repoStyles.slackBadge} aria-label="Slack connected">
                        <Link2 size={11} aria-hidden="true" />
                        Slack Connected
                      </span>
                    )}
                  </div>

                  <div className={repoStyles.repoCardDivider} aria-hidden="true" />

                  <div className={repoStyles.repoStatus}>
                    <div className={repoStyles.repoStatusLabel}>
                      <span
                        className={`${repoStyles.repoStatusText} ${
                          repo.is_active ? repoStyles.repoStatusTextActive : repoStyles.repoStatusTextInactive
                        }`}
                      >
                        {repo.is_active ? 'Monitoring Active' : 'Inactive'}
                      </span>
                      <span className={repoStyles.repoStatusSub}>Webhook status</span>
                    </div>
                    <label
                      className={repoStyles.toggle}
                      title={
                        demoActive
                          ? 'Disabled in read-only demo mode'
                          : repo.is_active
                          ? 'Disable webhook'
                          : 'Enable webhook'
                      }
                    >
                      <input
                        type="checkbox"
                        checked={repo.is_active}
                        disabled={demoActive}
                        onChange={() => handleToggleWebhook(repo.id, repo.is_active)}
                        aria-label={`Toggle webhook for ${repo.name}`}
                      />
                      <span className={repoStyles.toggleSlider} />
                    </label>
                  </div>

                  <div className={repoStyles.repoActions}>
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
                      disabled={demoActive}
                      aria-label={`Configure Slack for ${repo.name}`}
                    >
                      <Link2 size={14} aria-hidden="true" />
                      Configure Slack
                    </button>
                    <button
                      type="button"
                      className={`${styles.btn} ${styles.btnDanger} ${styles.btnIconOnly}`}
                      onClick={() => {
                        if (!demoActive) setRepoToDisconnect(repo);
                      }}
                      disabled={demoActive}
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

      <div
        id="add-panel"
        role="tabpanel"
        aria-labelledby="add-tab"
        hidden={activeTab !== 'add'}
        style={{ marginTop: '20px' }}
      >
        <div className={`${styles.formPanel} ${repoStyles.connectSection}`}>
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
                  disabled={demoActive}
                >
                  <option value={-1} disabled>Select a repository…</option>
                  {availableRepos.map((repo, idx) => (
                    <option key={repo.github_repo_id} value={idx}>
                      {repo.full_name}{repo.private ? ' (Private)' : ' (Public)'}
                    </option>
                  ))}
                </select>
              )}
              {!syncing && availableRepos.length === 0 && !demoActive && (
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
                disabled={demoActive}
              />
              <span id="slack-url-hint" className={styles.formHint}>
                Provide a Slack incoming webhook to enable Slack alert actions.
              </span>
            </div>

            <button
              type="submit"
              className={`${styles.btn} ${styles.btnPrimary} ${styles.btnFull} ${styles.btnLg}`}
              disabled={submitting || demoActive}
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

      {slackModalRepo && (
        <SlackConfigModal
          repo={slackModalRepo}
          slackInputUrl={slackInputUrl}
          error={slackModalError}
          submitting={slackSubmitting}
          onInputChange={setSlackInputUrl}
          onSave={handleSaveSlackWebhook}
          onRemove={handleRemoveSlackWebhook}
          onClose={closeSlackModal}
        />
      )}

      {repoToDisconnect && (
        <ConfirmModal
          title="Disconnect Repository"
          description={`Disconnect ${repoToDisconnect.full_name}? All webhook automations for this repository will stop.`}
          confirmLabel="Disconnect"
          submitting={disconnecting}
          onConfirm={confirmDisconnectRepo}
          onCancel={() => {
            if (!disconnecting) setRepoToDisconnect(null);
          }}
        />
      )}
    </div>
  );
}
