'use client';

import { Plus, SlidersHorizontal, X } from 'lucide-react';
import dashboardStyles from '../styles/dashboard.module.css';
import styles from '../styles/rules.module.css';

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

interface ConditionBuilderProps {
  eventType: 'issues' | 'pull_request';
  conditionMode: ConditionMode;
  keyword: string;
  compoundMatch: 'all' | 'any';
  advancedRows: ConditionDraftRow[];
  readOnlyDemo?: boolean;
  onConditionModeChange: (val: ConditionMode) => void;
  onKeywordChange: (val: string) => void;
  onCompoundMatchChange: (val: 'all' | 'any') => void;
  onUpdateAdvancedRow: (rowId: string, patch: Partial<Omit<ConditionDraftRow, 'id'>>) => void;
  onAddAdvancedRow: () => void;
  onRemoveAdvancedRow: (rowId: string) => void;
}

export default function ConditionBuilder({
  eventType,
  conditionMode,
  keyword,
  compoundMatch,
  advancedRows,
  readOnlyDemo = false,
  onConditionModeChange,
  onKeywordChange,
  onCompoundMatchChange,
  onUpdateAdvancedRow,
  onAddAdvancedRow,
  onRemoveAdvancedRow,
}: ConditionBuilderProps) {
  const availableFields = FIELD_OPTIONS.filter(
    (f) => !f.prOnly || eventType === 'pull_request'
  );

  return (
    <>
      <div
        className={dashboardStyles.formGroup}
        style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}
      >
        <label className={styles.actionCheckLabel}>
          <input
            type="checkbox"
            className={styles.actionCheckInput}
            checked={conditionMode === 'match_all'}
            onChange={(e) =>
              onConditionModeChange(e.target.checked ? 'match_all' : 'simple')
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
              onConditionModeChange(e.target.checked ? 'advanced' : 'simple')
            }
            disabled={readOnlyDemo}
          />
          <SlidersHorizontal size={14} aria-hidden="true" />
          Use Advanced Conditions (regex, numeric, list, AST risk, compound all/any)
        </label>
      </div>

      {conditionMode === 'simple' && (
        <div className={dashboardStyles.formGroup}>
          <label htmlFor="keyword" className={dashboardStyles.formLabel}>
            If Title Contains Keyword
          </label>
          <input
            id="keyword"
            type="text"
            className={dashboardStyles.input}
            placeholder="e.g. bug, fix, critical"
            value={keyword}
            onChange={(e) => onKeywordChange(e.target.value)}
            aria-required="true"
            aria-describedby="keyword-hint"
            disabled={readOnlyDemo}
          />
          <span id="keyword-hint" className={dashboardStyles.formHint}>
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
            <div className={dashboardStyles.formGroup} style={{ marginBottom: '12px' }}>
              <label htmlFor="compound-match" className={dashboardStyles.formLabel}>
                Compound Match Logic
              </label>
              <select
                id="compound-match"
                className={dashboardStyles.select}
                value={compoundMatch}
                onChange={(e) => onCompoundMatchChange(e.target.value as 'all' | 'any')}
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
                    <span className={dashboardStyles.formLabel} style={{ margin: 0 }}>
                      Condition #{idx + 1}
                    </span>
                    {advancedRows.length > 1 && (
                      <button
                        type="button"
                        className={`${dashboardStyles.btn} ${dashboardStyles.btnDanger} ${dashboardStyles.btnIconOnly}`}
                        onClick={() => onRemoveAdvancedRow(row.id)}
                        aria-label={`Remove condition ${idx + 1}`}
                        disabled={readOnlyDemo}
                      >
                        <X size={12} aria-hidden="true" />
                      </button>
                    )}
                  </div>

                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px' }}>
                    <div>
                      <label htmlFor={`cond-field-${row.id}`} className={dashboardStyles.formHint}>
                        Field
                      </label>
                      <select
                        id={`cond-field-${row.id}`}
                        aria-label={`Condition ${idx + 1} field`}
                        className={dashboardStyles.select}
                        value={row.field}
                        onChange={(e) =>
                          onUpdateAdvancedRow(row.id, { field: e.target.value })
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
                      <label htmlFor={`cond-op-${row.id}`} className={dashboardStyles.formHint}>
                        Operator
                      </label>
                      <select
                        id={`cond-op-${row.id}`}
                        aria-label={`Condition ${idx + 1} operator`}
                        className={dashboardStyles.select}
                        value={row.operator}
                        onChange={(e) =>
                          onUpdateAdvancedRow(row.id, {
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
                      <label htmlFor={`cond-val-${row.id}`} className={dashboardStyles.formHint}>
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
                        className={dashboardStyles.input}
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
                          onUpdateAdvancedRow(row.id, { rawValue: e.target.value })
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
              onClick={onAddAdvancedRow}
              className={dashboardStyles.btn}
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
    </>
  );
}
