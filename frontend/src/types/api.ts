export type MediaType = 'video' | 'audio';

export type QualityPreset =
  | 'best'
  | '2160p'
  | '1440p'
  | '1080p'
  | '720p'
  | '480p'
  | '360p'
  | 'audio_best';

export type VideoContainer = 'mp4' | 'mkv' | 'webm';

export type AudioContainer = 'mp3' | 'm4a' | 'opus' | 'flac' | 'wav';

export type MediaContainer = VideoContainer | AudioContainer;

export type AudioBitrate = '128' | '192' | '256' | '320';

export type TaskStatus =
  | 'queued'
  | 'downloading'
  | 'processing'
  | 'completed'
  | 'failed'
  | 'cancelling'
  | 'cancelled';

export type SseConnectionState =
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'disconnected';

export type FileSortOrder = 'newest' | 'oldest' | 'largest' | 'smallest' | 'title';

export type StorageHealthStatus = 'ok' | 'warning' | 'critical';

export interface FormatOption {
  format_id: string;
  ext: string | null;
  resolution: string | null;
  width: number | null;
  height: number | null;
  fps: number | null;
  vcodec: string | null;
  acodec: string | null;
  abr: number | null;
  tbr: number | null;
  filesize: number | null;
  filesize_approx: number | null;
  has_video: boolean;
  has_audio: boolean;
  format_note: string | null;
}

export interface AnalyzeResponse {
  url: string;
  webpage_url: string | null;
  extractor: string | null;
  id: string | null;
  title: string;
  uploader: string | null;
  duration_seconds: number | null;
  thumbnail: string | null;
  is_live: boolean;
  formats: FormatOption[];
}

export interface CreateDownloadRequest {
  url: string;
  media_type: MediaType;
  format_id: string | null;
  quality: QualityPreset;
  container: MediaContainer | null;
  audio_bitrate: AudioBitrate;
  embed_metadata: boolean;
  download_thumbnail: boolean;
  title?: string | null;
}

export interface DownloadTaskResponse {
  id: string;
  url: string;
  media_type: MediaType;
  status: TaskStatus;
  title: string | null;
  format_id: string | null;
  quality: string;
  container: string | null;
  audio_bitrate: string;
  embed_metadata: boolean;
  download_thumbnail: boolean;
  progress: number;
  downloaded_bytes?: number | null;
  total_bytes?: number | null;
  speed_bytes_per_sec: number | null;
  eta_seconds: number | null;
  file_id: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface MediaFileResponse {
  id: string;
  task_id: string;
  title: string;
  filename: string;
  media_type: MediaType;
  extension: string;
  size_bytes: number;
  duration_seconds: number | null;
  video_codec: string | null;
  audio_codec: string | null;
  width: number | null;
  height: number | null;
  has_thumbnail: boolean;
  thumbnail_url: string | null;
  download_url: string;
  stream_url: string;
  file_exists: boolean;
  created_at: string;
}

export interface ListFilesParams {
  media_type?: MediaType;
  q?: string;
  sort?: FileSortOrder;
  limit?: number;
  offset?: number;
}

export interface ListDownloadsParams {
  status?: TaskStatus;
  media_type?: MediaType;
  q?: string;
  limit?: number;
  offset?: number;
}

export interface PaginatedResult<T> {
  items: T[];
  total: number;
}

export interface DeleteFileResponse {
  id: string;
  deleted: boolean;
  freed_bytes: number;
}

export interface DeleteTaskResponse {
  id: string;
  deleted: boolean;
  freed_bytes: number;
}

export interface ClearHistoryResponse {
  deleted_count: number;
}

export interface DiskUsageMetrics {
  total_bytes: number;
  used_bytes: number;
  free_bytes: number;
  used_percent: number;
}

export interface DirectoryUsageMetrics {
  bytes: number;
  file_count: number;
}

export interface StorageDirectoriesMetrics {
  downloads: DirectoryUsageMetrics;
  temporary: DirectoryUsageMetrics;
  thumbnails: DirectoryUsageMetrics;
  database: DirectoryUsageMetrics;
}

export interface StorageLimitsMetrics {
  min_free_disk_mb: number;
  max_storage_mb: number;
  max_filesize_mb: number;
  temp_cleanup_interval_seconds: number;
  temp_file_max_age_seconds: number;
}

export interface StorageEntityCounts {
  files_total: number;
  video_files: number;
  audio_files: number;
  tasks_total: number;
  tasks_active: number;
  tasks_completed: number;
  tasks_failed: number;
  tasks_cancelled: number;
}

export interface StorageStatsResponse {
  status: StorageHealthStatus;
  warnings: string[];
  disk: DiskUsageMetrics;
  directories: StorageDirectoriesMetrics;
  managed_total_bytes: number;
  quota_used_bytes: number;
  quota_used_percent: number | null;
  limits: StorageLimitsMetrics;
  counts: StorageEntityCounts;
}

export interface StorageCleanupRequest {
  clean_temporary?: boolean;
  clean_orphans?: boolean;
  prune_missing_records?: boolean;
}

export interface StorageCleanupResponse {
  removed_temp_items: number;
  removed_orphan_files: number;
  pruned_missing_records: number;
  freed_bytes: number;
  storage: StorageStatsResponse;
}

export interface StoragePruneRequest {
  older_than_days?: number;
  keep_latest?: number;
  target_free_mb?: number;
}

export interface StoragePruneResponse {
  deleted_files: number;
  freed_bytes: number;
  storage: StorageStatsResponse;
}

export interface QueueStats {
  max_concurrent_downloads: number;
  active: number;
  queued: number;
}

export interface HealthResponse {
  status: string;
  app: string;
  capabilities: Record<string, boolean>;
  queue: QueueStats;
}

export interface DownloadSnapshotEvent {
  tasks: DownloadTaskResponse[];
  queue: QueueStats;
}

export interface DownloadTaskUpdateEvent {
  task: DownloadTaskResponse;
  queue: QueueStats;
}
