'use client';

import { BarChart2, ChevronDown, ShieldAlert, Sparkles } from 'lucide-react';
import dashboardStyles from '../styles/dashboard.module.css';
import styles from '../styles/events.module.css';

export interface ActionAudit {
  id: string;
  action_type: string;
  status: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface WebhookEventAudit {
  id: string;
  delivery_id: string;
  event_type: string;
  action: string | null;
  status: string;
  retry_count: number;
  error_message: string | null;
  created_at: string;
  processed_at: string | null;
  actions: ActionAudit[];
}

interface EventFeedProps {
  events: WebhookEventAudit[];
  expandedId: string | null;
  selectedDlqIds: string[];
  readOnlyDemo?: boolean;
  onToggleExpand: (eventId: string) => void;
  onToggleSelectDlq: (eventId: string) => void;
}

function formatRelativeTime(dateStr: string): string {
  const now = Date.now();
  const then = new Date(dateStr).getTime();
  const diffMs = now - then;
  const diffSec = Math.floor(diffMs / 1000);
  if (diffSec < 60) return `${diffSec}s ago`;
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  return new Date(dateStr).toLocaleDateString();
}

function getActionLabel(action: ActionAudit): string {
  if (action.action_type === 'send_slack') {
    const msg = (action.details?.message as string) || '';
    return `Slack: "${msg.slice(0, 32)}${msg.length > 32 ? '…' : ''}"`;
  }
  if (action.action_type === 'add_label') {
    return `Label: "${action.details?.label || ''}"`;
  }
  if (action.action_type === 'create_comment') {
    return 'Comment posted';
  }
  if (action.action_type === 'ast_security_scan') {
    const isSafe = action.details?.is_safe;
    const score = action.details?.risk_score;
    return `AST Linter: ${isSafe ? '🟢 Passed' : `🔴 Alert (Risk: ${score}/100)`}`;
  }
  if (action.action_type === 'ai_pr_review') {
    const prov = action.details?.provider || 'AI';
    return `AI Reviewer (${prov}): Report Generated`;
  }
  if (action.action_type === 'auto_label_semantic') {
    const labels = (action.details?.labels as string[]) || [];
    return `Semantic: [${labels.join(', ')}]`;
  }
  return action.action_type.replace(/_/g, ' ');
}

function getChipClass(status: string): string {
  switch (status) {
    case 'completed':
      return styles.chipCompleted;
    case 'failed':
    case 'dlq':
      return styles.chipFailed;
    case 'processing':
      return styles.chipProcessing;
    default:
      return styles.chipPending;
  }
}

export default function EventFeed({
  events,
  expandedId,
  selectedDlqIds,
  readOnlyDemo = false,
  onToggleExpand,
  onToggleSelectDlq,
}: EventFeedProps) {
  return (
    <section className={dashboardStyles.sectionCard} style={{ marginTop: '24px' }}>
      <div className={dashboardStyles.sectionHead}>
        <h2 id="event-feed-title" className={dashboardStyles.sectionTitle}>
          Ingested Webhook Audits & Dispatches
        </h2>
        <span className={dashboardStyles.sectionSubtitle}>Deduplicated by X-GitHub-Delivery</span>
      </div>

      {events.length === 0 ? (
        <div className={dashboardStyles.emptyState}>
          <div className={dashboardStyles.emptyIcon} aria-hidden="true">
            <BarChart2 size={28} />
          </div>
          <p className={dashboardStyles.emptyTitle}>No events yet</p>
          <p className={dashboardStyles.emptyDesc}>
            Connect a repository and open an issue or pull request to see the live feed here.
          </p>
        </div>
      ) : (
        <div className={styles.eventList} role="list" aria-label="Webhook events">
          {events.map((event) => {
            const isExpanded = expandedId === event.id;
            const isReplayable = event.status === 'dlq' || event.status === 'failed';
            const isSelected = selectedDlqIds.includes(event.id);
            return (
              <div key={event.id} className={styles.eventRow} role="listitem">
                <div style={{ display: 'flex', alignItems: 'center', width: '100%' }}>
                  {isReplayable && (
                    <label
                      style={{
                        paddingLeft: '14px',
                        display: 'inline-flex',
                        alignItems: 'center',
                        cursor: readOnlyDemo ? 'not-allowed' : 'pointer',
                      }}
                      title={
                        readOnlyDemo
                          ? 'Disabled in read-only demo mode'
                          : 'Select failed/DLQ event for replay'
                      }
                    >
                      <input
                        type="checkbox"
                        checked={isSelected}
                        disabled={readOnlyDemo}
                        onChange={() => onToggleSelectDlq(event.id)}
                        aria-label={`Select event ${event.id} for DLQ replay`}
                      />
                    </label>
                  )}
                  <button
                    type="button"
                    className={styles.eventHeader}
                    onClick={() => onToggleExpand(event.id)}
                    aria-expanded={isExpanded}
                    aria-controls={`event-detail-${event.id}`}
                    style={{ flex: 1 }}
                  >
                    <div className={styles.eventMeta}>
                      <span className={`${styles.chip} ${getChipClass(event.status)}`}>
                        <span className={styles.chipDot} aria-hidden="true" />
                        {event.status}
                      </span>
                      <span className={styles.eventType}>
                        {event.event_type.toUpperCase()}
                        {event.action ? ` · ${event.action}` : ''}
                      </span>
                      <span className={styles.eventTime}>
                        {formatRelativeTime(event.created_at)}
                      </span>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                      <span className={styles.eventId}>{String(event.delivery_id).slice(0, 8)}…</span>
                      <span
                        className={`${styles.expandChevron} ${
                          isExpanded ? styles.expandChevronOpen : ''
                        }`}
                        aria-hidden="true"
                      >
                        <ChevronDown size={16} />
                      </span>
                    </div>
                  </button>
                </div>

                {isExpanded && (
                  <div id={`event-detail-${event.id}`} className={styles.eventDetail}>
                    {event.error_message && (
                      <div className={styles.errorBanner} role="alert">
                        <strong>Error:</strong> {event.error_message}
                      </div>
                    )}

                    <p className={styles.eventDetailLabel}>
                      Dispatched Actions & Automated Reviews ({event.actions.length})
                    </p>

                    {event.actions.length === 0 ? (
                      <p style={{ fontSize: '0.825rem', color: 'var(--text-ghost)' }}>
                        No rule conditions matched this event.
                      </p>
                    ) : (
                      event.actions.map((act) => {
                        const isAst = act.action_type === 'ast_security_scan';
                        const isAi = act.action_type === 'ai_pr_review';
                        const findings = (act.details?.findings as Record<string, unknown>[]) || [];

                        return (
                          <div key={act.id} style={{ marginBottom: '14px' }}>
                            <div className={styles.actionRow}>
                              <div className={styles.actionLeft}>
                                <span
                                  className={`${styles.chip} ${
                                    act.status === 'success'
                                      ? styles.chipCompleted
                                      : styles.chipFailed
                                  }`}
                                >
                                  {act.status}
                                </span>
                                <span
                                  className={styles.actionType}
                                  style={{ display: 'flex', alignItems: 'center', gap: '6px' }}
                                >
                                  {isAst && <ShieldAlert size={14} style={{ color: '#ff6b7b' }} />}
                                  {isAi && <Sparkles size={14} style={{ color: '#fbbf24' }} />}
                                  {act.action_type.replace(/_/g, ' ').toUpperCase()}
                                </span>
                              </div>
                              <span className={styles.actionValue}>{getActionLabel(act)}</span>
                            </div>

                            {isAst && findings.length > 0 && (
                              <div
                                style={{
                                  background: '#111',
                                  padding: '12px',
                                  borderRadius: '10px',
                                  marginTop: '8px',
                                }}
                              >
                                <strong style={{ color: '#ff6b7b', fontSize: '0.8rem' }}>
                                  Detected AST Vulnerabilities ({findings.length}):
                                </strong>
                                <table className={styles.astTable}>
                                  <thead>
                                    <tr>
                                      <th>Rule ID</th>
                                      <th>Severity</th>
                                      <th>Line</th>
                                      <th>Description</th>
                                    </tr>
                                  </thead>
                                  <tbody>
                                    {findings.map((f, fi) => (
                                      <tr key={fi}>
                                        <td style={{ fontFamily: 'monospace', color: '#ff8c42' }}>
                                          {String(f.rule_id)}
                                        </td>
                                        <td
                                          style={{
                                            fontWeight: 700,
                                            color:
                                              f.severity === 'CRITICAL' ? '#ef4444' : '#f59e0b',
                                          }}
                                        >
                                          {String(f.severity)}
                                        </td>
                                        <td>L{String(f.line)}</td>
                                        <td>{String(f.message)}</td>
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            )}
                          </div>
                        );
                      })
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
