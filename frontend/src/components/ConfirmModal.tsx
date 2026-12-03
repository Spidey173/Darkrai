'use client';

import { useEffect } from 'react';
import { Loader2, X } from 'lucide-react';
import dashboardStyles from '../styles/dashboard.module.css';
import styles from '../styles/slack.module.css';

interface ConfirmModalProps {
  title: string;
  description: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
  submitting?: boolean;
  onConfirm: () => void | Promise<void>;
  onCancel: () => void;
}

export default function ConfirmModal({
  title,
  description,
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  danger = true,
  submitting = false,
  onConfirm,
  onCancel,
}: ConfirmModalProps) {
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !submitting) {
        onCancel();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [submitting, onCancel]);

  return (
    <div
      className={styles.modalOverlay}
      onClick={() => {
        if (!submitting) onCancel();
      }}
      role="presentation"
    >
      <div
        className={styles.modalDialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-modal-title"
        aria-describedby="confirm-modal-desc"
        onClick={(e) => e.stopPropagation()}
      >
        <div className={styles.modalHeader}>
          <div>
            <h2 id="confirm-modal-title" className={styles.modalTitle}>
              {title}
            </h2>
            <p id="confirm-modal-desc" className={styles.modalSubtitle}>
              {description}
            </p>
          </div>
          <button
            type="button"
            className={`${dashboardStyles.btn} ${dashboardStyles.btnGhost} ${dashboardStyles.btnIconOnly}`}
            onClick={onCancel}
            disabled={submitting}
            aria-label="Close confirmation dialog"
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>

        <div className={styles.modalFooter}>
          <button
            type="button"
            className={`${dashboardStyles.btn} ${dashboardStyles.btnGhost}`}
            onClick={onCancel}
            disabled={submitting}
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            className={`${dashboardStyles.btn} ${
              danger ? dashboardStyles.btnDanger : dashboardStyles.btnPrimary
            }`}
            onClick={onConfirm}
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
                Working…
              </>
            ) : (
              confirmLabel
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
