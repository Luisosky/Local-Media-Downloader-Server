<script lang="ts">
  import type { AnalyzeResponse } from '../types/api';
  import { formatDuration, isValidHttpUrl } from '../services/formatters';

  interface Props {
    media: AnalyzeResponse;
  }

  let { media }: Props = $props();

  let thumbnailError = $state(false);

  $effect(() => {
    void media;
    void media.thumbnail;
    thumbnailError = false;
  });

  let thumbnailUrl = $derived(
    media.thumbnail && media.thumbnail.trim().length > 0 && !thumbnailError
      ? media.thumbnail
      : null
  );

  let sourceUrl = $derived.by(() => {
    const candidate = media.webpage_url ?? media.url;
    return isValidHttpUrl(candidate) ? candidate : null;
  });

  let durationLabel = $derived(
    media.duration_seconds !== null &&
      media.duration_seconds !== undefined &&
      Number.isFinite(media.duration_seconds) &&
      media.duration_seconds >= 0
      ? formatDuration(media.duration_seconds)
      : null
  );
</script>

<article
  class="overflow-hidden rounded-2xl border border-slate-800 bg-slate-900/80 shadow-xl shadow-slate-950/50"
>
  <div class="relative aspect-video w-full overflow-hidden bg-slate-950">
    {#if thumbnailUrl}
      <img
        src={thumbnailUrl}
        alt={media.title}
        referrerpolicy="no-referrer"
        loading="lazy"
        onerror={() => {
          thumbnailError = true;
        }}
        class="h-full w-full object-cover"
      />
    {:else}
      <div
        class="flex h-full w-full flex-col items-center justify-center gap-2 bg-gradient-to-br from-slate-900 to-slate-950 text-slate-500"
      >
        <svg
          xmlns="http://www.w3.org/2000/svg"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.5"
          stroke-linecap="round"
          stroke-linejoin="round"
          class="h-12 w-12 text-slate-600"
          aria-hidden="true"
        >
          <rect width="18" height="14" x="3" y="5" rx="2" />
          <path d="m10 9 5 3-5 3Z" />
        </svg>
        <span class="text-xs font-medium text-slate-500">No preview thumbnail available</span>
      </div>
    {/if}

    {#if media.is_live}
      <span
        class="absolute bottom-2.5 right-2.5 inline-flex items-center gap-1.5 rounded-md bg-rose-600/95 px-2.5 py-1 text-xs font-semibold tracking-wide text-white shadow-md"
      >
        <span class="h-1.5 w-1.5 rounded-full bg-white animate-pulse" aria-hidden="true"></span>
        LIVE
      </span>
    {:else if durationLabel}
      <span
        class="absolute bottom-2.5 right-2.5 rounded-md bg-slate-950/85 px-2 py-0.5 text-xs font-medium tabular-nums text-slate-100 ring-1 ring-white/10"
      >
        {durationLabel}
      </span>
    {/if}
  </div>

  <div class="space-y-4 p-5">
    <div class="flex flex-wrap items-center gap-2">
      {#if media.extractor}
        <span
          class="inline-flex items-center rounded-full border border-sky-500/30 bg-sky-500/10 px-2.5 py-0.5 text-xs font-medium text-sky-300"
        >
          {media.extractor}
        </span>
      {/if}

      <span
        class="inline-flex items-center rounded-full border border-slate-700/80 bg-slate-800/80 px-2.5 py-0.5 text-xs font-medium text-slate-300 tabular-nums"
      >
        {media.formats.length} {media.formats.length === 1 ? 'format' : 'formats'} available
      </span>

      {#if media.is_live}
        <span
          class="inline-flex items-center rounded-full border border-rose-500/30 bg-rose-500/10 px-2.5 py-0.5 text-xs font-medium text-rose-300"
        >
          Live stream
        </span>
      {/if}
    </div>

    <h2 class="text-lg font-semibold leading-snug text-slate-100 break-words">
      {media.title}
    </h2>

    <div
      class="flex flex-wrap items-center justify-between gap-3 border-t border-slate-800/80 pt-3.5 text-sm text-slate-400"
    >
      <div class="flex min-w-0 items-center gap-2">
        <svg
          xmlns="http://www.w3.org/2000/svg"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
          class="h-4 w-4 shrink-0 text-slate-500"
          aria-hidden="true"
        >
          <path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2" />
          <circle cx="12" cy="7" r="4" />
        </svg>
        <span class="truncate" title={media.uploader ?? 'Unknown uploader'}>
          {media.uploader || 'Unknown uploader'}
        </span>
      </div>

      {#if sourceUrl}
        <a
          href={sourceUrl}
          target="_blank"
          rel="noopener noreferrer"
          class="inline-flex shrink-0 items-center gap-1.5 rounded-lg px-2 py-1 text-xs font-medium text-sky-400 transition-colors hover:bg-sky-500/10 hover:text-sky-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-900"
        >
          <span>Open source</span>
          <svg
            xmlns="http://www.w3.org/2000/svg"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="2"
            stroke-linecap="round"
            stroke-linejoin="round"
            class="h-3.5 w-3.5"
            aria-hidden="true"
          >
            <path d="M15 3h6v6" />
            <path d="M10 14 21 3" />
            <path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
          </svg>
        </a>
      {/if}
    </div>
  </div>
</article>
