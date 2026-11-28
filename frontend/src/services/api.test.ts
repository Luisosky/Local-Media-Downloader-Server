import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  AnalyzeResponse,
  CreateDownloadRequest,
  DownloadTaskResponse,
  HealthResponse,
} from '../types/api';
import {
  ApiError,
  analyzeUrl,
  cancelDownload,
  clearDownloadHistory,
  createDownload,
  deleteDownload,
  deleteFile,
  getApiBaseUrl,
  getDownload,
  getDownloadsEventsUrl,
  getFile,
  getFileDownloadUrl,
  getFileStreamUrl,
  getFileThumbnailUrl,
  getHealth,
  getStorageStats,
  listDownloads,
  listDownloadsHistory,
  listFiles,
  pruneStorage,
  resolveApiBaseUrl,
  runStorageCleanup,
} from './api';

describe('resolveApiBaseUrl', () => {
  it('returns empty string for missing, empty, or whitespace values', () => {
    expect(resolveApiBaseUrl(undefined)).toBe('');
    expect(resolveApiBaseUrl('')).toBe('');
    expect(resolveApiBaseUrl('   \t\n  ')).toBe('');
  });

  it('strips trailing slashes from configured URLs', () => {
    expect(resolveApiBaseUrl('http://192.168.1.50:8000/')).toBe(
      'http://192.168.1.50:8000',
    );
    expect(resolveApiBaseUrl('https://media.example.com/api///')).toBe(
      'https://media.example.com/api',
    );
    expect(resolveApiBaseUrl('/proxy/')).toBe('/proxy');
  });

  it('keeps localhost or 127.0.0.1 when browser location is missing, empty, or local', () => {
    expect(resolveApiBaseUrl('http://localhost:8000/')).toBe(
      'http://localhost:8000',
    );
    expect(
      resolveApiBaseUrl('http://localhost:8000/', {
        protocol: 'http:',
        hostname: '',
      }),
    ).toBe('http://localhost:8000');
    expect(
      resolveApiBaseUrl('http://localhost:8000', {
        protocol: 'http:',
        hostname: 'localhost',
      }),
    ).toBe('http://localhost:8000');
    expect(
      resolveApiBaseUrl('http://127.0.0.1:8000/', {
        protocol: 'http:',
        hostname: '127.0.0.1',
      }),
    ).toBe('http://127.0.0.1:8000');
  });

  it('rewrites localhost or 127.0.0.1 to browser LAN hostname preserving protocol and port', () => {
    expect(
      resolveApiBaseUrl('http://localhost:8000/', {
        protocol: 'http:',
        hostname: '192.168.1.42',
      }),
    ).toBe('http://192.168.1.42:8000');

    expect(
      resolveApiBaseUrl('https://127.0.0.1:8443/subpath/', {
        protocol: 'http:',
        hostname: 'nas.home.arpa',
      }),
    ).toBe('https://nas.home.arpa:8443/subpath');
  });

  it('does not rewrite explicit non-loopback hostnames', () => {
    expect(
      resolveApiBaseUrl('http://192.168.1.100:8000/', {
        protocol: 'http:',
        hostname: '192.168.1.42',
      }),
    ).toBe('http://192.168.1.100:8000');
  });
});

describe('getApiBaseUrl', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('returns empty string when VITE_API_BASE_URL is blank', () => {
    vi.stubEnv('VITE_API_BASE_URL', '');
    expect(getApiBaseUrl()).toBe('');
  });

  it('resolves configured VITE_API_BASE_URL without trailing slash', () => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://192.168.1.10:8000/');
    expect(getApiBaseUrl()).toBe('http://192.168.1.10:8000');
  });
});

describe('API client requests', () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal('fetch', fetchMock);
    vi.stubEnv('VITE_API_BASE_URL', '');
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it('getHealth requests GET /health and forwards AbortSignal', async () => {
    const payload: HealthResponse = {
      status: 'ok',
      app: 'Local Media Downloader Server',
      capabilities: { ffmpeg: true, ffprobe: true, yt_dlp: true, deno: false },
      queue: { max_concurrent_downloads: 2, active: 1, queued: 0 },
    };
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    const controller = new AbortController();
    const result = await getHealth(controller.signal);

    expect(result).toEqual(payload);
    expect(fetchMock).toHaveBeenCalledWith('/health', {
      method: 'GET',
      signal: controller.signal,
    });
  });

  it('analyzeUrl posts URL JSON to /api/analyze', async () => {
    const responsePayload: AnalyzeResponse = {
      url: 'https://example.com/watch?v=123',
      webpage_url: 'https://example.com/watch?v=123',
      extractor: 'youtube',
      id: '123',
      title: 'Sample Video',
      uploader: 'Channel',
      duration_seconds: 245,
      thumbnail: 'https://example.com/thumb.jpg',
      is_live: false,
      formats: [],
    };
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify(responsePayload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    const controller = new AbortController();
    const result = await analyzeUrl(
      'https://example.com/watch?v=123',
      controller.signal,
    );

    expect(result).toEqual(responsePayload);
    expect(fetchMock).toHaveBeenCalledWith('/api/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: 'https://example.com/watch?v=123' }),
      signal: controller.signal,
    });
  });

  it('createDownload posts payload to /api/downloads and handles 202 response', async () => {
    const requestPayload: CreateDownloadRequest = {
      url: 'https://example.com/watch?v=123',
      media_type: 'video',
      format_id: '137',
      quality: '1080p',
      container: 'mp4',
      audio_bitrate: '192',
      embed_metadata: true,
      download_thumbnail: true,
    };
    const taskResponse: DownloadTaskResponse = {
      id: '0123456789abcdef0123456789abcdef',
      url: requestPayload.url,
      media_type: 'video',
      status: 'queued',
      title: 'Sample Video',
      format_id: '137',
      quality: '1080p',
      container: 'mp4',
      audio_bitrate: '192',
      embed_metadata: true,
      download_thumbnail: true,
      progress: 0,
      speed_bytes_per_sec: null,
      eta_seconds: null,
      file_id: null,
      error_message: null,
      created_at: '2026-11-28T00:00:00Z',
      updated_at: '2026-11-28T00:00:00Z',
      completed_at: null,
    };
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify(taskResponse), {
        status: 202,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    const result = await createDownload(requestPayload);

    expect(result).toEqual(taskResponse);
    expect(fetchMock).toHaveBeenCalledWith('/api/downloads', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(requestPayload),
      signal: undefined,
    });
  });

  it('listDownloads requests GET /api/downloads', async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify([]), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    const result = await listDownloads();

    expect(result).toEqual([]);
    expect(fetchMock).toHaveBeenCalledWith('/api/downloads', {
      method: 'GET',
      signal: undefined,
    });
  });

  it('uses resolved configured base URL for requests', async () => {
    vi.stubEnv('VITE_API_BASE_URL', 'http://192.168.1.99:8000/');
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify([]), { status: 200 }),
    );

    await listDownloads();

    expect(fetchMock).toHaveBeenCalledWith(
      'http://192.168.1.99:8000/api/downloads',
      {
        method: 'GET',
        signal: undefined,
      },
    );
  });

  it('parses FastAPI string detail errors into ApiError', async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ detail: "URL must not start with '-'." }),
        {
          status: 400,
          statusText: 'Bad Request',
          headers: { 'Content-Type': 'application/json' },
        },
      ),
    );

    let caught: unknown;
    try {
      await analyzeUrl('-bad');
    } catch (error) {
      caught = error;
    }

    expect(caught).toBeInstanceOf(Error);
    expect(caught).toBeInstanceOf(ApiError);
    const apiError = caught as ApiError;
    expect(apiError.status).toBe(400);
    expect(apiError.detail).toBe("URL must not start with '-'.");
    expect(apiError.message).toBe("URL must not start with '-'.");
  });

  it('parses FastAPI validation error arrays into readable ApiError.detail', async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          detail: [
            {
              loc: ['body', 'url'],
              msg: 'String should have at least 1 character',
            },
            {
              loc: ['body'],
              msg: "Container 'mp3' is not allowed for video downloads.",
            },
          ],
        }),
        {
          status: 422,
          statusText: 'Unprocessable Entity',
          headers: { 'Content-Type': 'application/json' },
        },
      ),
    );

    await expect(
      createDownload({
        url: '',
        media_type: 'video',
        format_id: null,
        quality: 'best',
        container: 'mp3',
        audio_bitrate: '192',
        embed_metadata: true,
        download_thumbnail: true,
      }),
    ).rejects.toMatchObject({
      name: 'ApiError',
      status: 422,
      detail:
        "url: String should have at least 1 character; Container 'mp3' is not allowed for video downloads.",
    });
  });

  it('handles plain text and empty error bodies gracefully', async () => {
    fetchMock.mockResolvedValueOnce(
      new Response('Bad Gateway from proxy', {
        status: 502,
        statusText: 'Bad Gateway',
      }),
    );

    await expect(getHealth()).rejects.toMatchObject({
      status: 502,
      detail: 'Bad Gateway from proxy',
    });

    fetchMock.mockResolvedValueOnce(
      new Response('', {
        status: 503,
        statusText: 'Service Unavailable',
      }),
    );

    await expect(getHealth()).rejects.toMatchObject({
      status: 503,
      detail: '503 Service Unavailable',
    });
  });

  it('propagates AbortError when fetch rejects on cancellation', async () => {
    const abortErr = new DOMException('Aborted', 'AbortError');
    fetchMock.mockRejectedValueOnce(abortErr);

    await expect(analyzeUrl('https://example.com/v')).rejects.toBe(abortErr);
  });

  it('getDownload requests GET /api/downloads/{id} with encoded ID', async () => {
    const task: DownloadTaskResponse = {
      id: '0123456789abcdef0123456789abcdef',
      url: 'https://example.com/watch?v=123',
      media_type: 'video',
      status: 'downloading',
      title: 'Sample Video',
      format_id: '137',
      quality: '1080p',
      container: 'mp4',
      audio_bitrate: '192',
      embed_metadata: true,
      download_thumbnail: true,
      progress: 42.5,
      downloaded_bytes: 1024,
      total_bytes: 2048,
      speed_bytes_per_sec: 512,
      eta_seconds: 2,
      file_id: null,
      error_message: null,
      created_at: '2026-11-28T00:00:00Z',
      updated_at: '2026-11-28T00:00:01Z',
      completed_at: null,
    };
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify(task), { status: 200 }),
    );

    const controller = new AbortController();
    const result = await getDownload(
      '0123456789abcdef0123456789abcdef',
      controller.signal,
    );

    expect(result).toEqual(task);
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/downloads/0123456789abcdef0123456789abcdef',
      {
        method: 'GET',
        signal: controller.signal,
      },
    );
  });

  it('cancelDownload posts to /api/downloads/{id}/cancel', async () => {
    const cancelledTask: DownloadTaskResponse = {
      id: '0123456789abcdef0123456789abcdef',
      url: 'https://example.com/watch?v=123',
      media_type: 'video',
      status: 'cancelling',
      title: 'Sample Video',
      format_id: null,
      quality: 'best',
      container: 'mp4',
      audio_bitrate: '192',
      embed_metadata: true,
      download_thumbnail: true,
      progress: 10,
      speed_bytes_per_sec: null,
      eta_seconds: null,
      file_id: null,
      error_message: null,
      created_at: '2026-11-28T00:00:00Z',
      updated_at: '2026-11-28T00:00:02Z',
      completed_at: null,
    };
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify(cancelledTask), { status: 200 }),
    );

    const controller = new AbortController();
    const result = await cancelDownload(
      '0123456789abcdef0123456789abcdef',
      controller.signal,
    );

    expect(result).toEqual(cancelledTask);
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/downloads/0123456789abcdef0123456789abcdef/cancel',
      {
        method: 'POST',
        signal: controller.signal,
      },
    );
  });

  it('builds SSE events URL and encoded file download URL respecting API base URL', () => {
    vi.stubEnv('VITE_API_BASE_URL', '');
    expect(getDownloadsEventsUrl()).toBe('/api/downloads/events');
    expect(getFileDownloadUrl('file 123/abc')).toBe(
      '/api/files/file%20123%2Fabc/download',
    );

    vi.stubEnv('VITE_API_BASE_URL', 'http://192.168.1.50:8000/');
    expect(getDownloadsEventsUrl()).toBe(
      'http://192.168.1.50:8000/api/downloads/events',
    );
    expect(getFileDownloadUrl('abcdef1234567890')).toBe(
      'http://192.168.1.50:8000/api/files/abcdef1234567890/download',
    );
    expect(getFileStreamUrl('abcdef1234567890')).toBe(
      'http://192.168.1.50:8000/api/files/abcdef1234567890/download?inline=true',
    );
    expect(getFileThumbnailUrl('abcdef1234567890')).toBe(
      'http://192.168.1.50:8000/api/files/abcdef1234567890/thumbnail',
    );
  });

  it('lists library files with query params and parses X-Total-Count header', async () => {
    const sampleFile = {
      id: '0123456789abcdef0123456789abcdef',
      task_id: 'abcdef0123456789abcdef0123456789',
      title: 'Demo Video',
      filename: 'Demo Video.mp4',
      media_type: 'video',
      extension: 'mp4',
      size_bytes: 1024,
      duration_seconds: 60,
      video_codec: 'h264',
      audio_codec: 'aac',
      width: 1920,
      height: 1080,
      has_thumbnail: true,
      thumbnail_url: '/api/files/0123456789abcdef0123456789abcdef/thumbnail',
      download_url: '/api/files/0123456789abcdef0123456789abcdef/download',
      stream_url: '/api/files/0123456789abcdef0123456789abcdef/download?inline=true',
      file_exists: true,
      created_at: '2026-11-28T00:00:00Z',
    };
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify([sampleFile]), {
        status: 200,
        headers: { 'X-Total-Count': '42' },
      }),
    );

    const res = await listFiles({
      media_type: 'video',
      q: 'demo',
      sort: 'largest',
      limit: 10,
      offset: 20,
    });

    expect(res.total).toBe(42);
    expect(res.items).toEqual([sampleFile]);
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/files?media_type=video&q=demo&sort=largest&limit=10&offset=20',
      { method: 'GET', signal: undefined },
    );
  });

  it('fetches and deletes a single library file', async () => {
    const fileId = '0123456789abcdef0123456789abcdef';
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: fileId, title: 'Clip' }), { status: 200 }),
    );
    const fetched = await getFile(fileId);
    expect(fetched.id).toBe(fileId);

    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: fileId, deleted: true, freed_bytes: 4096 }), {
        status: 200,
      }),
    );
    const deleted = await deleteFile(fileId);
    expect(deleted).toEqual({ id: fileId, deleted: true, freed_bytes: 4096 });
    expect(fetchMock).toHaveBeenLastCalledWith(`/api/files/${fileId}`, {
      method: 'DELETE',
      signal: undefined,
    });
  });

  it('queries download history, deletes a task, and clears history', async () => {
    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify([]), {
        status: 200,
        headers: { 'X-Total-Count': '7' },
      }),
    );
    const hist = await listDownloadsHistory({ status: 'failed', q: 'err', limit: 15, offset: 0 });
    expect(hist.total).toBe(7);
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/downloads?status=failed&q=err&limit=15&offset=0',
      { method: 'GET', signal: undefined },
    );

    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ id: 'task1', deleted: true, freed_bytes: 512 }), {
        status: 200,
      }),
    );
    const del = await deleteDownload('task1', { deleteFile: true });
    expect(del.freed_bytes).toBe(512);
    expect(fetchMock).toHaveBeenLastCalledWith('/api/downloads/task1?delete_file=true', {
      method: 'DELETE',
      signal: undefined,
    });

    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ deleted_count: 3 }), { status: 200 }),
    );
    const cleared = await clearDownloadHistory('failed');
    expect(cleared.deleted_count).toBe(3);
    expect(fetchMock).toHaveBeenLastCalledWith('/api/downloads?status=failed', {
      method: 'DELETE',
      signal: undefined,
    });
  });

  it('fetches storage stats, runs cleanup, and prunes library files', async () => {
    const mockStats = {
      status: 'ok',
      warnings: [],
      disk: { total_bytes: 1000, used_bytes: 200, free_bytes: 800, used_percent: 20 },
      directories: {
        downloads: { bytes: 100, file_count: 1 },
        temporary: { bytes: 0, file_count: 0 },
        thumbnails: { bytes: 10, file_count: 1 },
        database: { bytes: 50, file_count: 1 },
      },
      managed_total_bytes: 160,
      quota_used_bytes: 110,
      quota_used_percent: null,
      limits: {
        min_free_disk_mb: 1024,
        max_storage_mb: 0,
        max_filesize_mb: 2048,
        temp_cleanup_interval_seconds: 900,
        temp_file_max_age_seconds: 3600,
      },
      counts: {
        files_total: 1,
        video_files: 1,
        audio_files: 0,
        tasks_total: 1,
        tasks_active: 0,
        tasks_completed: 1,
        tasks_failed: 0,
        tasks_cancelled: 0,
      },
    };

    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify(mockStats), { status: 200 }),
    );
    const stats = await getStorageStats();
    expect(stats.status).toBe('ok');

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          removed_temp_items: 2,
          removed_orphan_files: 1,
          pruned_missing_records: 0,
          freed_bytes: 2048,
          storage: mockStats,
        }),
        { status: 200 },
      ),
    );
    const cleanup = await runStorageCleanup({ clean_temporary: true, clean_orphans: true });
    expect(cleanup.removed_temp_items).toBe(2);
    expect(fetchMock).toHaveBeenLastCalledWith('/api/storage/cleanup', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ clean_temporary: true, clean_orphans: true }),
      signal: undefined,
    });

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ deleted_files: 1, freed_bytes: 100, storage: mockStats }),
        { status: 200 },
      ),
    );
    const pruned = await pruneStorage({ keep_latest: 5 });
    expect(pruned.deleted_files).toBe(1);
    expect(fetchMock).toHaveBeenLastCalledWith('/api/storage/prune', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ keep_latest: 5 }),
      signal: undefined,
    });
  });
});
