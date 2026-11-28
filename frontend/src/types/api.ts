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
