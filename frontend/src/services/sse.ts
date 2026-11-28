import type {
  DownloadSnapshotEvent,
  DownloadTaskResponse,
  DownloadTaskUpdateEvent,
  SseConnectionState,
} from '../types/api';
import { getDownloadsEventsUrl } from './api';

export interface DownloadStreamHandlers {
  onSnapshot: (event: DownloadSnapshotEvent) => void;
  onTaskUpdate: (event: DownloadTaskUpdateEvent) => void;
  onStateChange?: (state: SseConnectionState) => void;
  onError?: (message: string) => void;
}

export interface SubscribeToDownloadsOptions {
  url?: string;
  eventSourceFactory?: (url: string) => EventSource;
}

function createdAtTimestamp(task: DownloadTaskResponse): number {
  const parsed = Date.parse(task.created_at);
  return Number.isNaN(parsed) ? 0 : parsed;
}

/**
 * Purely insert or replace a download task, keeping the list sorted newest-first by created_at.
 */
export function upsertDownloadTask(
  tasks: DownloadTaskResponse[],
  updated: DownloadTaskResponse,
): DownloadTaskResponse[] {
  const exists = tasks.some((task) => task.id === updated.id);
  const next = exists
    ? tasks.map((task) => (task.id === updated.id ? updated : task))
    : [updated, ...tasks];

  return [...next].sort(
    (a, b) => createdAtTimestamp(b) - createdAtTimestamp(a),
  );
}

function parseJsonEvent<T>(
  rawData: unknown,
  validator: (value: unknown) => value is T,
): T | null {
  if (typeof rawData !== 'string' || !rawData.trim()) {
    return null;
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(rawData) as unknown;
  } catch {
    return null;
  }

  return validator(parsed) ? parsed : null;
}

function isSnapshotEvent(value: unknown): value is DownloadSnapshotEvent {
  if (!value || typeof value !== 'object') {
    return false;
  }
  const candidate = value as Partial<DownloadSnapshotEvent>;
  return (
    Array.isArray(candidate.tasks) &&
    candidate.queue !== null &&
    typeof candidate.queue === 'object'
  );
}

function isTaskUpdateEvent(value: unknown): value is DownloadTaskUpdateEvent {
  if (!value || typeof value !== 'object') {
    return false;
  }
  const candidate = value as Partial<DownloadTaskUpdateEvent>;
  return (
    candidate.task !== null &&
    typeof candidate.task === 'object' &&
    typeof candidate.task.id === 'string' &&
    candidate.queue !== null &&
    typeof candidate.queue === 'object'
  );
}

/**
 * Subscribe to the global SSE downloads stream and return an unsubscribe cleanup function.
 */
export function subscribeToDownloads(
  handlers: DownloadStreamHandlers,
  options: SubscribeToDownloadsOptions = {},
): () => void {
  const streamUrl = options.url ?? getDownloadsEventsUrl();
  let closed = false;
  let currentState: SseConnectionState | null = null;

  const setState = (nextState: SseConnectionState): void => {
    if (currentState !== nextState) {
      currentState = nextState;
      handlers.onStateChange?.(nextState);
    }
  };

  setState('connecting');

  let eventSource: EventSource;
  try {
    const createEventSource =
      options.eventSourceFactory ??
      ((url: string) => {
        if (typeof EventSource === 'undefined') {
          throw new Error('EventSource is not supported in this browser.');
        }
        return new EventSource(url);
      });
    eventSource = createEventSource(streamUrl);
  } catch (err) {
    const message =
      err instanceof Error ? err.message : 'Failed to open SSE connection.';
    handlers.onError?.(message);
    setState('disconnected');
    return () => {};
  }

  const handleOpen = (): void => {
    if (closed) {
      return;
    }
    setState('connected');
  };

  const handleError = (): void => {
    if (closed) {
      return;
    }
    const closedState = typeof EventSource !== 'undefined' ? EventSource.CLOSED : 2;
    if (eventSource.readyState === closedState) {
      setState('disconnected');
      handlers.onError?.('Live download stream closed.');
      return;
    }
    setState('reconnecting');
    handlers.onError?.('Connection interrupted. Reconnecting to live stream...');
  };

  const handleSnapshot = (event: Event): void => {
    if (closed) {
      return;
    }
    const payload = parseJsonEvent(
      (event as MessageEvent).data,
      isSnapshotEvent,
    );
    if (!payload) {
      handlers.onError?.('Received malformed snapshot payload from server.');
      return;
    }
    setState('connected');
    handlers.onSnapshot(payload);
  };

  const handleTaskUpdate = (event: Event): void => {
    if (closed) {
      return;
    }
    const payload = parseJsonEvent(
      (event as MessageEvent).data,
      isTaskUpdateEvent,
    );
    if (!payload) {
      handlers.onError?.('Received malformed task update payload from server.');
      return;
    }
    setState('connected');
    handlers.onTaskUpdate(payload);
  };

  eventSource.addEventListener('open', handleOpen);
  eventSource.addEventListener('error', handleError);
  eventSource.addEventListener('snapshot', handleSnapshot);
  eventSource.addEventListener('task_update', handleTaskUpdate);

  return () => {
    if (closed) {
      return;
    }
    closed = true;
    eventSource.removeEventListener('open', handleOpen);
    eventSource.removeEventListener('error', handleError);
    eventSource.removeEventListener('snapshot', handleSnapshot);
    eventSource.removeEventListener('task_update', handleTaskUpdate);
    eventSource.close();
    setState('disconnected');
  };
}
