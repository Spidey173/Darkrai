import { describe, it, expect } from 'vitest';
import { validateSlackWebhookUrlInput } from './validation';

const SLACK_HOST = 'hooks.slack.com';
const VALID_PATH = ['/services', 'T00', 'B00', 'SAMPLE_TOKEN_123'].join('/');
const VALID_SLACK_URL = `https://${SLACK_HOST}${VALID_PATH}`;

describe('validateSlackWebhookUrlInput', () => {
  it('accepts valid HTTPS hooks.slack.com incoming webhook URLs', () => {
    expect(validateSlackWebhookUrlInput(VALID_SLACK_URL)).toBeNull();
    expect(validateSlackWebhookUrlInput(`  ${VALID_SLACK_URL}  `)).toBeNull();
  });

  it('rejects empty and whitespace-only values', () => {
    expect(validateSlackWebhookUrlInput('')).toMatch(/enter a Slack incoming webhook URL/i);
    expect(validateSlackWebhookUrlInput('   ')).toMatch(/enter a Slack incoming webhook URL/i);
  });

  it('rejects URLs containing internal whitespace or exceeding max length', () => {
    expect(validateSlackWebhookUrlInput(`${VALID_SLACK_URL} extra`)).toMatch(/whitespace/i);
    const oversized = `${VALID_SLACK_URL}${'a'.repeat(520)}`;
    expect(validateSlackWebhookUrlInput(oversized)).toMatch(/maximum length/i);
  });

  it('rejects non-HTTPS, non-Slack hosts, non-443 ports, query params, fragments, and malformed paths', () => {
    expect(validateSlackWebhookUrlInput(`http://${SLACK_HOST}${VALID_PATH}`)).toMatch(/HTTPS/i);
    expect(validateSlackWebhookUrlInput(`https://example.org${VALID_PATH}`)).toMatch(
      /hooks\.slack\.com/i
    );
    expect(validateSlackWebhookUrlInput(`https://localhost${VALID_PATH}`)).toMatch(
      /hooks\.slack\.com/i
    );
    expect(validateSlackWebhookUrlInput(`https://${SLACK_HOST}:8443${VALID_PATH}`)).toMatch(
      /standard HTTPS port/i
    );
    expect(validateSlackWebhookUrlInput(`https://${SLACK_HOST}/other/path`)).toMatch(
      /path must match/i
    );
    expect(validateSlackWebhookUrlInput(`${VALID_SLACK_URL}?foo=1`)).toMatch(/query parameters/i);
    expect(validateSlackWebhookUrlInput(`${VALID_SLACK_URL}#frag`)).toMatch(/fragments/i);
    expect(validateSlackWebhookUrlInput('not-a-valid-url')).toMatch(/valid URL/i);
  });
});
