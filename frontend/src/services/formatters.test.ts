import { describe, expect, it } from 'vitest';
import type { FormatOption, TaskStatus } from '../types/api';
import {
  AUDIO_BITRATES,
  AUDIO_CONTAINERS,
  LOSSY_AUDIO_CONTAINERS,
  VIDEO_CONTAINERS,
  VIDEO_QUALITY_PRESETS,
  filterAndSortFormats,
  formatBitrate,
  formatBytes,
  formatDateTime,
  formatDuration,
  formatEta,
  formatResolutionLabel,
  formatSpeed,
  getFormatSize,
  isTaskCancellable,
  isTaskTerminal,
  isValidHttpUrl,
} from './formatters';

function makeFormat(overrides: Partial<FormatOption> = {}): FormatOption {
  return {
    format_id: 'fmt-1',
    ext: 'mp4',
    resolution: '1920x1080',
    width: 1920,
    height: 1080,
    fps: 30,
    vcodec: 'avc1',
    acodec: 'mp4a',
    abr: 128,
    tbr: 2500,
    filesize: 10_485_760,
    filesize_approx: null,
    has_video: true,
    has_audio: true,
    format_note: null,
    ...overrides,
  };
}

describe('formatter constants', () => {
  it('exposes backend-aligned allowlist constants', () => {
    expect(VIDEO_CONTAINERS).toEqual(['mp4', 'mkv', 'webm']);
    expect(AUDIO_CONTAINERS).toEqual(['mp3', 'm4a', 'opus', 'flac', 'wav']);
    expect(LOSSY_AUDIO_CONTAINERS).toEqual(['mp3', 'm4a', 'opus']);
    expect(AUDIO_BITRATES).toEqual(['128', '192', '256', '320']);
    expect(VIDEO_QUALITY_PRESETS.map((preset) => preset.value)).toEqual([
      'best',
      '2160p',
      '1440p',
      '1080p',
      '720p',
      '480p',
      '360p',
    ]);
    for (const preset of VIDEO_QUALITY_PRESETS) {
      expect(preset.label.trim().length).toBeGreaterThan(0);
    }
  });
});

describe('formatDuration', () => {
  it('handles nullish and invalid durations', () => {
    expect(formatDuration(null)).toBe('--:--');
    expect(formatDuration(undefined)).toBe('--:--');
    expect(formatDuration(-10)).toBe('--:--');
    expect(formatDuration(Number.NaN)).toBe('--:--');
    expect(formatDuration(Number.POSITIVE_INFINITY)).toBe('--:--');
  });

  it('formats zero, minutes:seconds, and hours:minutes:seconds', () => {
    expect(formatDuration(0)).toBe('0:00');
    expect(formatDuration(5)).toBe('0:05');
    expect(formatDuration(245)).toBe('4:05');
    expect(formatDuration(245.9)).toBe('4:05');
    expect(formatDuration(3723)).toBe('1:02:03');
  });
});

describe('formatBytes', () => {
  it('handles missing or invalid byte counts', () => {
    expect(formatBytes(null)).toBe('Unknown size');
    expect(formatBytes(undefined, true)).toBe('Unknown size');
    expect(formatBytes(-1)).toBe('Unknown size');
    expect(formatBytes(Number.NaN)).toBe('Unknown size');
  });

  it('formats byte values and applies approximate tilde prefix', () => {
    expect(formatBytes(0)).toBe('0 B');
    expect(formatBytes(0, true)).toBe('~0 B');
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1024)).toBe('1 KB');
    expect(formatBytes(Math.round(12.4 * 1024 * 1024))).toBe('12.4 MB');
    expect(formatBytes(Math.round(12.4 * 1024 * 1024), true)).toBe('~12.4 MB');
    expect(formatBytes(500 * 1024 * 1024)).toBe('500 MB');
    expect(formatBytes(Math.round(1.5 * 1024 ** 3))).toBe('1.5 GB');
  });
});

describe('formatBitrate', () => {
  it('handles missing or non-positive bitrates', () => {
    expect(formatBitrate(null)).toBe('--');
    expect(formatBitrate(undefined)).toBe('--');
    expect(formatBitrate(0)).toBe('--');
    expect(formatBitrate(-64)).toBe('--');
    expect(formatBitrate(Number.NaN)).toBe('--');
  });

  it('formats kbps and Mbps cleanly', () => {
    expect(formatBitrate(192)).toBe('192 kbps');
    expect(formatBitrate(128.4)).toBe('128 kbps');
    expect(formatBitrate(1400)).toBe('1.4 Mbps');
    expect(formatBitrate(2000)).toBe('2 Mbps');
  });
});

describe('getFormatSize', () => {
  it('prefers exact filesize over filesize_approx', () => {
    expect(
      getFormatSize(
        makeFormat({ filesize: 1024, filesize_approx: 2048 }),
      ),
    ).toEqual({ bytes: 1024, approximate: false });
  });

  it('falls back to filesize_approx when exact filesize is null', () => {
    expect(
      getFormatSize(
        makeFormat({ filesize: null, filesize_approx: 4096 }),
      ),
    ).toEqual({ bytes: 4096, approximate: true });
  });

  it('returns null bytes when neither size field is available', () => {
    expect(
      getFormatSize(
        makeFormat({ filesize: null, filesize_approx: null }),
      ),
    ).toEqual({ bytes: null, approximate: false });
  });
});

describe('filterAndSortFormats', () => {
  it('filters video formats and sorts by height desc, muxed first, then tbr desc', () => {
    const audioOnly = makeFormat({
      format_id: '140',
      height: null,
      has_video: false,
      has_audio: true,
      vcodec: null,
      tbr: 128,
    });
    const videoOnly1080HighTbr = makeFormat({
      format_id: '137',
      height: 1080,
      has_video: true,
      has_audio: false,
      acodec: null,
      tbr: 4200,
    });
    const muxed1080LowerTbr = makeFormat({
      format_id: '22-1080',
      height: 1080,
      has_video: true,
      has_audio: true,
      tbr: 2100,
    });
    const videoOnly2160 = makeFormat({
      format_id: '313',
      height: 2160,
      has_video: true,
      has_audio: false,
      acodec: null,
      tbr: 12000,
    });
    const videoOnly1080LowTbr = makeFormat({
      format_id: '248',
      height: 1080,
      has_video: true,
      has_audio: false,
      acodec: null,
      tbr: 1800,
    });
    const unknownHeightVideo = makeFormat({
      format_id: 'unknown-h',
      height: null,
      has_video: true,
      has_audio: false,
      tbr: 900,
    });

    const input = [
      audioOnly,
      videoOnly1080LowTbr,
      muxed1080LowerTbr,
      unknownHeightVideo,
      videoOnly1080HighTbr,
      videoOnly2160,
    ];
    const snapshot = [...input];

    const sorted = filterAndSortFormats(input, 'video');

    expect(input).toEqual(snapshot);
    expect(sorted.map((fmt) => fmt.format_id)).toEqual([
      '313',
      '22-1080',
      '137',
      '248',
      'unknown-h',
    ]);
  });

  it('prefers audio-only formats for audio mode sorted by abr or tbr desc', () => {
    const muxedHighTbr = makeFormat({
      format_id: '22',
      has_video: true,
      has_audio: true,
      abr: 192,
      tbr: 3000,
    });
    const audioOpus = makeFormat({
      format_id: '251',
      has_video: false,
      has_audio: true,
      vcodec: null,
      abr: 160,
      tbr: 165,
    });
    const audioAac = makeFormat({
      format_id: '140',
      has_video: false,
      has_audio: true,
      vcodec: null,
      abr: 128,
      tbr: 130,
    });
    const audioFallbackTbr = makeFormat({
      format_id: '250',
      has_video: false,
      has_audio: true,
      vcodec: null,
      abr: null,
      tbr: 256,
    });

    const sorted = filterAndSortFormats(
      [muxedHighTbr, audioAac, audioOpus, audioFallbackTbr],
      'audio',
    );

    expect(sorted.map((fmt) => fmt.format_id)).toEqual(['250', '251', '140']);
  });

  it('falls back to muxed formats with audio when no audio-only formats exist', () => {
    const videoOnly = makeFormat({
      format_id: '137',
      has_video: true,
      has_audio: false,
      abr: null,
      tbr: 4000,
    });
    const muxedLow = makeFormat({
      format_id: '18',
      has_video: true,
      has_audio: true,
      abr: 96,
      tbr: 500,
    });
    const muxedHigh = makeFormat({
      format_id: '22',
      has_video: true,
      has_audio: true,
      abr: 192,
      tbr: 1500,
    });

    const sorted = filterAndSortFormats(
      [videoOnly, muxedLow, muxedHigh],
      'audio',
    );

    expect(sorted.map((fmt) => fmt.format_id)).toEqual(['22', '18']);
  });
});

describe('isValidHttpUrl', () => {
  it('accepts valid http and https URLs', () => {
    expect(isValidHttpUrl('https://www.youtube.com/watch?v=dQw4w9WgXcQ')).toBe(
      true,
    );
    expect(isValidHttpUrl('http://example.com/video.mp4')).toBe(true);
    expect(isValidHttpUrl('  http://192.168.1.50:8080/media?id=1  ')).toBe(
      true,
    );
    expect(isValidHttpUrl('https://[::1]:8000/stream')).toBe(true);
  });

  it('rejects non-http schemes, empty strings, and malformed hosts', () => {
    expect(isValidHttpUrl('')).toBe(false);
    expect(isValidHttpUrl('   ')).toBe(false);
    expect(isValidHttpUrl('youtube.com/watch?v=123')).toBe(false);
    expect(isValidHttpUrl('ftp://example.com/file.mp4')).toBe(false);
    expect(isValidHttpUrl('javascript:alert(1)')).toBe(false);
    expect(isValidHttpUrl('file:///tmp/video.mp4')).toBe(false);
    expect(isValidHttpUrl('http://')).toBe(false);
    expect(isValidHttpUrl('https://.')).toBe(false);
    expect(isValidHttpUrl('https://a..b')).toBe(false);
    expect(isValidHttpUrl('https://example.com/has space')).toBe(false);
  });
});

describe('formatSpeed', () => {
  it('handles missing or invalid speeds', () => {
    expect(formatSpeed(null)).toBe('--');
    expect(formatSpeed(undefined)).toBe('--');
    expect(formatSpeed(-100)).toBe('--');
    expect(formatSpeed(Number.NaN)).toBe('--');
    expect(formatSpeed(Number.POSITIVE_INFINITY)).toBe('--');
  });

  it('formats speeds in B/s, KB/s, and MB/s', () => {
    expect(formatSpeed(0)).toBe('0 B/s');
    expect(formatSpeed(512 * 1024)).toBe('512 KB/s');
    expect(formatSpeed(Math.round(4.2 * 1024 * 1024))).toBe('4.2 MB/s');
  });
});

describe('formatEta', () => {
  it('handles missing or invalid ETA values', () => {
    expect(formatEta(null)).toBe('--');
    expect(formatEta(undefined)).toBe('--');
    expect(formatEta(-5)).toBe('--');
    expect(formatEta(Number.NaN)).toBe('--');
  });

  it('formats seconds, minutes/seconds, and hours/minutes', () => {
    expect(formatEta(0)).toBe('0s');
    expect(formatEta(12)).toBe('12s');
    expect(formatEta(135)).toBe('2m 15s');
    expect(formatEta(125)).toBe('2m 05s');
    expect(formatEta(3840)).toBe('1h 04m');
  });
});

describe('task status predicates', () => {
  it('identifies cancellable task statuses accurately', () => {
    const expected: Record<TaskStatus, boolean> = {
      queued: true,
      downloading: true,
      processing: true,
      completed: false,
      failed: false,
      cancelling: false,
      cancelled: false,
    };

    for (const [status, result] of Object.entries(expected)) {
      expect(isTaskCancellable(status as TaskStatus)).toBe(result);
    }
  });

  it('identifies terminal task statuses accurately', () => {
    const expected: Record<TaskStatus, boolean> = {
      queued: false,
      downloading: false,
      processing: false,
      completed: true,
      failed: true,
      cancelling: false,
      cancelled: true,
    };

    for (const [status, result] of Object.entries(expected)) {
      expect(isTaskTerminal(status as TaskStatus)).toBe(result);
    }
  });
});

describe('formatDateTime and formatResolutionLabel', () => {
  it('handles missing or invalid dates safely and formats valid ISO timestamps', () => {
    expect(formatDateTime(null)).toBe('--');
    expect(formatDateTime(undefined)).toBe('--');
    expect(formatDateTime('not-a-date')).toBe('--');
    expect(formatDateTime('2026-11-28T12:30:00Z')).not.toBe('--');
  });

  it('formats valid resolutions and returns null for invalid dimensions', () => {
    expect(formatResolutionLabel(1920, 1080)).toBe('1920x1080');
    expect(formatResolutionLabel(1280.4, 720.2)).toBe('1280x720');
    expect(formatResolutionLabel(null, 1080)).toBeNull();
    expect(formatResolutionLabel(0, 1080)).toBeNull();
    expect(formatResolutionLabel(-1, 720)).toBeNull();
  });
});
