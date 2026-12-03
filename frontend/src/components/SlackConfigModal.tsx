'use client';

import { useEffect } from 'react';
import { Loader2, X } from 'lucide-react';
import dashboardStyles from '../styles/dashboard.module.css';
import styles from '../styles/slack.module.css';

export interface SlackModalRepo {
  id: string;
  full_name: string;
  has_slack_webhook?: boolean;
}

interface SlackConfigModalProps {
  repo: SlackModalRepo;
  slackInputUrl: string;
  error: string;
  submitting: boolean;
  onInputChange: (val: string) => void;
  onSave: (e: React.FormEvent) => void;
  onRemove: () => void;
  onClose: () => void;
}

export default function SlackConfigModal({
  repo,
  slackInputUrl,
  error,
  submitting,
  onInputChange,
  onSave,
  onRemove,
  onClose,
}: SlackConfigModalProps) {
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !submitting) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [submitting, onClose]);

  const hasExisting = Boolean(repo.has_slack_webhook);

  return (
    <div className={styles.modalOverlay} onClick={onClose} role="presentation">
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
              {repo.full_name} ·{' '}
              {repo.has_slack_webhook
                ? 'Webhook currently configured (stored encrypted)'
                : 'No webhook configured'}
            </p>
          </div>
          <button
            type="button"
            className={`${dashboardStyles.btn} ${dashboardStyles.btnGhost} ${dashboardStyles.btnIconOnly}`}
            onClick={onClose}
            disabled={submitting}
            aria-label="Close Slack configuration modal"
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>

        {error && (
          <div className={dashboardStyles.alertError} role="alert">
            {error}
          </div>
        )}

        <form onSubmit={onSave} noValidate>
          <div className={dashboardStyles.formGroup}>
            <label htmlFor="modal-slack-url" className={dashboardStyles.formLabel}>
              {repo.has_slack_webhook
                ? 'New Slack Incoming Webhook URL'
                : 'Slack Incoming Webhook URL'}
            </label>
            <input
              id="modal-slack-url"
              type="url"
              className={dashboardStyles.input}
              placeholder="https://hooks.slack.com/services/T.../B.../..."
              value={slackInputUrl}
              onChange={(e) => onInputChange(e.target.value)}
              disabled={submitting}
              autoComplete="off"
              aria-describedby="modal-slack-hint"
            />
            <span id="modal-slack-hint" className={dashboardStyles.formHint}>
              {repo.has_slack_webhook
                ? 'Existing webhook URLs are encrypted and never displayed. Enter a new URL to rotate it, or remove the integration below.'
                : 'Must be an HTTPS hooks.slack.com incoming webhook URL.'}
            </span>
          </div>

          <div className={styles.modalFooter}>
            {hasExisting && (
              <button
                type="button"
                className={`${dashboardStyles.btn} ${dashboardStyles.btnDanger}`}
                onClick={onRemove}
                disabled={submitting}
                aria-busy={submitting}
                style={{ marginRight: 'auto' }}
              >
                {submitting ? 'Working…' : 'Remove Webhook'}
              </button>
            )}
            <button
              type="button"
              className={`${dashboardStyles.btn} ${dashboardStyles.btnGhost}`}
              onClick={onClose}
              disabled={submitting}
            >
              Cancel
            </button>
            <button
              type="submit"
              className={`${dashboardStyles.btn} ${dashboardStyles.btnPrimary}`}
              disabled={submitting}
              aria-busy={submitting}
            >
              {submitting ? (
                <>
                  <Loader2
                    size={14}
                    style={{ animation: 'spin 0.8s linear infinite' }}
                    aria-hidden="true"
                  />
                  Saving…
                </>
              ) : repo.has_slack_webhook ? (
                'Update Webhook'
              ) : (
                'Save Webhook'
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
