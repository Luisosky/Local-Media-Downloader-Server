<script lang="ts">
  import type {
    AnalyzeResponse,
    AudioBitrate,
    AudioContainer,
    CreateDownloadRequest,
    FormatOption,
    MediaContainer,
    MediaType,
    QualityPreset,
    VideoContainer
  } from '../types/api';
  import {
    AUDIO_BITRATES,
    AUDIO_CONTAINERS,
    LOSSY_AUDIO_CONTAINERS,
    VIDEO_CONTAINERS,
    VIDEO_QUALITY_PRESETS,
    filterAndSortFormats,
    formatBitrate,
    formatBytes,
    getFormatSize
  } from '../services/formatters';

  interface Props {
    media: AnalyzeResponse;
    submitting?: boolean;
    submitError?: string | null;
    onSubmit: (payload: CreateDownloadRequest) => void;
  }

  let {
    media,
    submitting = false,
    submitError = null,
    onSubmit
  }: Props = $props();

  let mediaType = $state<MediaType>('video');
  let mode = $state<'auto' | 'specific'>('auto');
  let videoQuality = $state<QualityPreset>('best');
  let container = $state<MediaContainer | null>('mp4');
  let audioBitrate = $state<AudioBitrate>('192');
  let selectedFormatId = $state<string | null>(null);
  let embedMetadata = $state(true);
  let downloadThumbnail = $state(true);

  $effect(() => {
    void media.url;
    void media.formats;
    selectedFormatId = null;
  });

  let filteredFormats = $derived(filterAndSortFormats(media.formats, mediaType));

  let showAudioBitrate = $derived(
    mediaType === 'audio' &&
      container !== null &&
      (LOSSY_AUDIO_CONTAINERS as readonly string[]).includes(container)
  );

  let canSubmit = $derived(
    !submitting && (mode === 'auto' || (selectedFormatId !== null && filteredFormats.some((f) => f.format_id === selectedFormatId)))
  );

  function selectMediaType(nextType: MediaType) {
    if (mediaType === nextType) return;
    mediaType = nextType;
    selectedFormatId = null;
    // Always reset container to a valid allowlisted default for the chosen media type.
    container = nextType === 'video' ? 'mp4' : 'mp3';
  }

  function handleContainerChange(event: Event) {
    const value = (event.currentTarget as HTMLSelectElement).value;
    if (!value) {
      container = null;
      return;
    }
    if (mediaType === 'video' && (VIDEO_CONTAINERS as readonly string[]).includes(value)) {
      container = value as VideoContainer;
    } else if (mediaType === 'audio' && (AUDIO_CONTAINERS as readonly string[]).includes(value)) {
      container = value as AudioContainer;
    }
  }

  function handleQualityChange(event: Event) {
    const value = (event.currentTarget as HTMLSelectElement).value;
    const match = VIDEO_QUALITY_PRESETS.find((preset) => preset.value === value);
    if (match) {
      videoQuality = match.value;
    }
  }

  function handleBitrateChange(event: Event) {
    const value = (event.currentTarget as HTMLSelectElement).value;
    if ((AUDIO_BITRATES as readonly string[]).includes(value)) {
      audioBitrate = value as AudioBitrate;
    }
  }

  function formatResolutionLabel(fmt: FormatOption): string {
    if (fmt.has_video) {
      const base =
        fmt.resolution ||
        (fmt.width && fmt.height
          ? `${fmt.width}x${fmt.height}`
          : fmt.height
            ? `${fmt.height}p`
            : 'Video stream');
      return fmt.fps ? `${base} · ${Math.round(fmt.fps)} fps` : base;
    }
    return fmt.format_note ? `Audio · ${fmt.format_note}` : 'Audio stream';
  }

  function formatSizeLabel(fmt: FormatOption): string {
    const size = getFormatSize(fmt);
    return formatBytes(size.bytes, size.approximate);
  }

  function formatBitrateLabel(fmt: FormatOption): string {
    const kbps = mediaType === 'audio' ? (fmt.abr ?? fmt.tbr) : (fmt.tbr ?? fmt.abr);
    return formatBitrate(kbps);
  }

  function handleSubmit(event: SubmitEvent) {
    event.preventDefault();
    if (!canSubmit) return;

    const allowedContainers: readonly string[] =
      mediaType === 'video' ? VIDEO_CONTAINERS : AUDIO_CONTAINERS;
    const safeContainer: MediaContainer | null =
      container === null
        ? null
        : allowedContainers.includes(container)
          ? container
          : mediaType === 'video'
            ? 'mp4'
            : 'mp3';

    const normalizedTitle = media.title.trim().slice(0, 300) || null;

    const payload: CreateDownloadRequest = {
      url: media.url,
      title: normalizedTitle,
      media_type: mediaType,
      format_id: mode === 'specific' ? selectedFormatId : null,
      quality: mediaType === 'audio' ? 'audio_best' : mode === 'auto' ? videoQuality : 'best',
      container: safeContainer,
      audio_bitrate: audioBitrate,
      embed_metadata: embedMetadata,
      download_thumbnail: downloadThumbnail
    };

    onSubmit(payload);
  }
</script>

<section
  aria-label="Download format options"
  class="rounded-2xl border border-slate-800 bg-slate-900/80 p-5 shadow-xl shadow-slate-950/50 sm:p-6"
>
  <form onsubmit={handleSubmit} class="space-y-5">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <h2 class="text-base font-semibold text-slate-100">Download Options</h2>

      <div
        role="group"
        aria-label="Media type"
        class="inline-flex rounded-xl border border-slate-800 bg-slate-950/80 p-1"
      >
        <button
          type="button"
          aria-pressed={mediaType === 'video'}
          onclick={() => selectMediaType('video')}
          class="rounded-lg px-3.5 py-1.5 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 {mediaType === 'video'
            ? 'bg-sky-500 text-slate-950 shadow-sm'
            : 'text-slate-300 hover:text-white'}"
        >
          Video
        </button>
        <button
          type="button"
          aria-pressed={mediaType === 'audio'}
          onclick={() => selectMediaType('audio')}
          class="rounded-lg px-3.5 py-1.5 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 {mediaType === 'audio'
            ? 'bg-emerald-500 text-slate-950 shadow-sm'
            : 'text-slate-300 hover:text-white'}"
        >
          Audio
        </button>
      </div>
    </div>

    <div
      role="group"
      aria-label="Selection mode"
      class="grid grid-cols-2 gap-2 rounded-xl border border-slate-800 bg-slate-950/70 p-1"
    >
      <button
        type="button"
        aria-pressed={mode === 'auto'}
        onclick={() => {
          mode = 'auto';
        }}
        class="rounded-lg px-3 py-2 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 {mode === 'auto'
          ? 'bg-slate-800 text-slate-100 shadow-sm'
          : 'text-slate-400 hover:text-slate-200'}"
      >
        Auto Preset
      </button>
      <button
        type="button"
        aria-pressed={mode === 'specific'}
        onclick={() => {
          mode = 'specific';
        }}
        class="rounded-lg px-3 py-2 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 {mode === 'specific'
          ? 'bg-slate-800 text-slate-100 shadow-sm'
          : 'text-slate-400 hover:text-slate-200'}"
      >
        Specific Format ({filteredFormats.length})
      </button>
    </div>

    {#if mode === 'auto'}
      <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
        {#if mediaType === 'video'}
          <div class="space-y-1.5">
            <label for="quality-preset-select" class="block text-xs font-medium text-slate-300">
              Quality Preset
            </label>
            <select
              id="quality-preset-select"
              value={videoQuality}
              onchange={handleQualityChange}
              class="w-full rounded-xl border border-slate-700/80 bg-slate-950/90 px-3 py-2.5 text-sm text-slate-100 transition-colors hover:border-slate-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400"
            >
              {#each VIDEO_QUALITY_PRESETS as preset (preset.value)}
                <option value={preset.value}>{preset.label}</option>
              {/each}
            </select>
          </div>
        {:else}
          <div class="space-y-1.5">
            <span class="block text-xs font-medium text-slate-300">Quality Preset</span>
            <div
              class="flex h-[42px] items-center rounded-xl border border-slate-800 bg-slate-950/60 px-3 text-sm text-slate-200"
            >
              Best available audio (<code class="ml-1 text-xs text-emerald-300">audio_best</code>)
            </div>
          </div>
        {/if}

        <div class="space-y-1.5">
          <label for="container-select" class="block text-xs font-medium text-slate-300">
            Output Container
          </label>
          <select
            id="container-select"
            value={container ?? ''}
            onchange={handleContainerChange}
            class="w-full rounded-xl border border-slate-700/80 bg-slate-950/90 px-3 py-2.5 text-sm text-slate-100 transition-colors hover:border-slate-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400"
          >
            {#if mediaType === 'video'}
              {#each VIDEO_CONTAINERS as ext (ext)}
                <option value={ext}>{ext.toUpperCase()}</option>
              {/each}
              <option value="">Auto (MP4 default)</option>
            {:else}
              {#each AUDIO_CONTAINERS as ext (ext)}
                <option value={ext}>{ext.toUpperCase()}</option>
              {/each}
            {/if}
          </select>
        </div>

        {#if showAudioBitrate}
          <div class="space-y-1.5 sm:col-span-2">
            <label for="audio-bitrate-select" class="block text-xs font-medium text-slate-300">
              Audio Bitrate
            </label>
            <select
              id="audio-bitrate-select"
              value={audioBitrate}
              onchange={handleBitrateChange}
              class="w-full rounded-xl border border-slate-700/80 bg-slate-950/90 px-3 py-2.5 text-sm text-slate-100 transition-colors hover:border-slate-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400"
            >
              {#each AUDIO_BITRATES as bitrate (bitrate)}
                <option value={bitrate}>{bitrate} kbps</option>
              {/each}
            </select>
          </div>
        {/if}
      </div>
    {:else}
      <div class="space-y-4">
        <div class="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div class="space-y-1.5">
            <label for="specific-container-select" class="block text-xs font-medium text-slate-300">
              Output Container
            </label>
            <select
              id="specific-container-select"
              value={container ?? ''}
              onchange={handleContainerChange}
              class="w-full rounded-xl border border-slate-700/80 bg-slate-950/90 px-3 py-2.5 text-sm text-slate-100 transition-colors hover:border-slate-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400"
            >
              {#if mediaType === 'video'}
                {#each VIDEO_CONTAINERS as ext (ext)}
                  <option value={ext}>{ext.toUpperCase()}</option>
                {/each}
                <option value="">Auto (MP4 default)</option>
              {:else}
                {#each AUDIO_CONTAINERS as ext (ext)}
                  <option value={ext}>{ext.toUpperCase()}</option>
                {/each}
              {/if}
            </select>
          </div>

          {#if showAudioBitrate}
            <div class="space-y-1.5">
              <label for="specific-bitrate-select" class="block text-xs font-medium text-slate-300">
                Audio Bitrate
              </label>
              <select
                id="specific-bitrate-select"
                value={audioBitrate}
                onchange={handleBitrateChange}
                class="w-full rounded-xl border border-slate-700/80 bg-slate-950/90 px-3 py-2.5 text-sm text-slate-100 transition-colors hover:border-slate-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400"
              >
                {#each AUDIO_BITRATES as bitrate (bitrate)}
                  <option value={bitrate}>{bitrate} kbps</option>
                {/each}
              </select>
            </div>
          {/if}
        </div>

        <div class="space-y-2">
          <div class="flex items-center justify-between text-xs text-slate-400">
            <span>Select a {mediaType} stream</span>
            {#if filteredFormats.length > 0 && !selectedFormatId}
              <span class="text-amber-300">Choose one format below</span>
            {/if}
          </div>

          {#if filteredFormats.length === 0}
            <div
              class="rounded-xl border border-slate-800 bg-slate-950/70 px-4 py-6 text-center text-sm text-slate-400"
            >
              No {mediaType} formats were reported by the extractor. Switch to <strong class="text-slate-200">Auto Preset</strong> to download.
            </div>
          {:else}
            <div
              role="radiogroup"
              aria-label="Available formats"
              class="max-h-72 space-y-2 overflow-y-auto pr-1"
            >
              {#each filteredFormats as fmt (fmt.format_id)}
                {@const isSelected = selectedFormatId === fmt.format_id}
                <button
                  type="button"
                  role="radio"
                  aria-checked={isSelected}
                  onclick={() => {
                    selectedFormatId = fmt.format_id;
                  }}
                  class="w-full rounded-xl border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 {isSelected
                    ? 'border-sky-500/70 bg-sky-500/10'
                    : 'border-slate-800 bg-slate-950/70 hover:border-slate-700 hover:bg-slate-900'}"
                >
                  <div class="flex flex-wrap items-start justify-between gap-2">
                    <div class="flex items-center gap-2.5">
                      <span
                        class="flex h-4 w-4 shrink-0 items-center justify-center rounded-full border {isSelected
                          ? 'border-sky-400 bg-sky-400/20'
                          : 'border-slate-600'}"
                        aria-hidden="true"
                      >
                        {#if isSelected}
                          <span class="h-2 w-2 rounded-full bg-sky-400"></span>
                        {/if}
                      </span>

                      <span class="text-sm font-semibold text-slate-100">
                        {formatResolutionLabel(fmt)}
                      </span>

                      <code
                        class="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] text-slate-300"
                      >
                        #{fmt.format_id}
                      </code>
                    </div>

                    <div class="flex items-center gap-2 text-xs text-slate-300 tabular-nums">
                      <span>{formatBitrateLabel(fmt)}</span>
                      <span class="text-slate-600" aria-hidden="true">·</span>
                      <span class="font-medium text-slate-200">{formatSizeLabel(fmt)}</span>
                    </div>
                  </div>

                  <div class="mt-2 flex flex-wrap items-center gap-1.5 pl-6">
                    {#if fmt.ext}
                      <span
                        class="rounded-md border border-slate-700 bg-slate-800/80 px-1.5 py-0.5 text-[11px] font-medium uppercase text-slate-300"
                      >
                        {fmt.ext}
                      </span>
                    {/if}

                    {#if fmt.vcodec && fmt.vcodec !== 'none'}
                      <span
                        class="rounded-md border border-slate-700/80 bg-slate-900 px-1.5 py-0.5 text-[11px] text-slate-300"
                      >
                        v: {fmt.vcodec}
                      </span>
                    {/if}

                    {#if fmt.acodec && fmt.acodec !== 'none'}
                      <span
                        class="rounded-md border border-slate-700/80 bg-slate-900 px-1.5 py-0.5 text-[11px] text-slate-300"
                      >
                        a: {fmt.acodec}
                      </span>
                    {/if}

                    {#if fmt.has_video && !fmt.has_audio}
                      <span
                        class="rounded-md border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 text-[11px] font-medium text-sky-300"
                      >
                        Video only · auto-merged with best audio
                      </span>
                    {:else if fmt.has_video && fmt.has_audio}
                      <span
                        class="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-300"
                      >
                        Video + Audio
                      </span>
                    {:else if fmt.has_audio}
                      <span
                        class="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-300"
                      >
                        Audio only
                      </span>
                    {/if}
                  </div>
                </button>
              {/each}
            </div>
          {/if}
        </div>
      </div>
    {/if}

    <div class="space-y-2.5 border-t border-slate-800/80 pt-4">
      <label class="flex cursor-pointer items-center gap-2.5 text-sm text-slate-200 select-none">
        <input
          type="checkbox"
          bind:checked={embedMetadata}
          class="h-4 w-4 rounded border-slate-600 bg-slate-950 text-sky-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900"
        />
        <span>Embed metadata tags (title, uploader, date)</span>
      </label>

      <label class="flex cursor-pointer items-center gap-2.5 text-sm text-slate-200 select-none">
        <input
          type="checkbox"
          bind:checked={downloadThumbnail}
          class="h-4 w-4 rounded border-slate-600 bg-slate-950 text-sky-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900"
        />
        <span>Download &amp; embed thumbnail</span>
      </label>
    </div>

    {#if submitError}
      <div
        role="alert"
        class="flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-950/50 px-4 py-3 text-sm text-rose-200"
      >
        <svg
          xmlns="http://www.w3.org/2000/svg"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
          class="mt-0.5 h-4 w-4 shrink-0 text-rose-400"
          aria-hidden="true"
        >
          <circle cx="12" cy="12" r="10" />
          <path d="m15 9-6 6" />
          <path d="m9 9 6 6" />
        </svg>
        <p class="leading-relaxed break-words">{submitError}</p>
      </div>
    {/if}

    <button
      type="submit"
      disabled={!canSubmit}
      aria-busy={submitting}
      class="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-500 px-5 py-3 text-sm font-semibold text-slate-950 shadow-sm shadow-emerald-500/20 transition-colors hover:bg-emerald-400 disabled:cursor-not-allowed disabled:opacity-55 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900"
    >
      {#if submitting}
        <svg
          xmlns="http://www.w3.org/2000/svg"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2.5"
          class="h-4 w-4 animate-spin"
          aria-hidden="true"
        >
          <circle cx="12" cy="12" r="10" class="opacity-25" />
          <path d="M12 2a10 10 0 0 1 10 10" class="opacity-90" />
        </svg>
        <span>Queueing Download…</span>
      {:else}
        <svg
          xmlns="http://www.w3.org/2000/svg"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
          class="h-4 w-4"
          aria-hidden="true"
        >
          <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
          <polyline points="7 10 12 15 17 10" />
          <line x1="12" x2="12" y1="15" y2="3" />
        </svg>
        <span>Queue Download</span>
      {/if}
    </button>
  </form>
</section>
