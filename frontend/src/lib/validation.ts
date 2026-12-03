const SLACK_WEBHOOK_PATH_RE = /^\/services\/T[A-Za-z0-9]+\/B[A-Za-z0-9]+\/[A-Za-z0-9_-]{8,}$/;
const MAX_SLACK_WEBHOOK_URL_LENGTH = 512;

/**
 * Validates a user-entered Slack incoming webhook URL before submitting to the backend.
 * Returns null when valid, or a user-facing error message when invalid.
 */
export function validateSlackWebhookUrlInput(rawUrl: string): string | null {
  const cleaned = rawUrl.trim();
  if (!cleaned) {
    return 'Please enter a Slack incoming webhook URL.';
  }
  if (cleaned.length > MAX_SLACK_WEBHOOK_URL_LENGTH) {
    return 'Slack webhook URL exceeds the maximum length of 512 characters.';
  }
  if (/\s/.test(cleaned)) {
    return 'Slack webhook URL must not contain whitespace.';
  }

  let parsed: URL;
  try {
    parsed = new URL(cleaned);
  } catch {
    return 'Enter a valid URL starting with https://hooks.slack.com/services/...';
  }

  if (parsed.protocol !== 'https:') {
    return 'Slack webhook URL must use HTTPS.';
  }
  if (parsed.username || parsed.password) {
    return 'Slack webhook URL must not contain embedded credentials.';
  }
  if (parsed.hostname.toLowerCase() !== 'hooks.slack.com') {
    return 'Slack webhook URL must target https://hooks.slack.com/services/...';
  }
  if (parsed.port && parsed.port !== '443') {
    return 'Slack webhook URL must use the standard HTTPS port (443).';
  }
  if (!SLACK_WEBHOOK_PATH_RE.test(parsed.pathname)) {
    return 'Slack webhook URL path must match /services/T.../B.../<token>.';
  }
  if (parsed.search || parsed.hash) {
    return 'Slack webhook URL must not contain query parameters or fragments.';
  }

  return null;
}
