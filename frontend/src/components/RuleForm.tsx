'use client';

import { Plus, X } from 'lucide-react';
import styles from '../styles/dashboard.module.css';
import ActionSelector, { type RuleAction } from './ActionSelector';
import ConditionBuilder, {
  BOOLEAN_OPERATORS,
  NUMERIC_OPERATORS,
  type ConditionDraftRow,
  type ConditionMode,
  type RuleCondition,
  type SingleRuleCondition,
  type SupportedOperator,
} from './ConditionBuilder';

export {
  BOOLEAN_OPERATORS,
  NUMERIC_OPERATORS,
  type ConditionDraftRow,
  type ConditionMode,
  type RuleAction,
  type RuleCondition,
  type SingleRuleCondition,
  type SupportedOperator,
};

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

          <ConditionBuilder
            eventType={eventType}
            conditionMode={conditionMode}
            keyword={keyword}
            compoundMatch={compoundMatch}
            advancedRows={advancedRows}
            readOnlyDemo={readOnlyDemo}
            onConditionModeChange={props.onConditionModeChange}
            onKeywordChange={props.onKeywordChange}
            onCompoundMatchChange={props.onCompoundMatchChange}
            onUpdateAdvancedRow={props.onUpdateAdvancedRow}
            onAddAdvancedRow={props.onAddAdvancedRow}
            onRemoveAdvancedRow={props.onRemoveAdvancedRow}
          />

          <ActionSelector
            enableAstScan={enableAstScan}
            enableAiReview={enableAiReview}
            enableSemanticLabel={enableSemanticLabel}
            enableLabel={enableLabel}
            labelText={labelText}
            enableComment={enableComment}
            commentText={commentText}
            enableSlack={enableSlack}
            slackText={slackText}
            readOnlyDemo={readOnlyDemo}
            onToggleAstScan={props.onToggleAstScan}
            onToggleAiReview={props.onToggleAiReview}
            onToggleSemanticLabel={props.onToggleSemanticLabel}
            onToggleLabel={props.onToggleLabel}
            onLabelTextChange={props.onLabelTextChange}
            onToggleComment={props.onToggleComment}
            onCommentTextChange={props.onCommentTextChange}
            onToggleSlack={props.onToggleSlack}
            onSlackTextChange={props.onSlackTextChange}
          />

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
