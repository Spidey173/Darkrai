'use client';

import {
  Info,
  Plus,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Tags,
  X,
} from 'lucide-react';
import styles from '../styles/dashboard.module.css';

export type SupportedOperator =
  | 'contains'
  | 'equals'
  | 'not_equals'
  | 'starts_with'
  | 'ends_with'
  | 'regex_match'
  | 'gt'
  | 'gte'
  | 'lt'
  | 'lte'
  | 'in_list'
  | 'is_true'
  | 'is_false';

export interface SingleRuleCondition {
  field: string;
  operator: SupportedOperator;
  value?: string | number | boolean | Array<string | number>;
}

export interface RuleCondition {
  field?: string;
  operator?: SupportedOperator | string;
  value?: string | number | boolean | Array<string | number>;
  match?: 'all' | 'any' | string;
  rules?: SingleRuleCondition[];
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

export interface ConditionDraftRow {
  id: string;
  field: string;
  operator: SupportedOperator;
  rawValue: string;
}

export type ConditionMode = 'simple' | 'match_all' | 'advanced';

export const NUMERIC_OPERATORS: ReadonlySet<SupportedOperator> = new Set([
  'gt',
  'gte',
  'lt',
  'lte',
]);

export const BOOLEAN_OPERATORS: ReadonlySet<SupportedOperator> = new Set([
  'is_true',
  'is_false',
]);

const FIELD_OPTIONS: Array<{
  value: string;
  label: string;
  prOnly?: boolean;
}> = [
  { value: 'title', label: 'Title' },
  { value: 'body', label: 'Body / Description' },
  { value: 'user.login', label: 'Author Username (user.login)' },
  { value: 'state', label: 'State (open / closed)' },
  { value: 'ast_risk', label: 'AST Risk Score (0–100)' },
  { value: 'findings_count', label: 'AST Findings Count' },
  { value: 'is_safe', label: 'AST Security Passed (is_safe)' },
  { value: 'base.ref', label: 'Target Branch (base.ref)', prOnly: true },
  { value: 'head.ref', label: 'Source Branch (head.ref)', prOnly: true },
  { value: 'draft', label: 'Draft PR (draft)', prOnly: true },
];

const OPERATOR_OPTIONS: Array<{ value: SupportedOperator; label: string }> = [
  { value: 'contains', label: 'contains' },
  { value: 'equals', label: 'equals' },
  { value: 'not_equals', label: 'does not equal' },
  { value: 'starts_with', label: 'starts with' },
  { value: 'ends_with', label: 'ends with' },
  { value: 'regex_match', label: 'matches regex (regex_match)' },
  { value: 'gt', label: 'greater than (gt)' },
  { value: 'gte', label: 'greater than or equal (gte)' },
  { value: 'lt', label: 'less than (lt)' },
  { value: 'lte', label: 'less than or equal (lte)' },
  { value: 'in_list', label: 'is in list (in_list)' },
  { value: 'is_true', label: 'is true (is_true)' },
  { value: 'is_false', label: 'is false (is_false)' },
];

interface RuleFormProps {
  editingRuleId: string | null;
  submitting: boolean;
  readOnlyDemo?: boolean;
  errorMsg: string;
  name: string;
  eventType: 'issues' | 'pull_request';
  conditionMode: ConditionMode;
  keyword: string;
  compoundMatch: 'all' | 'any';
  advancedRows: ConditionDraftRow[];
  enableLabel: boolean;
  labelText: string;
  enableComment: boolean;
  commentText: string;
  enableSlack: boolean;
  slackText: string;
  enableAstScan: boolean;
  enableAiReview: boolean;
  enableSemanticLabel: boolean;
  onNameChange: (val: string) => void;
  onEventTypeChange: (val: 'issues' | 'pull_request') => void;
  onConditionModeChange: (val: ConditionMode) => void;
  onKeywordChange: (val: string) => void;
  onCompoundMatchChange: (val: 'all' | 'any') => void;
  onUpdateAdvancedRow: (rowId: string, patch: Partial<Omit<ConditionDraftRow, 'id'>>) => void;
  onAddAdvancedRow: () => void;
  onRemoveAdvancedRow: (rowId: string) => void;
  onToggleLabel: (checked: boolean) => void;
  onLabelTextChange: (val: string) => void;
  onToggleComment: (checked: boolean) => void;
  onCommentTextChange: (val: string) => void;
  onToggleSlack: (checked: boolean) => void;
  onSlackTextChange: (val: string) => void;
  onToggleAstScan: (checked: boolean) => void;
  onToggleAiReview: (checked: boolean) => void;
  onToggleSemanticLabel: (checked: boolean) => void;
  onCancelEdit: () => void;
  onSubmit: (e: React.FormEvent) => void;
}

export default function RuleForm(props: RuleFormProps) {
  const {
    editingRuleId,
    submitting,
    readOnlyDemo = false,
    errorMsg,
    name,
    eventType,
    conditionMode,
    keyword,
    compoundMatch,
    advancedRows,
    enableLabel,
    labelText,
    enableComment,
    commentText,
    enableSlack,
    slackText,
    enableAstScan,
    enableAiReview,
    enableSemanticLabel,
  } = props;

  const availableFields = FIELD_OPTIONS.filter(
    (f) => !f.prOnly || eventType === 'pull_request'
  );

  return (
    <section aria-labelledby="create-rule-title">
      <div className={styles.formPanel}>
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            marginBottom: '12px',
          }}
        >
          <h2 id="create-rule-title" className={styles.formPanelTitle} style={{ margin: 0 }}>
            {editingRuleId ? 'Edit Automation Rule' : 'Create Automation Rule'}
          </h2>
          {editingRuleId && (
            <button
              type="button"
              onClick={props.onCancelEdit}
              className={styles.btn}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '4px',
                fontSize: '0.75rem',
              }}
            >
              <X size={12} aria-hidden="true" /> Cancel
            </button>
          )}
        </div>

        {errorMsg && (
          <div className={styles.alertError} role="alert">
            {errorMsg}
          </div>
        )}

        <form onSubmit={props.onSubmit} noValidate>
          <div className={styles.formGroup}>
            <label htmlFor="rule-name" className={styles.formLabel}>
              Rule Name
            </label>
            <input
              id="rule-name"
              type="text"
              className={styles.input}
              placeholder="e.g. PR Security Scan & AI Review"
              value={name}
              onChange={(e) => props.onNameChange(e.target.value)}
              aria-required="true"
              disabled={readOnlyDemo}
            />
          </div>

          <div className={styles.formGroup}>
            <label htmlFor="event-type" className={styles.formLabel}>
              Event Source
            </label>
            <select
              id="event-type"
              className={styles.select}
              value={eventType}
              onChange={(e) =>
                props.onEventTypeChange(e.target.value as 'issues' | 'pull_request')
              }
              disabled={readOnlyDemo}
            >
              <option value="issues">GitHub Issues</option>
              <option value="pull_request">GitHub Pull Requests</option>
            </select>
          </div>

          <div
            className={styles.formGroup}
            style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}
          >
            <label className={styles.actionCheckLabel}>
              <input
                type="checkbox"
                className={styles.actionCheckInput}
                checked={conditionMode === 'match_all'}
                onChange={(e) =>
                  props.onConditionModeChange(e.target.checked ? 'match_all' : 'simple')
                }
                disabled={readOnlyDemo}
              />
              Match all {eventType === 'pull_request' ? 'pull request' : 'issue'} events (no keyword
              filter)
            </label>

            <label className={styles.actionCheckLabel}>
              <input
                type="checkbox"
                className={styles.actionCheckInput}
                checked={conditionMode === 'advanced'}
                onChange={(e) =>
                  props.onConditionModeChange(e.target.checked ? 'advanced' : 'simple')
                }
                disabled={readOnlyDemo}
              />
              <SlidersHorizontal size={14} aria-hidden="true" />
              Use Advanced Conditions (regex, numeric, list, AST risk, compound all/any)
            </label>
          </div>

          {conditionMode === 'simple' && (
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
                onChange={(e) => props.onKeywordChange(e.target.value)}
                aria-required="true"
                aria-describedby="keyword-hint"
                disabled={readOnlyDemo}
              />
              <span id="keyword-hint" className={styles.formHint}>
                Case-insensitive. Partial matching supported.
              </span>
            </div>
          )}

          {conditionMode === 'advanced' && (
            <div
              className={`${styles.actionBlock} ${styles.actionBlockActive}`}
              style={{ marginBottom: '16px', padding: '14px' }}
              aria-label="Advanced conditions builder"
            >
              {advancedRows.length > 1 && (
                <div className={styles.formGroup} style={{ marginBottom: '12px' }}>
                  <label htmlFor="compound-match" className={styles.formLabel}>
                    Compound Match Logic
                  </label>
                  <select
                    id="compound-match"
                    className={styles.select}
                    value={compoundMatch}
                    onChange={(e) =>
                      props.onCompoundMatchChange(e.target.value as 'all' | 'any')
                    }
                    disabled={readOnlyDemo}
                  >
                    <option value="all">Match ALL conditions (AND)</option>
                    <option value="any">Match ANY condition (OR)</option>
                  </select>
                </div>
              )}

              <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                {advancedRows.map((row, idx) => {
                  const isBoolOp = BOOLEAN_OPERATORS.has(row.operator);
                  const isNumOp = NUMERIC_OPERATORS.has(row.operator);
                  const isListOp = row.operator === 'in_list';
                  const isRegexOp = row.operator === 'regex_match';

                  return (
                    <div
                      key={row.id}
                      style={{
                        border: '1px solid rgba(255,255,255,0.08)',
                        borderRadius: '8px',
                        padding: '10px',
                        display: 'flex',
                        flexDirection: 'column',
                        gap: '8px',
                      }}
                    >
                      <div
                        style={{
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                        }}
                      >
                        <span className={styles.formLabel} style={{ margin: 0 }}>
                          Condition #{idx + 1}
                        </span>
                        {advancedRows.length > 1 && (
                          <button
                            type="button"
                            className={`${styles.btn} ${styles.btnDanger} ${styles.btnIconOnly}`}
                            onClick={() => props.onRemoveAdvancedRow(row.id)}
                            aria-label={`Remove condition ${idx + 1}`}
                            disabled={readOnlyDemo}
                          >
                            <X size={12} aria-hidden="true" />
                          </button>
                        )}
                      </div>

                      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px' }}>
                        <div>
                          <label htmlFor={`cond-field-${row.id}`} className={styles.formHint}>
                            Field
                          </label>
                          <select
                            id={`cond-field-${row.id}`}
                            aria-label={`Condition ${idx + 1} field`}
                            className={styles.select}
                            value={row.field}
                            onChange={(e) =>
                              props.onUpdateAdvancedRow(row.id, { field: e.target.value })
                            }
                            disabled={readOnlyDemo}
                          >
                            {availableFields.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                        </div>

                        <div>
                          <label htmlFor={`cond-op-${row.id}`} className={styles.formHint}>
                            Operator
                          </label>
                          <select
                            id={`cond-op-${row.id}`}
                            aria-label={`Condition ${idx + 1} operator`}
                            className={styles.select}
                            value={row.operator}
                            onChange={(e) =>
                              props.onUpdateAdvancedRow(row.id, {
                                operator: e.target.value as SupportedOperator,
                              })
                            }
                            disabled={readOnlyDemo}
                          >
                            {OPERATOR_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>
                        </div>
                      </div>

                      {!isBoolOp && (
                        <div>
                          <label htmlFor={`cond-val-${row.id}`} className={styles.formHint}>
                            {isNumOp
                              ? 'Numeric Threshold'
                              : isListOp
                              ? 'Values (comma-separated)'
                              : isRegexOp
                              ? 'Regular Expression Pattern'
                              : 'Target Value'}
                          </label>
                          <input
                            id={`cond-val-${row.id}`}
                            aria-label={`Condition ${idx + 1} value`}
                            type={isNumOp ? 'number' : 'text'}
                            step={isNumOp ? 'any' : undefined}
                            className={styles.input}
                            placeholder={
                              isNumOp
                                ? 'e.g. 50'
                                : isListOp
                                ? 'e.g. main, release, hotfix'
                                : isRegexOp
                                ? 'e.g. ^feat\\(auth\\):'
                                : 'Enter value'
                            }
                            value={row.rawValue}
                            onChange={(e) =>
                              props.onUpdateAdvancedRow(row.id, { rawValue: e.target.value })
                            }
                            disabled={readOnlyDemo}
                          />
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>

              {advancedRows.length < 20 && (
                <button
                  type="button"
                  onClick={props.onAddAdvancedRow}
                  className={styles.btn}
                  disabled={readOnlyDemo}
                  style={{
                    marginTop: '10px',
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '6px',
                    fontSize: '0.8rem',
                  }}
                >
                  <Plus size={14} aria-hidden="true" /> Add Condition
                </button>
              )}
            </div>
          )}

          <div className={styles.formSectionDivider} aria-hidden="true" />
          <p className={styles.formSectionTitle}>Then Execute</p>

          <div
            className={`${styles.actionBlock} ${enableAstScan ? styles.actionBlockActive : ''}`}
          >
            <label className={styles.actionCheckLabel}>
              <input
                type="checkbox"
                className={styles.actionCheckInput}
                checked={enableAstScan}
                onChange={(e) => props.onToggleAstScan(e.target.checked)}
                disabled={readOnlyDemo}
              />
              <ShieldCheck size={14} aria-hidden="true" />
              Run Python AST Security Scan
            </label>
            <p className={styles.formHint} style={{ marginTop: '4px', marginLeft: '24px' }}>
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
                onChange={(e) => props.onToggleAiReview(e.target.checked)}
                disabled={readOnlyDemo}
              />
              <Sparkles size={14} aria-hidden="true" />
              Run AI Pull Request Review
            </label>
            <p className={styles.formHint} style={{ marginTop: '4px', marginLeft: '24px' }}>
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
                onChange={(e) => props.onToggleSemanticLabel(e.target.checked)}
                disabled={readOnlyDemo}
              />
              <Tags size={14} aria-hidden="true" />
              Auto-Label Semantically
            </label>
            <p className={styles.formHint} style={{ marginTop: '4px', marginLeft: '24px' }}>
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
                onChange={(e) => props.onToggleLabel(e.target.checked)}
                aria-controls="label-input"
                disabled={readOnlyDemo}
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
                  onChange={(e) => props.onLabelTextChange(e.target.value)}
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
                onChange={(e) => props.onToggleComment(e.target.checked)}
                aria-controls="comment-input"
                disabled={readOnlyDemo}
              />
              Post Comment
            </label>
            {enableComment && (
              <div className={styles.actionExpand} id="comment-input">
                <textarea
                  className={styles.textarea}
                  value={commentText}
                  onChange={(e) => props.onCommentTextChange(e.target.value)}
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
                onChange={(e) => props.onToggleSlack(e.target.checked)}
                aria-controls="slack-input"
                disabled={readOnlyDemo}
              />
              Send Slack Notification
            </label>
            {enableSlack && (
              <div className={styles.actionExpand} id="slack-input">
                <textarea
                  className={styles.textarea}
                  value={slackText}
                  onChange={(e) => props.onSlackTextChange(e.target.value)}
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

          <button
            type="submit"
            disabled={submitting || readOnlyDemo}
            className={`${styles.btn} ${styles.btnPrimary} ${styles.btnFull} ${styles.btnLg}`}
          >
            <Plus size={16} aria-hidden="true" />
            {readOnlyDemo
              ? 'Read-Only Demo Mode'
              : submitting
              ? 'Saving…'
              : editingRuleId
              ? 'Update Rule'
              : 'Save Rule'}
          </button>
        </form>
      </div>
    </section>
  );
}
