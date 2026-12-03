'use client';

import { useEffect, useState, useCallback } from 'react';
import { useRouter, useParams } from 'next/navigation';
import { ArrowLeft, Trash2, ShieldAlert, Pencil } from 'lucide-react';
import styles from '../../../../../styles/dashboard.module.css';
import ruleStyles from '../../../../../styles/rules.module.css';
import { apiFetch } from '../../../../../lib/api';
import { DEMO_RULES, isDemoMode } from '../../../../../lib/demo';
import RuleForm, {
  BOOLEAN_OPERATORS,
  SingleRuleCondition,
  SupportedOperator,
} from '../../../../../components/RuleForm';
import ConfirmModal from '../../../../../components/ConfirmModal';
import { Rule, useRuleForm } from '../../../../../hooks/useRuleForm';

export type { Rule };

function formatSingleConditionText(cond: SingleRuleCondition): string {
  if (BOOLEAN_OPERATORS.has(cond.operator)) {
    return `${cond.field} ${cond.operator.replace('_', ' ')}`;
  }
  if (Array.isArray(cond.value)) {
    return `${cond.field} in [${cond.value.join(', ')}]`;
  }
  return `${cond.field} ${cond.operator} "${cond.value ?? ''}"`;
}

function getActionLabel(type: string): string {
  switch (type) {
    case 'add_label':           return 'Label';
    case 'create_comment':      return 'Comment';
    case 'send_slack':          return 'Slack';
    case 'ast_security_scan':   return 'AST Security Scan';
    case 'ai_pr_review':        return 'AI PR Review';
    case 'auto_label_semantic': return 'Semantic Auto-Label';
    default: return type.replace(/_/g, ' ');
  }
}

export default function RulesPage() {
  const router = useRouter();
  const params = useParams();
  const repoId = params.id as string;

  const [rules, setRules] = useState<Rule[]>([]);
  const [loading, setLoading] = useState(true);
  const [demoActive, setDemoActive] = useState(false);
  const [ruleToDelete, setRuleToDelete] = useState<Rule | null>(null);
  const [deleting, setDeleting] = useState(false);

  const fetchRules = useCallback(async () => {
    if (isDemoMode()) {
      setDemoActive(true);
      setRules(DEMO_RULES);
      setLoading(false);
      return;
    }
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

  const form = useRuleForm({ repoId, demoActive, onSaved: fetchRules });

  useEffect(() => {
    fetchRules();
  }, [fetchRules]);

  const handleToggleRule = async (ruleId: string) => {
    if (demoActive) return;
    setRules((prev) =>
      prev.map((r) => (r.id === ruleId ? { ...r, is_active: !r.is_active } : r))
    );
    try {
      const res = await apiFetch(`/api/v1/rules/${ruleId}/toggle`, {
        method: 'PATCH',
      });
      if (!res.ok) await fetchRules();
    } catch {
      await fetchRules();
    }
  };

  const confirmDeleteRule = async () => {
    if (demoActive || !ruleToDelete || deleting) return;
    const targetId = ruleToDelete.id;
    setDeleting(true);
    try {
      const res = await apiFetch(`/api/v1/rules/${targetId}`, {
        method: 'DELETE',
      });
      if (res.ok) {
        setRules((prev) => prev.filter((r) => r.id !== targetId));
        if (form.editingRuleId === targetId) form.resetForm();
        setRuleToDelete(null);
      }
    } catch (e) {
      console.error('Delete rule failed:', e);
    } finally {
      setDeleting(false);
    }
  };

  const renderConditionSummary = (rule: Rule) => {
    const cond = rule.conditions;
    if (!cond || Object.keys(cond).length === 0) {
      return (
        <p className={ruleStyles.ruleCondition}>
          When any <span className={ruleStyles.ruleConditionCode}>{rule.event_type}</span> event is
          received
        </p>
      );
    }

    if (Array.isArray(cond.rules) && cond.rules.length > 0) {
      const joiner = cond.match === 'any' ? ' OR ' : ' AND ';
      return (
        <p className={ruleStyles.ruleCondition}>
          When <span className={ruleStyles.ruleConditionCode}>{rule.event_type}</span> matches{' '}
          <span className={ruleStyles.ruleConditionCode}>{(cond.match || 'all').toUpperCase()}</span>:{' '}
          {cond.rules.map((r) => formatSingleConditionText(r)).join(joiner)}
        </p>
      );
    }

    return (
      <p className={ruleStyles.ruleCondition}>
        When <span className={ruleStyles.ruleConditionCode}>{rule.event_type}</span>{' '}
        {formatSingleConditionText({
          field: cond.field || 'title',
          operator: (cond.operator || 'contains') as SupportedOperator,
          value: cond.value,
        })}
      </p>
    );
  };

  if (loading) {
    return (
      <div role="status" aria-label="Loading rules">
        <button className={ruleStyles.backBtn} disabled>
          <ArrowLeft size={14} aria-hidden="true" />
          Back
        </button>
        <div className={ruleStyles.twoCol}>
          {[0, 1].map((i) => (
            <div key={i} className={styles.skeletonCard} style={{ height: '200px' }} />
          ))}
        </div>
      </div>
    );
  }

  return (
    <div>
      <button
        className={ruleStyles.backBtn}
        onClick={() => router.push('/dashboard/repos')}
        aria-label="Back to repositories"
      >
        <ArrowLeft size={14} aria-hidden="true" />
        Repositories
      </button>

      <div className={styles.pageHeader}>
        <div className={styles.pageHeaderLeft}>
          <h1 className={styles.pageTitle}>Automation Rules</h1>
          <p className={styles.pageSubtitle}>
            {rules.length} rule{rules.length !== 1 ? 's' : ''} configured for this repository
          </p>
        </div>
      </div>

      <div className={ruleStyles.twoCol}>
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
              <div
                style={{ padding: '16px', display: 'flex', flexDirection: 'column', gap: '10px' }}
                role="list"
                aria-label="Automation rules"
              >
                {rules.map((rule, i) => (
                  <article
                    key={rule.id}
                    className={`${ruleStyles.ruleCard} ${!rule.is_active ? ruleStyles.ruleCardInactive : ''}`}
                    style={{ animationDelay: `${i * 0.05}s` }}
                    role="listitem"
                  >
                    <div className={ruleStyles.ruleCardTop}>
                      <h3 className={ruleStyles.ruleName}>{rule.name}</h3>
                      <div className={ruleStyles.ruleControls}>
                        <label
                          className={ruleStyles.togglePill}
                          title={
                            demoActive
                              ? 'Disabled in read-only demo mode'
                              : rule.is_active
                              ? 'Disable rule'
                              : 'Enable rule'
                          }
                        >
                          <input
                            type="checkbox"
                            checked={rule.is_active}
                            disabled={demoActive}
                            onChange={() => handleToggleRule(rule.id)}
                            aria-label={`Toggle rule "${rule.name}"`}
                          />
                          <span className={ruleStyles.togglePillSlider} />
                        </label>
                        <button
                          type="button"
                          className={`${styles.btn} ${styles.btnIconOnly}`}
                          onClick={() => form.loadRuleForEdit(rule)}
                          disabled={demoActive}
                          aria-label={`Edit rule "${rule.name}"`}
                          title="Edit rule"
                        >
                          <Pencil size={13} aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          className={`${styles.btn} ${styles.btnDanger} ${styles.btnIconOnly}`}
                          onClick={() => {
                            if (!demoActive) setRuleToDelete(rule);
                          }}
                          disabled={demoActive}
                          aria-label={`Delete rule "${rule.name}"`}
                        >
                          <Trash2 size={13} aria-hidden="true" />
                        </button>
                      </div>
                    </div>

                    {renderConditionSummary(rule)}

                    <div className={ruleStyles.ruleChips} aria-label="Actions">
                      {rule.actions.map((act, idx) => (
                        <span key={idx} className={ruleStyles.ruleChip}>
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

        <RuleForm
          editingRuleId={form.editingRuleId}
          submitting={form.submitting}
          readOnlyDemo={demoActive}
          errorMsg={form.errorMsg}
          name={form.name}
          eventType={form.eventType}
          conditionMode={form.conditionMode}
          keyword={form.keyword}
          compoundMatch={form.compoundMatch}
          advancedRows={form.advancedRows}
          enableLabel={form.enableLabel}
          labelText={form.labelText}
          enableComment={form.enableComment}
          commentText={form.commentText}
          enableSlack={form.enableSlack}
          slackText={form.slackText}
          enableAstScan={form.enableAstScan}
          enableAiReview={form.enableAiReview}
          enableSemanticLabel={form.enableSemanticLabel}
          onNameChange={form.setName}
          onEventTypeChange={form.setEventType}
          onConditionModeChange={form.setConditionMode}
          onKeywordChange={form.setKeyword}
          onCompoundMatchChange={form.setCompoundMatch}
          onUpdateAdvancedRow={form.updateAdvancedRow}
          onAddAdvancedRow={form.addAdvancedRow}
          onRemoveAdvancedRow={form.removeAdvancedRow}
          onToggleLabel={form.setEnableLabel}
          onLabelTextChange={form.setLabelText}
          onToggleComment={form.setEnableComment}
          onCommentTextChange={form.setCommentText}
          onToggleSlack={form.setEnableSlack}
          onSlackTextChange={form.setSlackText}
          onToggleAstScan={form.setEnableAstScan}
          onToggleAiReview={form.setEnableAiReview}
          onToggleSemanticLabel={form.setEnableSemanticLabel}
          onCancelEdit={form.resetForm}
          onSubmit={form.handleSubmitRule}
        />
      </div>

      {ruleToDelete && (
        <ConfirmModal
          title="Delete Automation Rule"
          description={`Are you sure you want to delete "${ruleToDelete.name}"? This action cannot be undone.`}
          confirmLabel="Delete Rule"
          submitting={deleting}
          onConfirm={confirmDeleteRule}
          onCancel={() => {
            if (!deleting) setRuleToDelete(null);
          }}
        />
      )}
    </div>
  );
}
