'use client';

import { Info, ShieldCheck, Sparkles, Tags } from 'lucide-react';
import dashboardStyles from '../styles/dashboard.module.css';
import styles from '../styles/rules.module.css';

export interface RuleAction {
  type:
    | 'add_label'
    | 'create_comment'
    | 'send_slack'
    | 'ast_security_scan'
    | 'ai_pr_review'
    | 'auto_label_semantic';
  value?: string;
}

interface ActionSelectorProps {
  enableAstScan: boolean;
  enableAiReview: boolean;
  enableSemanticLabel: boolean;
  enableLabel: boolean;
  labelText: string;
  enableComment: boolean;
  commentText: string;
  enableSlack: boolean;
  slackText: string;
  readOnlyDemo?: boolean;
  onToggleAstScan: (checked: boolean) => void;
  onToggleAiReview: (checked: boolean) => void;
  onToggleSemanticLabel: (checked: boolean) => void;
  onToggleLabel: (checked: boolean) => void;
  onLabelTextChange: (val: string) => void;
  onToggleComment: (checked: boolean) => void;
  onCommentTextChange: (val: string) => void;
  onToggleSlack: (checked: boolean) => void;
  onSlackTextChange: (val: string) => void;
}

export default function ActionSelector({
  enableAstScan,
  enableAiReview,
  enableSemanticLabel,
  enableLabel,
  labelText,
  enableComment,
  commentText,
  enableSlack,
  slackText,
  readOnlyDemo = false,
  onToggleAstScan,
  onToggleAiReview,
  onToggleSemanticLabel,
  onToggleLabel,
  onLabelTextChange,
  onToggleComment,
  onCommentTextChange,
  onToggleSlack,
  onSlackTextChange,
}: ActionSelectorProps) {
  return (
    <>
      <div className={dashboardStyles.formSectionDivider} aria-hidden="true" />
      <p className={dashboardStyles.formSectionTitle}>Then Execute</p>

      <div
        className={`${styles.actionBlock} ${enableAstScan ? styles.actionBlockActive : ''}`}
      >
        <label className={styles.actionCheckLabel}>
          <input
            type="checkbox"
            className={styles.actionCheckInput}
            checked={enableAstScan}
            onChange={(e) => onToggleAstScan(e.target.checked)}
            disabled={readOnlyDemo}
          />
          <ShieldCheck size={14} aria-hidden="true" />
          Run Python AST Security Scan
        </label>
        <p className={dashboardStyles.formHint} style={{ marginTop: '4px', marginLeft: '24px' }}>
          Parses changed Python files for dangerous exec/eval, shell/SQL injection, and secrets;
          posts warnings and applies <code>security:alert</code>.
        </p>
      </div>

      <div
        className={`${styles.actionBlock} ${enableAiReview ? styles.actionBlockActive : ''}`}
      >
        <label className={styles.actionCheckLabel}>
          <input
            type="checkbox"
            className={styles.actionCheckInput}
            checked={enableAiReview}
            onChange={(e) => onToggleAiReview(e.target.checked)}
            disabled={readOnlyDemo}
          />
          <Sparkles size={14} aria-hidden="true" />
          Run AI Pull Request Review
        </label>
        <p className={dashboardStyles.formHint} style={{ marginTop: '4px', marginLeft: '24px' }}>
          Generates an AST-grounded review comment (Gemini, OpenAI, or deterministic fallback)
          and applies suggested labels.
        </p>
      </div>

      <div
        className={`${styles.actionBlock} ${
          enableSemanticLabel ? styles.actionBlockActive : ''
        }`}
      >
        <label className={styles.actionCheckLabel}>
          <input
            type="checkbox"
            className={styles.actionCheckInput}
            checked={enableSemanticLabel}
            onChange={(e) => onToggleSemanticLabel(e.target.checked)}
            disabled={readOnlyDemo}
          />
          <Tags size={14} aria-hidden="true" />
          Auto-Label Semantically
        </label>
        <p className={dashboardStyles.formHint} style={{ marginTop: '4px', marginLeft: '24px' }}>
          Classifies changes by kind, area, security posture, and test coverage (e.g.,{' '}
          <code>kind:feature</code>, <code>area:auth</code>, <code>tests:needed</code>).
        </p>
      </div>

      <div className={`${styles.actionBlock} ${enableLabel ? styles.actionBlockActive : ''}`}>
        <label className={styles.actionCheckLabel}>
          <input
            type="checkbox"
            className={styles.actionCheckInput}
            checked={enableLabel}
            onChange={(e) => onToggleLabel(e.target.checked)}
            aria-controls="label-input"
            disabled={readOnlyDemo}
          />
          Apply Label to Issue / PR
        </label>
        {enableLabel && (
          <div className={styles.actionExpand} id="label-input">
            <input
              type="text"
              className={dashboardStyles.input}
              placeholder="Label name, e.g. bug"
              value={labelText}
              onChange={(e) => onLabelTextChange(e.target.value)}
              aria-label="Label text"
              disabled={readOnlyDemo}
            />
          </div>
        )}
      </div>

      <div
        className={`${styles.actionBlock} ${enableComment ? styles.actionBlockActive : ''}`}
      >
        <label className={styles.actionCheckLabel}>
          <input
            type="checkbox"
            className={styles.actionCheckInput}
            checked={enableComment}
            onChange={(e) => onToggleComment(e.target.checked)}
            aria-controls="comment-input"
            disabled={readOnlyDemo}
          />
          Post Comment
        </label>
        {enableComment && (
          <div className={styles.actionExpand} id="comment-input">
            <textarea
              className={dashboardStyles.textarea}
              value={commentText}
              onChange={(e) => onCommentTextChange(e.target.value)}
              aria-label="Comment text"
              disabled={readOnlyDemo}
            />
          </div>
        )}
      </div>

      <div
        className={`${styles.actionBlock} ${enableSlack ? styles.actionBlockActive : ''}`}
        style={{ marginBottom: '24px' }}
      >
        <label className={styles.actionCheckLabel}>
          <input
            type="checkbox"
            className={styles.actionCheckInput}
            checked={enableSlack}
            onChange={(e) => onToggleSlack(e.target.checked)}
            aria-controls="slack-input"
            disabled={readOnlyDemo}
          />
          Send Slack Notification
        </label>
        {enableSlack && (
          <div className={styles.actionExpand} id="slack-input">
            <textarea
              className={dashboardStyles.textarea}
              value={slackText}
              onChange={(e) => onSlackTextChange(e.target.value)}
              aria-label="Slack message template"
              style={{ marginBottom: '8px' }}
              disabled={readOnlyDemo}
            />
            <div
              style={{
                display: 'flex',
                alignItems: 'flex-start',
                gap: '6px',
                color: 'var(--text-ghost)',
                fontSize: '0.75rem',
                lineHeight: '1.5',
              }}
            >
              <Info size={12} style={{ flexShrink: 0, marginTop: '2px' }} aria-hidden="true" />
              <span>
                Supports{' '}
                <code style={{ fontFamily: 'monospace', color: 'var(--ember)' }}>
                  {'{number}'}
                </code>
                ,{' '}
                <code style={{ fontFamily: 'monospace', color: 'var(--ember)' }}>
                  {'{title}'}
                </code>
                ,{' '}
                <code style={{ fontFamily: 'monospace', color: 'var(--ember)' }}>
                  {'{repo}'}
                </code>
              </span>
            </div>
          </div>
        )}
      </div>
    </>
  );
}
