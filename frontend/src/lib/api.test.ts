import { describe, it, expect, vi, beforeEach } from 'vitest';
import { apiFetch, apiJson, ApiError, extractApiError, readApiError } from './api';

describe('apiFetch & error helpers', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('does not attach X-Requested-With on GET requests and preserves headers/credentials', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ ok: true }),
    });
    vi.stubGlobal('fetch', fetchMock);

    await apiFetch('/api/v1/repos', {
      headers: { Accept: 'application/json' },
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, opts] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/v1/repos');
    expect(opts.method).toBe('GET');
    expect(opts.credentials).toBe('same-origin');
    expect(opts.headers).toEqual({ Accept: 'application/json' });
    expect(opts.headers['X-Requested-With']).toBeUndefined();
  });

  it.each(['POST', 'PUT', 'PATCH', 'DELETE'] as const)(
    'automatically attaches X-Requested-With on %s requests while preserving caller headers',
    async (method) => {
      const fetchMock = vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({}),
      });
      vi.stubGlobal('fetch', fetchMock);

      await apiFetch('/api/v1/rules/123', {
        method,
        headers: { 'X-Custom-Trace': 'abc' },
        body: JSON.stringify({ name: 'test' }),
      });

      const [, opts] = fetchMock.mock.calls[0];
      expect(opts.method).toBe(method);
      expect(opts.headers['X-Requested-With']).toBe('XMLHttpRequest');
      expect(opts.headers['X-Custom-Trace']).toBe('abc');
      expect(opts.headers['Content-Type']).toBe('application/json');
    }
  );

  it('does not set Content-Type when sending FormData bodies', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({}),
    });
    vi.stubGlobal('fetch', fetchMock);

    const formData = new FormData();
    formData.append('file', 'content');

    await apiFetch('/api/v1/upload', {
      method: 'POST',
      body: formData,
    });

    const [, opts] = fetchMock.mock.calls[0];
    expect(opts.headers['X-Requested-With']).toBe('XMLHttpRequest');
    expect(opts.headers['Content-Type']).toBeUndefined();
    expect(opts.body).toBe(formData);
  });

  it('preserves useful backend validation and detail messages', async () => {
    expect(
      extractApiError(
        { detail: 'Validation error', errors: [{ msg: 'Value error, Regex too long' }] },
        'Fallback'
      )
    ).toBe('Regex too long');

    expect(extractApiError({ detail: 'Repository not found.' }, 'Fallback')).toBe(
      'Repository not found.'
    );

    const errRes = {
      ok: false,
      status: 422,
      json: async () => ({ detail: 'Invalid Slack webhook URL' }),
    } as unknown as Response;

    expect(await readApiError(errRes, 'Fallback')).toBe('Invalid Slack webhook URL');

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: false,
        status: 400,
        json: async () => ({ detail: 'Repository is already connected.' }),
      })
    );

    await expect(
      apiJson('/api/v1/repos/connect', { method: 'POST', body: '{}' }, 'Connect failed')
    ).rejects.toThrowError(ApiError);
  });
});
