import type {
  FormatOption,
  MediaType,
  QualityPreset,
  TaskStatus,
} from '../types/api';

export const VIDEO_CONTAINERS = ['mp4', 'mkv', 'webm'] as const;

export const AUDIO_CONTAINERS = ['mp3', 'm4a', 'opus', 'flac', 'wav'] as const;

export const LOSSY_AUDIO_CONTAINERS = ['mp3', 'm4a', 'opus'] as const;

export const VIDEO_QUALITY_PRESETS = [
  { value: 'best', label: 'Best Available' },
  { value: '2160p', label: '4K (2160p)' },
  { value: '1440p', label: '2K (1440p)' },
  { value: '1080p', label: 'Full HD (1080p)' },
  { value: '720p', label: 'HD (720p)' },
  { value: '480p', label: 'SD (480p)' },
  { value: '360p', label: 'Low (360p)' },
] as const satisfies readonly { value: QualityPreset; label: string }[];

export const AUDIO_BITRATES = ['128', '192', '256', '320'] as const;

const SIZE_UNITS = ['B', 'KB', 'MB', 'GB', 'TB'] as const;

/**
 * Format a duration in seconds as M:SS or H:MM:SS.
 */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds) || seconds < 0) {
    return '--:--';
  }

  const totalSeconds = Math.floor(seconds);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const secs = totalSeconds % 60;

  if (hours > 0) {
    return `${hours}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
  }

  return `${minutes}:${String(secs).padStart(2, '0')}`;
}

/**
 * Format a byte count into clean human-readable units (prefix '~' when approximate).
 */
export function formatBytes(
  bytes: number | null | undefined,
  approximate = false,
): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes) || bytes < 0) {
    return 'Unknown size';
  }

  const prefix = approximate ? '~' : '';
  if (bytes === 0) {
    return `${prefix}0 B`;
  }

  const unitIndex = Math.min(
    SIZE_UNITS.length - 1,
    Math.floor(Math.log(bytes) / Math.log(1024)),
  );

  if (unitIndex === 0) {
    return `${prefix}${Math.round(bytes)} B`;
  }

  const value = bytes / 1024 ** unitIndex;
  const formatted =
    value >= 100
      ? value.toFixed(0)
      : value.toFixed(1).replace(/\.0$/, '');

  return `${prefix}${formatted} ${SIZE_UNITS[unitIndex]}`;
}

/**
 * Format a bitrate in kbps into kbps or Mbps.
 */
export function formatBitrate(kbps: number | null | undefined): string {
  if (kbps === null || kbps === undefined || !Number.isFinite(kbps) || kbps <= 0) {
    return '--';
  }

  if (kbps >= 1000) {
    const mbps = (kbps / 1000).toFixed(1).replace(/\.0$/, '');
    return `${mbps} Mbps`;
  }

  return `${Math.round(kbps)} kbps`;
}

/**
 * Resolve exact or approximate byte size for a normalized format option.
 */
export function getFormatSize(fmt: FormatOption): {
  bytes: number | null;
  approximate: boolean;
} {
  if (
    fmt.filesize !== null &&
    fmt.filesize !== undefined &&
    Number.isFinite(fmt.filesize) &&
    fmt.filesize >= 0
  ) {
    return { bytes: fmt.filesize, approximate: false };
  }

  if (
    fmt.filesize_approx !== null &&
    fmt.filesize_approx !== undefined &&
    Number.isFinite(fmt.filesize_approx) &&
    fmt.filesize_approx >= 0
  ) {
    return { bytes: fmt.filesize_approx, approximate: true };
  }

  return { bytes: null, approximate: false };
}

/**
 * Filter and sort yt-dlp format options according to selected media type.
 */
export function filterAndSortFormats(
  formats: FormatOption[],
  mediaType: MediaType,
): FormatOption[] {
  if (mediaType === 'video') {
    return formats
      .filter((fmt) => fmt.has_video)
      .sort((a, b) => {
        const heightDiff = (b.height ?? -1) - (a.height ?? -1);
        if (heightDiff !== 0) {
          return heightDiff;
        }

        const muxedDiff = Number(b.has_audio) - Number(a.has_audio);
        if (muxedDiff !== 0) {
          return muxedDiff;
        }

        return (b.tbr ?? -1) - (a.tbr ?? -1);
      });
  }

  const audioOnly = formats.filter((fmt) => fmt.has_audio && !fmt.has_video);
  const candidates =
    audioOnly.length > 0
      ? audioOnly
      : formats.filter((fmt) => fmt.has_audio);

  return [...candidates].sort((a, b) => {
    const bRate = b.abr ?? b.tbr ?? -1;
    const aRate = a.abr ?? a.tbr ?? -1;
    return bRate - aRate;
  });
}

/**
 * Check whether a string is a syntactically valid http or https URL with a hostname.
 */
export function isValidHttpUrl(value: string): boolean {
  const trimmed = value.trim();
  if (!trimmed || /\s/.test(trimmed)) {
    return false;
  }

  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return false;
    }

    const hostname = parsed.hostname;
    if (
      !hostname ||
      hostname === '.' ||
      hostname.startsWith('.') ||
      hostname.includes('..')
    ) {
      return false;
    }

    return true;
  } catch {
    return false;
  }
}

const CANCELLABLE_TASK_STATUSES: ReadonlySet<TaskStatus> = new Set([
  'queued',
  'downloading',
  'processing',
]);

const TERMINAL_TASK_STATUSES: ReadonlySet<TaskStatus> = new Set([
  'completed',
  'failed',
  'cancelled',
]);

/**
 * Format download throughput in bytes/sec into a clean human-readable speed string.
 */
export function formatSpeed(bytesPerSec: number | null | undefined): string {
  if (
    bytesPerSec === null ||
    bytesPerSec === undefined ||
    !Number.isFinite(bytesPerSec) ||
    bytesPerSec < 0
  ) {
    return '--';
  }

  return `${formatBytes(bytesPerSec)}/s`;
}

/**
 * Format estimated remaining seconds into compact ETA units (e.g. '12s', '2m 15s', '1h 04m').
 */
export function formatEta(seconds: number | null | undefined): string {
  if (
    seconds === null ||
    seconds === undefined ||
    !Number.isFinite(seconds) ||
    seconds < 0
  ) {
    return '--';
  }

  const totalSeconds = Math.floor(seconds);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const secs = totalSeconds % 60;

  if (hours > 0) {
    return `${hours}h ${String(minutes).padStart(2, '0')}m`;
  }

  if (minutes > 0) {
    return `${minutes}m ${String(secs).padStart(2, '0')}s`;
  }

  return `${secs}s`;
}

/**
 * Return true when a task is in a state that allows user cancellation.
 */
export function isTaskCancellable(status: TaskStatus): boolean {
  return CANCELLABLE_TASK_STATUSES.has(status);
}

/**
 * Return true when a task has reached a final terminal state.
 */
export function isTaskTerminal(status: TaskStatus): boolean {
  return TERMINAL_TASK_STATUSES.has(status);
}

/**
 * Format an ISO-8601 timestamp into a compact human-readable local date/time string.
 */
export function formatDateTime(isoString: string | null | undefined): string {
  if (!isoString) {
    return '--';
  }
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) {
    return '--';
  }
  return date.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/**
 * Format pixel dimensions into a compact resolution label (e.g. '1920x1080').
 */
export function formatResolutionLabel(
  width: number | null | undefined,
  height: number | null | undefined,
): string | null {
  if (
    width === null ||
    width === undefined ||
    height === null ||
    height === undefined ||
    !Number.isFinite(width) ||
    !Number.isFinite(height) ||
    width <= 0 ||
    height <= 0
  ) {
    return null;
  }
  return `${Math.round(width)}x${Math.round(height)}`;
}
