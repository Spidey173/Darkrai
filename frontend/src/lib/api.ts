const API_BASE_URL = (process.env.NEXT_PUBLIC_API_URL || '').replace(/\/+$/, '');

export class ApiError extends Error {
  readonly status: number;
  readonly data: unknown;

  constructor(message: string, status: number, data: unknown = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.data = data;
  }
}

function buildApiUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) {
    return path;
  }
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  return `${API_BASE_URL}${normalizedPath}`;
}

function normalizeHeaders(headersInit?: HeadersInit): Record<string, string> {
  const result: Record<string, string> = {};
  if (!headersInit) return result;

  if (typeof Headers !== 'undefined' && headersInit instanceof Headers) {
    headersInit.forEach((value, key) => {
      result[key] = value;
    });
    return result;
  }

  if (Array.isArray(headersInit)) {
    for (const [key, value] of headersInit) {
      result[key] = value;
    }
    return result;
  }

  for (const [key, value] of Object.entries(headersInit)) {
    if (value !== undefined) {
      result[key] = String(value);
    }
  }
  return result;
}

function hasHeader(headers: Record<string, string>, targetName: string): boolean {
  const lower = targetName.toLowerCase();
  return Object.keys(headers).some((key) => key.toLowerCase() === lower);
}

function isBinaryOrFormBody(body: BodyInit | null | undefined): boolean {
  if (!body) return false;
  if (typeof FormData !== 'undefined' && body instanceof FormData) return true;
  if (typeof URLSearchParams !== 'undefined' && body instanceof URLSearchParams) return true;
  if (typeof Blob !== 'undefined' && body instanceof Blob) return true;
  if (typeof ArrayBuffer !== 'undefined' && (body instanceof ArrayBuffer || ArrayBuffer.isView(body))) {
    return true;
  }
  return false;
}

/**
 * Extracts a human-readable error message from a FastAPI/backend JSON error payload.
 */
export function extractApiError(data: unknown, fallback = 'Request failed.'): string {
  if (!data || typeof data !== 'object') return fallback;
  const obj = data as {
    detail?: unknown;
    errors?: Array<{ msg?: string }>;
    message?: unknown;
  };

  if (Array.isArray(obj.errors) && obj.errors.length > 0) {
    const firstMsg = obj.errors[0]?.msg;
    if (typeof firstMsg === 'string' && firstMsg.trim()) {
      return firstMsg.replace(/^Value error,\s*/i, '');
    }
  }

  if (Array.isArray(obj.detail) && obj.detail.length > 0) {
    const first = obj.detail[0] as { msg?: string };
    if (typeof first?.msg === 'string' && first.msg.trim()) {
      return first.msg.replace(/^Value error,\s*/i, '');
    }
  }

  if (typeof obj.detail === 'string' && obj.detail.trim()) {
    return obj.detail;
  }

  if (typeof obj.message === 'string' && obj.message.trim()) {
    return obj.message;
  }

  return fallback;
}

/**
 * Safely reads an error response body without assuming Response.text() or headers exist
 * in minimal test mocks, preserving useful backend error messages.
 */
export async function readApiError(res: Response, fallback = 'Request failed.'): Promise<string> {
  try {
    if (typeof res.json === 'function') {
      const data = await res.json().catch(() => null);
      return extractApiError(data, fallback);
    }
  } catch {
    // Fall through to fallback message
  }
  return fallback;
}

/**
 * Shared fetch wrapper for Darkrai API endpoints.
 *
 * - Attaches `X-Requested-With: XMLHttpRequest` on state-changing requests (non-GET/HEAD)
 *   to satisfy backend CSRF custom-header checks on cookie-authenticated routes.
 * - Preserves existing request headers, cookies (`credentials`), and `FormData` boundaries.
 */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const method = (init.method || 'GET').toUpperCase();
  const headers = normalizeHeaders(init.headers);

  if (method !== 'GET' && method !== 'HEAD' && !hasHeader(headers, 'X-Requested-With')) {
    headers['X-Requested-With'] = 'XMLHttpRequest';
  }

  if (
    init.body !== undefined &&
    init.body !== null &&
    !isBinaryOrFormBody(init.body) &&
    typeof init.body === 'string' &&
    !hasHeader(headers, 'Content-Type')
  ) {
    headers['Content-Type'] = 'application/json';
  }

  return fetch(buildApiUrl(path), {
    ...init,
    method,
    headers,
    credentials: init.credentials ?? 'same-origin',
  });
}

/**
 * Performs an `apiFetch` call and parses JSON, throwing `ApiError` with backend details on failure.
 */
export async function apiJson<T>(
  path: string,
  init: RequestInit = {},
  fallbackError = 'Request failed.'
): Promise<T> {
  const res = await apiFetch(path, init);
  if (!res.ok) {
    const data = typeof res.json === 'function' ? await res.json().catch(() => null) : null;
    throw new ApiError(extractApiError(data, fallbackError), res.status ?? 500, data);
  }
  if (res.status === 204 || typeof res.json !== 'function') {
    return undefined as T;
  }
  return (await res.json()) as T;
}
