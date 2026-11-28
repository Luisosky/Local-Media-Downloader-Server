import { afterEach, describe, expect, it, vi } from 'vitest';
import type {
  DownloadSnapshotEvent,
  DownloadTaskResponse,
  DownloadTaskUpdateEvent,
  QueueStats,
  SseConnectionState,
} from '../types/api';
import { subscribeToDownloads, upsertDownloadTask } from './sse';

function makeTask(
  overrides: Partial<DownloadTaskResponse> = {},
): DownloadTaskResponse {
  return {
    id: 'task-1',
    url: 'https://example.com/video',
    media_type: 'video',
    status: 'queued',
    title: 'Sample Video',
    format_id: null,
    quality: 'best',
    container: 'mp4',
    audio_bitrate: '192',
    embed_metadata: true,
    download_thumbnail: true,
    progress: 0,
    downloaded_bytes: null,
    total_bytes: null,
    speed_bytes_per_sec: null,
    eta_seconds: null,
    file_id: null,
    error_message: null,
    created_at: '2026-11-28T00:00:00Z',
    updated_at: '2026-11-28T00:00:00Z',
    completed_at: null,
    ...overrides,
  };
}

class MockEventSource extends EventTarget {
  readonly url: string;
  readyState = 0;
  close = vi.fn(() => {
    this.readyState = 2;
  });

  constructor(url: string) {
    super();
    this.url = url;
  }

  emitOpen(): void {
    this.readyState = 1;
    this.dispatchEvent(new Event('open'));
  }

  emitNamedEvent(name: string, data: string): void {
    this.dispatchEvent(new MessageEvent(name, { data }));
  }

  emitError(readyState = 0): void {
    this.readyState = readyState;
    this.dispatchEvent(new Event('error'));
  }
}

describe('upsertDownloadTask', () => {
  it('inserts new tasks sorted newest-first by created_at without mutating input', () => {
    const oldest = makeTask({
      id: 'oldest',
      created_at: '2026-11-28T00:00:00Z',
    });
    const newest = makeTask({
      id: 'newest',
      created_at: '2026-11-28T00:05:00Z',
    });
    const middle = makeTask({
      id: 'middle',
      created_at: '2026-11-28T00:02:00Z',
    });

    const initial = [newest, oldest];
    const result = upsertDownloadTask(initial, middle);

    expect(initial.map((task) => task.id)).toEqual(['newest', 'oldest']);
    expect(result.map((task) => task.id)).toEqual([
      'newest',
      'middle',
      'oldest',
    ]);
  });

  it('replaces existing task by id while preserving newest-first order', () => {
    const t1 = makeTask({
      id: 't1',
      status: 'queued',
      progress: 0,
      created_at: '2026-11-28T00:01:00Z',
    });
    const t2 = makeTask({
      id: 't2',
      status: 'completed',
      progress: 100,
      created_at: '2026-11-28T00:02:00Z',
    });

    const updatedT1 = makeTask({
      id: 't1',
      status: 'downloading',
      progress: 55.5,
      created_at: '2026-11-28T00:01:00Z',
    });

    const result = upsertDownloadTask([t2, t1], updatedT1);

    expect(result).toHaveLength(2);
    expect(result[0].id).toBe('t2');
    expect(result[1]).toEqual(updatedT1);
  });
});

describe('subscribeToDownloads', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('emits connecting, connected, snapshot, task_update, and disconnected on unsubscribe', () => {
    vi.stubEnv('VITE_API_BASE_URL', '');
    let createdSource: MockEventSource | null = null;
    const states: SseConnectionState[] = [];
    const onSnapshot = vi.fn<(event: DownloadSnapshotEvent) => void>();
    const onTaskUpdate = vi.fn<(event: DownloadTaskUpdateEvent) => void>();
    const onError = vi.fn<(message: string) => void>();

    const unsubscribe = subscribeToDownloads(
      {
        onSnapshot,
        onTaskUpdate,
        onStateChange: (state) => states.push(state),
        onError,
      },
      {
        eventSourceFactory: (url) => {
          createdSource = new MockEventSource(url);
          return createdSource as unknown as EventSource;
        },
      },
    );

    expect(createdSource).not.toBeNull();
    expect(createdSource!.url).toBe('/api/downloads/events');
    expect(states).toEqual(['connecting']);

    createdSource!.emitOpen();
    expect(states).toEqual(['connecting', 'connected']);

    const queue: QueueStats = {
      max_concurrent_downloads: 2,
      active: 1,
      queued: 0,
    };
    const snapshotEvent: DownloadSnapshotEvent = {
      tasks: [makeTask({ id: 't1', status: 'queued' })],
      queue,
    };
    createdSource!.emitNamedEvent('snapshot', JSON.stringify(snapshotEvent));
    expect(onSnapshot).toHaveBeenCalledTimes(1);
    expect(onSnapshot).toHaveBeenCalledWith(snapshotEvent);

    const updateEvent: DownloadTaskUpdateEvent = {
      task: makeTask({ id: 't1', status: 'downloading', progress: 40 }),
      queue,
    };
    createdSource!.emitNamedEvent('task_update', JSON.stringify(updateEvent));
    expect(onTaskUpdate).toHaveBeenCalledTimes(1);
    expect(onTaskUpdate).toHaveBeenCalledWith(updateEvent);
    expect(onError).not.toHaveBeenCalled();

    unsubscribe();
    expect(createdSource!.close).toHaveBeenCalledTimes(1);
    expect(states).toEqual(['connecting', 'connected', 'disconnected']);

    // Events emitted after unsubscribe are ignored and repeat unsubscribe is safe.
    createdSource!.emitNamedEvent('task_update', JSON.stringify(updateEvent));
    unsubscribe();
    expect(onTaskUpdate).toHaveBeenCalledTimes(1);
    expect(createdSource!.close).toHaveBeenCalledTimes(1);
  });

  it('transitions to reconnecting on error while open and recovers on subsequent event', () => {
    let source: MockEventSource | null = null;
    const states: SseConnectionState[] = [];
    const onError = vi.fn<(message: string) => void>();
    const onSnapshot = vi.fn<(event: DownloadSnapshotEvent) => void>();

    const unsubscribe = subscribeToDownloads(
      {
        onSnapshot,
        onTaskUpdate: vi.fn(),
        onStateChange: (state) => states.push(state),
        onError,
      },
      {
        url: '/custom/events',
        eventSourceFactory: (url) => {
          source = new MockEventSource(url);
          return source as unknown as EventSource;
        },
      },
    );

    expect(source!.url).toBe('/custom/events');
    source!.emitOpen();
    source!.emitError(0);

    expect(states).toEqual(['connecting', 'connected', 'reconnecting']);
    expect(onError).toHaveBeenCalledTimes(1);

    const recovered: DownloadSnapshotEvent = {
      tasks: [],
      queue: { max_concurrent_downloads: 2, active: 0, queued: 0 },
    };
    source!.emitNamedEvent('snapshot', JSON.stringify(recovered));
    expect(states).toEqual([
      'connecting',
      'connected',
      'reconnecting',
      'connected',
    ]);
    expect(onSnapshot).toHaveBeenCalledWith(recovered);

    unsubscribe();
  });

  it('ignores malformed JSON payloads and reports errors without crashing', () => {
    let source: MockEventSource | null = null;
    const onSnapshot = vi.fn();
    const onTaskUpdate = vi.fn();
    const onError = vi.fn<(message: string) => void>();

    const unsubscribe = subscribeToDownloads(
      {
        onSnapshot,
        onTaskUpdate,
        onError,
      },
      {
        eventSourceFactory: (url) => {
          source = new MockEventSource(url);
          return source as unknown as EventSource;
        },
      },
    );

    source!.emitNamedEvent('snapshot', '{invalid-json');
    source!.emitNamedEvent('task_update', '{"missing":"fields"}');
    source!.emitNamedEvent('task_update', '');

    expect(onSnapshot).not.toHaveBeenCalled();
    expect(onTaskUpdate).not.toHaveBeenCalled();
    expect(onError).toHaveBeenCalledTimes(3);

    unsubscribe();
  });

  it('emits disconnected when EventSource reaches CLOSED state on fatal error', () => {
    let source: MockEventSource | null = null;
    const states: SseConnectionState[] = [];
    const onError = vi.fn();

    subscribeToDownloads(
      {
        onSnapshot: vi.fn(),
        onTaskUpdate: vi.fn(),
        onStateChange: (state) => states.push(state),
        onError,
      },
      {
        eventSourceFactory: (url) => {
          source = new MockEventSource(url);
          return source as unknown as EventSource;
        },
      },
    );

    source!.emitError(2);
    expect(states).toEqual(['connecting', 'disconnected']);
    expect(onError).toHaveBeenCalledTimes(1);
  });
});
