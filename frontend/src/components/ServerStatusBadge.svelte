<script lang="ts">
  import type { HealthResponse } from '../types/api';

  interface Props {
    health: HealthResponse | null;
    loading?: boolean;
    error?: string | null;
    onRefresh: () => void;
  }

  let { health, loading = false, error = null, onRefresh }: Props = $props();

  let isChecking = $derived(loading && health === null);
  let isOnline = $derived(!error && health !== null && health.status.toLowerCase() === 'ok');

  let statusLabel = $derived(
    isChecking ? 'Checking…' : isOnline ? 'Online' : 'Offline'
  );

  let statusClasses = $derived(
    isChecking
      ? 'border-sky-500/30 bg-sky-500/10 text-sky-300'
      : isOnline
        ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
        : 'border-rose-500/30 bg-rose-500/10 text-rose-300'
  );

  let dotClasses = $derived(
    isChecking
      ? 'bg-sky-400 animate-pulse'
      : isOnline
        ? 'bg-emerald-400'
        : 'bg-rose-400'
  );

  let capabilityItems = $derived.by(() => {
    const caps = health?.capabilities ?? {};
    return [
      {
        label: 'yt-dlp',
        available: health ? Boolean(caps.yt_dlp ?? caps['yt-dlp']) : null
      },
      {
        label: 'FFmpeg',
        available: health ? Boolean(caps.ffmpeg) : null
      },
      {
        label: 'Deno',
        available: health ? Boolean(caps.deno) : null
      }
    ];
  });
</script>

<div
  class="flex flex-wrap items-center gap-2 rounded-xl border border-slate-800 bg-slate-900/90 px-3 py-2 text-xs shadow-sm"
  aria-live="polite"
>
  <span
    class="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-medium {statusClasses}"
    title={error ?? (health ? `${health.app}: ${health.status}` : 'Server status unavailable')}
  >
    <span class="h-2 w-2 rounded-full {dotClasses}" aria-hidden="true"></span>
    <span>{statusLabel}</span>
  </span>

  <span
    class="inline-flex items-center gap-1.5 rounded-full border border-slate-700/80 bg-slate-950/70 px-2.5 py-0.5 text-slate-300 tabular-nums"
    title="Active and queued downloads"
  >
    {#if health}
      <span>
        Queue: <strong class="font-semibold text-slate-100">{health.queue.active}/{health.queue.max_concurrent_downloads}</strong>
      </span>
      <span class="text-slate-600" aria-hidden="true">·</span>
      <span>{health.queue.queued} queued</span>
    {:else}
      <span class="text-slate-400">Queue: --/--</span>
    {/if}
  </span>

  <div class="flex flex-wrap items-center gap-1.5" aria-label="Server capabilities">
    {#each capabilityItems as cap (cap.label)}
      <span
        class="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-medium {cap.available === true
          ? 'border-emerald-500/25 bg-emerald-500/10 text-emerald-300'
          : cap.available === false
            ? 'border-amber-500/25 bg-amber-500/10 text-amber-300'
            : 'border-slate-700/80 bg-slate-950/60 text-slate-400'}"
        title={cap.available === null
          ? `${cap.label}: unknown`
          : cap.available
            ? `${cap.label}: available`
            : `${cap.label}: unavailable`}
        aria-label={`${cap.label}: ${cap.available === null ? 'unknown' : cap.available ? 'available' : 'unavailable'}`}
      >
        <span
          class="h-1.5 w-1.5 rounded-full {cap.available === true
            ? 'bg-emerald-400'
            : cap.available === false
              ? 'bg-amber-400'
              : 'bg-slate-500'}"
          aria-hidden="true"
        ></span>
        <span>{cap.label}</span>
      </span>
    {/each}
  </div>

  <button
    type="button"
    onclick={onRefresh}
    disabled={loading}
    aria-label="Refresh server status"
    title={error ? `Refresh server status (${error})` : 'Refresh server status'}
    class="inline-flex items-center justify-center rounded-lg border border-slate-700 bg-slate-800/80 p-1.5 text-slate-300 transition-colors hover:border-slate-600 hover:bg-slate-800 hover:text-slate-100 disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-400 focus-visible:ring-offset-2 focus-visible:ring-offset-slate-950"
  >
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
      class="h-3.5 w-3.5 {loading ? 'animate-spin text-sky-400' : ''}"
      aria-hidden="true"
    >
      <path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8" />
      <path d="M21 3v5h-5" />
    </svg>
  </button>

  {#if error}
    <span class="sr-only">Server status error: {error}</span>
  {/if}
</div>
