'use client';

import { useEffect, useState, useCallback } from 'react';
import { useRouter, useParams } from 'next/navigation';
import { ArrowLeft, Trash2, ShieldAlert, Pencil } from 'lucide-react';
import styles from '../../../../../styles/dashboard.module.css';
import { apiFetch, readApiError } from '../../../../../lib/api';
import { DEMO_RULES, isDemoMode } from '../../../../../lib/demo';
import RuleForm, {
  BOOLEAN_OPERATORS,
  ConditionDraftRow,
  ConditionMode,
  NUMERIC_OPERATORS,
  RuleAction,
  RuleCondition,
  SingleRuleCondition,
  SupportedOperator,
} from '../../../../../components/RuleForm';

export interface Rule {
  id: string;
  name: string;
  event_type: 'issues' | 'pull_request' | string;
  conditions: RuleCondition;
  actions: RuleAction[];
  is_active: boolean;
}

function createConditionRow(
  field = 'title',
  operator: SupportedOperator = 'contains',
  rawValue = ''
): ConditionDraftRow {
  return {
    id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    field,
    operator,
    rawValue,
  };
}

function formatSingleConditionText(cond: SingleRuleCondition): string {
  if (BOOLEAN_OPERATORS.has(cond.operator)) {
    return `${cond.field} ${cond.operator.replace('_', ' ')}`;
  }
  if (Array.isArray(cond.value)) {
    return `${cond.field} in [${cond.value.join(', ')}]`;
  }
  return `${cond.field} ${cond.operator} "${cond.value ?? ''}"`;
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
  const [demoActive, setDemoActive] = useState(false);

  // Form state
  const [name, setName] = useState('');
  const [eventType, setEventType] = useState<'issues' | 'pull_request'>('issues');
  const [conditionMode, setConditionMode] = useState<ConditionMode>('simple');
  const [keyword, setKeyword] = useState('');

  // Advanced compound condition state
  const [compoundMatch, setCompoundMatch] = useState<'all' | 'any'>('all');
  const [advancedRows, setAdvancedRows] = useState<ConditionDraftRow[]>([
    createConditionRow('ast_risk', 'gt', '50'),
  ]);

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
    setConditionMode('simple');
    setKeyword('');
    setCompoundMatch('all');
    setAdvancedRows([createConditionRow('ast_risk', 'gt', '50')]);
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

  const handleDeleteRule = async (ruleId: string) => {
    if (demoActive) return;
    if (!confirm('Delete this automation rule?')) return;
    try {
      const res = await apiFetch(`/api/v1/rules/${ruleId}`, {
        method: 'DELETE',
      });
      if (res.ok) {
        setRules((prev) => prev.filter((r) => r.id !== ruleId));
        if (editingRuleId === ruleId) resetForm();
      }
    } catch (e) {
      console.error('Delete rule failed:', e);
    }
  };

  const handleEditRule = (rule: Rule) => {
    if (demoActive) return;
    setEditingRuleId(rule.id);
    setName(rule.name);
    setEventType(rule.event_type === 'pull_request' ? 'pull_request' : 'issues');

    const cond = rule.conditions;
    if (!cond || Object.keys(cond).length === 0) {
      setConditionMode('match_all');
      setKeyword('');
    } else if (Array.isArray(cond.rules) && cond.rules.length > 0) {
      setConditionMode('advanced');
      setCompoundMatch(cond.match === 'any' ? 'any' : 'all');
      setAdvancedRows(
        cond.rules.map((r) =>
          createConditionRow(
            r.field,
            r.operator,
            Array.isArray(r.value)
              ? r.value.join(', ')
              : r.value !== undefined
              ? String(r.value)
              : ''
          )
        )
      );
    } else if (
      cond.field === 'title' &&
      cond.operator === 'contains' &&
      typeof cond.value === 'string'
    ) {
      setConditionMode('simple');
      setKeyword(cond.value);
    } else if (cond.field && cond.operator) {
      setConditionMode('advanced');
      setCompoundMatch('all');
      setAdvancedRows([
        createConditionRow(
          cond.field,
          cond.operator as SupportedOperator,
          Array.isArray(cond.value)
            ? cond.value.join(', ')
            : cond.value !== undefined
            ? String(cond.value)
            : ''
        ),
      ]);
    } else {
      setConditionMode('match_all');
      setKeyword('');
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
    setSlackText(slackAction?.value || 'Issue #{number} opened in {repo}: *{title}*');

    setEnableAstScan(rule.actions.some((a) => a.type === 'ast_security_scan'));
    setEnableAiReview(rule.actions.some((a) => a.type === 'ai_pr_review'));
    setEnableSemanticLabel(rule.actions.some((a) => a.type === 'auto_label_semantic'));
    setErrorMsg('');
  };

  const updateAdvancedRow = (
    rowId: string,
    patch: Partial<Omit<ConditionDraftRow, 'id'>>
  ) => {
    setAdvancedRows((prev) =>
      prev.map((row) => (row.id === rowId ? { ...row, ...patch } : row))
    );
  };

  const addAdvancedRow = () => {
    if (advancedRows.length >= 20) return;
    setAdvancedRows((prev) => [...prev, createConditionRow('title', 'contains', '')]);
  };

  const removeAdvancedRow = (rowId: string) => {
    setAdvancedRows((prev) => (prev.length > 1 ? prev.filter((r) => r.id !== rowId) : prev));
  };

  const buildValidatedConditions = (): {
    conditions?: Record<string, unknown>;
    error?: string;
  } => {
    if (conditionMode === 'match_all') {
      return { conditions: {} };
    }

    if (conditionMode === 'simple') {
      if (!keyword.trim()) {
        return { error: 'Enter a condition keyword or switch to "Match all events".' };
      }
      return {
        conditions: {
          field: 'title',
          operator: 'contains',
          value: keyword.trim(),
        },
      };
    }

    if (advancedRows.length === 0) {
      return { error: 'Add at least one advanced condition.' };
    }

    const builtRules: SingleRuleCondition[] = [];
    for (let idx = 0; idx < advancedRows.length; idx += 1) {
      const row = advancedRows[idx];
      const rowLabel = `Condition #${idx + 1}`;

      if (!row.field.trim()) {
        return { error: `${rowLabel}: select a field.` };
      }

      if (BOOLEAN_OPERATORS.has(row.operator)) {
        builtRules.push({ field: row.field, operator: row.operator });
        continue;
      }

      const trimmed = row.rawValue.trim();
      if (NUMERIC_OPERATORS.has(row.operator)) {
        if (!trimmed) {
          return { error: `${rowLabel}: numeric operator '${row.operator}' requires a number.` };
        }
        const parsedNum = Number(trimmed);
        if (Number.isNaN(parsedNum) || !Number.isFinite(parsedNum)) {
          return { error: `${rowLabel}: enter a valid numeric value for '${row.operator}'.` };
        }
        builtRules.push({ field: row.field, operator: row.operator, value: parsedNum });
        continue;
      }

      if (row.operator === 'in_list') {
        const items = trimmed
          .split(',')
          .map((item) => item.trim())
          .filter(Boolean);
        if (items.length === 0) {
          return {
            error: `${rowLabel}: provide at least one comma-separated value for 'in_list'.`,
          };
        }
        builtRules.push({ field: row.field, operator: 'in_list', value: items });
        continue;
      }

      if (row.operator === 'regex_match') {
        if (!trimmed) {
          return { error: `${rowLabel}: enter a regular expression pattern.` };
        }
        try {
          new RegExp(trimmed);
        } catch {
          return { error: `${rowLabel}: invalid regular expression syntax.` };
        }
        builtRules.push({ field: row.field, operator: 'regex_match', value: trimmed });
        continue;
      }

      if (!trimmed) {
        return { error: `${rowLabel}: value is required for operator '${row.operator}'.` };
      }
      builtRules.push({ field: row.field, operator: row.operator, value: trimmed });
    }

    if (builtRules.length === 1) {
      return { conditions: { ...builtRules[0] } };
    }

    return {
      conditions: {
        match: compoundMatch,
        rules: builtRules,
      },
    };
  };

  const handleSubmitRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting || demoActive) return;

    if (!name.trim()) {
      setErrorMsg('Rule name is required.');
      return;
    }

    const { conditions, error: conditionError } = buildValidatedConditions();
    if (conditionError || !conditions) {
      setErrorMsg(conditionError || 'Invalid rule condition.');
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
    const cond = rule.conditions;
    if (!cond || Object.keys(cond).length === 0) {
      return (
        <p className={styles.ruleCondition}>
          When any <span className={styles.ruleConditionCode}>{rule.event_type}</span> event is
          received
        </p>
      );
    }

    if (Array.isArray(cond.rules) && cond.rules.length > 0) {
      const joiner = cond.match === 'any' ? ' OR ' : ' AND ';
      return (
        <p className={styles.ruleCondition}>
          When <span className={styles.ruleConditionCode}>{rule.event_type}</span> matches{' '}
          <span className={styles.ruleConditionCode}>{(cond.match || 'all').toUpperCase()}</span>:{' '}
          {cond.rules.map((r) => formatSingleConditionText(r)).join(joiner)}
        </p>
      );
    }

    return (
      <p className={styles.ruleCondition}>
        When <span className={styles.ruleConditionCode}>{rule.event_type}</span>{' '}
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
      <button
        className={styles.backBtn}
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

      <div className={styles.twoCol}>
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
                    className={`${styles.ruleCard} ${!rule.is_active ? styles.ruleCardInactive : ''}`}
                    style={{ animationDelay: `${i * 0.05}s` }}
                    role="listitem"
                  >
                    <div className={styles.ruleCardTop}>
                      <h3 className={styles.ruleName}>{rule.name}</h3>
                      <div className={styles.ruleControls}>
                        <label
                          className={styles.togglePill}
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
                          <span className={styles.togglePillSlider} />
                        </label>
                        <button
                          type="button"
                          className={`${styles.btn} ${styles.btnIconOnly}`}
                          onClick={() => handleEditRule(rule)}
                          disabled={demoActive}
                          aria-label={`Edit rule "${rule.name}"`}
                          title="Edit rule"
                        >
                          <Pencil size={13} aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          className={`${styles.btn} ${styles.btnDanger} ${styles.btnIconOnly}`}
                          onClick={() => handleDeleteRule(rule.id)}
                          disabled={demoActive}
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

        <RuleForm
          editingRuleId={editingRuleId}
          submitting={submitting}
          readOnlyDemo={demoActive}
          errorMsg={errorMsg}
          name={name}
          eventType={eventType}
          conditionMode={conditionMode}
          keyword={keyword}
          compoundMatch={compoundMatch}
          advancedRows={advancedRows}
          enableLabel={enableLabel}
          labelText={labelText}
          enableComment={enableComment}
          commentText={commentText}
          enableSlack={enableSlack}
          slackText={slackText}
          enableAstScan={enableAstScan}
          enableAiReview={enableAiReview}
          enableSemanticLabel={enableSemanticLabel}
          onNameChange={setName}
          onEventTypeChange={setEventType}
          onConditionModeChange={setConditionMode}
          onKeywordChange={setKeyword}
          onCompoundMatchChange={setCompoundMatch}
          onUpdateAdvancedRow={updateAdvancedRow}
          onAddAdvancedRow={addAdvancedRow}
          onRemoveAdvancedRow={removeAdvancedRow}
          onToggleLabel={setEnableLabel}
          onLabelTextChange={setLabelText}
          onToggleComment={setEnableComment}
          onCommentTextChange={setCommentText}
          onToggleSlack={setEnableSlack}
          onSlackTextChange={setSlackText}
          onToggleAstScan={setEnableAstScan}
          onToggleAiReview={setEnableAiReview}
          onToggleSemanticLabel={setEnableSemanticLabel}
          onCancelEdit={resetForm}
          onSubmit={handleSubmitRule}
        />
      </div>
    </div>
  );
}
