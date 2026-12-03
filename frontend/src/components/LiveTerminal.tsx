'use client';

import { useEffect, useRef } from 'react';
import { Terminal, Trash2 } from 'lucide-react';
import styles from '../styles/dashboard.module.css';

export interface LogMessage {
  type: string;
  level: string;
  timestamp: string;
  data: Record<string, unknown>;
}

interface LiveTerminalProps {
  logs: LogMessage[];
  filter: string;
  isLiveConnected: boolean;
  onFilterChange: (filter: string) => void;
  onClear: () => void;
}

export default function LiveTerminal({
  logs,
  filter,
  isLiveConnected,
  onFilterChange,
  onClear,
}: LiveTerminalProps) {
  const terminalEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (terminalEndRef.current && typeof terminalEndRef.current.scrollIntoView === 'function') {
      terminalEndRef.current.scrollIntoView({ behavior: 'smooth' });
    }
  }, [logs]);

  const filteredLogs = logs.filter((log) => {
    if (filter === 'all') return true;
    if (filter === 'security') return log.type.includes('ast') || log.type.includes('security');
    if (filter === 'ai') return log.type.includes('ai');
    if (filter === 'queue') return log.type.includes('queue') || log.type.includes('worker');
    if (filter === 'webhook') return log.type.includes('webhook');
    return true;
  });

  return (
    <section className={styles.terminalCard} aria-label="Live stream terminal">
      <div className={styles.terminalHeader}>
        <div className={styles.terminalLeft}>
          <div className={styles.terminalDots}>
            <span className={`${styles.terminalDot} ${styles.dotRed}`} />
            <span className={`${styles.terminalDot} ${styles.dotYellow}`} />
            <span className={`${styles.terminalDot} ${styles.dotGreen}`} />
          </div>
          <div className={styles.terminalTitle}>
            <Terminal size={16} aria-hidden="true" /> Live Stream Terminal & Security Console
          </div>
          <div
            className={
              isLiveConnected
                ? styles.liveIndicator
                : `${styles.liveIndicator} ${styles.liveIndicatorOffline}`
            }
          >
            {isLiveConnected && <span className={styles.pulseDot} />}
            {isLiveConnected ? 'LIVE SOCKET STREAM' : 'POLLING REPLAY'}
          </div>
        </div>

        <div className={styles.terminalControls}>
          {[
            { key: 'all', label: 'All' },
            { key: 'security', label: 'Security (AST)' },
            { key: 'ai', label: 'AI Reviews' },
            { key: 'queue', label: 'Queue / DLQ' },
            { key: 'webhook', label: 'Webhooks' },
          ].map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={() => onFilterChange(item.key)}
              className={`${styles.terminalFilterButton} ${
                filter === item.key ? styles.terminalFilterActive : ''
              }`}
            >
              {item.label}
            </button>
          ))}
          <button
            type="button"
            onClick={onClear}
            className={styles.terminalClearButton}
            title="Clear terminal logs"
            aria-label="Clear terminal logs"
          >
            <Trash2 size={13} aria-hidden="true" />
          </button>
        </div>
      </div>

      <div className={styles.terminalBody}>
        {filteredLogs.map((log, index) => {
          const time = log.timestamp ? log.timestamp.split('T')[1]?.slice(0, 8) : '--:--:--';
          const isSec = log.type.includes('ast') || log.type.includes('security');
          const isWarn = log.level === 'WARNING' || log.type.includes('retry');
          const isError =
            log.level === 'ERROR' || log.type.includes('dlq') || log.type.includes('failed');

          let badgeClass = styles.badgeInfo;
          if (isSec) badgeClass = styles.badgeSec;
          else if (isError) badgeClass = styles.badgeError;
          else if (isWarn) badgeClass = styles.badgeWarn;

          return (
            <div key={index} className={styles.logEntry}>
              <span className={styles.logTimestamp}>[{time}]</span>
              <span className={`${styles.logBadge} ${badgeClass}`}>{log.level || 'INFO'}</span>
              <span className={styles.logComponent}>{log.type.replace(/_/g, ' ')}:</span>
              <span className={styles.logMessage}>{JSON.stringify(log.data || {})}</span>
            </div>
          );
        })}
        <div ref={terminalEndRef} />
      </div>
    </section>
  );
}
