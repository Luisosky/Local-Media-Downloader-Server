import type {
  AnalyzeResponse,
  CreateDownloadRequest,
  DownloadTaskResponse,
  HealthResponse,
} from '../types/api';

/**
 * Error thrown when a backend API request fails with a non-2xx HTTP status.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    Object.setPrototypeOf(this, ApiError.prototype);
  }
}

function stripTrailingSlashes(value: string): string {
  return value.replace(/\/+$/, '');
}

/**
 * Resolve the effective API base URL for local dev proxy or LAN deployments.
 */
export function resolveApiBaseUrl(
  configuredUrl?: string,
  loc: Pick<Location, 'protocol' | 'hostname'> | undefined =
    typeof window !== 'undefined' ? window.location : undefined,
): string {
  const trimmed = configuredUrl?.trim() ?? '';
  if (!trimmed) {
    return '';
  }

  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return stripTrailingSlashes(trimmed);
  }

  const configuredHost = parsed.hostname.toLowerCase();
  const browserHost = loc?.hostname?.trim() ?? '';
  const browserHostLower = browserHost.toLowerCase();

  if (
    (configuredHost === 'localhost' || configuredHost === '127.0.0.1') &&
    browserHostLower !== '' &&
    browserHostLower !== 'localhost' &&
    browserHostLower !== '127.0.0.1'
  ) {
    parsed.hostname =
      browserHost.includes(':') && !browserHost.startsWith('[')
        ? `[${browserHost}]`
        : browserHost;
  }

  return stripTrailingSlashes(parsed.toString());
}

/**
 * Return the resolved API base URL from Vite environment configuration.
 */
export function getApiBaseUrl(): string {
  const configured =
    typeof import.meta !== 'undefined' && import.meta.env
      ? import.meta.env.VITE_API_BASE_URL
      : undefined;
  return resolveApiBaseUrl(configured);
}

function buildUrl(path: string): string {
  const baseUrl = getApiBaseUrl();
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  return `${baseUrl}${normalizedPath}`;
}

function formatValidationItem(item: unknown): string | null {
  if (typeof item === 'string') {
    const trimmed = item.trim();
    return trimmed || null;
  }

  if (!item || typeof item !== 'object') {
    return null;
  }

  const record = item as { msg?: unknown; loc?: unknown };
  const msg = typeof record.msg === 'string' ? record.msg.trim() : '';
  const locParts = Array.isArray(record.loc)
    ? record.loc
        .filter(
          (part): part is string | number =>
            typeof part === 'string' || typeof part === 'number',
        )
        .map((part) => String(part))
    : [];

  const cleanedLoc =
    locParts.length > 0 &&
    (locParts[0] === 'body' || locParts[0] === 'query' || locParts[0] === 'path')
      ? locParts.slice(1)
      : locParts;

  if (cleanedLoc.length > 0 && msg) {
    return `${cleanedLoc.join('.')}: ${msg}`;
  }
  if (msg) {
    return msg;
  }
  if (cleanedLoc.length > 0) {
    return cleanedLoc.join('.');
  }
  return null;
}

async function readErrorPayload(response: Response): Promise<unknown> {
  if (typeof response.text === 'function') {
    const rawText = await response.text();
    const trimmed = rawText.trim();
    if (!trimmed) {
      return null;
    }
    try {
      return JSON.parse(trimmed) as unknown;
    } catch {
      return trimmed;
    }
  }

  if (typeof response.json === 'function') {
    try {
      return (await response.json()) as unknown;
    } catch {
      return null;
    }
  }

  return null;
}

async function parseErrorDetail(response: Response): Promise<string> {
  const fallback = response.statusText?.trim()
    ? `${response.status} ${response.statusText.trim()}`
    : `Request failed with status ${response.status}`;

  const payload = await readErrorPayload(response);
  if (typeof payload === 'string') {
    return payload || fallback;
  }

  if (payload && typeof payload === 'object' && 'detail' in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (typeof detail === 'string') {
      return detail.trim() || fallback;
    }
    if (Array.isArray(detail)) {
      const messages = detail
        .map(formatValidationItem)
        .filter((entry): entry is string => entry !== null);
      if (messages.length > 0) {
        return messages.join('; ');
      }
    }
  }

  return fallback;
}

async function requestJson<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const response = await fetch(buildUrl(path), init);
  if (!response.ok) {
    const detail = await parseErrorDetail(response);
    throw new ApiError(response.status, detail);
  }
  return (await response.json()) as T;
}

/**
 * Fetch backend service health, tool capabilities, and queue counters.
 */
export function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return requestJson<HealthResponse>('/health', {
    method: 'GET',
    signal,
  });
}

/**
 * Analyze a media URL via the backend and return metadata plus available formats.
 */
export function analyzeUrl(
  url: string,
  signal?: AbortSignal,
): Promise<AnalyzeResponse> {
  return requestJson<AnalyzeResponse>('/api/analyze', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ url }),
    signal,
  });
}

/**
 * Enqueue a validated media download task on the backend.
 */
export function createDownload(
  payload: CreateDownloadRequest,
  signal?: AbortSignal,
): Promise<DownloadTaskResponse> {
  return requestJson<DownloadTaskResponse>('/api/downloads', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(payload),
    signal,
  });
}

/**
 * List queued and historical download tasks.
 */
export function listDownloads(
  signal?: AbortSignal,
): Promise<DownloadTaskResponse[]> {
  return requestJson<DownloadTaskResponse[]>('/api/downloads', {
    method: 'GET',
    signal,
  });
}

/**
 * Retrieve details for a single download task by ID.
 */
export function getDownload(
  downloadId: string,
  signal?: AbortSignal,
): Promise<DownloadTaskResponse> {
  return requestJson<DownloadTaskResponse>(
    `/api/downloads/${encodeURIComponent(downloadId)}`,
    {
      method: 'GET',
      signal,
    },
  );
}

/**
 * Request cancellation of a queued or active download task.
 */
export function cancelDownload(
  downloadId: string,
  signal?: AbortSignal,
): Promise<DownloadTaskResponse> {
  return requestJson<DownloadTaskResponse>(
    `/api/downloads/${encodeURIComponent(downloadId)}/cancel`,
    {
      method: 'POST',
      signal,
    },
  );
}

/**
 * Build the SSE event stream URL for live download queue updates.
 */
export function getDownloadsEventsUrl(): string {
  return buildUrl('/api/downloads/events');
}

/**
 * Build the direct browser download URL for a completed media file.
 */
export function getFileDownloadUrl(fileId: string): string {
  return buildUrl(`/api/files/${encodeURIComponent(fileId)}/download`);
}
