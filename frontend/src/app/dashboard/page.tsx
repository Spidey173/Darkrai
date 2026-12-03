'use client';

import { useEffect, useState, useCallback } from 'react';
import {
  Activity,
  CheckCircle,
  AlertTriangle,
  Zap,
  Server,
  Layers,
  RefreshCw,
  RotateCcw,
} from 'lucide-react';
import styles from '../../styles/dashboard.module.css';
import terminalStyles from '../../styles/terminal.module.css';
import { apiFetch, readApiError } from '../../lib/api';
import {
  DEMO_EVENTS,
  DEMO_LOGS,
  DEMO_QUEUE_METRICS,
  DEMO_STATS,
  isDemoMode,
} from '../../lib/demo';
import LiveTerminal, { LogMessage } from '../../components/LiveTerminal';
import EventFeed, { WebhookEventAudit } from '../../components/EventFeed';

interface StatMetrics {
  total_events: number;
  successful_events: number;
  failed_events: number;
  total_actions: number;
  active_repositories: number;
}

interface QueueMetrics {
  backend: string;
  is_running: boolean;
  pending_events: number;
  dlq_events: number;
  total_enqueued: number;
  total_processed: number;
  total_retries: number;
  total_dlq: number;
}

export default function OverviewPage() {
  const [stats, setStats] = useState<StatMetrics | null>(null);
  const [queueMetrics, setQueueMetrics] = useState<QueueMetrics | null>(null);
  const [events, setEvents] = useState<WebhookEventAudit[]>([]);
  const [loading, setLoading] = useState(true);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [demoActive, setDemoActive] = useState(false);

  // DLQ replay state
  const [selectedDlqIds, setSelectedDlqIds] = useState<string[]>([]);
  const [isReplaying, setIsReplaying] = useState(false);
  const [replayNotice, setReplayNotice] = useState<{
    type: 'success' | 'error';
    message: string;
  } | null>(null);

  // Real-time terminal state
  const [logs, setLogs] = useState<LogMessage[]>([]);
  const [filter, setFilter] = useState<string>('all');
  const [isLiveConnected, setIsLiveConnected] = useState<boolean>(false);

  const fetchTelemetry = useCallback(async () => {
    if (isDemoMode()) {
      setDemoActive(true);
      setStats(DEMO_STATS);
      setQueueMetrics(DEMO_QUEUE_METRICS);
      setEvents(DEMO_EVENTS);
      setLogs(DEMO_LOGS);
      setIsLiveConnected(false);
      setLoading(false);
      return;
    }

    try {
      const [statsRes, eventsRes, queueRes, logsRes] = await Promise.all([
        apiFetch('/api/v1/dashboard/stats'),
        apiFetch('/api/v1/dashboard/events?limit=15'),
        apiFetch('/api/v1/dashboard/queue'),
        apiFetch('/api/v1/dashboard/logs'),
      ]);
      if (statsRes.ok) {
        const statsData = await statsRes.json();
        setStats(statsData);
        setIsLiveConnected(true);
      } else {
        setIsLiveConnected(false);
      }

      if (eventsRes.ok) {
        const eventsData = await eventsRes.json();
        const loadedEvents: WebhookEventAudit[] = eventsData.events || [];
        setEvents(loadedEvents);
        const replayableIds = new Set(
          loadedEvents
            .filter((ev) => ev.status === 'dlq' || ev.status === 'failed')
            .map((ev) => ev.id)
        );
        setSelectedDlqIds((prev) => prev.filter((id) => replayableIds.has(id)));
      }

      if (queueRes.ok) {
        const qData = await queueRes.json();
        setQueueMetrics(qData);
      }
      if (logsRes.ok) {
        const logsData = await logsRes.json();
        if (Array.isArray(logsData) && logsData.length > 0) {
          setLogs((prev) => {
            const seen = new Set(prev.map((l) => `${l.timestamp}-${l.type}`));
            const fresh = logsData.filter((l: LogMessage) => !seen.has(`${l.timestamp}-${l.type}`));
            return [...prev, ...fresh].slice(-100);
          });
        }
      }
    } catch (e) {
      console.error('Failed to load dashboard telemetry:', e);
      setIsLiveConnected(false);
    } finally {
      setLoading(false);
    }
  }, []);

  const toggleSelectDlqEvent = (eventId: string) => {
    setSelectedDlqIds((prev) =>
      prev.includes(eventId) ? prev.filter((id) => id !== eventId) : [...prev, eventId]
    );
  };

  const handleReplayDlq = async () => {
    if (isReplaying || demoActive) return;
    setIsReplaying(true);
    setReplayNotice(null);

    const requestBody = selectedDlqIds.length > 0 ? { event_ids: selectedDlqIds } : {};

    try {
      const res = await apiFetch('/api/v1/dashboard/dlq/replay', {
        method: 'POST',
        body: JSON.stringify(requestBody),
      });

      if (!res.ok) {
        const detail = await readApiError(res, 'Failed to replay dead-letter queue events.');
        setReplayNotice({ type: 'error', message: detail });
        return;
      }

      const data = await res.json().catch(() => null);
      const count = typeof data?.replayed_count === 'number' ? data.replayed_count : 0;
      setReplayNotice({
        type: 'success',
        message:
          count > 0
            ? `Successfully requeued ${count} dead-letter event${count === 1 ? '' : 's'} for processing.`
            : 'No eligible dead-letter events found to replay.',
      });
      setSelectedDlqIds([]);
      await fetchTelemetry();
    } catch {
      setReplayNotice({
        type: 'error',
        message: 'Network error while attempting to replay dead-letter events.',
      });
    } finally {
      setIsReplaying(false);
    }
  };

  useEffect(() => {
    fetchTelemetry();
    if (isDemoMode()) return;

    const interval = setInterval(fetchTelemetry, 8000);

    setLogs([
      {
        type: 'system:ready',
        level: 'INFO',
        timestamp: new Date().toISOString(),
        data: { message: 'Darkrai event listener active. Awaiting GitHub webhooks.' },
      },
    ]);

    let ws: WebSocket | null = null;
    let eventSource: EventSource | null = null;
    let isCancelled = false;

    const startSSE = () => {
      if (isCancelled || typeof EventSource === 'undefined') return;
      try {
        eventSource = new EventSource('/api/v1/dashboard/stream');
        eventSource.onopen = () => setIsLiveConnected(true);
        eventSource.onmessage = (e) => {
          try {
            const parsed = JSON.parse(e.data);
            setLogs((prev) => [...prev.slice(-99), parsed]);
          } catch {
            // Heartbeat or non-json message
          }
        };
        eventSource.onerror = () => setIsLiveConnected(false);
      } catch {
        setIsLiveConnected(false);
      }
    };

    if (typeof window !== 'undefined' && typeof WebSocket !== 'undefined') {
      try {
        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
        const wsUrl = `${protocol}//${window.location.host}/api/v1/dashboard/ws`;
        ws = new WebSocket(wsUrl);

        ws.onopen = () => setIsLiveConnected(true);
        ws.onmessage = (e) => {
          try {
            const parsed = JSON.parse(e.data);
            if (parsed.type !== 'pong') {
              setLogs((prev) => [...prev.slice(-99), parsed]);
            }
          } catch {
            // ignore non-json frames
          }
        };
        ws.onerror = () => {
          ws?.close();
          startSSE();
        };
        ws.onclose = () => {
          if (!isCancelled && !eventSource) {
            startSSE();
          }
        };
      } catch {
        startSSE();
      }
    }

    return () => {
      isCancelled = true;
      clearInterval(interval);
      if (ws) ws.close();
      if (eventSource) eventSource.close();
    };
  }, [fetchTelemetry]);

  if (loading) {
    return (
      <div role="status" aria-label="Loading overview">
        <div className={styles.statsGrid}>
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className={styles.skeletonCard}>
              <div className={`${styles.skeletonLine} ${styles.skeletonH}`} />
              <div className={`${styles.skeletonLine} ${styles.skeletonL}`} />
            </div>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div>
      {/* ── Page header ───────────────────────────── */}
      <div className={styles.pageHeader}>
        <div className={styles.pageHeaderLeft}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
            <h1 className={styles.pageTitle}>Observability Command Center</h1>
            <span
              style={{
                background: isLiveConnected
                  ? 'rgba(34, 197, 94, 0.12)'
                  : 'rgba(245, 158, 11, 0.12)',
                border: `1px solid ${
                  isLiveConnected ? 'rgba(34, 197, 94, 0.4)' : 'rgba(245, 158, 11, 0.4)'
                }`,
                color: isLiveConnected ? '#4ade80' : '#f59e0b',
                fontSize: '0.75rem',
                fontWeight: 600,
                padding: '2px 8px',
                borderRadius: '6px',
                letterSpacing: '0.04em',
              }}
            >
              {demoActive ? '● Read-Only Demo' : isLiveConnected ? '● Live Stream' : '○ Offline'}
            </span>
          </div>
          <p className={styles.pageSubtitle}>
            Real-time distributed webhook queue, AST security scanner, and AI PR reviewer
          </p>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <button
            type="button"
            onClick={handleReplayDlq}
            disabled={isReplaying || demoActive}
            title={demoActive ? 'Disabled in read-only demo mode' : 'Replay failed/DLQ events'}
            className={`${styles.btn} ${styles.btnPrimary}`}
            style={{ display: 'flex', alignItems: 'center', gap: '6px', padding: '6px 12px' }}
          >
            <RotateCcw size={14} aria-hidden="true" />
            {isReplaying
              ? 'Replaying DLQ…'
              : selectedDlqIds.length > 0
              ? `Replay Selected (${selectedDlqIds.length})`
              : 'Replay DLQ'}
          </button>
          <button
            type="button"
            onClick={fetchTelemetry}
            className={terminalStyles.terminalClearButton}
            style={{ display: 'flex', alignItems: 'center', gap: '6px', padding: '6px 12px' }}
          >
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
      </div>

      {replayNotice && (
        <div
          role={replayNotice.type === 'error' ? 'alert' : 'status'}
          className={replayNotice.type === 'error' ? styles.alertError : styles.sectionCard}
          style={
            replayNotice.type === 'success'
              ? {
                  padding: '12px 16px',
                  marginBottom: '16px',
                  borderColor: 'rgba(34, 197, 94, 0.4)',
                  color: '#4ade80',
                }
              : { marginBottom: '16px' }
          }
        >
          {replayNotice.message}
        </div>
      )}

      {/* ── Stats grid ────────────────────────────── */}
      <section className={styles.statsGrid} aria-label="Metrics summary">
        <div className={styles.statCard}>
          <div className={styles.statIcon} aria-hidden="true">
            <Activity size={20} />
          </div>
          <div>
            <div className={styles.statValue}>{stats?.total_events ?? 0}</div>
            <div className={styles.statLabel}>Total Webhooks</div>
          </div>
        </div>

        <div className={styles.statCard}>
          <div className={`${styles.statIcon} ${styles.statIconGreen}`} aria-hidden="true">
            <CheckCircle size={20} />
          </div>
          <div>
            <div className={styles.statValue}>{stats?.successful_events ?? 0}</div>
            <div className={styles.statLabel}>Completed</div>
          </div>
        </div>

        <div className={styles.statCard}>
          <div className={`${styles.statIcon} ${styles.statIconRed}`} aria-hidden="true">
            <AlertTriangle size={20} />
          </div>
          <div>
            <div className={styles.statValue}>{stats?.failed_events ?? 0}</div>
            <div className={styles.statLabel}>Failed (DLQ)</div>
          </div>
        </div>

        <div className={styles.statCard}>
          <div className={`${styles.statIcon} ${styles.statIconAmber}`} aria-hidden="true">
            <Zap size={20} />
          </div>
          <div>
            <div className={styles.statValue}>{stats?.total_actions ?? 0}</div>
            <div className={styles.statLabel}>Actions Fired</div>
          </div>
        </div>
      </section>

      {/* ── Distributed Queue Health Telemetry ───── */}
      <section className={styles.queueStatusCard}>
        <div className={styles.queueMetricItem}>
          <span className={styles.queueMetricLabel}>Queue Engine</span>
          <span className={styles.queueMetricValue}>
            <Server size={18} style={{ color: '#FF5A1F' }} />
            {queueMetrics?.backend === 'redis' ? 'Distributed Redis' : 'Async In-Process (Resilient)'}
          </span>
        </div>

        <div className={styles.queueMetricItem}>
          <span className={styles.queueMetricLabel}>In-Flight / Pending</span>
          <span className={styles.queueMetricValue} style={{ color: '#60a5fa' }}>
            <Layers size={18} />
            {queueMetrics?.pending_events ?? 0}
          </span>
        </div>

        <div className={styles.queueMetricItem}>
          <span className={styles.queueMetricLabel}>Dead-Letter Queue (DLQ)</span>
          <span
            className={styles.queueMetricValue}
            style={{ color: (queueMetrics?.dlq_events ?? 0) > 0 ? '#ef4444' : '#22c55e' }}
          >
            <AlertTriangle size={18} />
            {queueMetrics?.dlq_events ?? 0}
          </span>
        </div>

        <div className={styles.queueMetricItem}>
          <span className={styles.queueMetricLabel}>Retries / Backoff</span>
          <span className={styles.queueMetricValue} style={{ color: '#fbbf24' }}>
            <Zap size={18} />
            {queueMetrics?.total_retries ?? 0}
          </span>
        </div>
      </section>

      <LiveTerminal
        logs={logs}
        filter={filter}
        isLiveConnected={isLiveConnected}
        onFilterChange={setFilter}
        onClear={() => setLogs([])}
      />

      <EventFeed
        events={events}
        expandedId={expandedId}
        selectedDlqIds={selectedDlqIds}
        readOnlyDemo={demoActive}
        onToggleExpand={(id) => setExpandedId(expandedId === id ? null : id)}
        onToggleSelectDlq={toggleSelectDlqEvent}
      />
    </div>
  );
}
