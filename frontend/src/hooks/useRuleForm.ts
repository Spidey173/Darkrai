'use client';

import { useState } from 'react';
import { apiFetch, readApiError } from '../lib/api';
import {
  BOOLEAN_OPERATORS,
  ConditionDraftRow,
  ConditionMode,
  NUMERIC_OPERATORS,
  RuleAction,
  RuleCondition,
  SingleRuleCondition,
  SupportedOperator,
} from '../components/RuleForm';

export interface Rule {
  id: string;
  name: string;
  event_type: 'issues' | 'pull_request' | string;
  conditions: RuleCondition;
  actions: RuleAction[];
  is_active: boolean;
}

const DEFAULT_COMMENT_TEXT = 'Thank you for reporting. The bot has logged this item.';
const DEFAULT_SLACK_TEXT = 'Issue #{number} opened in {repo}: *{title}*';

export function createConditionRow(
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

function formatSingleConditionValue(value: SingleRuleCondition['value']): string {
  if (Array.isArray(value)) {
    return value.join(', ');
  }
  return value !== undefined ? String(value) : '';
}

interface UseRuleFormOptions {
  repoId: string;
  demoActive: boolean;
  onSaved: () => Promise<void>;
}

export function useRuleForm({ repoId, demoActive, onSaved }: UseRuleFormOptions) {
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [editingRuleId, setEditingRuleId] = useState<string | null>(null);

  const [name, setName] = useState('');
  const [eventType, setEventType] = useState<'issues' | 'pull_request'>('issues');
  const [conditionMode, setConditionMode] = useState<ConditionMode>('simple');
  const [keyword, setKeyword] = useState('');

  const [compoundMatch, setCompoundMatch] = useState<'all' | 'any'>('all');
  const [advancedRows, setAdvancedRows] = useState<ConditionDraftRow[]>([
    createConditionRow('ast_risk', 'gt', '50'),
  ]);

  const [enableLabel, setEnableLabel] = useState(false);
  const [labelText, setLabelText] = useState('bug');

  const [enableComment, setEnableComment] = useState(false);
  const [commentText, setCommentText] = useState(DEFAULT_COMMENT_TEXT);

  const [enableSlack, setEnableSlack] = useState(false);
  const [slackText, setSlackText] = useState(DEFAULT_SLACK_TEXT);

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
    setCommentText(DEFAULT_COMMENT_TEXT);
    setEnableSlack(false);
    setSlackText(DEFAULT_SLACK_TEXT);
    setEnableAstScan(false);
    setEnableAiReview(false);
    setEnableSemanticLabel(false);
    setErrorMsg('');
  };

  const loadRuleForEdit = (rule: Rule) => {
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
          createConditionRow(r.field, r.operator, formatSingleConditionValue(r.value))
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
          formatSingleConditionValue(cond.value)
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
    setCommentText(commentAction?.value || DEFAULT_COMMENT_TEXT);

    const slackAction = rule.actions.find((a) => a.type === 'send_slack');
    setEnableSlack(Boolean(slackAction));
    setSlackText(slackAction?.value || DEFAULT_SLACK_TEXT);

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
        await onSaved();
      } else {
        setErrorMsg(await readApiError(res, 'Failed to save rule.'));
      }
    } catch {
      setErrorMsg('Failed to save rule.');
    } finally {
      setSubmitting(false);
    }
  };

  return {
    submitting,
    errorMsg,
    editingRuleId,
    name,
    setName,
    eventType,
    setEventType,
    conditionMode,
    setConditionMode,
    keyword,
    setKeyword,
    compoundMatch,
    setCompoundMatch,
    advancedRows,
    enableLabel,
    setEnableLabel,
    labelText,
    setLabelText,
    enableComment,
    setEnableComment,
    commentText,
    setCommentText,
    enableSlack,
    setEnableSlack,
    slackText,
    setSlackText,
    enableAstScan,
    setEnableAstScan,
    enableAiReview,
    setEnableAiReview,
    enableSemanticLabel,
    setEnableSemanticLabel,
    resetForm,
    loadRuleForEdit,
    updateAdvancedRow,
    addAdvancedRow,
    removeAdvancedRow,
    handleSubmitRule,
  };
}
