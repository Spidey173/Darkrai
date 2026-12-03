'use client';

import { useEffect, useState, useCallback } from 'react';
import { useRouter, useParams } from 'next/navigation';
import {
  ArrowLeft,
  Trash2,
  ShieldAlert,
  Plus,
  Info,
  Pencil,
  X,
  Sparkles,
  Tags,
  ShieldCheck,
} from 'lucide-react';
import styles from '../../../../../styles/dashboard.module.css';
import { apiFetch, readApiError } from '../../../../../lib/api';

export interface RuleCondition {
  field?: string;
  operator?: string;
  value?: string;
  match?: string;
  rules?: Array<{ field: string; operator: string; value?: unknown }>;
}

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

export interface Rule {
  id: string;
  name: string;
  event_type: 'issues' | 'pull_request' | string;
  conditions: RuleCondition;
  actions: RuleAction[];
  is_active: boolean;
}

export default function RulesPage() {
  const router = useRouter();
  const params = useParams();
  const repoId = params.id as string;

  const [rules, setRules] = useState<Rule[]>([]);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [editingRuleId, setEditingRuleId] = useState<string | null>(null);

  // Form state
  const [name, setName] = useState('');
  const [eventType, setEventType] = useState<'issues' | 'pull_request'>('issues');
  const [matchAllEvents, setMatchAllEvents] = useState(false);
  const [keyword, setKeyword] = useState('');

  // Action states for all 6 supported backend action types
  const [enableLabel, setEnableLabel] = useState(false);
  const [labelText, setLabelText] = useState('bug');

  const [enableComment, setEnableComment] = useState(false);
  const [commentText, setCommentText] = useState(
    'Thank you for reporting. The bot has logged this item.'
  );

  const [enableSlack, setEnableSlack] = useState(false);
  const [slackText, setSlackText] = useState(
    'Issue #{number} opened in {repo}: *{title}*'
  );

  const [enableAstScan, setEnableAstScan] = useState(false);
  const [enableAiReview, setEnableAiReview] = useState(false);
  const [enableSemanticLabel, setEnableSemanticLabel] = useState(false);

  const resetForm = () => {
    setEditingRuleId(null);
    setName('');
    setEventType('issues');
    setMatchAllEvents(false);
    setKeyword('');
    setEnableLabel(false);
    setLabelText('bug');
    setEnableComment(false);
    setCommentText('Thank you for reporting. The bot has logged this item.');
    setEnableSlack(false);
    setSlackText('Issue #{number} opened in {repo}: *{title}*');
    setEnableAstScan(false);
    setEnableAiReview(false);
    setEnableSemanticLabel(false);
    setErrorMsg('');
  };

  const fetchRules = useCallback(async () => {
    try {
      const res = await apiFetch(`/api/v1/repos/${repoId}/rules`);
      if (res.ok) {
        const data = await res.json();
        setRules(data);
      }
    } catch (e) {
      console.error('Failed to fetch rules:', e);
    } finally {
      setLoading(false);
    }
  }, [repoId]);

  useEffect(() => {
    fetchRules();
  }, [fetchRules]);

  const handleToggleRule = async (ruleId: string) => {
    setRules((prev) =>
      prev.map((r) => (r.id === ruleId ? { ...r, is_active: !r.is_active } : r))
    );
    try {
      const res = await apiFetch(`/api/v1/rules/${ruleId}/toggle`, {
        method: 'PATCH',
      });
      if (!res.ok) {
        setErrorMsg(await readApiError(res, 'Failed to toggle rule.'));
        await fetchRules();
      }
    } catch {
      setErrorMsg('Network error while toggling rule.');
      await fetchRules();
    }
  };

  const handleDeleteRule = async (ruleId: string) => {
    if (!confirm('Delete this automation rule?')) return;
    try {
      const res = await apiFetch(`/api/v1/rules/${ruleId}`, {
        method: 'DELETE',
      });
      if (res.ok) {
        setRules((prev) => prev.filter((r) => r.id !== ruleId));
        if (editingRuleId === ruleId) resetForm();
      } else {
        setErrorMsg(await readApiError(res, 'Failed to delete rule.'));
      }
    } catch (e) {
      console.error('Delete rule failed:', e);
      setErrorMsg('Network error while deleting rule.');
    }
  };

  const handleEditRule = (rule: Rule) => {
    setEditingRuleId(rule.id);
    setName(rule.name);
    setEventType(rule.event_type === 'pull_request' ? 'pull_request' : 'issues');

    const condVal = rule.conditions?.value;
    if (!rule.conditions || Object.keys(rule.conditions).length === 0) {
      setMatchAllEvents(true);
      setKeyword('');
    } else {
      setMatchAllEvents(false);
      setKeyword(typeof condVal === 'string' ? condVal : '');
    }

    const labelAction = rule.actions.find((a) => a.type === 'add_label');
    setEnableLabel(Boolean(labelAction));
    setLabelText(labelAction?.value || 'bug');

    const commentAction = rule.actions.find((a) => a.type === 'create_comment');
    setEnableComment(Boolean(commentAction));
    setCommentText(
      commentAction?.value || 'Thank you for reporting. The bot has logged this item.'
    );

    const slackAction = rule.actions.find((a) => a.type === 'send_slack');
    setEnableSlack(Boolean(slackAction));
    setSlackText(
      slackAction?.value || 'Issue #{number} opened in {repo}: *{title}*'
    );

    setEnableAstScan(rule.actions.some((a) => a.type === 'ast_security_scan'));
    setEnableAiReview(rule.actions.some((a) => a.type === 'ai_pr_review'));
    setEnableSemanticLabel(rule.actions.some((a) => a.type === 'auto_label_semantic'));
    setErrorMsg('');
  };

  const handleSubmitRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;

    if (!name.trim()) {
      setErrorMsg('Rule name is required.');
      return;
    }
    if (!matchAllEvents && !keyword.trim()) {
      setErrorMsg('Enter a condition keyword or select "Match all events".');
      return;
    }

    const hasAnyAction =
      enableLabel ||
      enableComment ||
      enableSlack ||
      enableAstScan ||
      enableAiReview ||
      enableSemanticLabel;

    if (!hasAnyAction) {
      setErrorMsg('Configure at least one automation action.');
      return;
    }

    if (enableLabel && !labelText.trim()) {
      setErrorMsg('Label name is required when "Apply Label" is enabled.');
      return;
    }
    if (enableComment && !commentText.trim()) {
      setErrorMsg('Comment text is required when "Post Comment" is enabled.');
      return;
    }
    if (enableSlack && !slackText.trim()) {
      setErrorMsg('Slack message template is required when "Send Slack Notification" is enabled.');
      return;
    }

    setErrorMsg('');

    const conditions = matchAllEvents
      ? {}
      : { field: 'title', operator: 'contains', value: keyword.trim() };

    const actions: RuleAction[] = [];
    if (enableLabel) actions.push({ type: 'add_label', value: labelText.trim() });
    if (enableComment) actions.push({ type: 'create_comment', value: commentText.trim() });
    if (enableSlack) actions.push({ type: 'send_slack', value: slackText.trim() });
    if (enableAstScan) actions.push({ type: 'ast_security_scan', value: '' });
    if (enableAiReview) actions.push({ type: 'ai_pr_review', value: '' });
    if (enableSemanticLabel) actions.push({ type: 'auto_label_semantic', value: '' });

    setSubmitting(true);
    try {
      const endpoint = editingRuleId
        ? `/api/v1/rules/${editingRuleId}`
        : `/api/v1/repos/${repoId}/rules`;
      const method = editingRuleId ? 'PUT' : 'POST';

      const res = await apiFetch(endpoint, {
        method,
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          name: name.trim(),
          event_type: eventType,
          conditions,
          actions,
        }),
      });

      if (res.ok) {
        resetForm();
        await fetchRules();
      } else {
        setErrorMsg(await readApiError(res, 'Failed to save rule.'));
      }
    } catch {
      setErrorMsg('Failed to save rule.');
    } finally {
      setSubmitting(false);
    }
  };

  const getActionLabel = (type: string): string => {
    switch (type) {
      case 'add_label':           return 'Label';
      case 'create_comment':      return 'Comment';
      case 'send_slack':          return 'Slack';
      case 'ast_security_scan':   return 'AST Security Scan';
      case 'ai_pr_review':        return 'AI PR Review';
      case 'auto_label_semantic': return 'Semantic Auto-Label';
      default: return type.replace(/_/g, ' ');
    }
  };

  const renderConditionSummary = (rule: Rule) => {
    if (!rule.conditions || Object.keys(rule.conditions).length === 0) {
      return (
        <p className={styles.ruleCondition}>
          When any{' '}
          <span className={styles.ruleConditionCode}>{rule.event_type}</span>
          {' '}event is received
        </p>
      );
    }
    return (
      <p className={styles.ruleCondition}>
        When{' '}
        <span className={styles.ruleConditionCode}>{rule.event_type}</span>
        {' '}{rule.conditions.field || 'title'}{' '}
        {rule.conditions.operator || 'contains'}{' '}
        <span className={styles.ruleConditionCode}>
          &ldquo;{rule.conditions.value ?? ''}&rdquo;
        </span>
      </p>
    );
  };

  if (loading) {
    return (
      <div role="status" aria-label="Loading rules">
        <button className={styles.backBtn} disabled>
          <ArrowLeft size={14} aria-hidden="true" />
          Back
        </button>
        <div className={styles.twoCol}>
          {[0, 1].map((i) => (
            <div key={i} className={styles.skeletonCard} style={{ height: '200px' }} />
          ))}
        </div>
      </div>
    );
  }

  return (
    <div>
      {/* ── Back button ──────────────────────────── */}
      <button
        className={styles.backBtn}
        onClick={() => router.push('/dashboard/repos')}
        aria-label="Back to repositories"
      >
        <ArrowLeft size={14} aria-hidden="true" />
        Repositories
      </button>

      {/* ── Page header ──────────────────────────── */}
      <div className={styles.pageHeader}>
        <div className={styles.pageHeaderLeft}>
          <h1 className={styles.pageTitle}>Automation Rules</h1>
          <p className={styles.pageSubtitle}>
            {rules.length} rule{rules.length !== 1 ? 's' : ''} configured for this repository
          </p>
        </div>
      </div>

      {/* ── Two column layout ────────────────────── */}
      <div className={styles.twoCol}>

        {/* ── Rules list ──────────────────────────── */}
        <section aria-labelledby="rules-list-title">
          <div className={styles.sectionCard}>
            <div className={styles.sectionHead}>
              <h2 id="rules-list-title" className={styles.sectionTitle}>
                Configured Rules
              </h2>
              <span className={styles.sectionSubtitle}>{rules.length} total</span>
            </div>

            {rules.length === 0 ? (
              <div className={styles.emptyState}>
                <div className={styles.emptyIcon} aria-hidden="true">
                  <ShieldAlert size={26} />
                </div>
                <p className={styles.emptyTitle}>No rules yet</p>
                <p className={styles.emptyDesc}>
                  Use the form to create your first automation rule.
                </p>
              </div>
            ) : (
              <div style={{ padding: '16px', display: 'flex', flexDirection: 'column', gap: '10px' }} role="list" aria-label="Automation rules">
                {rules.map((rule, i) => (
                  <article
                    key={rule.id}
                    className={`${styles.ruleCard} ${!rule.is_active ? styles.ruleCardInactive : ''}`}
                    style={{ animationDelay: `${i * 0.05}s` }}
                    role="listitem"
                  >
                    <div className={styles.ruleCardTop}>
                      <h3 className={styles.ruleName}>{rule.name}</h3>
                      <div className={styles.ruleControls}>
                        {/* Toggle */}
                        <label
                          className={styles.togglePill}
                          title={rule.is_active ? 'Disable rule' : 'Enable rule'}
                        >
                          <input
                            type="checkbox"
                            checked={rule.is_active}
                            onChange={() => handleToggleRule(rule.id)}
                            aria-label={`Toggle rule "${rule.name}"`}
                          />
                          <span className={styles.togglePillSlider} />
                        </label>
                        {/* Edit */}
                        <button
                          className={`${styles.btn} ${styles.btnIconOnly}`}
                          onClick={() => handleEditRule(rule)}
                          aria-label={`Edit rule "${rule.name}"`}
                          title="Edit rule"
                        >
                          <Pencil size={13} aria-hidden="true" />
                        </button>
                        {/* Delete */}
                        <button
                          className={`${styles.btn} ${styles.btnDanger} ${styles.btnIconOnly}`}
                          onClick={() => handleDeleteRule(rule.id)}
                          aria-label={`Delete rule "${rule.name}"`}
                        >
                          <Trash2 size={13} aria-hidden="true" />
                        </button>
                      </div>
                    </div>

                    {renderConditionSummary(rule)}

                    <div className={styles.ruleChips} aria-label="Actions">
                      {rule.actions.map((act, idx) => (
                        <span key={idx} className={styles.ruleChip}>
                          {getActionLabel(act.type)}
                        </span>
                      ))}
                    </div>
                  </article>
                ))}
              </div>
            )}
          </div>
        </section>

        {/* ── Create / Edit rule form ──────────────── */}
        <section aria-labelledby="create-rule-title">
          <div className={styles.formPanel}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '12px' }}>
              <h2 id="create-rule-title" className={styles.formPanelTitle} style={{ margin: 0 }}>
                {editingRuleId ? 'Edit Automation Rule' : 'Create Automation Rule'}
              </h2>
              {editingRuleId && (
                <button
                  type="button"
                  onClick={resetForm}
                  className={styles.btn}
                  style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: '0.75rem' }}
                >
                  <X size={12} aria-hidden="true" /> Cancel
                </button>
              )}
            </div>

            {errorMsg && (
              <div className={styles.alertError} role="alert">{errorMsg}</div>
            )}

            <form onSubmit={handleSubmitRule} noValidate>
              {/* Rule name */}
              <div className={styles.formGroup}>
                <label htmlFor="rule-name" className={styles.formLabel}>Rule Name</label>
                <input
                  id="rule-name"
                  type="text"
                  className={styles.input}
                  placeholder="e.g. PR Security Scan & AI Review"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  aria-required="true"
                />
              </div>

              {/* Event type */}
              <div className={styles.formGroup}>
                <label htmlFor="event-type" className={styles.formLabel}>Event Source</label>
                <select
                  id="event-type"
                  className={styles.select}
                  value={eventType}
                  onChange={(e) => setEventType(e.target.value as 'issues' | 'pull_request')}
                >
                  <option value="issues">GitHub Issues</option>
                  <option value="pull_request">GitHub Pull Requests</option>
                </select>
              </div>

              {/* Match-all toggle */}
              <div className={styles.formGroup}>
                <label className={styles.actionCheckLabel}>
                  <input
                    type="checkbox"
                    className={styles.actionCheckInput}
                    checked={matchAllEvents}
                    onChange={(e) => setMatchAllEvents(e.target.checked)}
                  />
                  Match all {eventType === 'pull_request' ? 'pull request' : 'issue'} events (no keyword filter)
                </label>
              </div>

              {/* Keyword condition */}
              {!matchAllEvents && (
                <div className={styles.formGroup}>
                  <label htmlFor="keyword" className={styles.formLabel}>
                    If Title Contains Keyword
                  </label>
                  <input
                    id="keyword"
                    type="text"
                    className={styles.input}
                    placeholder="e.g. bug, fix, critical"
                    value={keyword}
                    onChange={(e) => setKeyword(e.target.value)}
                    aria-required="true"
                    aria-describedby="keyword-hint"
                  />
                  <span id="keyword-hint" className={styles.formHint}>
                    Case-insensitive. Partial matching supported.
                  </span>
                </div>
              )}

              <div className={styles.formSectionDivider} aria-hidden="true" />
              <p className={styles.formSectionTitle}>Then Execute</p>

              {/* AST Security Scan action */}
              <div className={`${styles.actionBlock} ${enableAstScan ? styles.actionBlockActive : ''}`}>
                <label className={styles.actionCheckLabel}>
                  <input
                    type="checkbox"
                    className={styles.actionCheckInput}
                    checked={enableAstScan}
                    onChange={(e) => setEnableAstScan(e.target.checked)}
                  />
                  <ShieldCheck size={14} aria-hidden="true" />
                  Run Python AST Security Scan
                </label>
                <p className={styles.formHint} style={{ marginTop: '4px', marginLeft: '24px' }}>
                  Parses changed Python files for dangerous exec/eval, shell/SQL injection, and secrets; posts warnings and applies <code>security:alert</code>.
                </p>
              </div>

              {/* AI PR Review action */}
              <div className={`${styles.actionBlock} ${enableAiReview ? styles.actionBlockActive : ''}`}>
                <label className={styles.actionCheckLabel}>
                  <input
                    type="checkbox"
                    className={styles.actionCheckInput}
                    checked={enableAiReview}
                    onChange={(e) => setEnableAiReview(e.target.checked)}
                  />
                  <Sparkles size={14} aria-hidden="true" />
                  Run AI Pull Request Review
                </label>
                <p className={styles.formHint} style={{ marginTop: '4px', marginLeft: '24px' }}>
                  Generates an AST-grounded review comment (Gemini, OpenAI, or deterministic fallback) and applies suggested labels.
                </p>
              </div>

              {/* Semantic Auto-Label action */}
              <div className={`${styles.actionBlock} ${enableSemanticLabel ? styles.actionBlockActive : ''}`}>
                <label className={styles.actionCheckLabel}>
                  <input
                    type="checkbox"
                    className={styles.actionCheckInput}
                    checked={enableSemanticLabel}
                    onChange={(e) => setEnableSemanticLabel(e.target.checked)}
                  />
                  <Tags size={14} aria-hidden="true" />
                  Auto-Label Semantically
                </label>
                <p className={styles.formHint} style={{ marginTop: '4px', marginLeft: '24px' }}>
                  Classifies changes by kind, area, security posture, and test coverage (e.g., <code>kind:feature</code>, <code>area:auth</code>, <code>tests:needed</code>).
                </p>
              </div>

              {/* Label action */}
              <div className={`${styles.actionBlock} ${enableLabel ? styles.actionBlockActive : ''}`}>
                <label className={styles.actionCheckLabel}>
                  <input
                    type="checkbox"
                    className={styles.actionCheckInput}
                    checked={enableLabel}
                    onChange={(e) => setEnableLabel(e.target.checked)}
                    aria-controls="label-input"
                  />
                  Apply Label to Issue / PR
                </label>
                {enableLabel && (
                  <div className={styles.actionExpand} id="label-input">
                    <input
                      type="text"
                      className={styles.input}
                      placeholder="Label name, e.g. bug"
                      value={labelText}
                      onChange={(e) => setLabelText(e.target.value)}
                      aria-label="Label text"
                    />
                  </div>
                )}
              </div>

              {/* Comment action */}
              <div className={`${styles.actionBlock} ${enableComment ? styles.actionBlockActive : ''}`}>
                <label className={styles.actionCheckLabel}>
                  <input
                    type="checkbox"
                    className={styles.actionCheckInput}
                    checked={enableComment}
                    onChange={(e) => setEnableComment(e.target.checked)}
                    aria-controls="comment-input"
                  />
                  Post Comment
                </label>
                {enableComment && (
                  <div className={styles.actionExpand} id="comment-input">
                    <textarea
                      className={styles.textarea}
                      value={commentText}
                      onChange={(e) => setCommentText(e.target.value)}
                      aria-label="Comment text"
                    />
                  </div>
                )}
              </div>

              {/* Slack action */}
              <div className={`${styles.actionBlock} ${enableSlack ? styles.actionBlockActive : ''}`} style={{ marginBottom: '24px' }}>
                <label className={styles.actionCheckLabel}>
                  <input
                    type="checkbox"
                    className={styles.actionCheckInput}
                    checked={enableSlack}
                    onChange={(e) => setEnableSlack(e.target.checked)}
                    aria-controls="slack-input"
                  />
                  Send Slack Notification
                </label>
                {enableSlack && (
                  <div className={styles.actionExpand} id="slack-input">
                    <textarea
                      className={styles.textarea}
                      value={slackText}
                      onChange={(e) => setSlackText(e.target.value)}
                      aria-label="Slack message template"
                      style={{ marginBottom: '8px' }}
                    />
                    <div style={{ display: 'flex', alignItems: 'flex-start', gap: '6px', color: 'var(--text-ghost)', fontSize: '0.75rem', lineHeight: '1.5' }}>
                      <Info size={12} style={{ flexShrink: 0, marginTop: '2px' }} aria-hidden="true" />
                      <span>
                        Supports{' '}
                        <code style={{ fontFamily: 'monospace', color: 'var(--ember)' }}>{'{number}'}</code>,{' '}
                        <code style={{ fontFamily: 'monospace', color: 'var(--ember)' }}>{'{title}'}</code>,{' '}
                        <code style={{ fontFamily: 'monospace', color: 'var(--ember)' }}>{'{repo}'}</code>
                      </span>
                    </div>
                  </div>
                )}
              </div>

              <button
                type="submit"
                disabled={submitting}
                className={`${styles.btn} ${styles.btnPrimary} ${styles.btnFull} ${styles.btnLg}`}
              >
                <Plus size={16} aria-hidden="true" />
                {submitting
                  ? 'Saving…'
                  : editingRuleId
                  ? 'Update Rule'
                  : 'Save Rule'}
              </button>
            </form>
          </div>
        </section>

      </div>
    </div>
  );
}
